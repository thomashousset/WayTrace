"""A scan that waited for another process's turn with archive.org keeps its own
time.

A command-line scan of the same machine holds the turn for as long as it runs,
up to its time limit, an hour by default. A server scan waits behind it. The
wait was not counted in the scan's time limit, but the deadlines inside the
scan (download, extraction, favicons) were counted from before it: a scan that
waited long enough read the index, asked for no page, and was saved complete
and empty, "scrape_budget" given as the cause, then handed back instead of a
new scan for 14 days.

The wait is simulated: the turn is "held elsewhere" for 3400 s of the
pipeline's wall clock, which takes no real time.
"""
import contextlib
import random
import time as real_time
from types import SimpleNamespace

import pytest
import pytest_asyncio

import db
from config import settings
from models import ScanConfig
from services import archive_lock, archive_rate, scraper
from store import JobStore
from tests.fake_archive import FakeArchive, quiet_scraper


@pytest_asyncio.fixture
async def base(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "database_url", str(tmp_path / "wt.db"))
    await db.init_db(settings.database_url)
    yield
    db._db_path = None


def _turn_held_elsewhere(monkeypatch, scan_module, seconds: float) -> list:
    """archive_turn as it behaves while a command-line scan holds the lock:
    refused at once without waiting, granted after `seconds` otherwise. The
    seconds pass on the pipeline's clock only."""
    offset = [0.0]
    monkeypatch.setattr(scan_module, "time", SimpleNamespace(
        time=lambda: real_time.time() + offset[0], monotonic=real_time.monotonic))
    waits = []

    @contextlib.asynccontextmanager
    async def turn(*, wait_seconds=None, on_wait=None):
        if wait_seconds is not None and wait_seconds <= 0:
            raise archive_lock.ArchiveBusy("held by another process")
        waits.append(seconds)
        offset[0] += seconds
        yield

    monkeypatch.setattr(archive_lock, "archive_turn", turn)
    return waits


@pytest.mark.asyncio
async def test_a_scan_that_waited_for_the_turn_downloads_its_whole_selection(base, monkeypatch):
    import routers.scan as scan_module
    import store as store_module
    quiet_scraper(monkeypatch)
    fresh = JobStore()
    for module in (store_module, scan_module, scraper):
        monkeypatch.setattr(module, "store", fresh)

    async def _no_favicons(*a, **k):
        return 0
    monkeypatch.setattr(scan_module, "hash_favicons", _no_favicons)
    monkeypatch.setattr(settings, "scan_timeout_seconds", 3600)
    monkeypatch.setattr(settings, "scrape_budget_seconds", 0)
    monkeypatch.setattr(settings, "scrape_delay_min", 0.0)
    monkeypatch.setattr(settings, "scrape_delay_max", 0.0)
    monkeypatch.setattr(settings, "archive_rate_per_minute", 6000)
    monkeypatch.setattr(settings, "archive_rate_max", 6000)
    monkeypatch.setattr(random, "uniform", lambda a, b: 0.0)
    archive_rate.reset()
    archive = FakeArchive(latency=0.0).install(monkeypatch, scraper)
    # 3400 s behind the command line: past the 3300 s the download had
    # (an hour less the 300 s kept for the end of the scan).
    waits = _turn_held_elsewhere(monkeypatch, scan_module, 3400.0)
    selected = [{"timestamp": f"20{10 + i % 10}0101000000", "url": f"http://ex.com/p{i}"}
                for i in range(20)]

    res = await fresh.create_job("ex.com", "9.9.9.9")
    await scan_module.run_scan(res["job_id"], ScanConfig(), selected_snapshots=selected)

    assert waits == [3400.0]
    row = await db.get_job_by_url_id(res["url_id"])
    meta = row["meta"]
    assert row["status"] == "completed"
    assert len(archive.sent) == 20
    assert meta["pages_attempted"] == meta["pages_scraped"] == 20
    assert meta["truncated"] is False and meta["truncation_reason"] is None
    # The wait is told apart, and the duration is the scan's own.
    assert meta["timings"]["turn_wait_seconds"] == pytest.approx(3400, abs=1)
    assert meta["scan_duration_seconds"] < 600


@pytest.mark.asyncio
async def test_a_scan_that_did_not_wait_says_nothing_about_a_wait(base, monkeypatch):
    import routers.scan as scan_module
    import store as store_module
    quiet_scraper(monkeypatch)
    fresh = JobStore()
    for module in (store_module, scan_module, scraper):
        monkeypatch.setattr(module, "store", fresh)

    async def _no_favicons(*a, **k):
        return 0
    monkeypatch.setattr(scan_module, "hash_favicons", _no_favicons)
    monkeypatch.setattr(settings, "scrape_delay_min", 0.0)
    monkeypatch.setattr(settings, "scrape_delay_max", 0.0)
    monkeypatch.setattr(random, "uniform", lambda a, b: 0.0)
    FakeArchive(latency=0.0).install(monkeypatch, scraper)
    res = await fresh.create_job("ex.com", "9.9.9.9")
    await scan_module.run_scan(res["job_id"], ScanConfig(), selected_snapshots=[
        {"timestamp": "20200101000000", "url": "http://ex.com/"}])
    row = await db.get_job_by_url_id(res["url_id"])
    assert row["status"] == "completed"
    assert "turn_wait_seconds" not in row["meta"]["timings"]
