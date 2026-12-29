"""The capture index follows the breaker as the pages do.

Two paths to archive.org did not:

  * a refused connection (TCP) on the index went to the breaker as a soft
    failure, was asked again 5 s and 10 s later, then by the fallback query:
    five connections for one index to an address refusing them, the rate
    untouched, and only the soft three-minute pause at the fifth;
  * the resume pages of a long index looked at the breaker for the first page
    only, and fed it nothing: opened by another scan, it let the walk go on,
    up to fifty heavy pages, through the cooldown.

Simulated on a clock the test owns (tests/fake_archive.py).
"""
import asyncio
import json
import random
from collections import Counter
from types import SimpleNamespace

import aiohttp
import pytest
from aiohttp.client_reqrep import ConnectionKey, RequestInfo
from yarl import URL

from config import settings
from services import archive_health, archive_rate, cdx
from tests.fake_archive import FakeArchive, FakeResponse, quiet_scraper, run_virtual

_URL = URL(cdx.CDX_URL)
_RI = RequestInfo(url=_URL, method="GET", headers={}, real_url=_URL)
_CK = ConnectionKey(host="web.archive.org", port=443, is_ssl=True, ssl=None,
                    proxy=None, proxy_auth=None, proxy_headers_hash=None)
_HEADER = ["timestamp", "original", "statuscode", "mimetype", "digest"]
_ROW = ["20200101000000", "http://ex.com/", "200", "text/html", "AAA"]


def refused():
    return aiohttp.ClientConnectorError(
        connection_key=_CK, os_error=ConnectionRefusedError(111, "Connection refused"))


class IndexResponse(FakeResponse):
    def __init__(self, status=200, headers=None, rows=None):
        self._raw = json.dumps([_HEADER, _ROW] if rows is None else rows).encode()
        super().__init__(status, headers, body=self._raw)

    def raise_for_status(self):
        if self.status >= 400:
            raise aiohttp.ClientResponseError(request_info=_RI, history=(), status=self.status,
                                              message="x", headers=self.headers)

    async def read(self):
        return self._raw


@pytest.fixture(autouse=True)
def _quiet(monkeypatch, tmp_path):
    quiet_scraper(monkeypatch)
    monkeypatch.setattr(random, "uniform", lambda a, b: (a + b) / 2)
    monkeypatch.setattr(settings, "url_inventory_max", 0)
    monkeypatch.setattr(cdx, "_CACHE_DIR", tmp_path / "cache")

    async def _inline(fn, *a, **k):     # a thread lets the simulated clock run ahead
        return fn(*a, **k)
    monkeypatch.setattr(asyncio, "to_thread", _inline)


def _run(monkeypatch, archive, body):
    archive.install(monkeypatch, cdx)

    async def main(loop):
        monkeypatch.setattr(cdx, "time", SimpleNamespace(monotonic=loop.time, time=loop.time))
        return await body(loop)
    return run_virtual(monkeypatch, main)


# --- a refused connection on the index ----------------------------------------

def test_a_refused_index_is_asked_once_and_counts_as_a_block(monkeypatch):
    import routers.scan as scan_module
    archive = FakeArchive(lambda n, url: refused())
    seen = {}

    async def body(loop):
        for domain in ("one.example", "two.example", "three.example", "one.example"):
            try:
                await scan_module._fetch_index(domain)
            except Exception as exc:
                seen.setdefault("errors", []).append(exc)
            seen.setdefault("sent", []).append(len(archive.sent))
        seen["rate"] = archive_rate.current_rate_per_minute()
        seen["hard"] = archive_health.is_hard_block()
    _run(monkeypatch, archive, body)

    # One request per index, and none once two refusals have opened the
    # breaker as a block (the third domain), nor for a domain refused a
    # moment ago (the first one again).
    assert seen["sent"] == [1, 2, 2, 2]
    assert seen["hard"] is True
    # Cut once per refusal, as for a page.
    assert seen["rate"] < settings.archive_rate_per_minute / 2
    assert all(isinstance(e, RuntimeError) for e in seen["errors"])
    assert scan_module.classify_failure(seen["errors"][0])[0] == "archive_paused"
    assert isinstance(seen["errors"][0], cdx.CdxBlocked)


