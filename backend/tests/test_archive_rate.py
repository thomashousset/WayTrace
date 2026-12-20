"""Tests for the adaptive (AIMD) archive.org rate governor."""
import asyncio
import time

import pytest

from config import settings
from services import archive_rate


@pytest.fixture(autouse=True)
def _reset():
    archive_rate.reset()
    yield
    archive_rate.reset()


# ---- AIMD: multiplicative decrease on refusal ----

def test_refusal_halves_the_rate(monkeypatch):
    monkeypatch.setattr(settings, "archive_rate_per_minute", 120)  # start 2/s
    monkeypatch.setattr(settings, "archive_rate_max", 120)         # the start no longer escapes the ceiling
    monkeypatch.setattr(settings, "archive_rate_min", 30)          # floor 0.5/s
    monkeypatch.setattr(settings, "archive_rate_decrease_factor", 0.5)
    archive_rate.reset()
    assert archive_rate.current_rate_per_minute() == 120
    archive_rate.report_refusal()
    assert archive_rate.current_rate_per_minute() == 60
    archive_rate.report_refusal()
    assert archive_rate.current_rate_per_minute() == 30   # hit the floor
    archive_rate.report_refusal()
    assert archive_rate.current_rate_per_minute() == 30   # clamped at the floor


# ---- AIMD: additive increase after a clean interval ----

def test_success_increases_only_after_interval(monkeypatch):
    monkeypatch.setattr(settings, "archive_rate_per_minute", 90)
    monkeypatch.setattr(settings, "archive_rate_max", 150)
    monkeypatch.setattr(settings, "archive_rate_step", 30)
    monkeypatch.setattr(settings, "archive_rate_increase_interval", 0.05)
    archive_rate.reset()

    time.sleep(0.06)
    archive_rate.report_success()
    assert archive_rate.current_rate_per_minute() == 120   # +30
    # a second success within the interval must NOT bump again
    archive_rate.report_success()
    assert archive_rate.current_rate_per_minute() == 120
    time.sleep(0.06)
    archive_rate.report_success()
    assert archive_rate.current_rate_per_minute() == 150   # +30, capped at max
    time.sleep(0.06)
    archive_rate.report_success()
    assert archive_rate.current_rate_per_minute() == 150   # clamped at the cap


def test_refusal_holds_off_the_next_increase(monkeypatch):
    monkeypatch.setattr(settings, "archive_rate_per_minute", 90)
    monkeypatch.setattr(settings, "archive_rate_max", 300)
    monkeypatch.setattr(settings, "archive_rate_step", 30)
    monkeypatch.setattr(settings, "archive_rate_min", 30)
    monkeypatch.setattr(settings, "archive_rate_increase_interval", 0.05)
    archive_rate.reset()

    archive_rate.report_refusal()                 # rate -> 45, clock reset
    r = archive_rate.current_rate_per_minute()
    archive_rate.report_success()                 # too soon after the refusal
    assert archive_rate.current_rate_per_minute() == r
    time.sleep(0.06)
    archive_rate.report_success()                 # interval elapsed -> may rise
    assert archive_rate.current_rate_per_minute() > r


# ---- the bucket honours the (adaptive) rate ----

@pytest.mark.asyncio
async def test_bucket_spaces_requests_at_current_rate(monkeypatch):
    monkeypatch.setattr(settings, "archive_rate_per_minute", 1200)  # 20/s
    monkeypatch.setattr(settings, "archive_rate_max", 1200)
    monkeypatch.setattr(settings, "archive_rate_burst", 1)
    monkeypatch.setattr(settings, "archive_rate_min", 60)
    monkeypatch.setattr(settings, "archive_rate_decrease_factor", 0.5)
    archive_rate.reset()
    # Drop the rate hard, then time 6 acquires: at ~10/s they take >= ~0.45s.
    archive_rate.report_refusal()   # 20 -> 10/s
    start = time.monotonic()
    for _ in range(6):
        await archive_rate.acquire()
    assert time.monotonic() - start >= 0.4


# ---- concurrency cap via slot() (the 5-users guarantee) ----

@pytest.mark.asyncio
async def test_slot_bounds_concurrent_connections(monkeypatch):
    monkeypatch.setattr(settings, "archive_rate_per_minute", 60000)  # rate not the limiter
    monkeypatch.setattr(settings, "archive_rate_burst", 100)
    archive_rate.reset()
    sem = asyncio.Semaphore(2)
    inside = 0
    peak = 0

    async def caller():
        nonlocal inside, peak
        async with archive_rate.slot(sem):
            inside += 1
            peak = max(peak, inside)
            await asyncio.sleep(0.02)
            inside -= 1

    await asyncio.gather(*(caller() for _ in range(10)))
    assert peak <= 2


# ---- a refusal really lowers the rate ----

