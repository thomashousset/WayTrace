"""What the page reads to compare a scan with the watched terms
(routers/watched.py): the normal forms of the findings and the texts, no term
asked for, and the access of the report."""
import json
import re
from datetime import timedelta

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

import db
from db import FTS_MAX_CHARS_PER_PAGE
from routers import watched
from tests.test_value_index import MAIL, ROOT, base, save, seen  # noqa: F401  (base is a fixture)


@pytest_asyncio.fixture
async def client(base):  # noqa: F811
    from main import app
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


@pytest.mark.asyncio
async def test_the_keys_name_the_findings_by_their_place(client):
    await save("a", "a.example", {"emails": [seen(value="info@wix.com"), seen(value="Jane@ACME.example")], "assigned_secrets": [seen(type="password", secret_sha8="0123abcd")],
                                  "favicons": [seen(url="https://a.example/f.ico", sha256="ab" * 32)], "french_business_ids": [seen(type="siret", value="12345678200010")]})
    r = await client.get("/api/s/a/keys")
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    # No hash, and no secret even by its fingerprint.
    assert sorted(r.json()["keys"]) == [["emails", 1, "email", "jane@acme.example"], ["french_business_ids", 0, "company", "123456782"]]


@pytest.mark.asyncio
async def test_the_texts_come_a_few_at_a_time_and_all_of_them(client):
    await save("a", "a.example", {}, meta={"pages_scraped": 120, "pages_indexed": 95, "search_partial": True})
    await save("b", "b.example", {})
    await db.index_scan_pages("b", [("20100101000000", "http://b.example/", "of another scan")])
    pages = [(f"2010{n:010d}", f"http://a.example/{n}", f"text {n}") for n in range(95)]
    await db.index_scan_pages("a", pages)
    got, after, turns = [], 0, 0
    while after is not None:
        d = (await client.get(f"/api/s/a/texts?after={after}")).json()
        assert len(d["pages"]) <= watched.TEXTS_AT_ONCE and d["total"] == 95 and d["partial"] and d["pages_scraped"] == 120
        got += [(p["timestamp"], p["url"], p["text"]) for p in d["pages"]]
        after, turns = d["next"], turns + 1
    assert got == pages and turns == 3
    past = (await client.get("/api/s/a/texts?after=95")).json()
    assert past["pages"] == [] and past["next"] is None
    # Under two million characters an answer.
    assert watched.TEXTS_AT_ONCE * FTS_MAX_CHARS_PER_PAGE < 2_000_000


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["keys", "texts"])
async def test_the_same_access_as_the_report(client, path):
    await save("old", "old.example", {}, days_left=-1)
    await save("bare", "bare.example", {})
    assert (await client.get(f"/api/s/nope/{path}")).status_code == 404
    assert (await client.get(f"/api/s/old/{path}")).status_code == 410
    assert (await client.get(f"/api/s/bare/{path}")).status_code == 200
    assert (await client.get(f"/api/s/bare/{path}")).json()["available"] is (path == "keys")
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc)
    await db.save_job(url_id="run", domain="run.example", client_ip="1.1.1.1", created_at=now, expires_at=now + timedelta(days=1), status="queued", meta={}, results=None)
    d = (await client.get(f"/api/s/run/{path}")).json()
    assert d["available"] is False and d["reason"] == "not_completed"


@pytest.mark.asyncio
async def test_neither_route_takes_a_term(client):
    """The reason they exist: a term sent, in an address or a body, would name
    in a log whom somebody investigates."""
    await save("a", "a.example", {"emails": [seen(**MAIL)]})
    for path in ("keys", "texts"):
        assert (await client.post(f"/api/s/a/{path}", json={"terms": ["jane"]})).status_code == 405
    asked = {r.path: {p.name for p in r.dependant.query_params} for r in watched.router.routes}
    assert asked == {"/api/s/{url_id}/keys": set(), "/api/s/{url_id}/texts": {"after"}}
    for bad in ("-1", "x", "99999999999"):
        assert (await client.get(f"/api/s/a/texts?after={bad}")).status_code == 422


@pytest.mark.asyncio
async def test_the_routes_answer_as_documented(client):
    await save("a", "a.example", {"emails": [seen(**MAIL)]}, meta={"pages_scraped": 1, "pages_indexed": 1})
    await db.index_scan_pages("a", [("20100101000000", "http://a.example/", "text")])
    api = (ROOT / "docs" / "API.md").read_text(encoding="utf-8")
    section = api[api.index("## Watched terms"):api.index("## Status")]
    for path, block in zip(("keys", "texts"), re.findall(r"```json\n(.*?)\n```", section, re.S), strict=True):
        documented, answered = json.loads(block), (await client.get(f"/api/s/a/{path}")).json()
        assert set(answered) == set(documented)
        if path == "texts":
            assert set(answered["pages"][0]) == set(documented["pages"][0])
    assert f"{watched.TEXTS_AT_ONCE} pages" in section
