"""Common Crawl, the second archive: the index, the records, the politeness.

Everything runs against tests/fake_commoncrawl.LocalCommonCrawl, an aiohttp
server on 127.0.0.1 standing in for both Common Crawl hosts: real sockets, so
the reading of a body that arrives in several network reads (CC-01) and the
one-connection rule on the index are observed and not assumed. No test asks
Common Crawl itself, and the suite's network guard would refuse it.
"""
from __future__ import annotations

import asyncio
import time

import aiohttp
import pytest
from aiohttp import web

from config import settings
from services import archive_health, archive_rate, cc_fetch, cc_politeness as polite, cdx
from services import commoncrawl, identity
from services.net_guard import BlockedAddressError, guarded_get, is_commoncrawl_url
from tests.fake_commoncrawl import (
    CrawlFile, LocalCommonCrawl, collinfo, filename, http, index_row, page_record, record,
)

DOMAIN = "example.com"
CRAWL_A, CRAWL_B = "CC-MAIN-2019-04", "CC-MAIN-2023-50"


@pytest.fixture(autouse=True)
def _isolated(monkeypatch, tmp_path):
    # These modules only run on an instance that turned Common Crawl on, and
    # every request now checks the switch (cc_politeness.request).
    monkeypatch.setattr(settings, "commoncrawl_enabled", True)
    monkeypatch.setattr(cdx, "_CACHE_DIR", tmp_path / "cdx-cache")
    monkeypatch.setattr(settings, "cc_index_rate_per_minute", 100000)
    monkeypatch.setattr(settings, "cc_index_rate_max", 100000)
    monkeypatch.setattr(settings, "cc_data_rate_per_minute", 100000)
    monkeypatch.setattr(settings, "cc_data_rate_max", 100000)
    monkeypatch.setattr(polite, "MIN_BACKOFF_SECONDS", 0.01)

    async def _agent():
        return "WayTrace-tests/1.0 (+https://example.invalid)"
    monkeypatch.setattr(identity, "current_user_agent", _agent)

    class _Store:
        async def update_job(self, *a, **k):
            return None
    monkeypatch.setattr(cc_fetch, "store", _Store())
    polite.reset()
    commoncrawl.reset_state_for_tests()
    archive_rate.reset()
    yield
    polite.reset()


def _point_at(monkeypatch, server):
    monkeypatch.setattr(commoncrawl, "INDEX_ORIGIN", server.origin)
    monkeypatch.setattr(commoncrawl, "DATA_ORIGIN", server.origin)
    allowed = lambda url: isinstance(url, str) and url.startswith(server.origin + "/")  # noqa: E731
    monkeypatch.setattr(polite.INDEX, "url_allowed", allowed)
    monkeypatch.setattr(polite.DATA, "url_allowed", allowed)


def _archive(pages: dict[str, list[tuple[str, str, bytes]]]):
    """crawl id -> [(url, timestamp, record bytes)] as index rows and files."""
    crawls, files = {}, {}
    for crawl, items in pages.items():
        f = CrawlFile(filename(crawl))
        rows = []
        for url, ts, member in items:
            off, length = f.add(member)
            rows.append(index_row(url, ts, f.name, off, length))
        crawls[crawl] = rows
        files[f.name] = bytes(f.data)
    return crawls, files


def _html(n: int) -> str:
    return f"<html><body><p>page {n}</p><footer>contact{n}@example.com</footer></body></html>"


# --- the two hosts, and nothing else ---------------------------------------------

@pytest.mark.parametrize("url,ok", [
    ("https://index.commoncrawl.org/CC-MAIN-2024-10-index", True),
    ("https://data.commoncrawl.org/crawl-data/x.warc.gz", True),
    ("https://data.commoncrawl.org:443/x", True),
    ("http://index.commoncrawl.org/collinfo.json", False),        # not TLS
    ("https://index.commoncrawl.org:8443/x", False),              # another port
    ("https://user@data.commoncrawl.org/x", False),
    ("https://commoncrawl.org/", False),
    ("https://evil.data.commoncrawl.org/x", False),
    ("https://data.commoncrawl.org.evil.example/x", False),
    ("https://169.254.169.254/latest/meta-data", False),
    ("https://[::1/", False),
    (None, False),
])
def test_only_the_two_common_crawl_hosts_pass(url, ok):
    assert is_commoncrawl_url(url) is ok


