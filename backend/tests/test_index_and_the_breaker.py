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


# --- the resume pages -------------------------------------------------------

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
