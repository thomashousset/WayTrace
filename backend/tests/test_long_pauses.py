"""A pause archive.org asks for is kept whole, and nobody sits through it.

A Retry-After of an hour was cut to ten minutes, and one written as a date was
ignored: a server that asked to be left alone was asked again six times an
hour, or twice in the minute. Kept whole, the wait has to stop costing: the
scope page used to wait the pause out, 604 s for a reading announced at 90 at
most, one of the few connections held; a scan would sleep to its deadline.

Simulated on a clock the test owns (tests/fake_archive.py).
"""
import asyncio
import random
from collections import Counter
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from types import SimpleNamespace

import aiohttp
import pytest
from httpx import ASGITransport, AsyncClient

from routers import scan as scan_mod
from services import archive_events, archive_health, archive_rate, cdx, favicon_hash, refusals, scraper
from tests.fake_archive import FakeArchive, FakeResponse, quiet_scraper, run_virtual, snapshots
from tests.test_cdx_slows_the_governor import IndexResponse


@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    quiet_scraper(monkeypatch)
    monkeypatch.setattr(random, "uniform", lambda a, b: (a + b) / 2)


def _in(seconds):
    return format_datetime(datetime.now(timezone.utc) + timedelta(seconds=seconds), usegmt=True)


@pytest.mark.parametrize("asked,pause", [("3600", 3600), ("86400", 3600), (1200, 1190), ("900", 900)],
                         ids=["an-hour", "a-day", "a-date", "15-min"])
def test_no_request_leaves_before_the_time_asked_for(monkeypatch, asked, pause):
    if isinstance(asked, int):
        asked = _in(asked)       # a date, that many seconds from now
    archive = FakeArchive(lambda n, url: FakeResponse(429, {"Retry-After": asked}) if n == 1
                          else FakeResponse(), latency=0.5).install(monkeypatch, scraper)

    async def main(loop):
        return await scraper.scrape_snapshots(snapshots(20), "job")    # no deadline
    pages = run_virtual(monkeypatch, main)
    decided = next(w for w, _, status in archive.answered if status == 429)
    assert archive.sent_between(decided, decided + pause) == []
    assert all(p["html"] is not None for p in pages)


@pytest.mark.parametrize("asked", ["Wed, 21 Oct 2015 07:28:00 +99999999999999999999",
                                   "Wed, 21 Oct 99999999999999999999 07:28:00 GMT"], ids=["zone", "year"])
def test_a_date_no_calendar_holds_is_a_429_like_another(monkeypatch, asked):
    """Reading it raised, in the middle of the answer: the page was lost
    without a word, and nothing paused, slowed down or counted the 429. 200
    of them were met at full pace, where five open the breaker."""
    archive = FakeArchive(lambda n, url: FakeResponse(429, {"Retry-After": asked}),
                          latency=0.5).install(monkeypatch, scraper)
    seen = {}

    async def main(loop):
        started = loop.time()
        pages = await scraper.scrape_snapshots(snapshots(200), "job", deadline=started + 600)
        seen["cuts"] = archive_rate.counters()["refusals"]
        return pages
    run_virtual(monkeypatch, main)
    first = archive.answered[0][0]
    assert archive.sent_between(first + 1, first + 5) == []
    assert seen["cuts"] and len(archive.sent) < 30
    assert archive_events.retry_after_seconds(asked) is None


def test_a_scan_that_cannot_outlast_the_pause_ends_with_what_it_has(monkeypatch):
    archive = FakeArchive(lambda n, url: FakeResponse(429, {"Retry-After": "3600"}) if n > 30
                          else FakeResponse(), latency=0.5).install(monkeypatch, scraper)
    seen = {}

    async def main(loop):
        started = loop.time()
        pages = await scraper.scrape_snapshots(snapshots(300), "job", deadline=started + 3300)
        seen["took"] = loop.time() - started
        return pages
    pages = run_virtual(monkeypatch, main)
    # It used to sleep to its deadline, 55 minutes, holding the queue.
    assert seen["took"] < 60
    # The thirty pages, the 429 and what was in flight with it, no more.
    assert len(archive.sent) <= 33
    assert Counter(p.get("error") or "ok" for p in pages) == {"ok": 30, "blocked": 270}
    assert not archive_health.is_open()