def test_a_refused_index_still_serves_an_earlier_answer(monkeypatch):
    import routers.scan as scan_module
    archive = FakeArchive(lambda n, url: refused())
    out = {}

    async def body(loop):
        cdx._save_cache_sync("held.example", {"snapshots": [
            {"timestamp": "20200101000000", "url": "http://held.example/", "statuscode": "200",
             "mimetype": "text/html", "digest": "A"}], "total_found": 1})
        # Past its six hours: only an index that cannot be read now serves it.
        await asyncio.sleep(7 * 3600)
        out["index"] = await scan_module._fetch_index("held.example")
    _run(monkeypatch, archive, body)
    assert len(archive.sent) == 1
    assert out["index"]["stale"] is True and out["index"]["total_found"] == 1


# --- a certificate this machine does not trust ---------------------------------

def test_a_certificate_not_trusted_is_not_blamed_on_the_archive(monkeypatch):
    """A Python with no root certificates: the person read that archive.org had
    refused the request, and three attempts paused every scan."""
    import ssl

    import routers.scan as scan_module
    archive = FakeArchive(lambda n, url: aiohttp.ClientConnectorCertificateError(
        _CK, ssl.SSLCertVerificationError(1, "self-signed certificate in certificate chain")))
    seen = {}

    async def body(loop):
        for _ in range(6):
            try:
                await scan_module._fetch_index("one.example")
            except Exception as exc:
                seen["error"] = exc
        seen["open"] = archive_health.is_open()
        seen["rate"] = archive_rate.current_rate_per_minute()
    _run(monkeypatch, archive, body)
    assert len(archive.sent) == 6, "one connection each time it is asked: no retry, no fallback"
    assert not seen["open"] and seen["rate"] == settings.archive_rate_per_minute
    assert scan_module.classify_failure(seen["error"])[0] == "tls_untrusted"


# --- archive.org not reached from this machine ---------------------------------

def _no_name():
    return aiohttp.ClientConnectorDNSError(_CK, OSError(-3, "Temporary failure in name resolution"))


def _no_network():
    return aiohttp.ClientConnectorError(_CK, OSError(101, "Network is unreachable"))


@pytest.mark.parametrize("failure", [_no_name, _no_network], ids=["dns", "no-network"])
def test_a_machine_without_dns_or_network_does_not_blame_the_archive(monkeypatch, failure):
    """Read as archive.org refusing the request, "temporary on their side":
    five attempts, the breaker opened, every scan paused."""
    import routers.scan as scan_module
    archive = FakeArchive(lambda n, url: failure())
    seen = {}

    async def body(loop):
        for _ in range(6):
            try:
                await scan_module._fetch_index("one.example")
            except Exception as exc:
                seen["error"] = exc
        seen["open"] = archive_health.is_open()
        seen["rate"] = archive_rate.current_rate_per_minute()
    _run(monkeypatch, archive, body)
    assert len(archive.sent) == 6, "one try each time it is asked: no retry, no fallback"
    assert not seen["open"] and seen["rate"] == settings.archive_rate_per_minute
    assert scan_module.classify_failure(seen["error"])[0] == "network_unreachable"


def _pages_without_a_name(monkeypatch, back_after: float | None):
    """40 pages whose index was cached, the name not resolved until
    `back_after` seconds into the download (never with None)."""
    from services import archive_events, scraper
    from tests.fake_archive import snapshots
    recorded = []

    async def _record(kind, **_k):
        recorded.append(kind)
    monkeypatch.setattr(archive_events, "record", _record)
    seen = {}

    def plan(n, url):
        now = asyncio.get_running_loop().time() - seen["start"]
        return _no_name() if back_after is None or now < back_after else FakeResponse()
    archive = FakeArchive(plan)
    archive.install(monkeypatch, scraper)

    async def main(loop):
        seen["start"] = loop.time()
        pages = await scraper.scrape_snapshots(snapshots(40), "job", deadline=loop.time() + 3300)
        return pages, loop.time() - seen["start"]
    pages, elapsed = run_virtual(monkeypatch, main)
    # Each failure was a cut connection, fed the breaker and the pauses.
    assert recorded == [] and not archive_health.is_open() and archive_health._fails == []
    assert archive_rate.current_rate_per_minute() >= settings.archive_rate_per_minute
    return Counter(p.get("error") for p in pages), len(archive.sent), elapsed


def test_pages_that_cannot_reach_the_archive_for_a_moment_are_tried_again(monkeypatch):
    errors, sent, _ = _pages_without_a_name(monkeypatch, back_after=15)
    assert errors == {None: 40} and sent > 40


