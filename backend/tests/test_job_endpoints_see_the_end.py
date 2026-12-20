"""/api/jobs/{id} and its event stream report the end of a scan.

Both routes only looked at the in-memory queue, and a job leaves it the moment
it is saved. A client polling /api/jobs/{id} saw `running`, then a 404 where
`completed` should have been; the stream, which looks every half second, ended
on `expired` instead of `complete` nearly every time. Both now fall back on the
saved row.

The interface does not use these two routes: it polls /api/s/{url_id}, which
has always read the saved row. They are the documented way to follow a scan
from a script.
"""
import asyncio
import os
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from config import settings
from db import get_job_by_job_id, init_db, save_job, save_queued_job
from main import app
from store import store


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest_asyncio.fixture
async def fresh_app(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "max_active_per_ip", 50)
    monkeypatch.setattr(settings, "max_active_total", 5)
    await store._reset_for_tests()
    await init_db(str(tmp_path / "wt.db"))
    yield
    await store._reset_for_tests()
    import db as _db
    _db._db_path = None


@pytest.fixture
def held_scan(monkeypatch):
    """The real pipeline on a download the test releases when it chooses."""
    import routers.scan as scan_module
    release = asyncio.Event()

    async def _scrape(selected, job_id, on_page=None, stats=None, deadline=None):
        out = [{**snap, "error": None,
                "html": "<html><body><a href='mailto:someone@ends.example.com'>mail</a></body></html>"}
               for snap in selected]
        for page in out:
            await on_page(page)
        await release.wait()
        return out
    monkeypatch.setattr(scan_module, "scrape_snapshots", _scrape)

    async def _no_favicons(*a, **k):
        return 0
    monkeypatch.setattr(scan_module, "hash_favicons", _no_favicons)
    return release


_BODY = {"domain": "ends.example.com", "selected_snapshots": [
    {"timestamp": "20200101000000", "url": "http://ends.example.com/"},
    {"timestamp": "20210101000000", "url": "http://ends.example.com/contact"},
]}


async def _until_saved(job_id, tries=400):
    for _ in range(tries):
        row = await get_job_by_job_id(job_id)
        if row and row["status"] in ("completed", "failed") and await store.get_job(job_id) is None:
            return row
        await asyncio.sleep(0.02)
    raise AssertionError("the scan was never saved")


def _events(text):
    return [block.split("\n")[1].removeprefix("event: ")
            for block in text.strip().split("\n\n") if block.startswith("id: ")]


@pytest.mark.anyio
async def test_polling_the_job_sees_it_completed_not_404(fresh_app, held_scan):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        created = (await client.post("/api/scan", json=_BODY)).json()
        job_id = created["job_id"]
        assert (await client.get(f"/api/jobs/{job_id}")).json()["status"] in ("queued", "running")
        held_scan.set()
        await _until_saved(job_id)
        r = await client.get(f"/api/jobs/{job_id}")
    # Before: 404 "Job not found or expired", for a scan that had just succeeded.
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "completed" and body["progress"] == 100
    assert body["id"] == job_id and body["url_id"] == created["url_id"]
    assert body["domain"] == "ends.example.com"
    assert body["meta"]["pages_scraped"] == 2
    assert [e["value"] for e in body["results"]["emails"]] == ["someone@ends.example.com"]


@pytest.mark.anyio
async def test_the_stream_ends_on_complete_not_expired(fresh_app, held_scan):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        job_id = (await client.post("/api/scan", json=_BODY)).json()["job_id"]
        stream = asyncio.ensure_future(client.get(f"/api/jobs/{job_id}/stream"))
        await asyncio.sleep(0.1)            # the stream has sent its first look
        held_scan.set()
        # Saved and gone from memory well inside the stream's half-second nap.
        await _until_saved(job_id)
        r = await asyncio.wait_for(stream, timeout=10)
    events = _events(r.text)
    assert events[-1] == "complete", events
    assert "expired" not in events
    last = r.text.strip().split("\n\n")[-1]
    assert '"status": "completed"' in last and "someone@ends.example.com" in last


@pytest.mark.anyio
async def test_a_stream_opened_after_the_end_still_gets_the_end(fresh_app, held_scan):
    held_scan.set()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        job_id = (await client.post("/api/scan", json=_BODY)).json()["job_id"]
        await _until_saved(job_id)
        r = await client.get(f"/api/jobs/{job_id}/stream")    # was a 404
    assert r.status_code == 200
    assert _events(r.text) == ["complete"]


async def _saved(job_id, url_id, *, status, meta, expires_in=timedelta(days=7)):
    now = datetime.now(timezone.utc)
    await save_queued_job(
        url_id=url_id, job_id=job_id, domain="saved.example.com", client_ip="9.9.9.9",
        created_at=now, expires_at=now + expires_in, user_id=None, config_json=None,
        selected_snapshots_json=None, publish_on_complete=False, notify_email=None)
    if status != "queued":
        await save_job(url_id=url_id, domain="saved.example.com", client_ip="9.9.9.9",
                       created_at=now, expires_at=now + expires_in, completed_at=now,
                       status=status, meta=meta, results={"emails": []} if status == "completed" else None)


@pytest.mark.anyio
async def test_a_failed_scan_ends_the_stream_on_error_with_its_code(fresh_app):
    await _saved("job-failed", "u" * 24, status="failed",
                 meta={"error": "cdx_timeout", "error_detail": "RuntimeError: /srv/secret/path"})
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        status = await client.get("/api/jobs/job-failed")
        stream = await client.get("/api/jobs/job-failed/stream")
    assert status.json()["status"] == "failed"
    assert status.json()["meta"] == {"error": "cdx_timeout"}      # no exception text
    assert _events(stream.text) == ["error"]
    assert '"error": "cdx_timeout"' in stream.text and "secret" not in stream.text


@pytest.mark.anyio
async def test_what_is_not_a_finished_scan_stays_not_found(fresh_app):
    await _saved("job-waiting", "w" * 24, status="queued", meta=None)
    await _saved("job-old", "o" * 24, status="completed", meta={}, expires_in=timedelta(hours=-1))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        for job_id in ("job-waiting", "job-old", "no-such-job"):
            assert (await client.get(f"/api/jobs/{job_id}")).status_code == 404
            assert (await client.get(f"/api/jobs/{job_id}/stream")).status_code == 404


@pytest.mark.anyio
async def test_a_deleted_scan_is_gone_for_the_job_routes_too(fresh_app, held_scan):
    held_scan.set()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        created = (await client.post("/api/scan", json=_BODY)).json()
        await _until_saved(created["job_id"])
        assert (await client.delete(f"/api/s/{created['url_id']}")).status_code == 200
        assert (await client.get(f"/api/jobs/{created['job_id']}")).status_code == 404
