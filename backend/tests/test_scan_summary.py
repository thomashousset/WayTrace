"""After a scan, what it cost archive.org and where its time went are on record.

The one thing this server must not do is get its address blocked, and when
that happens the questions are always the same: how many requests had left,
at what rate, what archive.org had been answering, how long each phase took.
The request count went into one log line of the scraper, the incidents into a
table nobody read, and nothing else was kept.

Each scan now ends with one summary line in the log, the same figures in its
meta (`archive`, `timings`), and /api/diagnostics gives the process-wide view.
None of it names a domain or a scan.
"""
import asyncio
import os
import random
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from loguru import logger

import db
from config import settings
from models import ScanConfig
from services import archive_events, archive_health, archive_rate, identity, scraper
from store import JobStore, job_ref
from tests.fake_archive import FakeArchive, FakeResponse


@pytest_asyncio.fixture
async def base(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "database_url", str(tmp_path / "wt.db"))
    await db.init_db(settings.database_url)
    yield
    db._db_path = None


@pytest.fixture
def pipeline(monkeypatch):
    """The real run_scan and the real scraper, on a fake archive.org, fast."""
    import routers.scan as scan_module
    import store as store_module
    fresh = JobStore()
    monkeypatch.setattr(store_module, "store", fresh)
    monkeypatch.setattr(scan_module, "store", fresh)
    monkeypatch.setattr(scraper, "store", fresh)

    async def _agent():
        return "WayTrace-tests"
    monkeypatch.setattr(identity, "current_user_agent", _agent)

    async def _no_favicons(*a, **k):
        return 0
    monkeypatch.setattr(scan_module, "hash_favicons", _no_favicons)
    monkeypatch.setattr(settings, "scrape_delay_min", 0.0)
    monkeypatch.setattr(settings, "scrape_delay_max", 0.0)
    monkeypatch.setattr(settings, "archive_rate_per_minute", 100000)
    monkeypatch.setattr(settings, "archive_rate_max", 100000)
    monkeypatch.setattr(settings, "scrape_budget_seconds", 0)
    monkeypatch.setattr(random, "uniform", lambda a, b: 0.0)
    real_sleep = asyncio.sleep

    async def _short(seconds):          # back-offs and pauses, without the wait
        await real_sleep(0)
    monkeypatch.setattr(scraper.asyncio, "sleep", _short)
    archive_rate.reset()
    return scan_module, fresh


def _selected(n):
    return [{"timestamp": f"20{10 + i % 15}0101000000", "url": f"http://summary.example.com/{i}"}
            for i in range(n)]


def _capture():
    lines: list[str] = []
    return lines, logger.add(lambda message: lines.append(str(message)), level="INFO")


