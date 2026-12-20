"""Holding the link must not reveal who ran the scan, or from where.

/api/s/{url_id} answers anyone with the link, and the HTML export is a file
people hand over. Both were serialising the whole jobs row. The API stripped
user_id by name and kept client_ip beside it; the export stripped nothing at
all, so a downloaded report carried the scanner's IP address and account id
inside a script tag, invisibly, wherever the file went next.

An allowlist, so a column added later cannot leak by default.
"""
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from config import settings
from db import init_db, save_job, get_job_by_url_id
from main import app
from services.html_export import build_standalone_html

_SECRET = ("client_ip", "user_id", "notify_email", "job_id",
           "config_json", "selected_snapshots_json")


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest_asyncio.fixture(autouse=True)
async def fresh_db(tmp_path, monkeypatch):
    db_path = str(tmp_path / "wt.db")
    monkeypatch.setattr(settings, "database_url", db_path)
    await init_db(db_path)
    now = datetime.now(timezone.utc)
    await save_job(
        url_id="ownerdata1", domain="x.com", client_ip="203.0.113.77",
        created_at=now, expires_at=now + timedelta(days=7),
        status="completed", meta={"snapshots_analyzed": 3},
        results={"emails": [{"value": "a@b.c", "occurrences": 1}]},
    )
    yield
    import db as _db
    _db._db_path = None


@pytest_asyncio.fixture
async def client():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


@pytest.mark.anyio
async def test_the_api_payload_carries_no_owner_data(client):
    r = await client.get("/api/s/ownerdata1")
    assert r.status_code == 200
    body = r.json()
    leaked = [k for k in _SECRET if k in body]
    assert leaked == [], f"the share link reveals {leaked}"
    assert "203.0.113.77" not in r.text


@pytest.mark.anyio
async def test_the_api_still_returns_what_the_report_needs(client):
    body = (await client.get("/api/s/ownerdata1")).json()
    for k in ("url_id", "domain", "status", "created_at", "expires_at",
              "completed_at", "meta", "results"):
        assert k in body, f"the report reads {k}"
    assert body["results"]["emails"][0]["value"] == "a@b.c"


@pytest.mark.anyio
async def test_the_downloaded_file_carries_no_owner_data(client):
    r = await client.get("/api/s/ownerdata1/export.html")
    assert r.status_code == 200
    assert "203.0.113.77" not in r.text
    m = re.search(r"window\.__WAYTRACE_PRELOAD__ = (\{.*?\});</script>", r.text, re.S)
    assert m, "no preload in the export"
    payload = json.loads(m.group(1).replace("<\\/", "</"))
    leaked = [k for k in _SECRET if k in payload]
    assert leaked == [], f"the handed-over file carries {leaked}"
    assert payload["domain"] == "x.com"
    assert payload["results"]["emails"][0]["value"] == "a@b.c"


@pytest.mark.anyio
async def test_the_json_export_carries_no_owner_data(client):
    r = await client.get("/api/s/ownerdata1/export.json")
    assert "203.0.113.77" not in r.text
    assert not any(k in r.json() for k in _SECRET)


@pytest.mark.anyio
async def test_an_unreadable_expiry_is_treated_as_expired(client):
    """The check parsed one timestamp format and answered "not expired" to
    anything else. Retention is a promise; a date it cannot read must not
    quietly extend it."""
    from routers.public import _is_expired
    assert _is_expired("2020-01-01T00:00:00Z") is True
    assert _is_expired("2020-01-01T00:00:00+00:00") is True     # offset form
    assert _is_expired("2020-01-01T00:00:00.123456+00:00") is True
    assert _is_expired("not a date at all") is True             # fail closed
    assert _is_expired(None) is False                           # never set
    assert _is_expired("2099-01-01T00:00:00Z") is False


# --- Why a scan failed: the code is for the reader, the exception is not -------
# A failed scan keeps "ExceptionName: message" in its meta so the operator can
# tell months later what happened. That text can name a file path or an
# internal host, and every view of the scan was handing it to the link holder.

