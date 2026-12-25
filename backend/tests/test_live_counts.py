"""A running scan shows what it has found so far.

The pipeline publishes a count per category after each extracted batch
(store.update_job(live_counts=...)) and the running-scan screen reads it from
/api/s/{url_id}. But update_job only writes the keys a job already has, and
the job was created without that one: every count was dropped, and the screen
showed none until the scan was over.
"""
import asyncio
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from config import settings
from db import init_db
from main import app
from store import JobStore, store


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


def _snapshots(n):
    return [{"timestamp": f"20{10 + i % 15:02d}0101000000", "url": f"http://live-counts.example.com/p{i}"}
            for i in range(n)]


async def _poll(client, url_id, until, tries=400):
    """GET the scan until `until(body)` holds. Bounded: a scan that never gets
    there fails the test instead of hanging it."""
    for _ in range(tries):
        body = (await client.get(f"/api/s/{url_id}")).json()
        if until(body):
            return body
        await asyncio.sleep(0.02)
    raise AssertionError(f"scan never reached the expected state, last answer: {body}")


@pytest.mark.anyio
async def test_a_running_scan_reports_its_partial_counts_through_the_api(fresh_app, monkeypatch):
    import routers.scan as scan_module

    release = asyncio.Event()
    emitted = []

    async def _scrape(selected, job_id, on_page=None, stats=None, deadline=None):
        """Thirty pages, then a download that does not end until told to: the
        scan stays running with one batch of 25 extracted."""
        out = []
        for i, snap in enumerate(selected):
            page = {**snap, "error": None, "html": (
                "<html><body><p>Write to "
                f"<a href='mailto:person{i}@live-counts.example.com'>person{i}@live-counts.example.com</a>"
                "</p></body></html>")}
            await on_page(page)
            emitted.append(page["url"])
            out.append(page)
        await release.wait()
        return out
    monkeypatch.setattr(scan_module, "scrape_snapshots", _scrape)

    async def _no_favicons(*a, **k):
        return 0
    monkeypatch.setattr(scan_module, "hash_favicons", _no_favicons)

    selected = _snapshots(30)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        r = await client.post("/api/scan", json={
            "domain": "live-counts.example.com", "selected_snapshots": selected})
        assert r.status_code == 200, r.text
        url_id = r.json()["url_id"]
        try:
            body = await _poll(client, url_id, lambda b: b.get("live_counts") and b.get("live_preview"))
            # Still running, nothing final yet, and the counts of the first
            # batch are there.
            assert body["status"] == "running"
            assert body["results"] is None
            assert body["live_counts"]["emails"] == 25
            assert all(isinstance(n, int) and n > 0 for n in body["live_counts"].values())
            # And its first values, through the same answer (scan._live_preview).
            preview = body["live_preview"]["emails"]
            assert preview["n"] == 25
            assert len(preview["top"]) == 3
            assert all(it["value"].endswith("@live-counts.example.com") for it in preview["top"])
        finally:
            release.set()
        done = await _poll(client, url_id, lambda b: b["status"] in ("completed", "failed"))
    assert done["status"] == "completed"
    assert len(done["results"]["emails"]) == 30
    assert len(emitted) == 30


@pytest.mark.asyncio
async def test_update_job_keeps_the_live_counts():
    fresh = JobStore()
    res = await fresh.create_job("counts.example.com", "9.9.9.9")
    await fresh.update_job(res["job_id"], live_counts={"emails": 3})
    job = await fresh.get_job(res["job_id"])
    assert job["live_counts"] == {"emails": 3}


@pytest.mark.asyncio
async def test_update_job_keeps_the_live_preview():
    fresh = JobStore()
    res = await fresh.create_job("counts.example.com", "9.9.9.9")
    await fresh.update_job(res["job_id"], live_preview={"emails": {"n": 1, "top": [{"value": "a@b.example"}]}})
    job = await fresh.get_job(res["job_id"])
    assert job["live_preview"]["emails"]["n"] == 1


@pytest.mark.asyncio
async def test_a_job_restored_after_a_restart_takes_live_counts_too():
    fresh = JobStore()
    assert await fresh._restore_one({
        "url_id": "u" * 24, "job_id": "restored-job", "domain": "counts.example.com",
        "client_ip": "9.9.9.9", "created_at": "2026-01-01T00:00:00Z",
        "config_json": None, "selected_snapshots_json": None,
    })
    await fresh.update_job("restored-job", live_counts={"phones": 1})
    assert (await fresh.get_job("restored-job"))["live_counts"] == {"phones": 1}
