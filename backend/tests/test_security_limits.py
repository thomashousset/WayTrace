"""Request-body size cap and preflight rate limit (unauthenticated DoS guards)."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from config import settings
from main import _BodySizeLimitMiddleware, app


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.mark.asyncio
async def test_body_size_middleware_rejects_oversized_via_content_length():
    sent = []

    async def send(msg):
        sent.append(msg)

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    inner_called = {"v": False}

    async def inner_app(scope, receive, send):
        inner_called["v"] = True

    mw = _BodySizeLimitMiddleware(inner_app, max_bytes=100)

    # Over the cap -> 413, inner app never invoked (body never buffered).
    over = {"type": "http", "method": "POST", "headers": [(b"content-length", b"101")]}
    await mw(over, receive, send)
    assert inner_called["v"] is False
    assert sent and sent[0]["type"] == "http.response.start" and sent[0]["status"] == 413

    # Under the cap -> passes through to the app.
    inner_called["v"] = False
    sent.clear()
    ok = {"type": "http", "method": "POST", "headers": [(b"content-length", b"50")]}
    await mw(ok, receive, send)
    assert inner_called["v"] is True


@pytest.mark.asyncio
async def test_body_size_cap_wired_into_the_app():
    # The real app must reject an oversized POST body before parsing it.
    cap = settings.max_request_body_bytes
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        r = await c.post("/api/scan/preflight", content=b"x" * (cap + 1),
                         headers={"Content-Type": "application/json"})
    assert r.status_code == 413


# --- a body that does not announce its size ---------------------------------
# Content-Length is a claim. With Transfer-Encoding: chunked there is no claim
# at all, and the cap above never fired: 6 MB sent in chunks were read in full
# and only then rejected by validation (422). The bytes are now counted as
# they arrive.


async def _chunks(total: int, size: int = 64 * 1024):
    sent = 0
    while sent < total:
        n = min(size, total - sent)
        sent += n
        yield b"x" * n


@pytest.mark.asyncio
async def test_body_size_middleware_counts_what_actually_arrives():
    sent = []
    seen = {"bytes": 0}
    chunks = [b"a" * 60, b"b" * 60, b"c" * 60]          # 180 bytes, cap is 100

    async def send(msg):
        sent.append(msg)

    async def receive():
        body = chunks.pop(0)
        return {"type": "http.request", "body": body, "more_body": bool(chunks)}

    async def inner_app(scope, receive, send):
        # What a framework does: read until the body ends.
        while True:
            message = await receive()
            seen["bytes"] += len(message["body"])
            if not message.get("more_body"):
                break
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    mw = _BodySizeLimitMiddleware(inner_app, max_bytes=100)
    await mw({"type": "http", "method": "POST", "headers": []}, receive, send)
    assert [m["status"] for m in sent if m["type"] == "http.response.start"] == [413]
    # Stopped at the chunk that crossed the line, the third was never pulled.
    assert seen["bytes"] == 60 and len(chunks) == 1


@pytest.mark.asyncio
async def test_body_size_middleware_lets_a_chunked_body_under_the_cap_through():
    sent = []
    chunks = [b"a" * 40, b"b" * 40]

    async def send(msg):
        sent.append(msg)

    async def receive():
        body = chunks.pop(0)
        return {"type": "http.request", "body": body, "more_body": bool(chunks)}

    async def inner_app(scope, receive, send):
        while (await receive()).get("more_body"):
            pass
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    await _BodySizeLimitMiddleware(inner_app, max_bytes=100)(
        {"type": "http", "method": "POST", "headers": []}, receive, send)
    assert sent[0]["status"] == 200


@pytest.mark.asyncio
@pytest.mark.parametrize("path", [
    "/api/scan",              # body parsed by FastAPI into a model
    "/api/scan/preflight",
    "/api/config/reset",      # body read by the handler itself (request.json())
])
async def test_chunked_body_over_the_cap_is_refused_by_the_app(path, monkeypatch):
    monkeypatch.setattr(settings, "config_panel_enabled", True)
    cap = settings.max_request_body_bytes
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        r = await c.post(path, content=_chunks(cap + 200_000),
                         headers={"Content-Type": "application/json"})
        # The request really carried no size, or this proves nothing.
        assert "content-length" not in r.request.headers
        assert r.request.headers["transfer-encoding"] == "chunked"
    assert r.status_code == 413, r.text
    assert r.json() == {"detail": "Request body too large."}


@pytest.mark.asyncio
async def test_chunked_body_under_the_cap_is_still_read():
    async def body():
        yield b'{"domain": '
        yield b'"not a domain"}'

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        r = await c.post("/api/scan/preflight", content=body(),
                         headers={"Content-Type": "application/json"})
    # Read, parsed and judged on its content: the refusal names the field.
    assert r.status_code == 422
    assert r.json()["detail"][0]["loc"] == ["body", "domain"]


# --- the per-IP cap cannot be talked around -----------------------------------
# The audit's reproduction: eight scans from one connection, each with a new
# X-Real-IP, all accepted under a cap of two.


@pytest_asyncio.fixture
async def scan_queue(tmp_path, monkeypatch):
    import db as dbmod
    import routers.scan as scan_mod
    from store import store

    await dbmod.init_db(str(tmp_path / "t.db"))
    await store._reset_for_tests()
    monkeypatch.setattr(settings, "max_active_per_ip", 2)
    monkeypatch.setattr(settings, "max_active_total", 50)
    monkeypatch.setattr(settings, "max_queue_total", 100)
    monkeypatch.setattr(settings, "trust_cloudflare", False)

    async def _no_scan(job_id):          # nothing leaves the process
        return None

    monkeypatch.setattr(scan_mod, "run_scan", _no_scan)
    yield
    await store._reset_for_tests()
    dbmod._db_path = None


async def _scan_statuses(n: int) -> list[int]:
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        return [(await c.post("/api/scan", json={"domain": f"site{i}.example.com"},
                              headers={"X-Real-IP": f"203.0.113.{i + 1}"})).status_code
                for i in range(n)]


@pytest.mark.asyncio
async def test_rotating_x_real_ip_does_not_dodge_the_per_ip_cap(scan_queue, monkeypatch):
    monkeypatch.setattr(settings, "trust_proxy_headers", False)
    assert await _scan_statuses(5) == [200, 200, 429, 429, 429]


@pytest.mark.asyncio
async def test_behind_a_declared_proxy_each_visitor_has_its_own_cap(scan_queue, monkeypatch):
    monkeypatch.setattr(settings, "trust_proxy_headers", True)
    assert await _scan_statuses(5) == [200] * 5


# --- preflight rate limit (hosted build only; ratelimit.py is server-only) ---


@pytest.mark.asyncio
async def test_preflight_is_rate_limited(monkeypatch):
    # ratelimit.py is stripped from the public/solo build (no accounts), and so
    # is the preflight rate-limit block — skip there.
    ratelimit = pytest.importorskip("services.ratelimit")
    import routers.scan as scan_mod
    from services import archive_health

    ratelimit.reset_all()
    monkeypatch.setattr(archive_health, "is_open", lambda: False)

    async def fake_cdx(*a, **k):
        return {"snapshots": []}

    monkeypatch.setattr(scan_mod, "fetch_cdx_snapshots", fake_cdx)

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        codes = []
        # preflight bucket = 20 / IP / min; the 21st from the same client is 429.
        for _ in range(22):
            r = await c.post("/api/scan/preflight", json={"domain": "example.com"},
                             headers={"X-Real-IP": "203.0.113.7"})
            codes.append(r.status_code)

    assert codes[0] == 200, codes[:3]
    assert 429 in codes
    assert codes[-1] == 429
    ratelimit.reset_all()