def test_a_short_pause_at_the_very_end_is_only_the_deadline(monkeypatch):
    """Not a refusal: the pages left are the ones the scan had no time for, as
    when nothing pauses it."""
    archive = FakeArchive(lambda n, url: FakeResponse(429, {"Retry-After": "60"}) if n == 20
                          else FakeResponse(), latency=0.5).install(monkeypatch, scraper)
    stats = {}

    async def main(loop):
        return await scraper.scrape_snapshots(snapshots(300), "job", stats=stats, deadline=loop.time() + 40)
    pages = run_virtual(monkeypatch, main)
    assert stats["budget_exhausted"] is True and stats["dropped"] > 250
    assert not any(p.get("error") == "blocked" for p in pages)
    assert len(archive.sent) <= 22


def test_the_icons_do_not_wait_a_long_pause_out(monkeypatch):
    archive = FakeArchive(lambda n, url: FakeResponse()).install(monkeypatch, favicon_hash)
    icons = [{"url": f"/f{i}.ico", "source_url": "https://web.archive.org/web/20200101000000/x"}
             for i in range(16)]

    async def main(loop):
        archive_rate.hold(1800)
        started = loop.time()
        await favicon_hash.hash_favicons(icons, "ex.com")
        return loop.time() - started
    assert run_virtual(monkeypatch, main) < 5
    assert archive.sent == []


@pytest.mark.parametrize("answer,by", [
    (FakeResponse(429, {"Retry-After": "3600"}), "asked"),
    (FakeResponse(429), "asked"),
    (FakeResponse(503, {"Retry-After": "600"}), "asked"),
    (aiohttp.ServerDisconnectedError(), "own"),
], ids=["429-retry-after", "429", "503-retry-after", "cut"])
def test_the_queue_is_told_who_asked_for_the_pause(monkeypatch, answer, by):
    """A scan kept in the queue says whether archive.org asked for the pause
    or this server decided it (background_tasks.held_for)."""
    FakeArchive(lambda n, url: answer if n == 1 else FakeResponse(), latency=0.5).install(monkeypatch, scraper)
    seen = {}

    async def main(loop):
        scan = asyncio.ensure_future(scraper.scrape_snapshots(snapshots(20), "job"))
        await asyncio.sleep(2)
        seen["by"], seen["left"] = archive_rate.hold_reason(), archive_rate.hold_remaining()
        scan.cancel()
        await asyncio.gather(scan, return_exceptions=True)
    run_virtual(monkeypatch, main)
    assert seen["by"] == by and seen["left"] > 5


@pytest.mark.parametrize("asked,by", [(600.0, "asked"), (None, "own")], ids=["retry-after", "none"])
@pytest.mark.asyncio
async def test_a_refusal_says_who_asked_for_its_pause(asked, by):
    await refusals.met("https://web.archive.org/web/2020/http://ex.com/", endpoint="replay",
                       status=403, headers={}, asked=asked)
    assert archive_rate.hold_reason() == by


@pytest.mark.parametrize("answer", [FakeResponse(429), FakeResponse(503, {"Retry-After": "90"})],
                         ids=["429", "503-retry-after"])
def test_an_icon_told_to_slow_down_says_archive_org_asked(monkeypatch, answer):
    FakeArchive(lambda n, url: answer if n == 1 else FakeResponse()).install(monkeypatch, favicon_hash)
    icons = [{"url": f"/f{i}.ico", "source_url": "https://web.archive.org/web/20200101000000/x"}
             for i in range(4)]

    async def main(loop):
        await favicon_hash.hash_favicons(icons, "ex.com")
        return archive_rate.hold_reason()
    assert run_virtual(monkeypatch, main) == "asked"


def test_a_pause_taken_up_from_the_log_was_asked_for():
    """The log keeps only the pauses archive.org asked for, a restart or
    another process takes them up as such."""
    assert archive_rate.resume(hold_seconds=600) and archive_rate.hold_reason() == "asked"


# --- the capture index -------------------------------------------------------

def _index(monkeypatch, tmp_path, plan, script):
    monkeypatch.setattr(cdx, "_CACHE_DIR", tmp_path)
    archive = FakeArchive(plan, latency=2.0).install(monkeypatch, cdx, scraper)

    async def main(loop):
        clock = SimpleNamespace(monotonic=loop.time, time=loop.time)
        monkeypatch.setattr(cdx, "time", clock)
        started = loop.time()
        with pytest.raises(RuntimeError) as exc:
            await script(loop)
        return loop.time() - started, exc.value
    return archive, *run_virtual(monkeypatch, main)


