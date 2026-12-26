import asyncio
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from config import settings
from main import app
from store import store


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest_asyncio.fixture(autouse=True)
async def reset_store():
    """Wipe the in-memory store between tests so per-IP cap doesn't bleed across them."""
    await store._reset_for_tests()
    yield
    # Cancel stray fire-and-forget run_scan tasks BEFORE the loop closes.
    # Since the restart-proof queue, run_scan writes to SQLite right away;
    # an orphaned task mid-write strands a non-daemon aiosqlite thread when
    # the loop closes, and that hangs interpreter shutdown after the run.
    import asyncio as _asyncio
    stray = [
        t for t in _asyncio.all_tasks()
        if t is not _asyncio.current_task()
        and getattr(t.get_coro(), "__qualname__", "").startswith("run_scan")
    ]
    for t in stray:
        t.cancel()
    if stray:
        await _asyncio.gather(*stray, return_exceptions=True)
    await store._reset_for_tests()


@pytest.fixture(autouse=True)
def relax_caps(monkeypatch):
    """Most API tests aren't about queue limits; let them all succeed."""
    monkeypatch.setattr(settings, "max_active_per_ip", 50)
    monkeypatch.setattr(settings, "max_queue_total", 100)
    monkeypatch.setattr(settings, "max_active_total", 50)
    # These tests pre-date account-required mode; scan anonymously.
    # require_account_to_scan only exists in the full (server) build; the solo
    # build has no account gate, so guard the override.
    if hasattr(settings, "require_account_to_scan"):
        monkeypatch.setattr(settings, "require_account_to_scan", False)


@pytest.fixture(autouse=True)
def dispatched_scans(monkeypatch):
    """Stand in for the scan pipeline.

    POST /api/scan hands an accepted job to run_scan in a background task. Left
    in place, that task set off towards web.archive.org while the test was
    still running: the suite sent real requests about a.com, dup.com and the
    like, and whether a slot was still held depended on how fast the attempt
    failed. These tests are about the route (what it accepts, refuses, queues
    and dispatches), so the stand-in records the job it is handed and leaves it
    in its slot, as a scan that has not finished yet."""
    dispatched: list[str] = []

    async def _recorded_run_scan(job_id, config=None, selected_snapshots=None):
        dispatched.append(job_id)

    monkeypatch.setattr("routers.scan.run_scan", _recorded_run_scan)
    return dispatched


@pytest_asyncio.fixture
async def client():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


@pytest.mark.anyio
async def test_health(client):
    resp = await client.get("/api/health")
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "ok"
    assert "active_jobs" in data
    assert "uptime_seconds" in data


@pytest.mark.anyio
async def test_health_reports_build_identity(client, monkeypatch):
    """/api/health names the image it is running, so "what is deployed" is a
    question with an answer. Empty from source, the exact commit from a built
    image; either way the fields are always present."""
    from config import settings

    resp = await client.get("/api/health")
    data = resp.json()
    assert "commit" in data and "built_at" in data
    assert data["commit"] == ""   # tests run from source, not from an image

    monkeypatch.setattr(settings, "waytrace_commit", "deadbee")
    monkeypatch.setattr(settings, "waytrace_built_at", "2026-09-06T00:00:00Z")
    data = (await client.get("/api/health")).json()
    assert data["commit"] == "deadbee"
    assert data["built_at"] == "2026-09-06T00:00:00Z"


@pytest.mark.anyio
async def test_stats(client):
    resp = await client.get("/api/stats")
    assert resp.status_code == 200
    data = resp.json()
    assert "total_scans_run" in data
    assert "active_jobs" in data


@pytest.mark.anyio
async def test_scan_returns_url_id_and_position(client, dispatched_scans):
    resp = await client.post("/api/scan", json={"domain": "example.com"})
    assert resp.status_code == 200
    data = resp.json()
    assert "job_id" in data
    assert "url_id" in data
    assert data["url"] == f"/s/{data['url_id']}"
    assert data["status"] == "queued"
    assert data["position"] == 0  # first job goes to active
    # ... and an active job is handed to the pipeline at once, exactly once.
    await asyncio.sleep(0)
    assert dispatched_scans == [data["job_id"]]


