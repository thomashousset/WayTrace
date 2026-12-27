"""HEAD on the pages, and a page for an address that is not ours.

FastAPI adds HEAD to no route: the home page, robots.txt and a report link
answered 405 to a tool that only asks HEAD. An unknown address opened in a
browser showed {"detail":"Not Found"}, where the interface has a "Page not
found" of its own.
"""
import re
from pathlib import Path

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from main import app

APP_JS = (Path(__file__).resolve().parents[2] / "frontend" / "app.js").read_text(encoding="utf-8")
HTML = {"Accept": "text/html,application/xhtml+xml"}


@pytest_asyncio.fixture
async def client():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["/", "/robots.txt", "/app.js", "/favicon.ico", "/s/AbCdEfGhIjKlMnOpQrStUvWx",
                                  "/s/demo/web/20160101000000/http://www.acme-industries.example/"])
async def test_head_is_answered_where_get_is(client, path):
    got = await client.get(path)
    head = await client.head(path)
    assert head.status_code == got.status_code == 200
    assert head.headers["content-type"] == got.headers["content-type"]


@pytest.mark.asyncio
async def test_the_api_keeps_its_methods(client):
    assert (await client.head("/api/health")).status_code == 405


def test_the_api_description_holds_no_page():
    """The home page was in it, its HEAD under the operation id of its GET:
    the ids of a description are unique, and FastAPI warned at each reading."""
    assert not [path for path in app.openapi()["paths"] if not path.startswith("/api/")]


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["/legal", "/s/a/b", "/connexion/x?y=1"])
async def test_an_unknown_address_in_a_browser_gets_the_page_and_a_404(client, path):
    r = await client.get(path, headers=HTML)
    assert r.status_code == 404
    assert r.headers["content-type"].startswith("text/html") and "view-notfound" in r.text
    assert r.headers["cache-control"] == "no-store"
    assert (await client.head(path, headers=HTML)).status_code == 404


@pytest.mark.asyncio
@pytest.mark.parametrize("path,accept", [
    ("/legal", "application/json"),          # not a browser
    ("/api/nothing-here", HTML["Accept"]),   # the API answers in JSON
    ("/icons/missing.png", HTML["Accept"]),  # an image opened directly
    ("/fonts/missing.woff2", HTML["Accept"]),
])
async def test_what_is_not_a_page_keeps_the_json_404(client, path, accept):
    r = await client.get(path, headers={"Accept": accept})
    assert r.status_code == 404 and r.json() == {"detail": "Not Found"}


def test_the_interface_shows_its_not_found_for_any_other_address():
    boot = APP_JS[APP_JS.index("// Promote /s/{url_id} path-only landings"):]
    assert re.search(r"else if \(!location\.hash && location\.pathname !== '/'\) \{\s*//[^\n]*\n"
                     r"\s*history\.replaceState\(null, '', '/#/notfound'\);", boot)
