"""A pause archive.org called for outlives the process that met it.

The circuit breaker, the pauses and the rate governor live in the memory of a
process. A restart of the server (a crash, a deployment, the restart button of
the Settings page) started again at full rate with the breaker closed, and so
did the server taking the turn from a command-line scan that had just been
refused: about three refused connections more per cycle, and the escalation
to the 30-minute pause never built up. The command line read the incident log
before sending anything; the server never did. Both now take up, from that
log, the pause and the slower rate it calls for: at the server's start, and
whenever a process takes the turn from another.
"""
import asyncio
import random
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

import db as dbmod
from config import settings
from models import ScanConfig
from services import archive_events, archive_health, archive_rate, runtime_config, scraper
from store import JobStore
from tests.fake_archive import FakeArchive, quiet_scraper


@pytest_asyncio.fixture
async def base(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "database_url", str(tmp_path / "wt.db"))
    await dbmod.init_db(settings.database_url)
    yield tmp_path / "wt.db"
    dbmod._db_path = None


def _seed(path, *incidents):
    """(seconds ago, kind, retry_after) rows, as another process wrote them."""
    now = datetime.now(timezone.utc)
    con = sqlite3.connect(str(path))
    try:
        for ago, kind, retry_after in incidents:
            at = (now - timedelta(seconds=ago)).strftime("%Y-%m-%dT%H:%M:%S")
            con.execute("INSERT INTO archive_events (occurred_at, endpoint, kind, retry_after)"
                        " VALUES (?, 'replay', ?, ?)", (at, kind, retry_after))
        con.commit()
    finally:
        con.close()


@pytest_asyncio.fixture
async def boot(base, monkeypatch):
    """Start the application the way uvicorn does (its lifespan)."""
    import main

    async def _idle(*a, **k):
        return None
    monkeypatch.setattr(main, "queue_worker_loop", _idle)
    monkeypatch.setattr(main, "cleanup_loop", _idle)
    monkeypatch.setattr(settings, "log_dir", str(base.parent / "logs"))
    runtime_config.reset_state_for_tests()
    yield lambda: main.lifespan(main.app)
    runtime_config.reset_state_for_tests()


@pytest.mark.asyncio
async def test_a_restart_during_a_hard_block_keeps_the_breaker_open(base, boot):
    _seed(base, (12, "conn_refused", None), (10, "conn_refused", None))
    async with boot():
        assert archive_health.is_hard_block()
        assert 100 <= archive_health.seconds_remaining() <= settings.archive_hard_cooldown_base - 10
        # Cut once per refusal, as by the refusals themselves: 75, 37.5,
        # then the floor.
        assert archive_rate.current_rate_per_minute() == archive_rate.rate_after([0.0, 2.0], 12.0)
        assert archive_rate.current_rate_per_minute() == settings.archive_rate_min
        import main
        async with AsyncClient(transport=ASGITransport(app=main.app), base_url="http://test") as client:
            r = await client.post("/api/scan", json={"domain": "example.com"})
            assert r.status_code == 200 and r.json()["position"] >= 1
            assert (await client.get(f"/api/s/{r.json()['url_id']}")).json()["held"]["by"] == "block"
            await main.store._reset_for_tests()
            status = (await client.get("/api/archive-status")).json()
            assert status["state"] == "paused" and status["blocked"] is True


@pytest.mark.asyncio
async def test_the_escalation_goes_on_across_a_restart(base, boot):
    # Two hard blocks ten minutes apart: the second one, inside
    # ARCHIVE_HARD_STREAK_RESET of the first, paused twice as long.
    _seed(base, (602, "conn_refused", None), (600, "conn_refused", None),
          (22, "conn_refused", None), (20, "conn_refused", None))
    async with boot():
        expected = 2 * settings.archive_hard_cooldown_base - 20
        assert abs(archive_health.seconds_remaining() - expected) <= 2
        # And a third one would pause four times as long.
        archive_health._open_until = 0.0
        archive_health.record_hard_block()
        archive_health.record_hard_block()
        assert archive_health.seconds_remaining() >= 4 * settings.archive_hard_cooldown_base - 2


@pytest.mark.asyncio
async def test_a_block_told_by_403s_goes_on_across_a_restart(base, boot):
    # The refusal that showed the block is logged under its own kind; the
    # ones before it, http_refused, are not a block and change nothing.
    _seed(base, (100, "http_refused", None), (99, "http_refused", None), (98, "http_block", None))
    async with boot():
        assert archive_health.is_hard_block()
        assert abs(archive_health.seconds_remaining() - (archive_health._REFUSED_COOLDOWN - 98)) <= 2
        assert archive_rate.current_rate_per_minute() < settings.archive_rate_per_minute


