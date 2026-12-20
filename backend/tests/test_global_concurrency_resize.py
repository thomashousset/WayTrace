"""Saving ARCHIVE_GLOBAL_CONCURRENCY during a scan keeps the bound it promises.

The setting used to replace the process-wide semaphore: the requests holding
the old one went on while the new one handed out its whole count. Saving the
same value, 3, during a scan put 4 requests in flight (6 with two scans), and
lowering it during an incident only took effect once the scan was over.

Simulated on a clock the test owns (tests/fake_archive.py).
"""
import asyncio
import random

from config import settings
from services import scraper
from tests.fake_archive import FakeArchive, quiet_scraper, run_virtual, snapshots


def _scan_while_saving(monkeypatch, new_value: int, concurrent_scrapes: int = 4):
    quiet_scraper(monkeypatch)
    monkeypatch.setattr(random, "uniform", lambda a, b: (a + b) / 2)
    monkeypatch.setattr(settings, "max_concurrent_scrapes", concurrent_scrapes)
    monkeypatch.setattr(settings, "archive_global_concurrency", 3)
    archive = FakeArchive(latency=8.0).install(monkeypatch, scraper)
    in_flight_after = []

    async def main(loop):
        async def save_setting_later():
            await asyncio.sleep(4)            # three requests in flight
            settings.archive_global_concurrency = new_value
            scraper.reset_global_semaphore()  # what PUT /api/config runs
            saved = loop.time()
            # Once those three have answered (8 s after they left), only
            # the new bound holds.
            await asyncio.sleep(9)
            in_flight_after.append((saved, archive.in_flight))
        await asyncio.gather(scraper.scrape_snapshots(snapshots(30), "job"), save_setting_later())
    run_virtual(monkeypatch, main)
    return archive, in_flight_after


def test_saving_the_same_value_mid_scan_keeps_the_bound(monkeypatch):
    archive, _ = _scan_while_saving(monkeypatch, 3)
    assert archive.peak_in_flight == 3


def test_saving_it_with_more_room_per_scan_keeps_the_bound(monkeypatch):
    archive, _ = _scan_while_saving(monkeypatch, 3, concurrent_scrapes=6)
    assert archive.peak_in_flight == 3


def test_lowering_it_mid_scan_takes_effect_at_once(monkeypatch):
    archive, after = _scan_while_saving(monkeypatch, 1)
    assert archive.peak_in_flight == 3                  # before the change
    assert after and after[0][1] <= 1
    saved = after[0][0]
    # No request left while three were still in flight under the old bound.
    assert [w for w, u in archive.sent if saved < w < saved + 4] == []
