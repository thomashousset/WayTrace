"""TRUST_PROXY_HEADERS=0 means X-Forwarded-For is ignored, uvicorn included.

From 127.0.0.1, uvicorn puts the address of that header in place of the
client's before the application sees the request, whatever the setting says:
four scans sent with four typed addresses were accepted under each of them,
past MAX_ACTIVE_PER_IP. --no-proxy-headers turns that off.
"""
import asyncio
import re
from pathlib import Path

import httpx
import pytest
import uvicorn

from config import settings
from services.ip_utils import get_client_ip

ROOT = Path(__file__).resolve().parents[2]


async def _address_seen(proxy_headers: bool) -> str:
    from starlette.requests import Request
    from starlette.responses import PlainTextResponse

    async def app(scope, receive, send):
        await PlainTextResponse(get_client_ip(Request(scope)))(scope, receive, send)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_level="error", lifespan="off",
                                           proxy_headers=proxy_headers))
    running = asyncio.ensure_future(server.serve())
    try:
        while not server.started:
            await asyncio.sleep(0.01)
        port = server.servers[0].sockets[0].getsockname()[1]
        async with httpx.AsyncClient(trust_env=False) as client:
            r = await client.get(f"http://127.0.0.1:{port}/", headers={"X-Forwarded-For": "10.0.0.7"})
        return r.text
    finally:
        server.should_exit = True
        await running


@pytest.mark.asyncio
async def test_a_typed_address_is_only_ignored_without_uvicorns_own_reading(monkeypatch):
    monkeypatch.setattr(settings, "trust_proxy_headers", False)
    monkeypatch.setattr(settings, "trust_cloudflare", False)
    assert await _address_seen(proxy_headers=False) == "127.0.0.1"
    # Why every command below carries the option: with uvicorn's default, the
    # setting is off and the typed address is believed all the same.
    assert await _address_seen(proxy_headers=True) == "10.0.0.7"
    # And with a declared proxy WayTrace reads the header itself.
    monkeypatch.setattr(settings, "trust_proxy_headers", True)
    assert await _address_seen(proxy_headers=False) == "10.0.0.7"


@pytest.mark.parametrize("name", ["README.md", "README.fr.md", "Dockerfile", "docker-compose.dev.yml"])
def test_every_way_of_starting_the_server_leaves_the_address_to_waytrace(name):
    text = (ROOT / name).read_text(encoding="utf-8").replace('", "', " ")
    commands = re.findall(r"uvicorn (?:backend\.)?main:app[^\n]*", text)
    assert commands, name
    assert all("--no-proxy-headers" in c for c in commands), commands
    if name.startswith("README"):
        assert not any("--reload" in c for c in commands)
