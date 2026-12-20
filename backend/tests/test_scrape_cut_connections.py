"""A scan stops asking archive.org for pages it keeps cutting off.

In production on 2026-11-13, archive.org reset the connection on 78 of the 85
pages of scarsdale.site.eboard.com at each of their four tries: 312 failed
requests over 19 minutes for a report built on 7 pages. On treblo.com
(2026-09-30) it was 1874 resets in 25 minutes. A page that fails goes back to
the end of the queue, so every page made its first try before any made its
second: no rule based on a page's own retries could stop that early.

The scan now counts the requests whose connection was cut against the pages it
downloaded, and stops once the cuts are at least ten and at least ten times as
many as the pages. A healthy scan is never cut short. Its cuts come in bursts at
the very end (aege.fr: 886 of 902 pages downloaded, then 60 resets in 50 s on
its 16 failing pages), or mid-scan against hundreds of downloaded pages.
"""
import asyncio
import os
import random
import sys
from collections import Counter
from types import SimpleNamespace

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import aiohttp
import pytest
import pytest_asyncio

from config import settings
from services import archive_events, scraper
from tests.fake_archive import ChunkedBody

_real_sleep = asyncio.sleep


class _Resp:
    status = 200

    def __init__(self):
        self.headers = {}
        self.content = ChunkedBody(b"<html><body>ok</body></html>")


class _Request:
    def __init__(self, cut: bool, exc=aiohttp.ServerDisconnectedError):
        self._cut = cut
        self._exc = exc

    async def __aenter__(self):
        await _real_sleep(0)
        if self._cut:
            raise self._exc()
        return _Resp()

    async def __aexit__(self, *a):
        return False


class _Archive:
    """Answers each request, or cuts it when `cut(url, request_number)` says so.
    Records every URL requested, in order."""

    def __init__(self, cut, exc=aiohttp.ServerDisconnectedError):
        self._cut = cut
        self._exc = exc
        self.calls: list[str] = []

    def get(self, url, *a, **k):
        self.calls.append(url)
        return _Request(self._cut(url, len(self.calls)), self._exc)


@pytest.fixture
def archive(monkeypatch):
    holder = {}

    class _Session:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return holder["archive"]

        async def __aexit__(self, *a):
            return False

    # No wait, but the clock moves: a back-off is waited out until it is
    # over, so the time it asks for has to pass for the code under test.
    clock = {"now": 1000.0}

    async def _no_wait(_s=0, *a, **k):
        clock["now"] += _s
        await _real_sleep(0)

    async def _no_record(*a, **k):
        return None

    monkeypatch.setattr(scraper.aiohttp, "ClientSession", _Session)
    monkeypatch.setattr(asyncio, "sleep", _no_wait)
    monkeypatch.setattr(random, "uniform", lambda a, b: 0)
    monkeypatch.setattr(archive_events, "record", _no_record)
    # The production settings that shape the queue: six pages at a time, each
    # tried four times.
    monkeypatch.setattr(settings, "max_concurrent_scrapes", 6)
    monkeypatch.setattr(settings, "scrape_max_retries", 3)
    monkeypatch.setattr(settings, "scrape_budget_seconds", 0)
    monkeypatch.setattr(settings, "archive_rate_per_minute", 100000)
    monkeypatch.setattr(settings, "archive_rate_max", 100000)
    from services import archive_health, archive_rate
    monkeypatch.setattr(archive_rate, "time", SimpleNamespace(monotonic=lambda: clock["now"]))
    monkeypatch.setattr(archive_health, "time", SimpleNamespace(time=lambda: clock["now"]))
    archive_rate.reset()

    def _install(cut, exc=aiohttp.ServerDisconnectedError):
        holder["archive"] = _Archive(cut, exc)
        return holder["archive"]
    return _install


def _snaps(n):
    return [{"url": f"http://x.test/{i}", "timestamp": f"{2000 + i % 26}0101000000"}
            for i in range(n)]


def _page(url):
    return int(url.rsplit("/", 1)[1])


@pytest.mark.asyncio
async def test_a_scan_whose_every_request_is_cut_stops_asking(archive):
    arch = archive(lambda url, n: True)
    results = await scraper.scrape_snapshots(_snaps(85), "job-all-cut")

    errors = Counter(r.get("error") for r in results)
    assert len(results) == 85 and all(r["html"] is None for r in results)
    # Before: 85 pages tried 4 times each, 340 requests. Now ten cuts, plus
    # the requests already in flight when the tenth came back.
    assert len(arch.calls) <= 10 + settings.max_concurrent_scrapes
    assert errors["abandoned"] >= 85 - len(arch.calls)
    # This is not an IP block: nothing is reported as one.
    assert errors["blocked"] == 0