@pytest.mark.anyio
async def test_scan_invalid_domain(client):
    resp = await client.post("/api/scan", json={"domain": "not_a_domain"})
    assert resp.status_code == 422


@pytest.mark.anyio
async def test_scan_accepts_pasted_url(client):
    # People paste full URLs from the address bar; the host must be extracted
    # instead of rejecting the submission.
    resp = await client.post(
        "/api/scan", json={"domain": "https://www.pasted-url-test.com/some/page?q=1"})
    assert resp.status_code == 200
    assert resp.json()["status"] == "queued"


def test_normalize_domain_url_forms():
    from models import _normalize_domain
    assert _normalize_domain("https://example.com") == "example.com"
    assert _normalize_domain("http://www.example.com/") == "example.com"
    assert _normalize_domain("https://sub.example.com/path/page.html#frag") == "sub.example.com"
    assert _normalize_domain("example.com:8080") == "example.com"
    assert _normalize_domain("user:pass@example.com") == "example.com"
    assert _normalize_domain("EXAMPLE.com.") == "example.com"


def test_normalize_domain_still_rejects_garbage():
    from models import _normalize_domain
    for bad in ["not_a_domain", "https://192.168.1.1/admin", "http://",
                "just words", "example", ""]:
        with pytest.raises(ValueError):
            _normalize_domain(bad)


@pytest.mark.anyio
async def test_scan_rejects_foreign_snapshot_url(client):
    # A selected snapshot on a different host must be rejected (no fetching an
    # unrelated domain through Wayback).
    resp = await client.post("/api/scan", json={
        "domain": "example.com",
        "selected_snapshots": [{"timestamp": "20200101000000", "url": "http://evil.com/x"}],
    })
    assert resp.status_code == 422


@pytest.mark.anyio
async def test_scan_rejects_a_snapshot_url_that_climbs_out_of_its_site(client, dispatched_scans):
    # "http://example.com/../../../save/x" is on the scanned domain, and was
    # requested as https://web.archive.org/save/x. Refused before it is queued.
    resp = await client.post("/api/scan", json={
        "domain": "example.com",
        "selected_snapshots": [
            {"timestamp": "20200101000000", "url": "http://example.com/a"},
            {"timestamp": "20200101000000", "url": "http://example.com/../../../save/x"},
        ],
    })
    assert resp.status_code == 422
    assert dispatched_scans == []


@pytest.mark.anyio
async def test_scan_rejects_a_timestamp_followed_by_a_newline(client, dispatched_scans):
    resp = await client.post("/api/scan", json={
        "domain": "example.com",
        "selected_snapshots": [{"timestamp": "20200101000000\n", "url": "http://example.com/a"}],
    })
    assert resp.status_code == 422
    assert dispatched_scans == []


@pytest.mark.anyio
async def test_scan_accepts_own_domain_and_subdomain_snapshots(client):
    resp = await client.post("/api/scan", json={
        "domain": "example.com",
        "selected_snapshots": [
            {"timestamp": "20200101000000", "url": "http://example.com/a"},
            {"timestamp": "20200101000000", "url": "http://blog.example.com/b"},
        ],
    })
    assert resp.status_code == 200


@pytest.mark.anyio
async def test_scan_refused_with_503_when_breaker_open(client, monkeypatch):
    # When archive.org has the server IP blocked/throttled (breaker open), a new
    # scan is refused fast - queued nothing, sent no request - with a clear 503
    # so we never add load while being rate-limited.
    monkeypatch.setattr("routers.scan.archive_health.is_open", lambda: True)
    monkeypatch.setattr(
        "routers.scan.archive_health.status",
        lambda: {"state": "paused", "message": "archive.org is blocking us",
                 "cooldown_remaining": 1800},
    )
    monkeypatch.setattr("routers.scan.archive_health.seconds_remaining", lambda: 1800)
    r = await client.post("/api/scan", json={"domain": "example.com"})
    assert r.status_code == 503
    assert r.json()["detail"]["error"] == "archive_paused"