@pytest.mark.asyncio
async def test_guarded_get_checks_the_first_address_and_every_redirect():
    hops = []

    class _Resp:
        def __init__(self, status, location=None):
            self.status, self.headers = status, ({"Location": location} if location else {})

            class _C:
                async def read(self, n=-1):
                    return b""
            self.content = _C()

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        def close(self):
            pass

    class _Session:
        def get(self, url, **kw):
            hops.append(url)
            if url.endswith("/start"):
                return _Resp(302, "https://data.commoncrawl.org/next")
            if url.endswith("/next"):
                return _Resp(302, "http://169.254.169.254/")
            return _Resp(200)

    with pytest.raises(BlockedAddressError):
        async with guarded_get(_Session(), "https://192.0.2.1/x", url_allowed=is_commoncrawl_url):
            pass
    assert hops == []                                   # nothing sent
    with pytest.raises(BlockedAddressError):
        async with guarded_get(_Session(), "https://index.commoncrawl.org/start",
                               url_allowed=is_commoncrawl_url):
            pass
    assert hops == ["https://index.commoncrawl.org/start", "https://data.commoncrawl.org/next"]


# --- the crawl list and the crawl choice ------------------------------------------

def test_the_crawl_list_keeps_valid_ids_and_ignores_the_address_it_gives():
    info = collinfo(("CC-MAIN-2024-10", "2024-02-20T00:00:00", "2024-03-05T00:00:00"),
                    ("CC-MAIN-2012", "2012-01-01", "2012-12-31"))
    info.append({"id": "CC-MAIN-2024-10/../../admin", "from": "2024-01-01"})
    info.append({"id": "CC-MAIN-2020-05", "cdx-api": "http://169.254.169.254/latest"})
    info.append("not an entry")
    crawls = commoncrawl.clean_collinfo(info)
    assert [c["id"] for c in crawls] == ["CC-MAIN-2024-10", "CC-MAIN-2020-05"]
    assert all(set(c) == {"id", "from", "to"} for c in crawls)
    assert commoncrawl.index_url("CC-MAIN-2020-05") == f"{commoncrawl.INDEX_ORIGIN}/CC-MAIN-2020-05-index"
    with pytest.raises(ValueError):
        commoncrawl.index_url("../collinfo")
    assert commoncrawl.clean_collinfo({"crawls": []}) == []


def test_one_crawl_a_year_within_the_dates_spread_past_the_cap():
    crawls = commoncrawl.clean_collinfo(collinfo(*[
        (f"CC-MAIN-{y}-{w:02d}", f"{y}-{m:02d}-01", f"{y}-{m:02d}-20")
        for y in range(2013, 2027) for w, m in ((10, 3), (40, 10))]))
    picked = commoncrawl.select_crawls(crawls, max_crawls=50)
    assert [c["id"] for c in picked] == [f"CC-MAIN-{y}-40" for y in range(2013, 2027)]
    ranged = commoncrawl.select_crawls(crawls, date_from="2016-01", date_to="2018-06", max_crawls=50)
    assert [c["id"] for c in ranged] == ["CC-MAIN-2016-40", "CC-MAIN-2017-40", "CC-MAIN-2018-10"]
    capped = commoncrawl.select_crawls(crawls, max_crawls=4)
    assert len(capped) == 4 and capped[0]["id"] == "CC-MAIN-2013-40" and capped[-1]["id"] == "CC-MAIN-2026-40"


# --- rows ------------------------------------------------------------------------------

def test_only_usable_rows_on_the_domain_in_a_response_file_are_kept():
    good = commoncrawl.normalize_row(index_row(f"https://www.{DOMAIN}/a", "20240221051234",
                                               filename(CRAWL_B), 0, 900), CRAWL_B)
    assert commoncrawl.is_cc_usable(good, DOMAIN)
    assert good["source"] == "commoncrawl" and good["mimetype"] == "text/html"
    for change in (
        {"url": "https://other.example/a"},
        {"url": f"https://evil{DOMAIN}/a"},
        {"filename": filename(CRAWL_B).replace("/warc/", "/robotstxt/")},
        {"filename": "crawl-data/CC-MAIN-2024-10/segments/1/warc/x.warc.gz?x-amz=1"},
        {"filename": "../../etc/passwd"},
        {"status": "301"},
        {"mimetype": "application/pdf"},
        {"length": settings.cc_max_record_bytes + 1},
        {"offset": -1},
    ):
        assert not commoncrawl.is_cc_usable({**good, **change}, DOMAIN), change


