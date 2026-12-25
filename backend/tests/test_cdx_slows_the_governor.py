"""A refusal on the capture index slows the whole process down, like one on a page.

A page answered 429, or 503 with Retry-After, halves the governor's rate and
pauses every archive.org request until the wait is over. The index request
did neither: on a 429 it slept thirty seconds on its own, and the pages of a
scan in progress kept leaving meanwhile, at a rate that was still allowed to
climb. archive.org limits an address, not an endpoint.

Same simulations as test_scrape_pause, on a clock the test owns: once the
index has been told to wait, no request leaves before the end of that wait,
the rate is halved, and the index sends exactly the requests it sent before,
never sooner.
"""
import asyncio
import json
import random
from types import SimpleNamespace

import aiohttp
import pytest
from aiohttp.client_reqrep import RequestInfo
from yarl import URL

from config import settings
from services import archive_rate, cdx, scraper
from tests.fake_archive import (
    FakeArchive, FakeResponse, quiet_scraper, run_virtual, snapshots,
)

_URL = URL(cdx.CDX_URL)
_REQUEST_INFO = RequestInfo(url=_URL, method="GET", headers={}, real_url=_URL)
_HEADER = ["timestamp", "original", "statuscode", "mimetype", "digest"]
_ROW = ["20200101000000", "http://ex.com/", "200", "text/html", "AAA"]
_RESUME_KEY = ["a-resume-key-long-enough-to-be-one"]


class IndexResponse(FakeResponse):
    """What the index code asks of a response, on top of FakeResponse."""

    def __init__(self, status=200, headers=None, rows=None):
        self._raw = json.dumps([_HEADER, _ROW] if rows is None else rows).encode()
        super().__init__(status, headers, body=self._raw)

    def raise_for_status(self):
        if self.status >= 400:
            raise aiohttp.ClientResponseError(
                request_info=_REQUEST_INFO, history=(), status=self.status,
                message=f"HTTP {self.status}", headers=self.headers)

    async def read(self):
        return self._raw

    async def text(self):
        return self._raw.decode()


@pytest.fixture(autouse=True)
def _defaults(monkeypatch):
    quiet_scraper(monkeypatch)
    monkeypatch.setattr(settings, "scrape_budget_seconds", 0)
    # Delays and jitter at their middle value, so a run is the same every time.
    monkeypatch.setattr(random, "uniform", lambda a, b: (a + b) / 2)


def _run(monkeypatch, archive, body):
    """Run `body(loop)` on the virtual clock, the index code reading it too."""
    archive.install(monkeypatch, cdx)

    async def main(loop):
        monkeypatch.setattr(cdx, "time", SimpleNamespace(monotonic=loop.time, time=loop.time))
        return await body(loop)
    return run_virtual(monkeypatch, main)


def _index_requests(archive):
    return [when for when, url in archive.sent if url.startswith(cdx.CDX_URL)]


def _answer(archive, status):
    return next(when for when, _url, code in archive.answered if code == status)


def _index_plan(*answers):
    """The index gets `answers` in order, then 200; a page always gets 200."""
    left = list(answers)

    def plan(n, url):
        if not url.startswith(cdx.CDX_URL):
            return FakeResponse()
        return left.pop(0) if left else IndexResponse()
    return plan


def test_a_429_on_the_index_stops_the_pages_of_a_running_scan(monkeypatch):
    archive = FakeArchive(_index_plan(IndexResponse(429, {"Retry-After": "40"})))

    async def body(loop):
        async def index_a_little_later():
            await asyncio.sleep(10)
            return await cdx.fetch_cdx_snapshots("other.example", use_cache=False, retries=1)
        return await asyncio.gather(
            scraper.scrape_snapshots(snapshots(120), "job-sim"), index_a_little_later())

    pages, index = _run(monkeypatch, archive, body)

    decided = _answer(archive, 429)
    # Before: about fifty page requests left in those forty seconds.
    assert archive.sent_between(decided, decided + 40) == []
    # Then everything goes on: every page is downloaded and the index, asked
    # once more as before, answers.
    assert all(p["html"] is not None for p in pages)
    assert index["total_found"] == 1
    assert len(_index_requests(archive)) == 2
    assert len(archive.sent) == 122