def test_pages_that_cannot_reach_the_archive_stop_the_requests_and_are_not_called_cut(monkeypatch):
    """Counted on the last try of a page only, the run that stops the
    requests came after the first three tries of every page: a machine
    without DNS kept its scan for over half an hour, for 40 pages, and the
    pages left were written up as archive.org cutting the connection."""
    errors, sent, elapsed = _pages_without_a_name(monkeypatch, back_after=None)
    assert errors == {"unreachable": 40}
    assert sent < 20 and elapsed < 120, "a run of them stops the requests"


def test_no_route_to_host_still_counts_against_the_archive(monkeypatch):
    # A firewall on the way can answer it: not taken for this machine's fault.
    import routers.scan as scan_module
    archive = FakeArchive(lambda n, url: aiohttp.ClientConnectorError(_CK, OSError(113, "No route to host")))
    seen = {}

    async def body(loop):
        try:
            await scan_module._fetch_index("one.example")
        except Exception as exc:
            seen["error"] = exc
    _run(monkeypatch, archive, body)
    assert len(archive.sent) > 1
    assert scan_module.classify_failure(seen["error"])[0] != "network_unreachable"


# --- the resume pages -------------------------------------------------------

_KEY = [[], ["resume-key-of-the-second-page-long-enough"]]
_WWW = ["20210101000000", "http://www.partial.example/", "200", "text/html", "BBB"]


@pytest.mark.parametrize("second,max_snapshots,partial", [
    (lambda: IndexResponse(rows=[_HEADER, _WWW]), 100, None),                   # the end of the index
    (lambda: IndexResponse(503), 100, "interrupted"),
    (lambda: asyncio.TimeoutError(), 100, "interrupted"),
    (lambda: IndexResponse(rows=[_HEADER, _WWW, *_KEY]), 2, "limit"),            # as much as asked for
], ids=["whole", "503", "timeout", "budget"])
def test_an_index_read_in_part_says_so_and_is_kept_saying_so(monkeypatch, second, max_snapshots, partial):
    """Sorted by address, the index lost whole hosts at the end of the
    alphabet, www among them, and the part was served and kept as the whole."""
    archive = FakeArchive(lambda n, url: IndexResponse(rows=[_HEADER, _ROW, *_KEY]) if n == 1 else second())
    seen = {}

    async def body(loop):
        seen["read"] = await cdx.fetch_cdx_snapshots("partial.example", max_snapshots=max_snapshots, retries=0)
        seen["kept"] = await cdx.fetch_cdx_snapshots("partial.example", max_snapshots=max_snapshots, retries=0)
    _run(monkeypatch, archive, body)
    assert seen["read"].get("partial") == partial and seen["kept"].get("partial") == partial
    assert len(archive.sent) == 2, "the second look is answered by the cache"


def test_a_first_page_cut_short_is_an_index_read_in_part(monkeypatch):
    whole = json.dumps([_HEADER, _ROW, _WWW, *_KEY]).encode()
    cut = whole[: whole.index(b'"http://www.partial.example/"') + 5]
    archive = FakeArchive(lambda n, url: _Raw(cut))
    seen = {}

    async def body(loop):
        seen["read"] = await cdx.fetch_cdx_snapshots("partial.example", retries=0)
    _run(monkeypatch, archive, body)
    assert seen["read"]["total_found"] == 1 and seen["read"]["partial"] == "interrupted"


class _Raw(IndexResponse):
    def __init__(self, raw):
        super().__init__()
        self._raw = raw


def _endless_index(n, url):
    """Every page names the next one."""
    return IndexResponse(rows=[_HEADER, _ROW, [], [f"resume-key-number-{n:04d}-long-enough"]])


@pytest.mark.parametrize("how", ["hard", "soft"])
def test_the_resume_pages_stop_when_the_breaker_opens(monkeypatch, how):
    archive = FakeArchive(_endless_index, latency=2.0)
    seen = {}

    async def body(loop):
        async def another_scan_trips_the_breaker():
            await asyncio.sleep(5)
            if how == "hard":
                archive_health.record_hard_block()
                archive_health.record_hard_block()
            else:
                for _ in range(5):
                    archive_health.record_failure()
            seen["opened_at"] = loop.time()
        trip = asyncio.ensure_future(another_scan_trips_the_breaker())
        await cdx.fetch_cdx_snapshots("ex.com", use_cache=False, max_snapshots=10_000,
                                      deadline_seconds=240)
        await trip
    _run(monkeypatch, archive, body)
    assert len(archive.sent) >= 3            # the walk had started
    assert [w for w, _ in archive.sent if w > seen["opened_at"]] == []


