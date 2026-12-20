"""A running scan says where its time went and whether archive.org holds it;
the list of scans says how much each one found and read.

- The seconds of each finished step were kept by the scan's probe and only
  written to meta at the end, and a pause asked by archive.org reached the
  running screen through a status the page polls once a minute.
- /api/local-scans gave a domain, a status and two dates: nothing to tell a
  scan worth opening from an empty one.
"""
import os
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

import db
from config import settings
from main import app
from routers import public
from routers import scan as scan_router
from services import archive_health, archive_rate
from store import store


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest_asyncio.fixture
async def client(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "database_url", str(tmp_path / "wt.db"))
    await store._reset_for_tests()
    await db.init_db(settings.database_url)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c
    await store._reset_for_tests()
    db._db_path = None


def _calm(monkeypatch, held=0.0, health=None):
    monkeypatch.setattr(archive_rate, "hold_remaining", lambda: held)
    monkeypatch.setattr(archive_health, "status", lambda: health or {"state": "ok", "cooldown_remaining": 0})


def test_the_steps_already_over_come_with_their_seconds(monkeypatch):
    _calm(monkeypatch)
    probe = scan_router._ScanProbe()
    probe.phase("queued_seconds", 3.2)
    probe.phase("index_seconds", 41.7)
    monkeypatch.setitem(scan_router._probes, "job-1", probe)
    timings, pause = public._live_progress({"id": "job-1", "status": "running"})
    assert timings == {"queued_seconds": 3.2, "index_seconds": 41.7}
    assert pause is None


def test_a_scan_without_a_probe_has_no_timings(monkeypatch):
    _calm(monkeypatch)
    assert public._live_progress({"id": "unknown", "status": "running"}) == ({}, None)


def test_a_hold_of_the_rate_limiter_is_a_pause(monkeypatch):
    _calm(monkeypatch, held=20.4)
    _, pause = public._live_progress({"id": "x", "status": "running"})
    assert pause == {"seconds": 20, "by": "rate"}


def test_the_breaker_cooldown_is_a_pause_too(monkeypatch):
    _calm(monkeypatch, held=5.0, health={"state": "paused", "cooldown_remaining": 300})
    _, pause = public._live_progress({"id": "x", "status": "running"})
    assert pause == {"seconds": 300, "by": "breaker"}


def test_a_pause_under_a_second_is_not_announced(monkeypatch):
    _calm(monkeypatch, held=0.4)
    assert public._live_progress({"id": "x", "status": "running"})[1] is None


@pytest.mark.anyio
async def test_the_list_of_scans_carries_findings_and_pages(client):
    keep = datetime.now(timezone.utc) + timedelta(days=7)
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    await db.save_job(url_id="done1", domain="a.example.com", client_ip="9.9.9.9", created_at=start,
                      expires_at=keep, status="completed",
                      meta={"total_findings": 412, "pages_scraped": 240}, results={})
    await db.save_job(url_id="fail1", domain="b.example.com", client_ip="9.9.9.9",
                      created_at=start + timedelta(minutes=1), expires_at=keep, status="failed",
                      meta={}, results=None)
    scans = {s["url_id"]: s for s in (await client.get("/api/local-scans")).json()["scans"]}
    assert (scans["done1"]["findings"], scans["done1"]["pages"]) == (412, 240)
    assert (scans["fail1"]["findings"], scans["fail1"]["pages"]) == (None, None)
    # The client's address is never part of the answer.
    assert "9.9.9.9" not in str(scans)


# --- what the pages do with them --------------------------------------------

from pathlib import Path
import re

APP = (Path(__file__).resolve().parents[2] / "frontend" / "app.js").read_text(encoding="utf-8")


def _fn(name: str) -> str:
    m = re.search(r"^(?:async )?function " + re.escape(name) + r"\(", APP, re.M)
    return APP[m.start():APP.index("\n}\n", m.start())]


def test_the_running_screen_shows_the_seconds_and_the_scan_s_own_pause():
    running = _fn("renderPublicScan")
    assert "_updatePhases(live, phaseIdx, job.timings)" in running
    assert "job.archive_pause" in running
    assert "_r2Dur(secs)" in _fn("_updatePhases")


def test_a_history_row_says_what_it_found_and_read():
    row = _fn("_histRow")
    assert "s.findings != null" in row and "s.pages" in row


def test_a_running_scan_says_which_archive_it_reads(monkeypatch):
    # The running screen shows Common Crawl's state only to a scan reading it.
    from models import ScanConfig
    _calm(monkeypatch)
    base = {"id": "job-src", "url_id": "u-src", "domain": "ex.com", "status": "queued",
            "created_at": datetime.now(timezone.utc)}
    assert public._live_to_payload({**base})["source"] == "wayback"
    assert public._live_to_payload({**base, "config": ScanConfig()})["source"] == "wayback"
    both = ScanConfig.model_construct(source="both")
    assert public._live_to_payload({**base, "config": both})["source"] == "both"
