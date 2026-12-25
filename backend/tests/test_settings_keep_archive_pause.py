"""Changing a setting does not lift a pause archive.org asked for.

Saving the starting rate or the burst from the Settings page, or resetting
them, used to rebuild the rate governor. The governor also keeps the pause in
progress (Retry-After, or our own back-off), and it was rebuilt without it:
whatever asked for a token after that left at once, in the middle of the wait
archive.org had asked for, with a full bucket and at the full starting rate.
The settings are now applied to the governor as it stands.

Simulated on a clock the test owns (see fake_archive): a scan is paused by a
429 with Retry-After: 60, the settings are reset ten seconds in, and a second
scan starts five seconds later.
"""
import asyncio
import random

import pytest

from config import settings
from services import archive_rate, runtime_config, scraper
from tests.fake_archive import (
    FakeArchive, FakeResponse, quiet_scraper, run_virtual, snapshots,
)


@pytest.fixture(autouse=True)
def _defaults(monkeypatch):
    quiet_scraper(monkeypatch)
    monkeypatch.setattr(settings, "scrape_budget_seconds", 0)
    monkeypatch.setattr(random, "uniform", lambda a, b: (a + b) / 2)


def _simulate(monkeypatch, change):
    archive = FakeArchive(lambda n, url: FakeResponse(429, {"Retry-After": "60"})
                          if n == 6 else FakeResponse())
    archive.install(monkeypatch, scraper)
    rates = {}

    async def main(loop):
        async def operator_then_a_second_scan():
            while not any(code == 429 for _w, _u, code in archive.answered):
                await asyncio.sleep(0.25)
            await asyncio.sleep(10)
            change()
            rates["after"] = archive_rate.current_rate_per_minute()
            await asyncio.sleep(5)
            return await scraper.scrape_snapshots(snapshots(20, "two.example"), "job-b")
        return await asyncio.gather(
            scraper.scrape_snapshots(snapshots(40, "one.example"), "job-a"),
            operator_then_a_second_scan())

    first, second = run_virtual(monkeypatch, main)
    decided = next(when for when, _u, code in archive.answered if code == 429)
    return archive, decided, rates, first + second


@pytest.mark.parametrize("hooks", [{"rate_reset"}, {"rate_reset", "sem_reset", "ua_reset"}])
def test_no_request_leaves_during_the_pause_after_a_settings_change(monkeypatch, hooks):
    archive, decided, rates, pages = _simulate(
        monkeypatch, lambda: runtime_config._run_hooks(hooks))

    # Before: the second scan's first pages left at +15 s.
    assert archive.sent_between(decided, decided + 60) == []
    assert all(p["html"] is not None for p in pages)
    # The rate that follows the pause is still the reduced one.
    assert rates["after"] == 37.5


def test_the_pause_does_not_end_in_a_burst_after_a_settings_change(monkeypatch):
    archive, decided, _rates, _pages = _simulate(
        monkeypatch, lambda: runtime_config._run_hooks({"rate_reset"}))
    after = [when for when, _u in archive.sent if when > decided][:6]
    interval = 60.0 / 37.5
    # A rebuilt bucket started full: these six requests left together. Then
    # it was handed over empty, but it was still another bucket: the requests
    # already waiting drew from the old one and the second scan from the new,
    # and two left together. The governor is now reconfigured in place, on
    # one bucket: the pause ends one request at a time, an interval apart.
    gaps = [b - a for a, b in zip(after, after[1:])]
    assert min(gaps) >= interval * 0.99, after


def test_the_other_hooks_leave_the_governor_alone(monkeypatch):
    archive, decided, rates, _pages = _simulate(
        monkeypatch, lambda: runtime_config._run_hooks({"sem_reset", "ua_reset"}))
    assert archive.sent_between(decided, decided + 60) == []
    assert rates["after"] == 37.5