# --- reading the index -----------------------------------------------------------------

@pytest.mark.asyncio
async def test_the_index_is_read_one_connection_at_a_time_and_kept(monkeypatch):
    crawls, files = _archive({
        CRAWL_A: [(f"https://www.{DOMAIN}/p{i}", f"2019020{i}000000", page_record(
            f"https://www.{DOMAIN}/p{i}", f"2019020{i}000000", _html(i))) for i in range(1, 8)],
        CRAWL_B: [(f"https://blog.{DOMAIN}/q{i}", f"2023120{i}000000", page_record(
            f"https://blog.{DOMAIN}/q{i}", f"2023120{i}000000", _html(i))) for i in range(1, 5)],
    })
    monkeypatch.setattr(settings, "cc_max_pages_per_crawl", 2)
    async with LocalCommonCrawl(crawls, files, rows_per_page=3) as server:
        _point_at(monkeypatch, server)
        first = await commoncrawl.read_index(DOMAIN, deadline_seconds=30)
        assert server.peak["index"] == 1
        assert server.user_agents == {"WayTrace-tests/1.0 (+https://example.invalid)"}
        # collinfo, then per crawl a page count and two pages spread over it.
        assert server.counts == {"collinfo": 1, "count": 2, "page": 4, "data": 0}
        assert first["requests"] == 7 and first["partial"] is False
        a = next(c for c in first["crawls"] if c["id"] == CRAWL_A)
        assert (a["pages_total"], a["pages_read"]) == (3, 2)
        assert {r["source"] for r in first["snapshots"]} == {"commoncrawl"}
        assert {f"https://blog.{DOMAIN}/"} <= {r["url"] for r in first["host_rows"]}
        # Asked again: everything comes from what was kept.
        again = await commoncrawl.read_index(DOMAIN, deadline_seconds=30)
        assert server.counts["count"] == 2 and server.counts["page"] == 4
        assert again["requests"] == 0 and again["snapshots"] == first["snapshots"]


@pytest.mark.asyncio
async def test_a_crawl_with_no_captures_is_empty_not_failed(monkeypatch):
    crawls, files = _archive({CRAWL_B: [(f"https://{DOMAIN}/", "20231201000000",
                                         page_record(f"https://{DOMAIN}/", "20231201000000", _html(0)))]})
    info = collinfo((CRAWL_B, "2023-11-28", "2023-12-11"), (CRAWL_A, "2019-01-15", "2019-01-24"))
    async with LocalCommonCrawl(crawls, files, info=info) as server:
        _point_at(monkeypatch, server)
        result = await commoncrawl.read_index(DOMAIN, deadline_seconds=30)
    a = next(c for c in result["crawls"] if c["id"] == CRAWL_A)
    assert a["error"] is None and a["pages_total"] == 0 and a["complete"] is True
    assert result["partial"] is False and len(result["snapshots"]) == 1


@pytest.mark.asyncio
async def test_an_empty_crawl_list_is_an_error_and_is_not_kept(monkeypatch):
    async with LocalCommonCrawl({}, {}, info=[]) as server:
        _point_at(monkeypatch, server)
        with pytest.raises(polite.CcError):
            await commoncrawl.read_index(DOMAIN, deadline_seconds=10)
        assert not commoncrawl._collinfo_path().exists()


@pytest.mark.asyncio
async def test_a_short_deadline_leaves_the_rest_for_the_next_reading(monkeypatch):
    items = {f"CC-MAIN-{y}-10": [(f"https://{DOMAIN}/{y}", f"{y}0310000000",
                                  page_record(f"https://{DOMAIN}/{y}", f"{y}0310000000", _html(y)))]
             for y in range(2014, 2022)}
    crawls, files = _archive(items)
    # Each page count "takes" a hundred seconds: the clock the deadline is
    # read on jumps, and the real time it adds, a second jump made it count on
    # the speed of the machine, is nothing beside it.
    jump = [0.0]
    clock = lambda: time.monotonic() + jump[0]  # noqa: E731
    monkeypatch.setattr(polite, "_now", clock)
    monkeypatch.setattr(commoncrawl, "_now", clock)

    def slow(kind, n, request):
        if kind == "count":
            jump[0] += 100.0
        return None
    async with LocalCommonCrawl(crawls, files, script=slow) as server:
        _point_at(monkeypatch, server)
        # No attempt leaves with under two seconds to go: the fifth count
        # ends at 500 s of 501, and nothing more is sent.
        quick = await commoncrawl.read_index(DOMAIN, deadline_seconds=501)
        assert quick["partial"] is True and quick["stopped"] == "cc_deadline"
        assert server.counts["count"] == 5 and server.counts["page"] == 4
        # The years read are spread over the span, not the first ones only.
        years = sorted(int(s["timestamp"][:4]) for s in quick["snapshots"])
        assert years == [2014, 2016, 2018, 2020]
        full = await commoncrawl.read_index(DOMAIN, deadline_seconds=6000)
        assert full["partial"] is False and len(full["snapshots"]) == 8
        assert server.counts["count"] == 8 and server.counts["page"] == 8   # none asked twice