def test_a_429_on_the_index_halves_the_rate(monkeypatch):
    archive = FakeArchive(_index_plan(IndexResponse(429)))
    rates = []

    async def body(loop):
        rates.append(archive_rate.current_rate_per_minute())
        await cdx.fetch_cdx_snapshots("ex.com", use_cache=False, retries=1)
        rates.append(archive_rate.current_rate_per_minute())

    _run(monkeypatch, archive, body)
    assert rates == [75.0, 37.5]


def test_without_retry_after_the_pause_is_the_index_s_own_back_off(monkeypatch):
    # 30 s after a first 429, 60 s after a second one: the waits the index
    # request already observed, now observed by every request.
    archive = FakeArchive(_index_plan(IndexResponse(429), IndexResponse(429)))

    async def body(loop):
        async def index_a_little_later():
            await asyncio.sleep(5)
            return await cdx.fetch_cdx_snapshots("other.example", use_cache=False, retries=2)
        return await asyncio.gather(
            scraper.scrape_snapshots(snapshots(150), "job-sim"), index_a_little_later())

    _run(monkeypatch, archive, body)
    first, second = [when for when, _u, code in archive.answered if code == 429]
    assert archive.sent_between(first, first + 30) == []
    assert archive.sent_between(second, second + 60) == []
    assert len(_index_requests(archive)) == 3


@pytest.mark.parametrize("retry_after, pause", [
    ("5000", scraper._RETRY_AFTER_CAP_SECONDS),   # capped, as for a page
    ("45", 45),                                   # longer than our back-off: honoured
    ("1", 30),                                    # shorter: our back-off stands
    ("0", 30),
    ("Wed, 21 Oct 2026 07:28:00 GMT", 30),        # not a number of seconds: ignored
])
def test_retry_after_on_the_index_is_bounded_and_never_shortens_the_wait(
        monkeypatch, retry_after, pause):
    archive = FakeArchive(_index_plan(IndexResponse(429, {"Retry-After": retry_after})))

    async def body(loop):
        await cdx.fetch_cdx_snapshots(
            "ex.com", use_cache=False, retries=1, deadline_seconds=3600)

    _run(monkeypatch, archive, body)
    decided = _answer(archive, 429)
    asked_again = _index_requests(archive)[1]
    # The retry leaves once the pause is over, one request interval later
    # (the bucket is emptied by a pause): never before, and not much after.
    assert pause <= asked_again - decided <= pause + 2


def test_a_503_with_retry_after_on_the_index_pauses_everything(monkeypatch):
    archive = FakeArchive(_index_plan(IndexResponse(503, {"Retry-After": "50"})))
    seen = {}

    async def body(loop):
        async def index_a_little_later():
            await asyncio.sleep(10)
            out = await cdx.fetch_cdx_snapshots("other.example", use_cache=False, retries=1)
            seen["rate"] = archive_rate.current_rate_per_minute()
            return out
        return await asyncio.gather(
            scraper.scrape_snapshots(snapshots(120), "job-sim"), index_a_little_later())

    _pages, index = _run(monkeypatch, archive, body)
    decided = _answer(archive, 503)
    assert archive.sent_between(decided, decided + 50) == []
    assert seen["rate"] == 37.5
    # One retry, as before, and it waited for the pause instead of 5 seconds.
    assert len(_index_requests(archive)) == 2
    assert index["total_found"] == 1


def test_a_slow_machine_does_not_move_the_simulated_clock(monkeypatch):
    """The test above, with the URL inventory of the index built slowly, as
    on a loaded machine. That work went to a thread, and while it ran the
    simulated clock moved on to the scraper's timers: past the 90 s after
    which the rate climbs back, it read 52.5 instead of 37.5 (2 suites in 9
    under load). Thread work now runs inline on that clock (run_virtual)."""
    import time
    from services import url_inventory
    real = url_inventory.Builder.add_rows

    def slow_add_rows(self, rows):
        time.sleep(0.3)
        return real(self, rows)
    monkeypatch.setattr(url_inventory.Builder, "add_rows", slow_add_rows)
    test_a_503_with_retry_after_on_the_index_pauses_everything(monkeypatch)