def test_a_refusal_halves_the_default_rate():
    # Start 75, floor 60: "halve" used to mean 75 -> 60, and 60 again on the
    # next refusal. Measured on v2.4.0: 75, 60, 60, then back to 80 in 3 min.
    assert archive_rate.current_rate_per_minute() == 75
    archive_rate.report_refusal()
    assert archive_rate.current_rate_per_minute() == 37.5
    archive_rate.report_refusal()
    assert archive_rate.current_rate_per_minute() == settings.archive_rate_min == 20
    archive_rate.report_refusal()
    assert archive_rate.current_rate_per_minute() == 20


def test_a_floor_pinned_at_the_old_default_still_lets_a_refusal_cut(monkeypatch):
    # A .env copied from the previous .env.example carries ARCHIVE_RATE_MIN=60.
    monkeypatch.setattr(settings, "archive_rate_min", 60)
    archive_rate.reset()
    archive_rate.report_refusal()
    assert archive_rate.current_rate_per_minute() == 40   # half the ceiling of 80
    archive_rate.report_refusal()
    assert archive_rate.current_rate_per_minute() == 40


def test_the_defaults_are_not_faster_than_before():
    # Same start, same ceiling, same step, same interval: only the way down
    # changed.
    assert settings.archive_rate_per_minute == 75
    assert settings.archive_rate_max == 80
    assert settings.archive_rate_step == 15
    assert settings.archive_rate_increase_interval == 90.0
    assert settings.archive_rate_burst == 6
    assert settings.archive_rate_min < 60


# ---- the ceiling bounds the starting rate too ----

def test_a_start_above_the_ceiling_runs_at_the_ceiling(monkeypatch):
    # ARCHIVE_RATE_PER_MINUTE=200 under ARCHIVE_RATE_MAX=80 ran at 200, then
    # at 100 after a refusal, for good: the ceiling was only applied on the
    # way up.
    monkeypatch.setattr(settings, "archive_rate_per_minute", 200)
    archive_rate.reset()
    assert archive_rate.current_rate_per_minute() == 80
    archive_rate.report_refusal()
    assert archive_rate.current_rate_per_minute() == 40


def test_a_ceiling_lowered_while_running_applies_at_once(monkeypatch):
    assert archive_rate.current_rate_per_minute() == 75
    monkeypatch.setattr(settings, "archive_rate_max", 30)
    assert archive_rate.current_rate_per_minute() == 30


def test_a_floor_above_the_ceiling_does_not_lift_the_rate(monkeypatch):
    monkeypatch.setattr(settings, "archive_rate_min", 300)
    archive_rate.reset()
    assert archive_rate.current_rate_per_minute() == 75
    archive_rate.report_refusal()
    assert archive_rate.current_rate_per_minute() == 40


# ---- hold(): no token for anyone during a pause ----

def _on_virtual_clock(monkeypatch, main):
    from types import SimpleNamespace
    from tests.fake_archive import VirtualTimeLoop
    loop = VirtualTimeLoop()
    monkeypatch.setattr(archive_rate, "time", SimpleNamespace(monotonic=loop.time))
    archive_rate.reset()
    try:
        return loop.run_until_complete(main(loop))
    finally:
        loop.close()


def test_no_token_is_handed_out_during_a_hold(monkeypatch):
    async def main(loop):
        await archive_rate.acquire()
        start = loop.time()
        archive_rate.hold(20)
        assert archive_rate.hold_remaining() == 20
        taken = []

        async def caller():
            await archive_rate.acquire()
            taken.append(loop.time() - start)

        await asyncio.gather(*(caller() for _ in range(8)))
        return taken

    taken = _on_virtual_clock(monkeypatch, main)
    assert min(taken) >= 20


def test_the_bucket_does_not_fill_up_during_a_hold(monkeypatch):
    # Six tokens used to wait at the end of a pause and leave together.
    async def main(loop):
        await archive_rate.acquire()
        start = loop.time()
        archive_rate.hold(30)
        taken = []
        for _ in range(4):
            await archive_rate.acquire()
            taken.append(loop.time() - start)
        return taken

    taken = _on_virtual_clock(monkeypatch, main)
    interval = 60 / 75
    assert taken == pytest.approx([30 + interval * k for k in (1, 2, 3, 4)], abs=0.01)


def test_a_hold_is_lengthened_never_shortened(monkeypatch):
    async def main(loop):
        archive_rate.hold(30)
        archive_rate.hold(5)
        assert archive_rate.hold_remaining() == 30
        archive_rate.hold(45)
        assert archive_rate.hold_remaining() == 45
        start = loop.time()
        await asyncio.sleep(10)
        archive_rate.hold(50)          # a second signal while waiting
        await archive_rate.acquire()
        return loop.time() - start

    assert _on_virtual_clock(monkeypatch, main) >= 60


def test_a_hold_holds_the_index_and_favicon_path_too(monkeypatch):
    # slot() is how the CDX client and the favicon pass take their turn.
    async def main(loop):
        sem = asyncio.Semaphore(3)
        archive_rate.hold(12)
        start = loop.time()
        async with archive_rate.slot(sem):
            return loop.time() - start

    assert _on_virtual_clock(monkeypatch, main) >= 12