@pytest.mark.asyncio
async def test_the_budget_stops_the_index(monkeypatch):
    crawls, files = _archive({f"CC-MAIN-{y}-10": [(f"https://{DOMAIN}/", f"{y}0310000000", b"x")]
                              for y in range(2014, 2020)})
    async with LocalCommonCrawl(crawls, files) as server:
        _point_at(monkeypatch, server)
        budget = polite.RequestBudget(4)
        result = await commoncrawl.read_index(DOMAIN, deadline_seconds=30, budget=budget)
    assert result["stopped"] == "cc_budget" and budget.exhausted
    assert sum(server.counts.values()) == 4


# --- slowing down: 503 SlowDown, Retry-After, the breaker ------------------------------

@pytest.mark.asyncio
async def test_a_503_slowdown_with_retry_after_halves_the_rate_and_pauses_the_index(monkeypatch):
    crawls, files = _archive({CRAWL_B: [(f"https://{DOMAIN}/", "20231201000000", b"x")]})
    times = []

    def script(kind, n, request):
        times.append((kind, time.monotonic()))
        if kind == "count" and n == 1:
            return web.Response(status=503, text="<Error><Code>SlowDown</Code></Error>",
                                headers={"Retry-After": "0.4"})
        return None
    async with LocalCommonCrawl(crawls, files, script=script) as server:
        _point_at(monkeypatch, server)
        before = polite.INDEX.rate.current_rate_per_minute()
        result = await commoncrawl.read_index(DOMAIN, deadline_seconds=30)
    assert result["partial"] is False
    counts = [t for k, t in times if k == "count"]
    assert len(counts) == 2 and counts[1] - counts[0] >= 0.4      # the pause was kept
    assert polite.INDEX.rate.refusals == 1 and polite.INDEX.rate.pauses == 1
    assert polite.INDEX.rate.current_rate_per_minute() < before
    # archive.org's governor and breaker saw nothing of it.
    assert archive_rate.counters()["refusals"] == 0 and not archive_health.is_open()


@pytest.mark.asyncio
async def test_a_503_without_retry_after_backs_off_and_doubles(monkeypatch):
    monkeypatch.setattr(polite, "MIN_BACKOFF_SECONDS", 0.2)
    monkeypatch.setattr(settings, "cc_max_retries", 2)
    times = []

    def script(kind, n, request):
        times.append(time.monotonic())
        return web.Response(status=503, text="busy")
    async with LocalCommonCrawl({}, {}, script=script) as server:
        _point_at(monkeypatch, server)
        with pytest.raises(polite.CcHttpError):
            await commoncrawl.read_index(DOMAIN, deadline_seconds=30)
    assert len(times) == 3
    assert times[1] - times[0] >= 0.2 and times[2] - times[1] >= 0.4


def test_a_common_crawl_block_escalates_and_keeps_a_longer_pause_like_archive_org(monkeypatch):
    """Counted from the refusal and not from the end of the pause, the fifth
    block of a host that went on refusing paused for two minutes again; and
    two refused connections cut a pause of 180 s down to 120."""
    breaker = polite.Breaker("test", "Common Crawl")
    clock = {"now": 1000.0}
    monkeypatch.setattr(polite.time, "time", lambda: clock["now"])
    pauses = []
    for _ in range(7):
        for _ in range(archive_health._HARD_FAIL_THRESHOLD):
            breaker.record_hard_block()
        pauses.append(breaker._open_until - clock["now"])
        clock["now"] = breaker._open_until + 2
    assert pauses == [120, 240, 480, 960, 1800, 1800, 1800]

    breaker.reset()
    clock["now"] = 100000.0
    for _ in range(5):
        breaker.record_failure()
    assert breaker.seconds_remaining() == archive_health._COOLDOWN
    for _ in range(archive_health._HARD_FAIL_THRESHOLD):
        breaker.record_hard_block()
    assert breaker.seconds_remaining() == archive_health._COOLDOWN and breaker.is_hard_block()