@pytest.mark.parametrize("answer,counted", [
    (lambda: IndexResponse(status=500), "soft"),
    (lambda: refused(), "hard"),
])
def test_a_resume_page_that_fails_feeds_the_breaker(monkeypatch, answer, counted):
    def plan(n, url):
        return _endless_index(n, url) if n == 1 else answer()
    archive = FakeArchive(plan, latency=0.5)

    async def body(loop):
        return await cdx.fetch_cdx_snapshots("ex.com", use_cache=False, deadline_seconds=240)
    out = _run(monkeypatch, archive, body)
    assert len(archive.sent) == 2 and out["total_found"] == 1
    if counted == "soft":
        # Among the recent answers the failure rate rule reads (the first
        # page's success, recorded after the walk, clears the streak).
        assert [failed for _, failed in archive_health._recent].count(True) == 1
    else:
        assert len(archive_health._hard_fails) == 1
        assert archive_rate.current_rate_per_minute() == settings.archive_rate_per_minute / 2


# --- a resume page answered 503 ----------------------------------------------

def _then(*answers):
    """The first page names a second one, which gets `answers` in order, then its rows."""
    left = list(answers)

    def plan(n, url):
        if n == 1:
            return IndexResponse(rows=[_HEADER, _ROW, *_KEY])
        return left.pop(0)() if left else IndexResponse(rows=[_HEADER, _WWW])
    return plan


def _sent(archive):
    return [when for when, _ in archive.sent]


def test_a_resume_page_answered_503_is_asked_again_as_the_first_page_is(monkeypatch):
    """Their front door answers 503 when it has no room, whatever the
    question: the walk stopped there, and the index was read in part."""
    archive = FakeArchive(_then(lambda: IndexResponse(503), lambda: IndexResponse(503)))

    async def body(loop):
        return await cdx.fetch_cdx_snapshots("partial.example", use_cache=False, retries=3)
    out = _run(monkeypatch, archive, body)
    assert out["total_found"] == 2 and "partial" not in out
    when = _sent(archive)
    # 5 s after the first 503, 10 s after the second, as for the first page.
    assert len(when) == 4 and [round(b - a) for a, b in zip(when[1:], when[2:])] == [5, 10]


def test_a_resume_page_is_asked_again_no_more_than_the_first_page(monkeypatch):
    archive = FakeArchive(_then(*[lambda: IndexResponse(503)] * 10))

    async def body(loop):
        return await cdx.fetch_cdx_snapshots("partial.example", use_cache=False, retries=2)
    out = _run(monkeypatch, archive, body)
    assert len(archive.sent) == 1 + 1 + 2
    assert out["total_found"] == 1 and out["partial"] == "interrupted"


@pytest.mark.parametrize("latency,sent", [(10, 3), (13, 2)])
def test_a_resume_page_is_asked_again_only_with_the_time_to_answer(monkeypatch, latency, sent):
    # A 60 s call: a request leaves with 30 s at least. Two answers of 13 s
    # and the wait of 5 s leave 29.
    archive = FakeArchive(_then(lambda: IndexResponse(503)), latency=latency)

    async def body(loop):
        return await cdx.fetch_cdx_snapshots("partial.example", use_cache=False, retries=3,
                                             deadline_seconds=60, request_timeout=60)
    out = _run(monkeypatch, archive, body)
    assert len(archive.sent) == sent
    assert out.get("partial") == (None if sent == 3 else "interrupted")


@pytest.mark.parametrize("answer", [
    lambda: IndexResponse(403),
    lambda: IndexResponse(503, {"Retry-After": "600"}),     # a pause longer than the call
    lambda: refused(),
], ids=["refused", "pause-too-long", "connection-refused"])
def test_a_resume_page_refused_is_not_asked_again(monkeypatch, answer):
    archive = FakeArchive(_then(answer, answer))

    async def body(loop):
        return await cdx.fetch_cdx_snapshots("partial.example", use_cache=False, retries=3)
    out = _run(monkeypatch, archive, body)
    assert len(archive.sent) == 2 and out["partial"] == "interrupted"


def test_a_503_that_opens_the_breaker_is_not_asked_again(monkeypatch):
    archive = FakeArchive(_then(lambda: IndexResponse(503)))

    async def body(loop):
        for _ in range(4):              # another scan's failures, one short of the pause
            archive_health.record_failure()
        return await cdx.fetch_cdx_snapshots("partial.example", use_cache=False, retries=3)
    out = _run(monkeypatch, archive, body)
    assert len(archive.sent) == 2 and out["partial"] == "interrupted"