def test_reset_clears_a_hold():
    archive_rate.hold(600)
    assert archive_rate.hold_remaining() > 599
    archive_rate.reset()
    assert archive_rate.hold_remaining() == 0


# ---- reconfigure(): a settings change is applied to the governor as it stands ----

def test_reconfigure_keeps_a_hold_and_the_bucket(monkeypatch):
    async def main(loop):
        bucket = archive_rate._get_bucket()
        await archive_rate.acquire()                    # 5 of 6 tokens left
        monkeypatch.setattr(settings, "archive_rate_burst", 3)
        archive_rate.reconfigure()
        # Same bucket, its tokens kept, down to the new burst and not refilled.
        assert archive_rate._get_bucket() is bucket
        assert bucket._capacity == 3 and bucket._tokens == 3
        archive_rate.hold(40)
        monkeypatch.setattr(settings, "archive_rate_burst", 12)
        archive_rate.reconfigure()
        assert archive_rate._get_bucket() is bucket
        assert bucket._capacity == 12 and bucket._tokens == 0
        return archive_rate.hold_remaining()

    assert _on_virtual_clock(monkeypatch, main) == 40


def test_waiting_and_new_callers_share_one_bucket_after_a_reconfigure(monkeypatch):
    # Rebuilt, the callers already waiting drew from the old bucket and the
    # next ones from the new: two tokens at once when the pause ended.
    async def main(loop):
        await archive_rate.acquire()
        start = loop.time()
        archive_rate.hold(30)
        taken = []

        async def caller():
            await archive_rate.acquire()
            taken.append(loop.time() - start)

        waiting = [asyncio.ensure_future(caller()) for _ in range(3)]
        await asyncio.sleep(10)
        archive_rate.reconfigure()
        await asyncio.gather(*waiting, *(caller() for _ in range(3)))
        return sorted(taken)

    taken = _on_virtual_clock(monkeypatch, main)
    interval = 60 / 37.5         # the pause counts as a refusal of the start
    assert taken == pytest.approx([30 + interval * k for k in range(1, 7)], abs=0.01)


def test_a_bucket_first_used_during_a_hold_starts_empty(monkeypatch):
    async def main(loop):
        archive_rate.hold(15)                           # no bucket yet
        start = loop.time()
        taken = []
        for _ in range(3):
            await archive_rate.acquire()
            taken.append(loop.time() - start)
        return taken

    taken = _on_virtual_clock(monkeypatch, main)
    interval = 60 / 75
    assert taken == pytest.approx([15 + interval * k for k in (1, 2, 3)], abs=0.01)


def test_reconfigure_applies_a_new_start_when_nothing_slowed_the_rate(monkeypatch):
    monkeypatch.setattr(settings, "archive_rate_per_minute", 42)
    archive_rate.reconfigure()
    assert archive_rate.current_rate_per_minute() == 42
    monkeypatch.setattr(settings, "archive_rate_per_minute", 70)
    archive_rate.reconfigure()
    assert archive_rate.current_rate_per_minute() == 70


def test_reconfigure_does_not_undo_a_refusal(monkeypatch):
    archive_rate.report_refusal()                       # 75 -> 37.5
    archive_rate.reconfigure()                          # "reset all": start still 75
    assert archive_rate.current_rate_per_minute() == 37.5
    monkeypatch.setattr(settings, "archive_rate_per_minute", 80)
    archive_rate.reconfigure()                          # a higher start changes nothing
    assert archive_rate.current_rate_per_minute() == 37.5
    monkeypatch.setattr(settings, "archive_rate_per_minute", 30)
    archive_rate.reconfigure()                          # a lower one applies
    assert archive_rate.current_rate_per_minute() == 30


def test_a_rate_that_climbed_back_is_no_longer_held_down(monkeypatch):
    monkeypatch.setattr(settings, "archive_rate_increase_interval", 0.0)
    archive_rate.report_refusal()                       # 75 -> 37.5
    for expected in (52.5, 67.5, 80):
        archive_rate.report_success()
        assert archive_rate.current_rate_per_minute() == expected
    monkeypatch.setattr(settings, "archive_rate_per_minute", 78)
    archive_rate.reconfigure()
    assert archive_rate.current_rate_per_minute() == 78


def test_reconfigure_during_a_hold_cuts_the_new_start(monkeypatch):
    # A pause with no refusal on record (a cut connection, the breaker waited
    # out): the rate that follows it is the new start cut by the factor, as
    # before, and never above the rate in force.
    archive_rate.hold(300)
    monkeypatch.setattr(settings, "archive_rate_per_minute", 42)
    archive_rate.reconfigure()
    assert archive_rate.current_rate_per_minute() == 21
    monkeypatch.setattr(settings, "archive_rate_per_minute", 600)
    archive_rate.reconfigure()
    assert archive_rate.current_rate_per_minute() == 21
