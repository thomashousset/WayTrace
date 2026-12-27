"""120 requests a minute to archive.org, whatever is configured.

The Settings page accepted 600 a minute with a burst of 50, 650 requests in the
worst minute measured, in one save. A .env was not checked at all: a rate of
100 000, a decrease factor of 2 that made a 429 raise the rate, a cooldown of 0
that asked an address refusing connections 300 times in a row.
"""
import json
import random

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from loguru import logger

import config
import db as dbmod
from config import ARCHIVE_BOUNDS, ARCHIVE_RATE_HARD_CAP, Settings, settings
from services import archive_rate, runtime_config, scraper
from tests.fake_archive import FakeArchive, quiet_scraper, run_virtual, snapshots

WORST = {key: low if key in ("scrape_delay_min", "scrape_delay_max", "archive_rate_increase_interval") else high
         for key, (low, high) in ARCHIVE_BOUNDS.items()}


@pytest.fixture
def said():
    lines = []
    sink = logger.add(lambda m: lines.append(str(m)), level="WARNING", format="{message}")
    yield lines
    logger.remove(sink)


def _busiest_minute(monkeypatch, n=700, **values):
    quiet_scraper(monkeypatch)
    monkeypatch.setattr(random, "uniform", lambda a, b: (a + b) / 2)
    for key, value in values.items():
        monkeypatch.setattr(settings, key, value)
    archive = FakeArchive(latency=0.05).install(monkeypatch, scraper)

    async def main(loop):
        return await scraper.scrape_snapshots(snapshots(n), "job")
    pages = run_virtual(monkeypatch, main)
    assert all(p["html"] is not None for p in pages)
    times = [when for when, _ in archive.sent]
    return max(sum(1 for t in times[i:i + ARCHIVE_RATE_HARD_CAP + 50] if t < start + 60)
               for i, start in enumerate(times))


def test_the_worst_the_settings_allow_stays_under_the_cap(monkeypatch):
    assert _busiest_minute(monkeypatch, **WORST) <= ARCHIVE_RATE_HARD_CAP == 120


def test_a_value_that_got_past_the_checks_does_not_get_past_the_governor(monkeypatch):
    assert _busiest_minute(monkeypatch, archive_rate_per_minute=100_000, archive_rate_max=100_000,
                           archive_rate_burst=100_000, max_concurrent_scrapes=50, archive_global_concurrency=50,
                           scrape_delay_min=0.0, scrape_delay_max=0.0) <= ARCHIVE_RATE_HARD_CAP


def test_the_defaults_do_not_feel_the_cap(monkeypatch):
    assert 75 <= _busiest_minute(monkeypatch) <= 86


# --- .env --------------------------------------------------------------------

@pytest.mark.parametrize("name,value,used", [
    ("ARCHIVE_RATE_PER_MINUTE", "100000", 120), ("ARCHIVE_RATE_MAX", "600", 120), ("ARCHIVE_RATE_MIN", "0", 1),
    ("ARCHIVE_RATE_DECREASE_FACTOR", "2", 0.95), ("ARCHIVE_RATE_DECREASE_FACTOR", "nan", 0.05),
    ("ARCHIVE_HARD_COOLDOWN_BASE", "0", 10), ("ARCHIVE_HARD_COOLDOWN_MAX", "0", 60),
    ("ARCHIVE_GLOBAL_CONCURRENCY", "500", 50), ("SCRAPE_DELAY_MIN", "-5", 0.0),
    ("ARCHIVE_RETRY_COUNT", "10", 3),
])
def test_a_value_out_of_bounds_in_env_is_brought_back(monkeypatch, name, value, used):
    monkeypatch.setattr(config, "adjusted_settings", {})
    monkeypatch.setenv(name, value)
    s = Settings(_env_file=None)
    assert getattr(s, name.lower()) == used
    assert config.adjusted_settings[name.lower()][1] == used