def test_normalize_domain_accepts_internationalised_names():
    # The archive indexes these hosts under their punycode form. A visitor who
    # typed one was refused before, and the interface blamed archive.org.
    from models import _normalize_domain
    assert _normalize_domain("café.fr") == "xn--caf-dma.fr"
    assert _normalize_domain("https://www.пример.рф/page") == "xn--e1afmkfd.xn--p1ai"
    assert _normalize_domain("xn--e1afmkfd.xn--p1ai") == "xn--e1afmkfd.xn--p1ai"
    assert _normalize_domain("Bücher.DE") == "xn--bcher-kva.de"


def test_normalize_domain_rejects_what_is_still_not_a_host():
    from models import _normalize_domain
    for bad in ["under_score.com", "a.xn--", "exa mple.com", "-lead.com",
                "café", "\u2603\u2603.\u2603", "x" * 64 + ".com"]:
        with pytest.raises(ValueError):
            _normalize_domain(bad)


def test_frontend_domain_rule_matches_the_server():
    # app.js checks the domain before the sign-in wall with its own copy of
    # DOMAIN_RE; if the two drift, a name passes one and fails the other.
    import pathlib
    import re
    from models import DOMAIN_RE
    js = (pathlib.Path(__file__).resolve().parents[2] / "frontend" / "app.js").read_text()
    m = re.search(r"const _DOMAIN_OK = /(.+)/;", js)
    assert m, "_DOMAIN_OK not found in app.js"
    front = re.compile(m.group(1))
    for host in ["example.com", "a.b.example.co.uk", "xn--caf-dma.fr",
                 "xn--e1afmkfd.xn--p1ai", "a-b.io", "under_score.com", "-a.com",
                 "a-.com", "example", "example.c", "1.2.3.4", "a.xn--",
                 "x" * 63 + ".com", "x" * 64 + ".com", "ex..com"]:
        assert bool(front.match(host)) == bool(DOMAIN_RE.match(host)), host


@pytest.mark.anyio
async def test_refused_request_is_logged_without_its_value(client):
    from loguru import logger
    lines = []
    sink = logger.add(lambda m: lines.append(str(m)), level="INFO")
    try:
        resp = await client.post("/api/scan/preflight", json={"domain": "secret_value.com"})
    finally:
        logger.remove(sink)
    assert resp.status_code == 422
    logged = [l for l in lines if "422 on POST /api/scan/preflight" in l]
    assert logged and "domain" in logged[0]
    assert not any("secret_value" in l for l in lines)


@pytest.mark.anyio
async def test_a_refused_request_does_not_choose_the_length_of_its_log_line(client):
    """The name of a field nobody asked for was written whole: 2 MB a line."""
    from loguru import logger
    lines = []
    sink = logger.add(lambda m: lines.append(str(m)), level="INFO")
    try:
        resp = await client.post("/api/scan/preflight", json={"domain": "acme.fr", "k" * 1_000_000: 1})
        await client.post("/api/" + "x" * 50_000, headers={"Origin": "https://elsewhere.example"})
    finally:
        logger.remove(sink)
    assert resp.status_code == 422
    assert len([l for l in lines if "422 on" in l or "cross-origin" in l]) == 2
    assert max(map(len, lines)) < 2000


@pytest.mark.anyio
async def test_a_refused_domain_does_not_stay_in_memory(client):
    """The refusal and what it refused held each other: 2 MB a request, and
    several hundred MB before the garbage collector got there."""
    import gc
    from fastapi.exceptions import RequestValidationError
    gc.collect()
    gc.disable()
    try:
        resp = await client.post("/api/scan/preflight", json={"domain": "a" * 1000})
        held = [o for o in gc.get_objects() if isinstance(o, RequestValidationError)]
    finally:
        gc.enable()
    assert resp.status_code == 422 and "Domain too long" in resp.json()["detail"][0]["msg"]
    assert not held


@pytest.mark.anyio
async def test_scan_rejects_ip(client):
    resp = await client.post("/api/scan", json={"domain": "192.168.1.1"})
    assert resp.status_code == 422