def _asked_for_a_pause(monkeypatch, tmp_path, script):
    return _index(monkeypatch, tmp_path,
                  lambda n, url: IndexResponse(429, {"Retry-After": "1800"}), script)


def test_the_scope_page_answers_at_once_when_a_long_pause_is_asked_for(monkeypatch, tmp_path):
    archive, took, exc = _asked_for_a_pause(
        monkeypatch, tmp_path, lambda loop: scan_mod._fetch_index("ex.com"))
    # The answer to the one request sent, and none after it.
    assert took < 5 and len(archive.sent) == 1
    assert scan_mod.classify_failure(exc)[0] == "archive_paused"
    # As for a page: a scan kept in the queue says archive.org asked for it.
    assert archive_rate.hold_reason() == "asked"


def test_the_scope_page_answers_at_once_while_a_pause_runs(monkeypatch, tmp_path):
    async def script(loop):
        archive_rate.hold(600)
        await scan_mod._fetch_index("ex.com")
    archive, took, exc = _asked_for_a_pause(monkeypatch, tmp_path, script)
    assert took == 0 and archive.sent == []
    assert scan_mod.classify_failure(exc)[0] == "archive_paused"


def test_a_pause_that_begins_during_the_wait_does_not_hold_the_scope_page(monkeypatch, tmp_path):
    """Every connection is taken by a page, and each of them waits for the
    pause: the wait for a connection is as long as the pause."""
    async def script(loop):
        limiter = scraper._get_global_sem()

        async def page():
            async with archive_rate.slot(limiter):
                pass
        archive_rate.hold(5)
        pages = [asyncio.ensure_future(page()) for _ in range(6)]
        await asyncio.sleep(1)
        asyncio.get_running_loop().call_later(3, archive_rate.hold, 1800)
        try:
            await scan_mod._fetch_index("ex.com")
        finally:
            for task in pages:
                task.cancel()
    archive, took, exc = _asked_for_a_pause(monkeypatch, tmp_path, script)
    assert took <= scan_mod._INDEX_DEADLINE_SECONDS + 1 and archive.sent == []
    assert scan_mod.classify_failure(exc)[0] == "archive_paused"


def test_no_index_request_leaves_during_a_block_decided_while_it_waited(monkeypatch, tmp_path):
    async def script(loop):
        archive_rate.hold(10)
        asked = asyncio.ensure_future(scan_mod._fetch_index("ex.com"))
        await asyncio.sleep(5)
        archive_health.record_hard_block()
        archive_health.record_hard_block()
        await asked
    archive, took, exc = _asked_for_a_pause(monkeypatch, tmp_path, script)
    assert archive.sent == [] and took < 20
    assert scan_mod.classify_failure(exc)[0] == "archive_paused"


@pytest.mark.asyncio
async def test_the_api_says_how_long_the_pause_lasts(monkeypatch, tmp_path):
    """The scope page is told at once; the scan waits in the queue, and its
    page is told as well (tests/test_queue_waits_for_archive.py)."""
    from main import app
    from store import store
    monkeypatch.setattr(cdx, "_CACHE_DIR", tmp_path)
    archive_rate.hold(1800, "asked")
    await store._reset_for_tests()
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            answer = await client.post("/api/scan/preflight", json={"domain": "ex.com"})
            assert answer.status_code == 503
            detail = answer.json()["detail"]
            assert detail["error"] == "archive_paused" and 1700 <= detail["retry_after"] <= 1800
            answer = await client.post("/api/scan", json={"domain": "ex.com"})
            assert answer.status_code == 200 and answer.json()["position"] == 1
            held = (await client.get(f"/api/s/{answer.json()['url_id']}")).json()["held"]
            assert held["by"] == "asked" and 1700 <= held["seconds"] <= 1800
    finally:
        await store._reset_for_tests()
    assert archive_events.totals()["requests"] == {}


@pytest.mark.asyncio
async def test_a_place_waited_for_too_long_is_given_up_and_a_permit_never_lost():
    limiter = scraper._Limiter(1)
    async with archive_rate.slot(limiter):
        with pytest.raises(archive_rate.NoSlot):
            async with archive_rate.slot(limiter, max_wait=0.05):
                pass
    archive_rate.hold(100)
    with pytest.raises(archive_rate.PausedTooLong):
        async with archive_rate.slot(limiter, max_wait=5):
            pass
    archive_rate.reset()
    async with archive_rate.slot(limiter, max_wait=5):
        assert limiter._used == 1
    assert limiter._used == 0