def test_the_common_crawl_breakers_and_archive_org_are_apart():
    for _ in range(5):
        polite.INDEX.breaker.record_failure()
    assert polite.INDEX.breaker.is_open()
    assert not polite.DATA.breaker.is_open() and not archive_health.is_open()
    polite.reset()
    try:
        for _ in range(5):
            archive_health.record_failure()
        assert archive_health.is_open()
        assert not polite.INDEX.breaker.is_open() and not polite.DATA.breaker.is_open()
    finally:
        with archive_health._lock:
            archive_health._fails.clear()
            archive_health._recent.clear()
            archive_health._open_until = 0.0


@pytest.mark.asyncio
async def test_an_open_breaker_sends_nothing(monkeypatch):
    async with LocalCommonCrawl({}, {}) as server:
        _point_at(monkeypatch, server)
        for _ in range(5):
            polite.INDEX.breaker.record_failure()
        with pytest.raises(polite.CcPaused):
            await commoncrawl.read_index(DOMAIN, deadline_seconds=10)
        assert sum(server.counts.values()) == 0


# --- the records -----------------------------------------------------------------------

async def _fetch(monkeypatch, members, *, piece=None, script=None, budget=None, lengths=None,
                 deadline=30.0):
    f = CrawlFile(filename(CRAWL_B))
    snaps = []
    for i, (url, ts, member) in enumerate(members):
        off, length = f.add(member)
        if lengths and i in lengths:
            length = lengths[i]
        snaps.append(commoncrawl.normalize_row(index_row(url, ts, f.name, off, length), CRAWL_B))
    stats: dict = {}
    async with LocalCommonCrawl({}, {f.name: bytes(f.data)}, piece=piece, script=script) as server:
        _point_at(monkeypatch, server)
        pages = await cc_fetch.fetch_pages(snaps, "job-cc", stats=stats, budget=budget,
                                           deadline=time.monotonic() + deadline)
    return server, pages, stats


@pytest.mark.asyncio
async def test_a_record_delivered_in_many_small_pieces_is_read_whole(monkeypatch):
    big = "<html><body>" + "<p>ligne de contenu archivee</p>\n" * 3000 + \
          "<footer>bottom@example.com</footer></body></html>"
    member = page_record(f"https://{DOMAIN}/big", "20231201000000", big)
    server, pages, stats = await _fetch(monkeypatch, [(f"https://{DOMAIN}/big", "20231201000000", member)],
                                        piece=97)
    assert len(member) > 97 * 5
    assert pages[0]["html"] == big and "truncated" not in pages[0]
    assert pages[0]["source"] == "commoncrawl"
    assert pages[0]["source_url"].startswith(f"{server.origin}/{CRAWL_B}-index?url=")
    assert pages[0]["source_warc"]["filename"] == filename(CRAWL_B)
    assert pages[0]["response_headers"]["content-encoding"] == "gzip"   # X-Crawler- restored
    assert stats["requests"] == 1 and stats["failures"] == {}