@pytest.mark.asyncio
async def test_a_reset_raised_as_client_connection_reset_error_is_a_cut(archive):
    # On 2026-12-01 archive.org reset 1428 requests over 19 minutes for the
    # 421 pages of uqload.vc, 64 of which downloaded. The scan never stopped
    # asking: aiohttp raises a reset as ClientConnectionResetError, which is a
    # ConnectionResetError but not a ClientOSError, so it fell outside the
    # errors counted as a cut and every page used its four tries.
    arch = archive(lambda url, n: _page(url) % 7 != 0,
                   exc=aiohttp.ClientConnectionResetError)
    results = await scraper.scrape_snapshots(_snaps(421), "job-reset-error")

    errors = Counter(r.get("error") for r in results)
    assert errors["abandoned"] > 0
    # Before: 1424 requests (61 pages once, 360 pages four times).
    assert len(arch.calls) < 421
    assert errors["client"] == 0


@pytest.mark.asyncio
async def test_a_few_pages_getting_through_do_not_keep_a_cut_scan_going(archive):
    # The scarsdale profile: 7 pages of 85 download, the others are cut on
    # every try. Before: 7 + 78 x 4 = 319 requests.
    lucky = {i for i in range(85) if i % 12 == 5}
    assert len(lucky) == 7
    arch = archive(lambda url, n: _page(url) not in lucky)
    results = await scraper.scrape_snapshots(_snaps(85), "job-scarsdale")

    errors = Counter(r.get("error") for r in results)
    assert len(arch.calls) <= 60
    assert errors["abandoned"] > 0
    assert errors["blocked"] == 0


@pytest.mark.asyncio
async def test_failing_pages_at_the_end_of_a_healthy_scan_do_not_stop_it(archive):
    # The aege.fr profile: most pages download, a few are cut on every try,
    # and their retries all land at the end of the queue.
    failing = {i for i in range(316) if i % 19 == 7}
    assert len(failing) == 17
    arch = archive(lambda url, n: _page(url) in failing)
    results = await scraper.scrape_snapshots(_snaps(316), "job-aege")

    errors = Counter(r.get("error") for r in results)
    assert errors["abandoned"] == 0
    assert sum(1 for r in results if r["html"] is not None) == 316 - 17
    assert errors["conn"] == 17
    # Every failing page still got its four tries.
    assert len(arch.calls) == (316 - 17) + 17 * 4


@pytest.mark.asyncio
async def test_a_burst_of_cuts_mid_scan_does_not_stop_a_scan_that_was_downloading(archive):
    # Forty requests in a row cut after sixty clean pages, as on kalshi.com or
    # indiamart.com, then archive.org answers again. The cut pages come back
    # at the end of the queue and download.
    arch = archive(lambda url, n: 61 <= n <= 100)
    results = await scraper.scrape_snapshots(_snaps(200), "job-burst")

    errors = Counter(r.get("error") for r in results)
    assert errors["abandoned"] == 0
    assert all(r["html"] is not None for r in results)
    assert len(arch.calls) == 240


@pytest.mark.asyncio
async def test_ten_cuts_with_no_page_downloaded_is_the_threshold(archive):
    # Nine cuts and then archive.org answers: the scan goes on.
    arch = archive(lambda url, n: n <= 9)
    results = await scraper.scrape_snapshots(_snaps(40), "job-nine")
    assert Counter(r.get("error") for r in results)["abandoned"] == 0
    assert all(r["html"] is not None for r in results)


# --- the pipeline counts abandoned pages apart from blocked ones ------------

@pytest_asyncio.fixture
async def fresh_db(tmp_path):
    from db import init_db
    await init_db(str(tmp_path / "wt.db"))
    yield
    import db as _db
    _db._db_path = None


@pytest.mark.asyncio
async def test_the_report_counts_abandoned_pages_apart_from_blocked_ones(fresh_db, monkeypatch):
    import routers.scan as scan_module
    import store as store_module
    from db import get_job_by_url_id
    from models import ScanConfig
    from store import JobStore

    fresh = JobStore()
    monkeypatch.setattr(store_module, "store", fresh)
    monkeypatch.setattr(scan_module, "store", fresh)
    pages = (
        [{"timestamp": "20200101000000", "url": "http://ex.com/",
          "html": "<html><body>Bonjour</body></html>", "error": None}]
        + [{"timestamp": "20200101000000", "url": f"http://ex.com/c{i}", "html": None, "error": "conn"}
           for i in range(10)]
        + [{"timestamp": "20200101000000", "url": f"http://ex.com/a{i}", "html": None, "error": "abandoned"}
           for i in range(74)]
    )

    async def _fake_scrape(selected, job_id, on_page=None, stats=None, deadline=None):
        for p in pages:
            if on_page:
                await on_page(p)
        return pages
    monkeypatch.setattr(scan_module, "scrape_snapshots", _fake_scrape)

    res = await fresh.create_job("ex.com", "9.9.9.9")
    selected = [{"timestamp": p["timestamp"], "url": p["url"]} for p in pages]
    await scan_module.run_scan(res["job_id"], ScanConfig(), selected_snapshots=selected)

    meta = (await get_job_by_url_id(res["url_id"]))["meta"]
    assert meta["pages_scraped"] == 1
    assert meta["pages_failed"] == 84
    assert meta["pages_abandoned"] == 74
    assert meta["pages_blocked"] == 0
    # Every selected page was handled: the scan is not reported as cut short.
    assert meta["truncated"] is False
