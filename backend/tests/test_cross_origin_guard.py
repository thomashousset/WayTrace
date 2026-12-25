"""A page on another site must not be able to change anything here.

CORS decides who may READ a response. It does nothing about a request that
is merely SENT: a form on any website could POST /api/config/restart to a
local instance, and three of those abandoned the scan in progress; a
text/plain form to /api/config/reset wiped every setting. The server now looks
at where a state-changing request comes from.

What must keep working is as important: the interface itself, the origins an
operator listed in CORS_ORIGINS, and curl or a script, which is how the README
tells people to drive the API and which sends neither header.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

import db as dbmod
import main
from config import settings
from main import app
from routers import selfhost_config
from services import archive_rate, runtime_config

# (method, path, body) for every route the task names: settings write, reset,
# restart, first-run flag, report deletion, scan creation.
ROUTES = [
    ("PUT", "/api/config", {"scrape_max_retries": 4}),
    ("POST", "/api/config/reset", {}),
    ("POST", "/api/config/restart", None),
    ("POST", "/api/config/complete-setup", None),
    ("DELETE", "/api/s/unknownscanid0000000000", None),
    # An invalid domain: the request is judged, and no scan is started.
    ("POST", "/api/scan", {"domain": "not a domain"}),
]
# What each answers once it is let through.
PASSES = {"/api/config": 200, "/api/config/reset": 200, "/api/config/restart": 200,
          "/api/config/complete-setup": 200, "/api/s/unknownscanid0000000000": 404,
          "/api/scan": 422}


@pytest_asyncio.fixture(autouse=True)
async def instance(tmp_path, monkeypatch):
    await dbmod.init_db(str(tmp_path / "t.db"))
    saved = {k: getattr(settings, k) for k in runtime_config.TUNABLES}
    monkeypatch.setattr(settings, "config_panel_enabled", True)
    monkeypatch.setattr(main, "_CORS_ORIGINS", [])
    runtime_config.reset_state_for_tests()

    # /api/config/restart re-execs the process. Here it only leaves a mark.
    restarts = []

    async def _no_reexec():
        restarts.append(1)

    monkeypatch.setattr(selfhost_config, "_reexec_soon", _no_reexec)
    yield restarts
    for k, v in saved.items():
        setattr(settings, k, v)
    runtime_config.reset_state_for_tests()
    archive_rate.reset()
    dbmod._db_path = None


@pytest_asyncio.fixture
async def client():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


async def _send(client, method, path, body, headers):
    return await client.request(method, path, json=body, headers=headers)


def _refused(r) -> bool:
    return r.status_code == 403 and r.json()["detail"]["error"] == "cross_origin"


@pytest.mark.asyncio
@pytest.mark.parametrize("method,path,body", ROUTES)
@pytest.mark.parametrize("headers", [
    {"Sec-Fetch-Site": "cross-site", "Origin": "https://evil.example"},
    # Another port of the same host is "same-site" to a browser, and it is
    # exactly the dev server of some other project running next door.
    {"Sec-Fetch-Site": "same-site", "Origin": "http://test:3000"},
    {"Sec-Fetch-Site": "cross-site"},
    # Older browsers: no Sec-Fetch-Site, Origin only.
    {"Origin": "https://evil.example"},
    {"Origin": "http://test:3000"},
    # A sandboxed frame, or a form submitted under no-referrer.
    {"Origin": "null"},
    # The browser's verdict wins over an Origin that looks like ours.
    {"Sec-Fetch-Site": "cross-site", "Origin": "http://test"},
], ids=["cross-site", "same-site", "cross-site-no-origin", "origin-foreign",
        "origin-other-port", "origin-null", "verdict-wins"])
async def test_a_foreign_page_is_refused(client, instance, method, path, body, headers):
    r = await _send(client, method, path, body, headers)
    assert _refused(r), (r.status_code, r.text)
    assert "ALLOWED_HOSTS" in r.json()["detail"]["message"]
    assert instance == []                          # nothing restarted
    assert settings.scrape_max_retries != 4        # nothing written


@pytest.mark.asyncio
@pytest.mark.parametrize("method,path,body", ROUTES)
@pytest.mark.parametrize("headers", [
    {},                                                        # curl, a script
    {"Sec-Fetch-Site": "same-origin", "Origin": "http://test"},  # the interface
    {"Sec-Fetch-Site": "same-origin"},
    {"Sec-Fetch-Site": "none"},                                # typed by the user
    {"Origin": "http://test"},                                 # older browser, same origin
    {"Origin": "http://TEST:80"},
    # TLS ends at a proxy that passes Host through: the browser says https,
    # the server only ever sees the name.
    {"Origin": "https://test"},
], ids=["no-headers", "same-origin", "same-origin-no-origin", "none", "origin-ours",
        "origin-ours-default-port", "origin-ours-behind-tls"])
async def test_our_own_requests_go_through(client, method, path, body, headers):
    r = await _send(client, method, path, body, headers)
    assert r.status_code == PASSES[path], (r.status_code, r.text)


@pytest.mark.asyncio
async def test_the_audit_reset_reproduction_no_longer_works(client):
    # A form with enctype=text/plain: a "simple" request, sent without any
    # CORS preflight, whose body happens to parse as JSON.
    await client.put("/api/config", json={"scan_retention_days": 3})
    r = await client.post("/api/config/reset", content=b"{}",
                          headers={"Content-Type": "text/plain",
                                   "Origin": "https://evil.example"})
    assert _refused(r)
    assert settings.scan_retention_days == 3


@pytest.mark.asyncio
async def test_restart_from_a_foreign_page_does_not_restart(client, instance):
    r = await client.post("/api/config/restart", headers={"Origin": "https://evil.example"})
    assert _refused(r)
    r = await client.post("/api/config/restart", headers={"Origin": "http://test"})
    assert r.status_code == 200
    import asyncio
    await asyncio.sleep(0)
    assert instance == [1]


@pytest.mark.asyncio
@pytest.mark.parametrize("method,path,body", ROUTES)
async def test_an_origin_listed_in_cors_origins_is_let_in(client, monkeypatch, method, path, body):
    # A separate frontend the operator declared: cross-site by definition, and
    # allowed on purpose.
    monkeypatch.setattr(main, "_CORS_ORIGINS", ["https://app.example.net"])
    ok = {"Sec-Fetch-Site": "cross-site", "Origin": "https://app.example.net"}
    assert (await _send(client, method, path, body, ok)).status_code == PASSES[path]
    other = {"Sec-Fetch-Site": "cross-site", "Origin": "https://app.example.net.evil.example"}
    assert _refused(await _send(client, method, path, body, other))


@pytest.mark.asyncio
async def test_cors_star_means_any_origin(client, monkeypatch):
    monkeypatch.setattr(main, "_CORS_ORIGINS", ["*"])
    r = await client.post("/api/config/complete-setup",
                          headers={"Sec-Fetch-Site": "cross-site", "Origin": "https://any.example"})
    assert r.status_code == 200


@pytest.mark.asyncio
async def test_a_declared_host_behind_a_proxy_that_rewrites_host(client, monkeypatch):
    # nginx's default proxy_pass sends Host: 127.0.0.1:8000, so the public name
    # only shows in Origin. Over plain HTTP, or in a browser without
    # Sec-Fetch-Site, that is all there is to go on: a name the operator put in
    # ALLOWED_HOSTS is theirs, any other is not.
    monkeypatch.setattr(settings, "allowed_hosts", "test,waytrace.example.org")
    r = await client.post("/api/config/complete-setup",
                          headers={"Origin": "https://waytrace.example.org"})
    assert r.status_code == 200
    for foreign in ("https://other.example.org",
                    # The declared name on a port of its own is another service
                    # on that machine, which CORS_ORIGINS exists to name.
                    "https://waytrace.example.org:8443",
                    "http://waytrace.example.org:3000"):
        r = await client.post("/api/config/complete-setup", headers={"Origin": foreign})
        assert _refused(r), foreign


@pytest.mark.asyncio
async def test_localhost_on_another_port_is_never_ours_by_name():
    # "localhost" is accepted as a Host without being declared. That must not
    # turn every page served from localhost into this instance's own.
    async with AsyncClient(transport=ASGITransport(app=app),
                           base_url="http://localhost:8000") as c:
        r = await c.post("/api/config/complete-setup", headers={"Origin": "http://localhost:5173"})
        assert _refused(r)
        r = await c.post("/api/config/complete-setup", headers={"Origin": "http://localhost:8000"})
        assert r.status_code == 200
    async with AsyncClient(transport=ASGITransport(app=app),
                           base_url="http://[::1]:8000") as c:
        r = await c.post("/api/config/complete-setup", headers={"Origin": "http://[::1]:8000"})
        assert r.status_code == 200
        r = await c.post("/api/config/complete-setup", headers={"Origin": "http://[::1]:3000"})
        assert _refused(r)


@pytest.mark.asyncio
async def test_reading_is_left_to_cors(client):
    # GET changes nothing here, and a browser already keeps a foreign page
    # from reading the answer. Refusing it would break plain links.
    r = await client.get("/api/health", headers={"Sec-Fetch-Site": "cross-site",
                                                 "Origin": "https://evil.example"})
    assert r.status_code == 200
    assert "access-control-allow-origin" not in r.headers


@pytest.mark.asyncio
async def test_the_refusal_is_logged_without_the_scan_token(client):
    from loguru import logger
    lines = []
    sink = logger.add(lambda m: lines.append(str(m)), level="WARNING")
    try:
        await client.delete("/api/s/secrettoken0000000000000",
                            headers={"Origin": "https://evil.example"})
    finally:
        logger.remove(sink)
    hit = [l for l in lines if "cross-origin" in l]
    assert hit and "https://evil.example" in hit[0]
    assert "/api/s/[id]" in hit[0]
    assert not any("secrettoken" in l for l in lines)