def test_a_503_without_retry_after_on_the_index_changes_nothing(monkeypatch):
    archive = FakeArchive(_index_plan(IndexResponse(503)))
    seen = {}

    async def body(loop):
        await cdx.fetch_cdx_snapshots("ex.com", use_cache=False, retries=1)
        seen["rate"] = archive_rate.current_rate_per_minute()
        seen["hold"] = archive_rate.hold_remaining()

    _run(monkeypatch, archive, body)
    first, second = _index_requests(archive)
    # The index's own 5 s delay, and nothing for anyone else.
    assert 5 <= second - first < 6
    assert seen == {"rate": 75.0, "hold": 0.0}


def test_a_429_on_a_resume_page_pauses_everything_too(monkeypatch):
    first_page = IndexResponse(rows=[_HEADER, _ROW, _RESUME_KEY])
    archive = FakeArchive(_index_plan(
        first_page, IndexResponse(429, {"Retry-After": "45"}), IndexResponse(rows=[_ROW])))
    seen = {}

    async def body(loop):
        out = await cdx.fetch_cdx_snapshots("ex.com", use_cache=False)
        seen["rate"] = archive_rate.current_rate_per_minute()
        return out

    index = _run(monkeypatch, archive, body)
    decided = _answer(archive, 429)
    assert archive.sent_between(decided, decided + 45) == []
    assert seen["rate"] == 37.5
    assert len(_index_requests(archive)) == 3
    assert index["total_found"] == 2


def test_a_503_with_retry_after_on_a_resume_page_leaves_its_pause_behind(monkeypatch):
    # The walk stops on that page, as before: no request is added. What it
    # was asked still holds for whatever the process sends next.
    first_page = IndexResponse(rows=[_HEADER, _ROW, _RESUME_KEY])
    archive = FakeArchive(_index_plan(first_page, IndexResponse(503, {"Retry-After": "20"})))
    seen = {}

    async def body(loop):
        out = await cdx.fetch_cdx_snapshots("ex.com", use_cache=False)
        seen["rate"] = archive_rate.current_rate_per_minute()
        seen["hold"] = archive_rate.hold_remaining()
        return out

    index = _run(monkeypatch, archive, body)
    assert index["total_found"] == 1
    assert len(_index_requests(archive)) == 2
    assert seen["rate"] == 37.5
    assert seen["hold"] == pytest.approx(20, abs=0.01)


def test_a_long_retry_after_is_waited_out_and_costs_no_request(monkeypatch):
    # Retry-After: 300 on a call whose deadline is 55 s away. The pages wait
    # the five minutes, and so does the index: it is not asked again inside
    # them, nor afterwards, its deadline being long past.
    archive = FakeArchive(_index_plan(IndexResponse(429, {"Retry-After": "300"})))

    async def body(loop):
        async def index_a_little_later():
            await asyncio.sleep(5)
            with pytest.raises(RuntimeError):
                await cdx.fetch_cdx_snapshots(
                    "other.example", use_cache=False, retries=3, deadline_seconds=55)
        return await asyncio.gather(
            scraper.scrape_snapshots(snapshots(60), "job-sim"), index_a_little_later())

    pages, _ = _run(monkeypatch, archive, body)
    decided = _answer(archive, 429)
    assert archive.sent_between(decided, decided + 300) == []
    assert len(_index_requests(archive)) == 1
    assert all(p["html"] is not None for p in pages)


@pytest.mark.parametrize("status, headers, rate, hold", [
    (429, {}, 37.5, 30),
    (429, {"Retry-After": "90"}, 37.5, 90),
    (503, {"Retry-After": "12"}, 37.5, 12),
    (503, {}, 75.0, 0),
    (500, {"Retry-After": "12"}, 75.0, 0),
])
def test_the_size_probe_reports_a_refusal_as_well(monkeypatch, status, headers, rate, hold):
    archive = FakeArchive(_index_plan(IndexResponse(status, headers)))
    seen = {}

    async def body(loop):
        out = await cdx.cdx_size_probe("ex.com")
        seen["rate"] = archive_rate.current_rate_per_minute()
        seen["hold"] = archive_rate.hold_remaining()
        return out

    probe = _run(monkeypatch, archive, body)
    assert probe["ok"] is False and probe["error"] == f"HTTP {status}"
    assert len(archive.sent) == 1
    assert seen["rate"] == rate
    assert seen["hold"] == pytest.approx(hold, abs=0.01)
