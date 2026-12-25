"""A trip of the breaker halves the request rate, once.

After a run of soft failures (503 without Retry-After, timeouts) the breaker
paused every request for three minutes, then let them go again at the same
rate into the same answers. A scan of gov.ly met 86 answers 503, spent 1315
of its 1500 seconds paused, and its rate never moved from 80 a minute.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from services import archive_health as ah
from services import archive_rate


def _reset():
    with ah._lock:
        ah._fails.clear()
        ah._recent.clear()
        ah._open_until = 0.0
    archive_rate.reset()


def setup_function():
    _reset()


def teardown_function():
    _reset()


def test_a_trip_halves_the_rate_once():
    before = archive_rate.current_rate_per_minute()
    for _ in range(ah._FAIL_THRESHOLD):
        ah.record_failure()
    assert ah.is_open()
    after_trip = archive_rate.current_rate_per_minute()
    assert after_trip < before
    # More failures while it is open do not cut again: one trip, one cut.
    for _ in range(ah._FAIL_THRESHOLD):
        ah.record_failure()
    assert archive_rate.current_rate_per_minute() == after_trip


def test_failures_below_the_threshold_leave_the_rate_alone():
    before = archive_rate.current_rate_per_minute()
    for _ in range(ah._FAIL_THRESHOLD - 1):
        ah.record_failure()
    assert not ah.is_open()
    assert archive_rate.current_rate_per_minute() == before