@pytest.mark.asyncio
async def test_a_scan_records_what_it_sent_and_what_came_back(base, pipeline, monkeypatch):
    scan_module, fresh = pipeline
    # Request 3 answers 503 (retried), request 6 answers 429 with a pause
    # asked for; everything else is a page.
    plan = {3: FakeResponse(503), 6: FakeResponse(429, {"Retry-After": "2"})}
    archive = FakeArchive(lambda n, url: plan.get(n) or FakeResponse(
        body=b"<html><body>hello <a href='mailto:a@summary.example.com'>a</a></body></html>"),
        latency=0).install(monkeypatch, scraper)
    # The scraper counts its requests through aiohttp's tracing, which a fake
    # session does not fire: report what the fake archive saw leave.
    real_scrape = scan_module.scrape_snapshots

    async def _counted(selected, job_id, on_page=None, stats=None, deadline=None):
        out = await real_scrape(selected, job_id, on_page=on_page, stats=stats, deadline=deadline)
        stats["requests"] = len(archive.sent)
        return out
    monkeypatch.setattr(scan_module, "scrape_snapshots", _counted)
    # The hold of the 429 is real time in the governor: make it instant.
    monkeypatch.setattr(archive_rate, "hold", lambda seconds, reason="own", _real=archive_rate.hold: _real(0.01, reason))

    lines, sink = _capture()
    try:
        res = await fresh.create_job("summary.example.com", "9.9.9.9")
        await scan_module.run_scan(res["job_id"], ScanConfig(), selected_snapshots=_selected(12))
    finally:
        logger.remove(sink)
    job = await db.get_job_by_url_id(res["url_id"])
    assert job["status"] == "completed" and job["meta"]["pages_scraped"] == 12

    cost = job["meta"]["archive"]
    assert cost["requests"] == {"replay": len(archive.sent)} and len(archive.sent) == 14
    assert cost["incidents"] == {"replay/http_429": 1, "replay/http_503": 1}
    assert cost["refusals"] == 1                      # the 429 cut the rate
    assert cost["pauses"] >= 1 and cost["paused_seconds"] >= 0
    assert cost["rate_end_per_minute"] > 0

    timings = job["meta"]["timings"]
    assert set(timings) == {"queued_seconds", "download_seconds", "extraction_seconds",
                            "finalize_seconds", "search_index_seconds"}
    assert all(seconds >= 0 for seconds in timings.values())

    summary = [line for line in lines if "Scan summary for job" in line]
    assert len(summary) == 1
    line = summary[0]
    assert f"job {job_ref(res['job_id'])}: status=completed" in line
    assert "requests [replay=14]" in line
    assert "incidents [replay/http_429=1 replay/http_503=1]" in line
    assert "rate cuts=1" in line and "download_seconds=" in line
    # No name, no key.
    for secret in ("summary.example.com", res["job_id"], res["url_id"]):
        assert secret not in line

    kept = archive_events.recent_scans()
    assert len(kept) == 1 and kept[0]["job"] == job_ref(res["job_id"])
    assert kept[0]["status"] == "completed" and kept[0]["archive"] == cost
    assert "domain" not in kept[0]


@pytest.mark.asyncio
async def test_a_scan_that_fails_is_summarised_too(base, pipeline, monkeypatch):
    scan_module, fresh = pipeline

    async def _silent(domain):
        archive_events.note_request("cdx", 2)
        raise RuntimeError("CDX API unreachable after 1 attempts: TimeoutError")
    monkeypatch.setattr(scan_module, "_fetch_index", _silent)

    lines, sink = _capture()
    try:
        res = await fresh.create_job("failing.example.com", "9.9.9.9")
        await scan_module.run_scan(res["job_id"], ScanConfig())
    finally:
        logger.remove(sink)
    line = next(line for line in lines if "Scan summary for job" in line)
    assert "status=failed (cdx_timeout)" in line and "requests [cdx=2]" in line
    assert "failing.example.com" not in line
    assert archive_events.recent_scans()[-1]["error"] == "cdx_timeout"
    assert scan_module._probes == {}


@pytest.mark.asyncio
async def test_the_index_phase_is_timed_and_its_requests_counted(base, pipeline, monkeypatch):
    scan_module, fresh = pipeline

    async def _index(domain):
        archive_events.note_request("cdx")
        return {"snapshots": [], "total_found": 0}
    monkeypatch.setattr(scan_module, "_fetch_index", _index)
    res = await fresh.create_job("empty.example.com", "9.9.9.9")
    await scan_module.run_scan(res["job_id"], ScanConfig())
    meta = (await db.get_job_by_url_id(res["url_id"]))["meta"]
    assert meta["archive"]["requests"] == {"cdx": 1}
    assert "index_seconds" in meta["timings"] and "queued_seconds" in meta["timings"]


# --- the tallies ---------------------------------------------------------------

def test_pauses_that_overlap_are_not_counted_end_to_end():
    archive_rate.hold(30)
    archive_rate.hold(10)            # inside the first: adds nothing
    archive_rate.hold(45)            # 15 s more
    counted = archive_rate.counters()
    assert counted["pauses"] == 2 and counted["paused_seconds"] == pytest.approx(45, abs=0.5)
    archive_rate.report_refusal()
    assert archive_rate.counters()["refusals"] == 1
    archive_rate.reset()
    assert archive_rate.counters() == {"refusals": 0, "pauses": 0, "paused_seconds": 0.0}