@pytest.mark.asyncio
async def test_records_of_every_kind(monkeypatch):
    u = lambda p: f"https://{DOMAIN}/{p}"  # noqa: E731
    ts = "20231201000000"
    chunked_old = page_record(u("old"), ts, "", headers=["Transfer-Encoding: chunked",
                                                        "Content-Type: text/html"])
    # An old-style record: the header says chunked, the body is decoded.
    chunked_old = record(http(b"<!DOCTYPE html>\r\n<html>old@example.com</html>",
                              ["Transfer-Encoding: chunked", "Content-Type: text/html"]),
                         uri=u("old"), date="2023-12-01T00:00:00Z")
    chunked_real = record(http(b"6\r\n<html>\r\n7\r\n</html>\r\n0\r\n\r\n",
                               ["Transfer-Encoding: chunked"]), uri=u("chunked"),
                          date="2023-12-01T00:00:00Z")
    import gzip as _gzip
    gz_body = record(http(_gzip.compress(b"<html>zipped@example.com</html>"), ["Content-Encoding: gzip"]),
                     uri=u("gz"), date="2023-12-01T00:00:00Z")
    revisit = record(b"HTTP/1.1 200 OK\r\n\r\n", warc_type="revisit", uri=u("rev"),
                     date="2023-12-01T00:00:00Z")
    pdf = record(http(b"%PDF-1.4 binary", ["Content-Type: application/pdf"]), uri=u("pdf"),
                 date="2023-12-01T00:00:00Z")
    other = page_record(u("elsewhere"), ts, "<html>x</html>")
    missing = page_record(u("gone"), ts, "<html>404</html>")
    missing = record(http(b"<html>not found</html>", [], "HTTP/1.1 404 Not Found"), uri=u("gone"),
                     date="2023-12-01T00:00:00Z")
    import random as _random
    rng = _random.Random(7)
    noise = "".join(rng.choice("abcdefghij") for _ in range(20000))
    long = page_record(u("long"), ts, "<html>zzz" + noise + "</html>")
    members = [(u("old"), ts, chunked_old), (u("chunked"), ts, chunked_real), (u("gz"), ts, gz_body),
               (u("rev"), ts, revisit), (u("pdf"), ts, pdf), (u("mismatch"), ts, other),
               (u("gone"), ts, missing), (u("long"), ts, long)]
    _server, pages, stats = await _fetch(monkeypatch, members, lengths={7: len(long) // 2})
    by = {p["url"].rsplit("/", 1)[1]: p for p in pages}
    assert by["old"]["html"].endswith("old@example.com</html>")
    assert by["chunked"]["html"] == "<html></html>"
    assert by["gz"]["html"] == "<html>zipped@example.com</html>"
    assert by["rev"]["error"] == "revisit" and by["rev"]["html"] is None
    assert by["pdf"]["error"] == "not_html"
    assert by["mismatch"]["error"] == "warc_mismatch"
    assert by["gone"]["error"] == "http_404"
    # Half the record, as an index length shorter than it is: kept, marked.
    assert by["long"]["html"].startswith("<html>zzz") and by["long"]["truncated"] == "record"
    assert stats["failures"] == {"revisit": 1, "not_html": 1, "warc_mismatch": 1, "http_404": 1}
    assert stats["truncated"] == 1


@pytest.mark.asyncio
async def test_a_range_the_server_ignored_is_never_read(monkeypatch):
    member = page_record(f"https://{DOMAIN}/", "20231201000000", "<html>x</html>")
    served = {}

    async def whole_file(kind, n, request):
        if kind == "data":
            response = web.StreamResponse(status=200)
            await response.prepare(request)
            served["started"] = True
            try:
                for _ in range(2000):
                    await response.write(b"\0" * 65536)       # a "gigabyte"
                    await asyncio.sleep(0)
            except (ConnectionError, asyncio.CancelledError):
                served["cut"] = True
                raise
            return response
        return None
    _server, pages, stats = await _fetch(monkeypatch, [(f"https://{DOMAIN}/", "20231201000000", member)],
                                         script=whole_file)
    assert pages[0]["error"] == "range_ignored"
    assert served.get("started")


@pytest.mark.asyncio
async def test_a_data_503_slows_the_records_only_and_is_retried(monkeypatch):
    member = page_record(f"https://{DOMAIN}/", "20231201000000", "<html>ok@example.com</html>")

    def script(kind, n, request):
        if kind == "data" and n == 1:
            return web.Response(status=503, text="<Code>SlowDown</Code>", headers={"Retry-After": "0.2"})
        return None
    _server, pages, stats = await _fetch(monkeypatch, [(f"https://{DOMAIN}/", "20231201000000", member)],
                                         script=script)
    assert pages[0]["html"] == "<html>ok@example.com</html>"
    assert stats["requests"] == 2
    assert polite.DATA.rate.refusals == 1 and polite.INDEX.rate.refusals == 0
    assert archive_rate.counters()["refusals"] == 0 and archive_rate.hold_remaining() == 0


@pytest.mark.asyncio
async def test_the_budget_stops_the_records_and_says_so(monkeypatch):
    members = [(f"https://{DOMAIN}/{i}", "20231201000000",
                page_record(f"https://{DOMAIN}/{i}", "20231201000000", _html(i))) for i in range(6)]
    server, pages, stats = await _fetch(monkeypatch, members, budget=polite.RequestBudget(3))
    assert server.counts["data"] == 3 and len(pages) == 3
    assert stats["dropped"] == 3 and stats["budget_exhausted"] is True and stats["stopped"] == "cc_budget"


@pytest.mark.asyncio
async def test_a_refused_connection_is_a_block_of_common_crawl_only(monkeypatch):
    member = page_record(f"https://{DOMAIN}/", "20231201000000", "<html>x</html>")
    f = CrawlFile(filename(CRAWL_B))
    off, length = f.add(member)
    snaps = [commoncrawl.normalize_row(index_row(f"https://{DOMAIN}/{i}", "20231201000000", f.name, off,
                                                 length), CRAWL_B) for i in range(4)]
    # A port nothing listens on: the connection is refused.
    probe = web.AppRunner(web.Application())
    await probe.setup()
    site = web.TCPSite(probe, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    await probe.cleanup()
    origin = f"http://127.0.0.1:{port}"
    monkeypatch.setattr(commoncrawl, "DATA_ORIGIN", origin)
    monkeypatch.setattr(polite.DATA, "url_allowed", lambda url: url.startswith(origin))
    monkeypatch.setattr(settings, "cc_data_concurrency", 1)
    stats: dict = {}
    pages = await cc_fetch.fetch_pages(snaps, "job-refused", stats=stats,
                                       deadline=time.monotonic() + 20)
    assert polite.DATA.breaker.snapshot()["hard_block"] is True or stats["stopped"] == "blocked"
    assert stats["stopped"] == "blocked"
    assert any(p.get("error") == "blocked" for p in pages)
    assert not archive_health.is_open() and not polite.INDEX.breaker.is_open()


@pytest.mark.asyncio
async def test_a_pause_longer_than_the_deadline_is_not_slept_through(monkeypatch):
    # Another request was told Retry-After: 600. A preview with 10 s to go
    # stops at once instead of holding the browser for ten minutes.
    crawls, files = _archive({CRAWL_B: [(f"https://{DOMAIN}/", "20231201000000", b"x")]})
    async with LocalCommonCrawl(crawls, files) as server:
        _point_at(monkeypatch, server)
        polite.INDEX.rate.hold(600)
        started = time.monotonic()
        with pytest.raises(polite.CcDeadline):
            await commoncrawl.read_index(DOMAIN, deadline_seconds=10)
        assert time.monotonic() - started < 5
        assert sum(server.counts.values()) == 0


# --- the switch -------------------------------------------------------------------

@pytest.mark.asyncio
async def test_turning_common_crawl_off_stops_a_scan_in_progress(monkeypatch):
    """COMMONCRAWL_ENABLED was read when the scan started only: turned off on
    the Settings page, the Common Crawl part of a scan in progress went on to
    its end, up to its budget of 400 requests."""
    f = CrawlFile(filename(CRAWL_B))
    snaps = []
    for i in range(6):
        url = f"https://{DOMAIN}/{i}"
        off, length = f.add(page_record(url, "20231201000000", _html(i)))
        snaps.append(commoncrawl.normalize_row(index_row(url, "20231201000000", f.name, off, length), CRAWL_B))
    monkeypatch.setattr(settings, "cc_data_concurrency", 1)

    async def switch_off_after_the_first(page):
        settings.commoncrawl_enabled = False

    stats: dict = {}
    async with LocalCommonCrawl({}, {f.name: bytes(f.data)}) as server:
        _point_at(monkeypatch, server)
        pages = await cc_fetch.fetch_pages(snaps, "job-cc", stats=stats, on_page=switch_off_after_the_first,
                                           deadline=time.monotonic() + 30)
    assert server.counts["data"] == 1 and len(pages) == 1
    assert stats["stopped"] == "commoncrawl_disabled"


@pytest.mark.asyncio
async def test_the_index_is_not_read_once_common_crawl_is_off(monkeypatch):
    crawls, files = _archive({CRAWL_B: [(f"https://{DOMAIN}/", "20231201000000", b"x")]})
    async with LocalCommonCrawl(crawls, files) as server:
        _point_at(monkeypatch, server)
        monkeypatch.setattr(settings, "commoncrawl_enabled", False)
        with pytest.raises(polite.CcError) as caught:
            await commoncrawl.read_index(DOMAIN, deadline_seconds=30)
    assert caught.value.code == "commoncrawl_disabled"
    assert sum(server.counts.values()) == 0