@pytest.mark.anyio
async def test_job_not_found(client):
    resp = await client.get("/api/jobs/nonexistent-uuid")
    assert resp.status_code == 404


@pytest.mark.anyio
async def test_preflight_empty_archive_returns_200(client, monkeypatch):
    """A domain with no Wayback archive must yield a clean empty preflight,
    not a 500. Regression: _compute_cap(0, 0) returns 0 and ScanConfig
    rejected cap=0, so the advanced 'pick subdomains' flow surfaced an
    'Internal Server Error' instead of 'no archive for this domain'."""
    async def _empty_cdx(*args, **kwargs):
        return {"snapshots": [], "total_found": 0}

    monkeypatch.setattr("routers.scan.fetch_cdx_snapshots", _empty_cdx)
    monkeypatch.setattr("routers.scan.archive_health.is_open", lambda: False)

    resp = await client.post(
        "/api/scan/preflight", json={"domain": "no-archive-example.com"}
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["total_snapshots"] == 0
    assert data["html_snapshots"] == 0
    assert data["unique_paths"] == 0
    assert data["subdomain_groups"] == []
    assert data["path_groups"] == []


def test_hosted_ceiling_clamps_and_defaults_cap(monkeypatch):
    """On the hosted service the per-scan cap is bounded by the ceiling. A
    scan with no cap keeps its depth's own cap, which the selection bounds by
    the ceiling (see test_every_depth_is_bounded_by_the_ceiling)."""
    from routers.scan import _apply_hosted_ceiling
    from models import ScanConfig
    monkeypatch.setattr(settings, "hosted_snapshot_ceiling", 100)
    cfg, _ = _apply_hosted_ceiling(ScanConfig(cap=999999), None)
    assert cfg.cap == 100                      # clamped down
    cfg2, _ = _apply_hosted_ceiling(None, None)
    assert cfg2 is None                        # left to the depth
    cfg3, _ = _apply_hosted_ceiling(ScanConfig(cap=40), None)
    assert cfg3.cap == 40                      # already under ceiling, untouched


def _many_snapshots(n):
    return [{"timestamp": f"{2005 + i % 18}0101000000", "url": f"https://e.com/p{i}",
             "mimetype": "text/html", "statuscode": "200", "digest": f"D{i}"}
            for i in range(n)]


def test_every_depth_is_bounded_by_the_ceiling(monkeypatch):
    """A quick scan read up to the ceiling (3000 by default) instead of its own
    500, because the ceiling stood in for the missing cap. Each depth now keeps
    its cap, and the ceiling only ever lowers it."""
    from routers.scan import _apply_hosted_ceiling
    from services.filters import filter_snapshots
    from models import ScanConfig
    snaps = _many_snapshots(4000)
    monkeypatch.setattr(settings, "hosted_snapshot_ceiling", 3000)
    quick, _ = _apply_hosted_ceiling(ScanConfig(depth="quick"), None)
    assert len(filter_snapshots(snaps, quick)["selected"]) <= 500
    full, _ = _apply_hosted_ceiling(ScanConfig(depth="max"), None)
    assert len(filter_snapshots(snaps, full)["selected"]) <= 3000
    monkeypatch.setattr(settings, "hosted_snapshot_ceiling", 100)
    quick, _ = _apply_hosted_ceiling(ScanConfig(depth="quick"), None)
    assert len(filter_snapshots(snaps, quick)["selected"]) <= 100
    assert len(filter_snapshots(snaps, quick, apply_ceiling=False)["selected"]) > 100


def test_hosted_ceiling_trims_selected_snapshots_representatively(monkeypatch):
    from routers.scan import _apply_hosted_ceiling
    monkeypatch.setattr(settings, "hosted_snapshot_ceiling", 50)
    sel = [{"timestamp": "20130601120000", "url": f"https://e.com/o{i}"} for i in range(10)]
    sel += [{"timestamp": "20240601120000", "url": f"https://e.com/n{i}"} for i in range(400)]
    _, out = _apply_hosted_ceiling(None, sel)
    assert len(out) <= 50
    assert any(s["timestamp"].startswith("2013") for s in out)  # rare year kept


def test_hosted_ceiling_disabled_is_unlimited(monkeypatch):
    """ceiling=0 is the self-hosted/local mode: no cap forced, full scan."""
    from routers.scan import _apply_hosted_ceiling
    monkeypatch.setattr(settings, "hosted_snapshot_ceiling", 0)
    cfg, _ = _apply_hosted_ceiling(None, None)
    assert cfg is None


@pytest.mark.anyio
async def test_second_scan_same_domain_attaches_to_live_one(client, dispatched_scans):
    """Launch hardening: a domain already in flight is not scanned twice; the
    second submission attaches to the live scan (force=True bypasses)."""
    r1 = await client.post("/api/scan", json={"domain": "dup.com"})
    r2 = await client.post("/api/scan", json={"domain": "dup.com"})
    assert r2.json()["url_id"] == r1.json()["url_id"]
    assert r2.json()["reused"] is True
    assert r2.json()["live"] is True
    r3 = await client.post("/api/scan", json={"domain": "dup.com", "force": True})
    assert r3.json()["url_id"] != r1.json()["url_id"]
    # Attaching starts nothing: only the first and the forced submission
    # reached the pipeline.
    await asyncio.sleep(0)
    assert dispatched_scans == [r1.json()["job_id"], r3.json()["job_id"]]


@pytest.mark.anyio
async def test_scan_invalid_categories(client):
    resp = await client.post("/api/scan", json={
        "domain": "example.com",
        "config": {"categories": ["emails", "not_a_category"]},
    })
    assert resp.status_code == 422


@pytest.mark.anyio
async def test_scan_valid_categories(client):
    resp = await client.post("/api/scan", json={
        "domain": "cat-test.com",
        "config": {"categories": ["emails", "phones"]},
    })
    assert resp.status_code == 200
    assert "url_id" in resp.json()


@pytest.mark.anyio
async def test_scan_with_selected_snapshots(client):
    resp = await client.post("/api/scan", json={
        "domain": "snap-test.com",
        "selected_snapshots": [
            {"timestamp": "20220601120000", "url": "https://snap-test.com/"},
        ],
    })
    assert resp.status_code == 200
    assert "url_id" in resp.json()


@pytest.mark.anyio
async def test_scan_smart_dedup_flag(client):
    resp = await client.post("/api/scan", json={
        "domain": "dedup-flag-test.com",
        "config": {"smart_dedup": False},
    })
    assert resp.status_code == 200


@pytest.mark.anyio
async def test_scan_smart_dedup_default(client):
    resp = await client.post("/api/scan", json={
        "domain": "dedup-default-test.com",
        "config": {},
    })
    assert resp.status_code == 200


@pytest.mark.anyio
async def test_per_ip_limit_triggers_429(client, monkeypatch):
    monkeypatch.setattr(settings, "max_active_per_ip", 2)
    await client.post("/api/scan", json={"domain": "a.com"})
    await client.post("/api/scan", json={"domain": "b.com"})
    r = await client.post("/api/scan", json={"domain": "c.com"})
    assert r.status_code == 429
    assert r.json()["detail"]["error"] == "per_ip_limit"


@pytest.mark.anyio
async def test_queue_full_triggers_503(client, monkeypatch, dispatched_scans):
    monkeypatch.setattr(settings, "max_active_per_ip", 100)
    monkeypatch.setattr(settings, "max_queue_total", 2)
    monkeypatch.setattr(settings, "max_active_total", 1)
    first = await client.post("/api/scan", json={"domain": "a.com"})
    second = await client.post("/api/scan", json={"domain": "b.com"})
    r = await client.post("/api/scan", json={"domain": "c.com"})
    assert r.status_code == 503
    assert r.json()["detail"]["error"] == "service_full"
    assert "retry-after" in {k.lower() for k in r.headers}
    # The one active slot went to the first job; the second waits for the
    # queue worker and must not have been started by the route.
    assert second.json()["position"] == 1
    await asyncio.sleep(0)
    assert dispatched_scans == [first.json()["job_id"]]



@pytest.mark.anyio
async def test_persist_and_finish_pins_example_scan(tmp_path, monkeypatch):
    """A completed scan of the example domain persists with a far-future
    expiry so the homepage demo report never falls out of retention."""
    from datetime import datetime, timedelta, timezone
    from db import init_db, get_job_by_url_id
    from routers.scan import _persist_and_finish

    db_path = str(tmp_path / "wt.db")
    monkeypatch.setattr(settings, "database_url", db_path)
    monkeypatch.setattr(settings, "example_scan_domain", "demo-pin.example")
    await init_db(db_path)

    await store._reset_for_tests()
    res = await store.create_job("demo-pin.example", client_ip="1.2.3.4")
    await store.update_job(res["job_id"], status="completed", progress=100)
    await _persist_and_finish(res["job_id"], start=0.0)

    persisted = await get_job_by_url_id(res["url_id"])
    assert persisted is not None
    expires = datetime.strptime(
        persisted["expires_at"], "%Y-%m-%dT%H:%M:%SZ"
    ).replace(tzinfo=timezone.utc)
    assert expires > datetime.now(timezone.utc) + timedelta(days=3650)


@pytest.mark.anyio
async def test_persist_and_finish_does_not_pin_failed_example_scan(tmp_path, monkeypatch):
    """A FAILED scan of the example domain keeps the normal retention window:
    only a completed report is worth pinning forever."""
    from datetime import datetime, timedelta, timezone
    from db import init_db, get_job_by_url_id
    from routers.scan import _persist_and_finish

    db_path = str(tmp_path / "wt.db")
    monkeypatch.setattr(settings, "database_url", db_path)
    monkeypatch.setattr(settings, "example_scan_domain", "demo-pin.example")
    await init_db(db_path)

    await store._reset_for_tests()
    res = await store.create_job("demo-pin.example", client_ip="1.2.3.4")
    await store.update_job(res["job_id"], status="failed", step="Boom")
    await _persist_and_finish(res["job_id"], start=0.0)

    persisted = await get_job_by_url_id(res["url_id"])
    assert persisted is not None
    expires = datetime.strptime(
        persisted["expires_at"], "%Y-%m-%dT%H:%M:%SZ"
    ).replace(tzinfo=timezone.utc)
    assert expires < datetime.now(timezone.utc) + timedelta(
        days=settings.scan_retention_days + 1
    )


@pytest.mark.anyio
async def test_persist_and_finish_does_not_pin_other_domains(tmp_path, monkeypatch):
    """Completed scans of any other domain keep the normal retention window."""
    from datetime import datetime, timedelta, timezone
    from db import init_db, get_job_by_url_id
    from routers.scan import _persist_and_finish

    db_path = str(tmp_path / "wt.db")
    monkeypatch.setattr(settings, "database_url", db_path)
    monkeypatch.setattr(settings, "example_scan_domain", "demo-pin.example")
    await init_db(db_path)

    await store._reset_for_tests()
    res = await store.create_job("ordinary.example", client_ip="1.2.3.4")
    await store.update_job(res["job_id"], status="completed", progress=100)
    await _persist_and_finish(res["job_id"], start=0.0)

    persisted = await get_job_by_url_id(res["url_id"])
    assert persisted is not None
    expires = datetime.strptime(
        persisted["expires_at"], "%Y-%m-%dT%H:%M:%SZ"
    ).replace(tzinfo=timezone.utc)
    assert expires < datetime.now(timezone.utc) + timedelta(
        days=settings.scan_retention_days + 1
    )


def test_preflight_response_structure():
    """PreflightResponse has expected fields."""
    from models import DateRange, PreflightResponse, ScanConfig

    resp = PreflightResponse(
        domain="example.com",
        total_snapshots=100,
        html_snapshots=80,
        unique_paths=10,
        unique_content=70,
        date_range=DateRange(first="2020-01", last="2024-12"),
        suggested_config=ScanConfig(cap=200),
    )
    assert resp.domain == "example.com"
    assert resp.total_snapshots == 100
    assert resp.html_snapshots == 80
    assert resp.path_groups == []