@pytest.mark.asyncio
async def test_what_happened_since_a_reading(base):
    archive_events.note_request("replay", 40)
    await archive_events.record("http_503", endpoint="replay", http_status=503)
    before = archive_events.totals()
    assert archive_events.since(before) == {
        "requests": {}, "incidents": {}, "refusals": 0, "pauses": 0, "paused_seconds": 0.0}
    archive_events.note_request("replay", 3)
    archive_events.note_request("cdx")
    await archive_events.record("timeout", endpoint="cdx")
    await archive_events.record("http_503", endpoint="replay", http_status=503)
    archive_rate.report_refusal()
    assert archive_events.since(before) == {
        "requests": {"cdx": 1, "replay": 3},
        "incidents": {"cdx/timeout": 1, "replay/http_503": 1},
        "refusals": 1, "pauses": 0, "paused_seconds": 0.0}
    last = archive_events.last_incident()
    assert last["kind"] == "http_503" and last["endpoint"] == "replay" and last["http_status"] == 503


def test_the_breaker_says_how_long_ago_archive_org_last_answered():
    assert archive_health.snapshot()["seconds_since_last_success"] is None
    archive_health.record_success()
    assert archive_health.snapshot()["seconds_since_last_success"] == 0


# --- /api/diagnostics -----------------------------------------------------------

@pytest_asyncio.fixture
async def client(base):
    from main import app
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


@pytest.mark.asyncio
async def test_the_diagnostics_give_the_whole_picture(client, tmp_path, monkeypatch):
    from services import cdx
    monkeypatch.setattr(settings, "config_panel_enabled", True)
    monkeypatch.setattr(cdx, "_CACHE_DIR", tmp_path / "cdx-cache")
    cdx._save_cache_sync("secret-target.example", {"snapshots": [1], "total_found": 1})
    cdx._remember_unanswered("secret-target.example", "urlkey", "timeout", "TimeoutError")
    archive_events.note_request("replay", 120)
    archive_events.note_request("cdx", 2)
    await archive_events.record("conn_refused", endpoint="replay", domain="secret-target.example")
    archive_rate.report_refusal()
    archive_rate.hold(60)
    archive_health.record_index_timeout()
    archive_events.remember_scan({"job": "abcd1234", "status": "completed"})

    r = await client.get("/api/diagnostics")
    assert r.status_code == 200
    d = r.json()
    assert d["rate"]["per_minute"] == 37.5 and d["rate"]["refusals"] == 1
    assert d["rate"]["pauses"] == 1 and 59 < d["rate"]["pause_remaining"] <= 60
    assert d["rate"]["start"] == 75 and d["rate"]["max"] == 80
    assert d["breaker"]["open"] is False and d["breaker"]["index_timeouts_total"] == 1
    assert d["requests"] == {"replay": 120, "cdx": 2}
    assert d["incidents"]["since_start"] == {"replay/conn_refused": 1}
    assert d["incidents"]["last_24h"] == {"replay/conn_refused": 1}
    assert d["incidents"]["last"]["kind"] == "conn_refused"
    assert d["queue"] == {"active": 0, "waiting": 0}
    assert d["index_cache"]["files"] == 1 and d["index_cache"]["not_asked_again"] == 1
    assert d["index_cache"]["max_bytes"] == 200 * 1024 * 1024
    assert d["last_scans"] == [{"job": "abcd1234", "status": "completed"}]
    # It names no domain.
    assert "secret-target" not in r.text


@pytest.mark.asyncio
async def test_the_diagnostics_are_off_where_the_settings_page_is_off(client, monkeypatch):
    monkeypatch.setattr(settings, "config_panel_enabled", False)
    assert (await client.get("/api/diagnostics")).status_code == 404
