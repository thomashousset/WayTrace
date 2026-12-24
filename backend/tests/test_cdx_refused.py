"""A 403 on the capture index is archive.org's answer about the domain, not an outage.

In production archive.org answered 403 to the index request for x.com (55
times), reddit.com (34) and twitter.com (4), and for no other domain: the
Wayback Machine does not serve them. Each 403 was handled like a 503: retried
three times, then the urlkey fallback asked again, every one of them counted
by the circuit breaker (five in two minutes pauses every scan on the service
for three minutes), recorded as an `http_5xx` incident, and the person was
told it was temporary and to try again later.

A refusal now ends the request at once, under its own code, and neither the
preflight nor the scan asks again: one request where there were up to five.
What protects this server is left exactly as it was: each 403 is still fed to
the breaker and the incident log, so if archive.org ever answered 403 to block
us, five of them would still pause every scan.
"""
from __future__ import annotations

import asyncio
import os
import sys
from unittest.mock import AsyncMock, MagicMock

import aiohttp
import pytest
import pytest_asyncio
from aiohttp.client_reqrep import RequestInfo
from httpx import ASGITransport, AsyncClient
from yarl import URL

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from services import archive_events, archive_health, cdx, identity  # noqa: E402

_URL = URL("https://web.archive.org/cdx/search/cdx")
_REQUEST_INFO = RequestInfo(url=_URL, method="GET", headers={}, real_url=_URL)


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture(autouse=True)
def _clean(monkeypatch, tmp_path):
    identity.reset_state_for_tests()
    monkeypatch.setattr(identity, "_instance_id", "abc123")
    monkeypatch.setattr(cdx, "_CACHE_DIR", tmp_path)
    real_sleep = asyncio.sleep

    async def _instant(_s):
        await real_sleep(0)

    monkeypatch.setattr(asyncio, "sleep", _instant)
    with archive_health._lock:
        archive_health._fails.clear(); archive_health._hard_fails.clear()
        archive_health._open_until = 0.0; archive_health._tripped_hard = False
    yield
    with archive_health._lock:
        archive_health._fails.clear(); archive_health._open_until = 0.0
    identity.reset_state_for_tests()


@pytest.fixture
def events(monkeypatch):
    seen: list[str] = []

    async def _record(kind, **kw):
        seen.append(kind)

    monkeypatch.setattr(archive_events, "record", _record)
    monkeypatch.setattr(cdx.archive_events, "record", _record)
    return seen


def _response(status):
    resp = AsyncMock()
    resp.status = status
    resp.headers = {}

    def _raise():
        raise aiohttp.ClientResponseError(
            request_info=_REQUEST_INFO, history=(), status=status, message="FORBIDDEN")
    resp.raise_for_status = MagicMock(side_effect=_raise)
    resp.__aenter__ = AsyncMock(return_value=resp)
    resp.__aexit__ = AsyncMock(return_value=False)
    return resp


def _install(monkeypatch, status):
    session = AsyncMock()
    session.get = MagicMock(side_effect=lambda *a, **k: _response(status))

    class FakeCS:
        def __init__(self, *_a, **_kw):
            pass

        async def __aenter__(self):
            return session

        async def __aexit__(self, *_a):
            return False

    monkeypatch.setattr(cdx.aiohttp, "ClientSession", FakeCS)
    return session


@pytest.mark.asyncio
async def test_a_403_is_asked_once_and_named(monkeypatch, events):
    session = _install(monkeypatch, 403)
    with pytest.raises(cdx.CdxRefused) as exc:
        await cdx.fetch_cdx_snapshots("x.com", use_cache=False, retries=2)
    assert session.get.call_count == 1
    assert "403" in str(exc.value)
    # Still a RuntimeError: every caller that only knows that keeps working.
    assert isinstance(exc.value, RuntimeError)


@pytest.mark.asyncio
async def test_one_attempt_no_longer_pauses_the_service_on_its_own(monkeypatch, events):
    # Before: three attempts plus the two of the fallback, five failures in a
    # few seconds, and the breaker opened for everyone (2026-11-08 08:21).
    _install(monkeypatch, 403)
    with pytest.raises(cdx.CdxRefused):
        await cdx.fetch_cdx_snapshots("x.com", use_cache=False, retries=2)
    assert len(archive_health._fails) == 1
    assert not archive_health.is_open()
    # Recorded as before.
    assert len(events) == 1