@pytest.mark.asyncio
async def test_lone_403s_do_not_pause_a_server_that_restarts(base, boot):
    _seed(base, (30, "http_refused", None), (20, "http_refused", None), (10, "http_refused", None))
    async with boot():
        assert not archive_health.is_open()


@pytest.mark.asyncio
async def test_a_retry_after_is_waited_out_across_a_restart(base, boot):
    _seed(base, (20, "http_429", 120))
    async with boot():
        assert 95 <= archive_rate.hold_remaining() <= 100
        assert archive_rate.current_rate_per_minute() == settings.archive_rate_per_minute / 2
        assert not archive_health.is_open()


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["http_refused", "http_block"])
async def test_the_retry_after_of_a_refusal_is_waited_out_across_a_restart(base, boot, kind):
    # A 403 with Retry-After pauses the process that met it (refusals.met);
    # the process that started next asked again at once.
    _seed(base, (20, kind, 120))
    async with boot():
        assert 95 <= archive_rate.hold_remaining() <= 100


@pytest.mark.asyncio
async def test_incidents_that_are_over_change_nothing(base, boot):
    # A hard block that ended long ago, a 429 whose pause is over and whose
    # rate cut has had time to climb back, a 503 that asked for nothing.
    _seed(base, (3000, "conn_refused", None), (2998, "conn_refused", None),
          (900, "http_429", 60), (5, "http_503", None))
    async with boot():
        assert not archive_health.is_open()
        assert archive_rate.hold_remaining() == 0
        assert archive_rate.current_rate_per_minute() == settings.archive_rate_per_minute


@pytest.mark.asyncio
async def test_a_server_scan_after_a_refused_command_line_scan_sends_nothing(base, monkeypatch):
    """The turn passes from a command-line scan, refused twice ten seconds
    ago, to a scan of the server: it takes up the block, and its pages are
    reported blocked without a request."""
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
    _seed(base, (12, "conn_refused", None), (10, "conn_refused", None))
    archive = FakeArchive(latency=0.0).install(monkeypatch, scraper)
    selected = [{"timestamp": f"20{10 + i}0101000000", "url": f"http://ex.com/p{i}"} for i in range(8)]

    res = await fresh.create_job("ex.com", "9.9.9.9")
    await scan_module.run_scan(res["job_id"], ScanConfig(), selected_snapshots=selected)

    assert archive.sent == []
    row = await dbmod.get_job_by_url_id(res["url_id"])
    assert row["meta"]["pages_blocked"] == 8


def test_a_refusal_of_this_process_is_not_counted_twice():
    """Taking the turn again, a process reads its own refusals in the log
    too: those before it last let go of the turn are already counted."""
    import time
    own = time.time() - 30
    archive_health.record_hard_block()            # counted here, as it happened
    replayed = archive_health.replay_refusals([own])
    assert archive_health.resume(replayed, others_since=own + 1) == 0
    assert not archive_health.is_open()
    # Another process's refusal, after this one let go of the turn, adds up
    # with it: two refusals inside the window, the block it would have seen.
    other = archive_health.replay_refusals([time.time() - 5])
    assert archive_health.resume(other, others_since=own + 1) > 0
    assert archive_health.is_hard_block()


def test_rate_after_climbs_back_one_step_per_interval(monkeypatch):
    monkeypatch.setattr(settings, "archive_rate_per_minute", 80)
    monkeypatch.setattr(settings, "archive_rate_max", 80)
    monkeypatch.setattr(settings, "archive_rate_min", 20)
    monkeypatch.setattr(settings, "archive_rate_step", 10)
    monkeypatch.setattr(settings, "archive_rate_increase_interval", 90.0)
    monkeypatch.setattr(settings, "archive_rate_decrease_factor", 0.5)
    assert archive_rate.rate_after([], 1000.0) == 80
    assert archive_rate.rate_after([1000.0], 1000.0) == 40
    assert archive_rate.rate_after([1000.0], 1000.0 + 2 * 90 + 1) == 60
    # Two cuts in a row: 80 -> 40 -> 20, the floor.
    assert archive_rate.rate_after([1000.0, 1001.0], 1001.0) == 20
    assert archive_rate.rate_after([1000.0], 1000.0 + 50 * 90) == 80


@pytest.mark.asyncio
async def test_a_no_save_command_keeps_its_incidents_in_the_real_database(base, monkeypatch):
    import waytrace
    async with waytrace._database(save=False) as scratch:
        assert scratch != str(base)
        await archive_events.record("conn_refused", endpoint="replay", domain="secret.example")
    con = sqlite3.connect(str(base))
    try:
        rows = con.execute("SELECT kind, domain FROM archive_events").fetchall()
    finally:
        con.close()
    # Kept, and without the domain the scan was not to keep.
    assert rows == [("conn_refused", None)]