@pytest.mark.parametrize("name,value,used", [
    # Refused with a traceback: the server, and the command line, did not start.
    ("MAX_CONCURRENT_SCRAPES", "60", 50), ("ARCHIVE_REQUEST_TIMEOUT", "180", 120),
    # Accepted as they were: no scan ran, or the cleanup never paused.
    ("MAX_ACTIVE_TOTAL", "0", 1), ("MAX_QUEUE_TOTAL", "0", 1),
    ("SCAN_TIMEOUT_SECONDS", "0", 60), ("CLEANUP_INTERVAL_SECONDS", "0", 60),
])
def test_a_value_that_cannot_work_is_brought_back_too(monkeypatch, name, value, used):
    monkeypatch.setattr(config, "adjusted_settings", {})
    monkeypatch.setenv(name, value)
    s = Settings(_env_file=None)
    assert getattr(s, name.lower()) == used
    assert config.adjusted_settings == {name.lower(): (int(value), used)}


def test_a_floor_keeps_a_value_above_what_the_page_offers(monkeypatch):
    monkeypatch.setattr(config, "adjusted_settings", {})
    monkeypatch.setenv("SCAN_TIMEOUT_SECONDS", "172800")
    assert Settings(_env_file=None).scan_timeout_seconds == 172800
    assert config.adjusted_settings == {}


def test_the_defaults_are_within_the_bounds_and_the_page_has_the_same(monkeypatch):
    monkeypatch.setattr(config, "adjusted_settings", {})
    Settings(_env_file=None)
    assert config.adjusted_settings == {}
    for key, bounds in ARCHIVE_BOUNDS.items():
        spec = runtime_config.TUNABLES[key]
        assert (spec.min, spec.max) == bounds, key


# --- the Settings page -------------------------------------------------------

@pytest_asyncio.fixture
async def base(tmp_path, monkeypatch):
    await dbmod.init_db(str(tmp_path / "t.db"))
    for key in runtime_config.TUNABLES:
        monkeypatch.setattr(settings, key, getattr(settings, key))
    monkeypatch.setattr(settings, "config_panel_enabled", True)
    monkeypatch.setattr(runtime_config, "adjusted_settings", {})
    runtime_config.reset_state_for_tests()
    yield
    runtime_config.reset_state_for_tests()
    dbmod._db_path = None


@pytest.mark.asyncio
async def test_the_page_refuses_more_than_the_cap(base):
    from main import app
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        for key in ("archive_rate_per_minute", "archive_rate_min", "archive_rate_max"):
            refused = await client.put("/api/config", json={key: 121})
            assert refused.status_code == 400 and "120" in refused.json()["detail"]
        assert (await client.put("/api/config", json={"archive_rate_max": 120})).status_code == 200
        groups = (await client.get("/api/config")).json()["groups"]
    shown = {s["key"]: s for g in groups for s in g["settings"]}
    assert shown["archive_rate_max"]["max"] == 120
    # "Apply the recommended settings" used to remove the ceiling of a scan.
    assert shown["hosted_snapshot_ceiling"]["recommended"] == Settings(_env_file=None).hosted_snapshot_ceiling


@pytest.mark.asyncio
async def test_a_value_saved_above_the_cap_is_brought_back_at_start(base, said):
    await dbmod.set_app_state("cfg_overrides", json.dumps(
        {"archive_rate_max": 600, "archive_rate_per_minute": 300, "scrape_max_retries": 2, "max_queue_total": "many"}))
    await runtime_config.load_overrides()
    assert (settings.archive_rate_max, settings.archive_rate_per_minute) == (120, 120)
    assert settings.scrape_max_retries == 2
    assert archive_rate.current_rate_per_minute() == 120
    told = [line for line in said if "archive_rate_max" in line]
    assert len(told) == 1 and "600" in told[0] and "never sends archive.org more than 120 requests a minute" in told[0]
    # Written down: the page shows it, and the next start has nothing to say.
    assert json.loads(await dbmod.get_app_state("cfg_overrides")) == {
        "archive_rate_max": 120, "archive_rate_per_minute": 120, "scrape_max_retries": 2}
    said.clear()
    await runtime_config.load_overrides()
    assert said == []


@pytest.mark.asyncio
async def test_a_value_brought_back_from_env_is_said_at_start(base, said, monkeypatch):
    monkeypatch.setattr(runtime_config, "adjusted_settings", {"archive_rate_max": (600, 120)})
    await runtime_config.load_overrides()
    assert len(said) == 1 and "ARCHIVE_RATE_MAX is 600 in .env" in said[0] and "120 is used instead" in said[0]
