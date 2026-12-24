"""A pause of archive.org's stops the queue, it does not empty it.

The worker started the next scan whatever archive.org had just answered. With
nothing to send, each one ended at once: six scans gone in a tenth of a second,
failed, or complete with 0 page of 40 when their index was in the cache, and
those empty reports were handed back for 14 days in place of a new scan.
"""
import asyncio
from datetime import datetime, timedelta, timezone

import pytest
import pytest_asyncio

import db
import routers.scan as scan_module
import store as store_module
from config import settings
from models import ScanConfig
from services import archive_events, archive_health, archive_rate, cdx, scraper
from services.background_tasks import queue_worker_tick
from store import JobStore
from tests.fake_archive import FakeArchive, FakeResponse

PAGES = [{"timestamp": f"20{10 + i}0101000000", "url": f"http://ex.com/{i}"} for i in range(4)]


async def _queue(*jobs):
    """A store whose one slot is free and whose queue holds `jobs`."""
    store = JobStore()
    first = await store.create_job("running.com", "1.1.1.1")
    made = [await store.create_job(domain, f"2.2.2.{i}", **kw) for i, (domain, kw) in enumerate(jobs)]
    await store.finish_job(first["job_id"])
    return store, [m["job_id"] for m in made]


async def _tick(store):
    async def run(job_id):
        return None
    return await queue_worker_tick(store, run)


def _hard_block():
    archive_health.record_hard_block()
    archive_health.record_hard_block()


def _soft_pause():
    for _ in range(archive_health._FAIL_THRESHOLD):
        archive_health.record_failure()


@pytest.mark.parametrize("pause", [_hard_block, _soft_pause, lambda: archive_rate.hold(600)],
                         ids=["block", "breaker", "retry-after"])
@pytest.mark.asyncio
async def test_the_queue_waits_as_long_as_archive_org_is_left_alone(pause):
    store, (a, b) = await _queue(("a.com", {}), ("b.com", {"selected_snapshots": PAGES}))
    pause()
    assert [await _tick(store) for _ in range(5)] == [None] * 5
    assert list(store.waiting) == [a, b]
    archive_health._open_until = 0.0
    archive_rate.reset()
    assert await _tick(store) == a


@pytest.mark.asyncio
async def test_what_asks_archive_org_nothing_does_not_wait():
    store, (wayback, crawl) = await _queue(
        ("a.com", {}), ("b.com", {"config": ScanConfig(source="commoncrawl")}))
    _hard_block()
    assert await _tick(store) == crawl
    assert list(store.waiting) == [wayback]


@pytest.mark.asyncio
async def test_only_the_scans_that_need_the_index_wait_for_the_index():
    store, (unread, chosen) = await _queue(("a.com", {}), ("b.com", {"selected_snapshots": PAGES}))
    for _ in range(archive_health._FAIL_THRESHOLD):
        archive_health.record_index_timeout()
    assert archive_health.index_is_open() and not archive_health.is_open()
    assert await _tick(store) == chosen
    assert list(store.waiting) == [unread]


# --- the reports a refusal leaves --------------------------------------------

@pytest_asyncio.fixture
async def base(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "database_url", str(tmp_path / "wt.db"))
    monkeypatch.setattr(cdx, "_CACHE_DIR", tmp_path / "cdx")
    monkeypatch.setattr(settings, "scrape_delay_min", 0.0)
    monkeypatch.setattr(settings, "scrape_delay_max", 0.0)
    await db.init_db(settings.database_url)
    yield
    db._db_path = None


@pytest.mark.asyncio
async def test_a_queue_met_by_a_wall_keeps_its_scans(base, monkeypatch):
    """The real pipeline: the first scan meets the refusals, the second is
    still waiting afterwards, and the first one's report is not reused."""
    fresh = JobStore()
    for module in (store_module, scan_module, scraper):
        monkeypatch.setattr(module, "store", fresh)
    archive = FakeArchive(lambda n, url: FakeResponse(403), latency=0.0).install(monkeypatch, scraper)
    monkeypatch.setattr("services.refusals._PAUSE_SECONDS", 0.0)
    many = [{"timestamp": f"20{10 + i % 10}0101000000", "url": f"http://ex.com/{i}"} for i in range(40)]
    first = await fresh.create_job("ex.com", "1.1.1.1", config=ScanConfig(), selected_snapshots=many)
    second = await fresh.create_job("other.com", "2.2.2.2", config=ScanConfig(), selected_snapshots=PAGES)

    await asyncio.wait_for(scan_module.run_scan(first["job_id"]), 20)
    assert len(archive.sent) <= 6
    assert await queue_worker_tick(fresh, scan_module.run_scan) is None
    assert list(fresh.waiting) == [second["job_id"]]
    kinds = await archive_events.counts(hours=1)
    assert kinds[("replay", "http_block")] == 1

    row = await db.get_job_by_url_id(first["url_id"])
    assert row["status"] == "completed" and row["meta"]["pages_blocked"] == 40
    assert await db.find_recent_scan_for_domain("ex.com", None) is None


@pytest.mark.parametrize("meta,reused", [
    ({"snapshots_analyzed": 40, "pages_scraped": 0, "pages_blocked": 40}, False),
    ({"snapshots_analyzed": 40, "pages_scraped": 0, "pages_abandoned": 40}, False),
    ({"snapshots_analyzed": 3000, "pages_scraped": 12, "pages_blocked": 2988}, False),
    ({"snapshots_analyzed": 3000, "pages_scraped": 1200, "pages_blocked": 1800}, True),
    ({"snapshots_analyzed": 40, "pages_scraped": 35, "pages_blocked": 5}, True),
    ({"snapshots_analyzed": 40, "pages_scraped": 1, "pages_failed": 39}, True),
    # Nothing archived: that is the answer, and it is kept.
    ({"snapshots_analyzed": 0, "pages_scraped": 0}, True),
    ({"domain": "ex.com"}, True),
    (None, True),
], ids=["blocked", "abandoned", "nearly-all-blocked", "blocked-late", "a-few-blocked", "gaps", "nothing-archived", "old", "none"])
@pytest.mark.asyncio
async def test_an_empty_report_is_not_handed_back(base, meta, reused):
    now = datetime.now(timezone.utc)

    async def save(url_id, at, meta):
        await db.save_job(url_id=url_id, domain="ex.com", client_ip="1.1.1.1", created_at=at,
                          expires_at=now + timedelta(days=14), completed_at=at, status="completed",
                          meta=meta, results={})
    good = {"snapshots_analyzed": 40, "pages_scraped": 40, "pages_blocked": 0}
    await save("older", now - timedelta(days=2), good)
    await save("newer", now, meta)
    found = await db.find_recent_scan_for_domain("ex.com", None)
    # The earlier, full report is still there to be handed back.
    assert found["url_id"] == ("newer" if reused else "older")