@pytest.mark.asyncio
async def test_refusals_still_feed_the_breaker(monkeypatch, events):
    # The protection is unchanged: refusals keep counting, and enough of them
    # in the window still pause every scan.
    session = _install(monkeypatch, 403)
    for n in range(archive_health._FAIL_THRESHOLD):
        with pytest.raises(RuntimeError):
            # One domain each: a refusal is remembered, and the same domain
            # asked again sends nothing (test_a_refused_domain_is_not_asked_again).
            await cdx.fetch_cdx_snapshots(f"refused-{n}.example", use_cache=False, retries=2)
    assert session.get.call_count == archive_health._FAIL_THRESHOLD
    assert archive_health.is_open()


@pytest.mark.asyncio
async def test_a_refused_domain_is_not_asked_again(monkeypatch, events):
    session = _install(monkeypatch, 403)
    for _ in range(4):
        with pytest.raises(cdx.CdxRefused) as exc:
            await cdx.fetch_cdx_snapshots("x.com", use_cache=False, retries=2)
        assert "403" in str(exc.value)
    assert session.get.call_count == 1
    assert events == ["http_refused"]


@pytest.mark.asyncio
async def test_a_503_is_still_retried_and_counted(monkeypatch, events):
    session = _install(monkeypatch, 503)
    with pytest.raises(RuntimeError) as exc:
        await cdx.fetch_cdx_snapshots("ex.com", use_cache=False, retries=2)
    assert not isinstance(exc.value, cdx.CdxRefused)
    assert session.get.call_count == 3
    assert events == ["http_503"] * 3


def test_the_refusal_has_its_own_failure_code():
    from routers.scan import classify_failure
    code, message = classify_failure(cdx.CdxRefused("archive.org refuses the capture index for x.com (HTTP 403)"))
    assert code == "cdx_refused"
    assert "temporary" not in message.lower()


@pytest.mark.asyncio
async def test_the_scan_does_not_fall_back_after_a_refusal(monkeypatch):
    from routers import scan as scan_mod
    calls = []

    async def _refuse(domain, **kw):
        calls.append(kw.get("collapse"))
        raise cdx.CdxRefused("archive.org refuses the capture index for x.com (HTTP 403)")

    monkeypatch.setattr(scan_mod, "fetch_cdx_snapshots", _refuse)
    with pytest.raises(cdx.CdxRefused):
        await scan_mod._fetch_index("x.com")
    assert calls == ["timestamp:6"]


@pytest.mark.asyncio
async def test_the_fallback_still_runs_after_a_timeout(monkeypatch):
    from routers import scan as scan_mod
    calls = []

    async def _slow_then_ok(domain, **kw):
        calls.append(kw.get("collapse"))
        if kw.get("collapse") == "timestamp:6":
            raise RuntimeError("CDX API unreachable after 3 attempts: TimeoutError")
        return {"snapshots": [], "total_found": 0}

    monkeypatch.setattr(scan_mod, "fetch_cdx_snapshots", _slow_then_ok)
    result = await scan_mod._fetch_index("ex.com")
    assert result["total_found"] == 0
    assert calls == ["timestamp:6", "urlkey"]


@pytest_asyncio.fixture
async def client(monkeypatch):
    from main import app
    try:
        # The hosted build rate-limits the preflight; the self-hosted one has
        # no such module.
        from services import ratelimit
    except ImportError:
        ratelimit = None
    if ratelimit:
        ratelimit.reset_all()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        yield c
    if ratelimit:
        ratelimit.reset_all()


@pytest.mark.anyio
async def test_the_preflight_names_the_refusal(client, monkeypatch):
    from routers import scan as scan_mod

    async def _refuse(domain, **kw):
        raise cdx.CdxRefused("archive.org refuses the capture index for x.com (HTTP 403)")

    monkeypatch.setattr(scan_mod, "fetch_cdx_snapshots", _refuse)
    resp = await client.post("/api/scan/preflight", json={"domain": "x.com"})
    assert resp.status_code == 502
    assert resp.json()["detail"]["error"] == "cdx_refused"


@pytest.mark.anyio
async def test_the_preflight_no_longer_dumps_the_exception(client, monkeypatch):
    from routers import scan as scan_mod

    async def _down(domain, **kw):
        raise RuntimeError(
            "CDX API unreachable after 3 attempts: ClientResponseError: 503, "
            "message='Service Unavailable', url='https://web.archive.org/cdx/search/cdx?url=*.ex.com/*'")

    monkeypatch.setattr(scan_mod, "fetch_cdx_snapshots", _down)
    resp = await client.post("/api/scan/preflight", json={"domain": "ex.com"})
    assert resp.status_code == 502
    detail = resp.json()["detail"]
    assert detail["error"] == "cdx_error"
    # The old text sent people to launch the scan, which sends the same
    # request with the same budget, and quoted the raw exception.
    assert "web.archive.org/cdx" not in detail["message"]
    assert "retry budget" not in detail["message"]
