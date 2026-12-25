"""The instance only answers to its own names.

A self-hosted WayTrace has no accounts: reaching the API is all it takes to
list every scan and rewrite the configuration. A web page cannot normally do
that to a server on 127.0.0.1, because the browser keeps origins apart. DNS
rebinding removes the barrier: the page is served from attacker.example, that
name is then re-pointed at 127.0.0.1, and the page's requests to "its own
origin" land on the local instance. They still say Host: attacker.example,
which is the one thing the server can check.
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
from services import runtime_config


@pytest.fixture(autouse=True)
def default_hosts(monkeypatch):
    # conftest declares the suite's own client names; here the subject is the
    # shipped default, where nothing is declared.
    monkeypatch.setattr(settings, "allowed_hosts", "")
    monkeypatch.setattr(main, "_CORS_ORIGINS", [])


async def _get(host: str, path: str = "/api/health"):
    async with AsyncClient(transport=ASGITransport(app=app),
                           base_url=f"http://{host}") as c:
        return await c.get(path)


async def _raw(headers: list[tuple[bytes, bytes]], path: str = "/api/health"):
    """One request straight into the ASGI app, for Host values no HTTP client
    would agree to send."""
    sent = []

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        sent.append(message)

    await app({"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
               "method": "GET", "scheme": "http", "path": path, "raw_path": path.encode(),
               "query_string": b"", "root_path": "", "headers": headers,
               "client": ("127.0.0.1", 1234), "server": ("127.0.0.1", 8000)},
              receive, send)
    status = sent[0]["status"]
    body = b"".join(m.get("body", b"") for m in sent[1:])
    return status, dict(sent[0]["headers"]), body.decode("utf-8")


@pytest.mark.asyncio
@pytest.mark.parametrize("host", [
    "localhost", "localhost:8000", "LOCALHOST:8000", "localhost.:8000",
    "127.0.0.1", "127.0.0.1:8000", "[::1]", "[::1]:8000",
])
async def test_loopback_names_work_out_of_the_box(host):
    # What a browser on the same machine sends, and what the container's own
    # healthcheck sends (http://localhost:8000/api/health).
    status, _, _ = await _raw([(b"host", host.encode())])
    assert status == 200


@pytest.mark.asyncio
@pytest.mark.parametrize("host", ["192.168.1.20:8000", "10.0.0.5", "100.101.102.103:8000",
                                  "[fd7a:115c:a1e0::1]:8000"])
async def test_a_literal_address_is_not_a_rebound_name(host):
    # Rebinding needs a NAME the attacker controls. A Host that is an address
    # means the browser really connected to that address under that origin, so
    # an instance reached by its LAN or VPN address keeps working unconfigured.
    status, _, _ = await _raw([(b"host", host.encode())])
    assert status == 200


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["/api/config", "/api/local-scans", "/", "/app.js",
                                  "/api/health"])
async def test_a_foreign_name_reaches_nothing(path):
    r = await _get("attacker-rebind.example:8000", path)
    assert r.status_code == 400


@pytest.mark.asyncio
async def test_a_foreign_name_cannot_change_the_configuration():
    before = settings.scan_retention_days
    async with AsyncClient(transport=ASGITransport(app=app),
                           base_url="http://attacker-rebind.example:8000") as c:
        r = await c.put("/api/config", json={"scan_retention_days": 1})
    assert r.status_code == 400
    assert settings.scan_retention_days == before


@pytest.mark.asyncio
async def test_the_refusal_says_what_to_set():
    # A self-hoster behind a reverse proxy meets this page after upgrading. It
    # has to be readable without the documentation, and safe to copy from.
    r = await _get("waytrace.example.org")
    assert r.status_code == 400
    assert r.headers["content-type"].startswith("text/plain")
    assert r.headers["x-content-type-options"] == "nosniff"
    assert "ALLOWED_HOSTS=waytrace.example.org" in r.text
    assert r.text.count("\n") == 1


@pytest.mark.asyncio
async def test_a_request_without_a_host_is_refused():
    status, _, body = await _raw([])
    assert status == 400
    assert "ALLOWED_HOSTS=" in body


@pytest.mark.asyncio
@pytest.mark.parametrize("host", ['"><svg onload=alert(1)>', "evil.example/<script>",
                                  "a" * 300 + ".example", "user@localhost", "évil.example"])
async def test_a_hostile_host_value_is_not_echoed(host):
    status, headers, body = await _raw([(b"host", host.encode("utf-8"))])
    assert status == 400
    assert headers[b"content-type"].startswith(b"text/plain")
    assert "<" not in body and "@" not in body
    assert "ALLOWED_HOSTS=your.domain" in body


@pytest.mark.asyncio
async def test_declared_names_are_accepted(monkeypatch):
    monkeypatch.setattr(settings, "allowed_hosts", " waytrace.example.org , wt.lan ")
    assert (await _get("waytrace.example.org")).status_code == 200
    assert (await _get("WayTrace.Example.org:8443")).status_code == 200
    assert (await _get("wt.lan")).status_code == 200
    assert (await _get("other.example.org")).status_code == 400
    # A suffix match would let the attacker register a longer name.
    assert (await _get("waytrace.example.org.attacker.example")).status_code == 400
    assert (await _get("notwt.lan")).status_code == 400


@pytest.mark.asyncio
async def test_a_pasted_url_or_port_is_forgiven(monkeypatch):
    monkeypatch.setattr(settings, "allowed_hosts", "https://waytrace.example.org:8443/,wt.lan:8000")
    assert (await _get("waytrace.example.org")).status_code == 200
    assert (await _get("wt.lan:9000")).status_code == 200


@pytest.mark.asyncio
async def test_wildcard_covers_subdomains_only(monkeypatch):
    monkeypatch.setattr(settings, "allowed_hosts", "*.example.org")
    assert (await _get("a.example.org")).status_code == 200
    assert (await _get("a.b.example.org:8000")).status_code == 200
    assert (await _get("example.org")).status_code == 400
    assert (await _get("evilexample.org")).status_code == 400
    assert (await _get("example.org.attacker.example")).status_code == 400


@pytest.mark.asyncio
async def test_star_switches_the_check_off(monkeypatch):
    monkeypatch.setattr(settings, "allowed_hosts", "*")
    assert (await _get("anything.example")).status_code == 200
    status, _, _ = await _raw([])
    assert status == 200


@pytest.mark.asyncio
async def test_hosts_of_the_cors_origins_are_accepted(monkeypatch):
    # Whoever listed https://app.example.net as an allowed origin has already
    # said that name is theirs; asking for it twice would only break upgrades.
    monkeypatch.setattr(main, "_CORS_ORIGINS", ["https://app.example.net:8443", "*"])
    assert (await _get("app.example.net")).status_code == 200
    # "*" there opens CORS, it does not name a host.
    assert (await _get("attacker-rebind.example")).status_code == 400


# public_base_url only exists on the server build (see test_security_txt.py).
_HAS_BASE_URL = hasattr(settings, "public_base_url")


@pytest.mark.asyncio
@pytest.mark.skipif(not _HAS_BASE_URL, reason="public_base_url is server-only")
async def test_the_public_base_url_is_one_of_our_names(monkeypatch):
    # The hosted service already says what it is called; an upgrade must not
    # take it down for want of a second setting saying the same thing.
    monkeypatch.setattr(settings, "public_base_url", "https://waytrace.example.org/")
    assert (await _get("waytrace.example.org")).status_code == 200
    assert (await _get("other.example.org")).status_code == 400


def test_a_base_url_is_parsed_like_any_declared_name():
    # The same rule without the setting, which the public tree does not have.
    _, names, _, _ = main._parse_host_rules(",https://waytrace.example.org/", ())
    assert names == {"waytrace.example.org"}
    assert main._parse_host_rules(",", ()) == (False, frozenset(), (), frozenset())


@pytest_asyncio.fixture
async def panel(tmp_path, monkeypatch):
    await dbmod.init_db(str(tmp_path / "t.db"))
    monkeypatch.setattr(settings, "config_panel_enabled", True)
    monkeypatch.setattr(settings, "cors_origins", settings.cors_origins)
    runtime_config.reset_state_for_tests()
    yield
    runtime_config.reset_state_for_tests()
    dbmod._db_path = None


@pytest.mark.asyncio
async def test_the_settings_panel_cannot_widen_the_check(panel):
    # The audit's persistence step: one write to cors_origins, and every later
    # request from that name is at home. The list both checks use is the one
    # read at boot, and the panel no longer takes the setting at all: it used
    # to save a value that was never applied.
    before = settings.cors_origins
    async with AsyncClient(transport=ASGITransport(app=app),
                           base_url="http://localhost:8000") as c:
        r = await c.put("/api/config", json={"cors_origins": "https://attacker-rebind.example"})
        assert r.status_code == 400
    assert settings.cors_origins == before
    assert (await _get("attacker-rebind.example")).status_code == 400


@pytest.mark.asyncio
async def test_a_refused_name_is_logged_once(monkeypatch):
    from loguru import logger
    monkeypatch.setattr(main, "_refused_hosts_logged", set())
    lines = []
    sink = logger.add(lambda m: lines.append(str(m)), level="WARNING")
    try:
        for _ in range(3):
            await _get("noisy.example", "/api/s/sometoken123")
    finally:
        logger.remove(sink)
    hits = [l for l in lines if "noisy.example" in l]
    assert len(hits) == 1
    assert "ALLOWED_HOSTS" in hits[0]
    assert "sometoken123" not in hits[0]
