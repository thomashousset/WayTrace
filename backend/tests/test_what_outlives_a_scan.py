"""What is left of a scan once it is gone, and what the log says of it meanwhile.

The code states the rule itself: a scanned domain is an investigation target,
and what names it must not outlive the scan. Three places broke it.

- The log printed job ids, and url_ids on some error paths. Either one opens
  the report to whoever reads it, for as long as the scan is kept.
- The archive.org incident log names the domain of an index request that
  failed, and keeps its rows 90 days where scans are kept 14.
- A finished scan whose final write failed once was dropped, and run again
  from zero at the next start.
"""
import ast
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from loguru import logger

import db
from config import settings
from models import ScanConfig
from services import archive_events
from store import JobStore, job_ref, store

BACKEND = Path(__file__).resolve().parents[1]


@pytest_asyncio.fixture
async def base(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "database_url", str(tmp_path / "wt.db"))
    await db.init_db(settings.database_url)
    yield
    db._db_path = None


# --- the log ------------------------------------------------------------------

def test_a_reference_is_short_stable_and_not_the_id():
    job_id = "3f2b8c1e-aaaa-4bbb-8ccc-1234567890ab"
    ref = job_ref(job_id)
    assert len(ref) == 8 and ref == job_ref(job_id) and ref not in job_id
    assert job_ref("another") != ref
    assert len(job_ref(None)) == 8


@pytest.mark.parametrize("module", ["routers/scan.py", "store.py", "services/scraper.py",
                                    "services/background_tasks.py", "routers/public.py",
                                    "services/cdx.py", "db.py"])
def test_no_log_call_is_handed_a_job_id_or_a_url_id(module):
    """Read from the source: a log line added later with a bare id fails here."""
    ids = {"job_id", "url_id", "_uid", "jid"}
    tree = ast.parse((BACKEND / module).read_text(encoding="utf-8"))
    offenders = []
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and isinstance(node.func.value, ast.Name) and node.func.value.id == "logger"):
            continue
        for arg in node.args[1:]:
            bare = isinstance(arg, ast.Name) and arg.id in ids
            looked_up = (isinstance(arg, ast.Call) and isinstance(arg.func, ast.Attribute)
                         and arg.func.attr == "get" and arg.args
                         and isinstance(arg.args[0], ast.Constant) and arg.args[0].value in ids)
            subscript = (isinstance(arg, ast.Subscript) and isinstance(arg.slice, ast.Constant)
                         and arg.slice.value in ids)
            if bare or looked_up or subscript:
                offenders.append(f"{module}:{node.lineno}")
    assert offenders == []


@pytest.mark.asyncio
async def test_a_whole_scan_leaves_neither_id_in_the_log(base, monkeypatch):
    import routers.scan as scan_module
    import store as store_module
    fresh = JobStore()
    monkeypatch.setattr(store_module, "store", fresh)
    monkeypatch.setattr(scan_module, "store", fresh)

    async def _scrape(selected, job_id, on_page=None, stats=None, deadline=None):
        out = [{**snap, "html": "<html><body>hello</body></html>", "error": None} for snap in selected]
        for page in out:
            await on_page(page)
        return out[:1]                       # one page short: a "partial coverage" line too
    monkeypatch.setattr(scan_module, "scrape_snapshots", _scrape)

    async def _no_favicons(*a, **k):
        return 0
    monkeypatch.setattr(scan_module, "hash_favicons", _no_favicons)

    lines: list[str] = []
    sink = logger.add(lambda message: lines.append(str(message)), level="DEBUG")
    try:
        res = await fresh.create_job("logged.example.com", "9.9.9.9")
        await scan_module.run_scan(res["job_id"], ScanConfig(), selected_snapshots=[
            {"timestamp": "20200101000000", "url": "http://logged.example.com/"},
            {"timestamp": "20210101000000", "url": "http://logged.example.com/a"}])
        # And a scan that fails, which logs on another path.
        bad = await fresh.create_job("failing.example.com", "9.9.9.9")

        async def _boom(*a, **k):
            raise RuntimeError("CDX API unreachable after 1 attempts: TimeoutError")
        monkeypatch.setattr(scan_module, "_fetch_index", _boom)
        await scan_module.run_scan(bad["job_id"], ScanConfig())
    finally:
        logger.remove(sink)

    text = "".join(lines)
    assert "Scan started for job " + job_ref(res["job_id"]) in text
    assert "Scan completed for job " + job_ref(res["job_id"]) in text
    assert "Scan failed for job " + job_ref(bad["job_id"]) in text
    for secret in (res["job_id"], res["url_id"], bad["job_id"], bad["url_id"]):
        assert secret not in text


# --- the final write ------------------------------------------------------------