_DETAIL = "OperationalError: unable to open database file /data/private/waytrace.db"


async def _save_failed(url_id="failed1"):
    now = datetime.now(timezone.utc)
    await save_job(
        url_id=url_id, domain="x.com", client_ip="203.0.113.77",
        created_at=now, expires_at=now + timedelta(days=7), status="failed",
        meta={"domain": "x.com", "error": "unexpected", "error_detail": _DETAIL,
              "failed_at": "2026-01-01T00:00:00Z", "scan_duration_seconds": 1.0},
        results={},
    )


@pytest.mark.anyio
@pytest.mark.parametrize("suffix", ["", "/export.json", "/export.html"])
async def test_the_exception_text_stays_with_the_operator(client, suffix):
    await _save_failed()
    r = await client.get("/api/s/failed1" + suffix)
    assert r.status_code == 200
    assert "error_detail" not in r.text
    assert "/data/private" not in r.text
    # The reader still learns that it failed, and which kind of failure.
    assert "unexpected" in r.text


@pytest.mark.anyio
async def test_the_exception_text_is_still_recorded(client):
    await _save_failed()
    row = await get_job_by_url_id("failed1")
    assert row["meta"]["error_detail"] == _DETAIL


@pytest.mark.anyio
async def test_a_live_failed_scan_hides_it_too(client):
    from store import store
    await store._reset_for_tests()
    try:
        res = await store.create_job("live.example.com", client_ip="9.9.9.9")
        store._jobs[res["job_id"]].update(
            status="failed", meta={"error": "unexpected", "error_detail": _DETAIL})
        r = await client.get(f"/api/s/{res['url_id']}")
        assert r.status_code == 200
        assert r.json()["meta"] == {"error": "unexpected"}
    finally:
        await store._reset_for_tests()


@pytest.mark.anyio
async def test_the_job_status_route_hides_it_as_well(client):
    # /api/jobs/{id} still returned the meta of a failed scan as stored, after
    # the views above had stopped. The interface reads meta.error and nothing
    # else, here or there.
    from store import store
    await store._reset_for_tests()
    try:
        res = await store.create_job("status.example.com", client_ip="9.9.9.9")
        job = store._jobs[res["job_id"]]
        job.update(status="failed", meta={
            "domain": "status.example.com", "error": "unexpected", "error_detail": _DETAIL,
            "failed_at": "2026-01-01T00:00:00Z", "scan_duration_seconds": 1.0})
        r = await client.get(f"/api/jobs/{res['job_id']}")
        assert r.status_code == 200
        assert "error_detail" not in r.text and "/data/private" not in r.text
        assert r.json()["status"] == "failed"
        assert r.json()["meta"] == {
            "domain": "status.example.com", "error": "unexpected",
            "failed_at": "2026-01-01T00:00:00Z", "scan_duration_seconds": 1.0}
        # Hidden from the answer, not removed from the record.
        assert job["meta"]["error_detail"] == _DETAIL
    finally:
        await store._reset_for_tests()


@pytest.mark.anyio
async def test_the_job_status_route_returns_the_rest_of_the_meta(client):
    from store import store
    await store._reset_for_tests()
    try:
        res = await store.create_job("done.example.com", client_ip="9.9.9.9")
        meta = {"domain": "done.example.com", "pages_scraped": 12, "truncation_reason": None}
        store._jobs[res["job_id"]].update(status="completed", progress=100, meta=meta,
                                          results={"emails": []})
        body = (await client.get(f"/api/jobs/{res['job_id']}")).json()
        assert body["meta"] == meta
        assert body["results"] == {"emails": []}
        # A scan that has not produced a meta yet has none to filter.
        other = await store.create_job("queued.example.com", client_ip="9.9.9.9")
        assert (await client.get(f"/api/jobs/{other['job_id']}")).json()["meta"] is None
    finally:
        await store._reset_for_tests()