@pytest.fixture
def finishing(monkeypatch):
    import routers.scan as scan_module
    import store as store_module
    fresh = JobStore()
    monkeypatch.setattr(store_module, "store", fresh)
    monkeypatch.setattr(scan_module, "store", fresh)
    monkeypatch.setattr(scan_module, "_SAVE_RETRY_PAUSES", (0, 0, 0))
    return scan_module, fresh


@pytest.mark.asyncio
async def test_a_final_write_that_fails_is_tried_again(base, finishing, monkeypatch):
    scan_module, fresh = finishing
    real_save = scan_module._save_job_to_db
    tries = []

    async def _locked_twice(**kw):
        tries.append(1)
        if len(tries) < 3:
            raise RuntimeError("database is locked")
        await real_save(**kw)
    monkeypatch.setattr(scan_module, "_save_job_to_db", _locked_twice)

    res = await fresh.create_job("saved.example.com", "9.9.9.9")
    await fresh.update_job(res["job_id"], status="completed", meta={"n": 1},
                           results={"emails": [{"value": "kept@saved.example.com"}]})
    await scan_module._persist_and_finish(res["job_id"], 0.0)

    assert len(tries) == 3
    saved = await db.get_job_by_url_id(res["url_id"])
    # Before: dropped at the first failure, and the row left "queued".
    assert saved["status"] == "completed"
    assert saved["results"] == {"emails": [{"value": "kept@saved.example.com"}]}
    assert await fresh.get_job(res["job_id"]) is None and res["job_id"] not in fresh.active


@pytest.mark.asyncio
async def test_a_write_that_never_succeeds_still_frees_the_slot(base, finishing, monkeypatch):
    scan_module, fresh = finishing
    tries = []

    async def _never(**kw):
        tries.append(1)
        raise RuntimeError("disk full")
    monkeypatch.setattr(scan_module, "_save_job_to_db", _never)

    res = await fresh.create_job("lost.example.com", "9.9.9.9")
    await fresh.update_job(res["job_id"], status="completed", meta={}, results={})
    await scan_module._persist_and_finish(res["job_id"], 0.0)
    assert len(tries) == 3
    assert await fresh.get_job(res["job_id"]) is None
    assert fresh.per_ip_count == {}


def test_the_pauses_between_two_tries_are_what_was_decided():
    import routers.scan as scan_module
    assert scan_module._SAVE_RETRY_PAUSES == (0, 3, 10)


# --- the incident log -----------------------------------------------------------

async def _incident(domain, days_ago):
    when = (datetime.now(timezone.utc) - timedelta(days=days_ago)).strftime("%Y-%m-%dT%H:%M:%S")
    conn = await db.get_db()
    try:
        await conn.execute(
            "INSERT INTO archive_events (occurred_at, endpoint, kind, domain) VALUES (?, 'cdx', 'timeout', ?)",
            (when, domain))
        await conn.commit()
    finally:
        await conn.close()


async def _incidents():
    conn = await db.get_db()
    try:
        cur = await conn.execute("SELECT domain, kind FROM archive_events ORDER BY occurred_at")
        return [tuple(r) for r in await cur.fetchall()]
    finally:
        await conn.close()


@pytest.mark.asyncio
async def test_an_incident_loses_its_domain_when_the_scans_of_its_time_are_gone(base, monkeypatch):
    monkeypatch.setattr(settings, "scan_retention_days", 14)
    for domain, days_ago in (("ancient.example", 100), ("old.example", 20), ("recent.example", 3)):
        await _incident(domain, days_ago)
    assert await archive_events.purge() == 1               # past 90 days: the row goes, as before
    # The row of twenty days ago keeps its figures and loses the name.
    assert await _incidents() == [(None, "timeout"), ("recent.example", "timeout")]


@pytest.mark.asyncio
async def test_with_scans_kept_for_ever_the_incidents_keep_their_domain(base, monkeypatch):
    monkeypatch.setattr(settings, "scan_retention_days", 0)
    await _incident("old.example", 60)
    await archive_events.purge()
    assert await _incidents() == [("old.example", "timeout")]


@pytest.mark.asyncio
async def test_deleting_the_last_scan_of_a_domain_blanks_it_in_the_incident_log(base, tmp_path, monkeypatch):
    from main import app
    from services import cdx
    monkeypatch.setattr(cdx, "_CACHE_DIR", tmp_path / "cdx-cache")
    await store._reset_for_tests()
    now = datetime.now(timezone.utc)
    for url_id in ("one", "two"):
        await db.save_job(url_id=url_id, domain="target.example", client_ip="1.1.1.1", created_at=now,
                          expires_at=now + timedelta(days=7), status="completed", meta={}, results={})
    await _incident("target.example", 1)
    await _incident("other.example", 1)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        assert (await client.delete("/api/s/one")).status_code == 200
        assert ("target.example", "timeout") in await _incidents()      # a scan of it remains
        assert (await client.delete("/api/s/two")).status_code == 200
    assert sorted(await _incidents(), key=str) == [("other.example", "timeout"), (None, "timeout")]
