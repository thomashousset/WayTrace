"""The routes that read what the scans have in common (routers/crossscan.py), and
the command line that searches them: whose scans they answer with, what they
answer, and what they refuse."""
import json
import re

import pytest
from httpx import ASGITransport, AsyncClient

from services import value_index
from tests.test_value_index import MAIL, ROOT, base, save, seen  # noqa: F401  (base is a fixture)


@pytest.mark.asyncio
async def test_the_routes_ask_whose_scans_in_one_place(base, monkeypatch):
    from main import app
    from routers import crossscan
    results = {"emails": [seen(**MAIL)]}
    await save("one", "one.example", results, owner=1)
    await save("one-b", "one-b.example", results, owner=1)
    await save("anon", "anon.example", results)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        async def told():
            e = (await client.get("/api/s/one/elsewhere")).json()
            s = (await client.post("/api/search", json={"q": "jane"})).json()
            return e["available"], [d["domain"] for d in e["domains"]], {x["domain"] for v in s["values"] for x in v["scans"]}
        assert await told() == (False, [], {"anon.example"})

        async def _account(request):
            return 1
        monkeypatch.setattr(crossscan, "_asker", _account)
        assert await told() == (True, ["one-b.example"], {"one.example", "one-b.example"})

        async def _nobody(request):
            return value_index.NO_ONE
        monkeypatch.setattr(crossscan, "_asker", _nobody)
        assert await told() == (False, [], set())


@pytest.mark.asyncio
async def test_the_routes_answer_as_documented(base):
    from main import app
    await save("a", "a.example", {"emails": [seen(**MAIL)]})
    await save("b", "b.example", {"emails": [seen(**MAIL)]})
    await save("old", "old.example", {}, days_left=-1)
    api = (ROOT / "docs" / "API.md").read_text(encoding="utf-8")
    section = api[api.index("## Across scans"):api.index("## Status")]
    assert f"{value_index.MAX_VALUES} values a scan" in section and f"lists {value_index.MAX_DOMAINS} of them" in section
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        r = await client.get("/api/s/a/elsewhere")
        assert r.status_code == 200 and r.headers["cache-control"] == "no-store" and "noindex" in r.headers["x-robots-tag"]
        documented = json.loads(re.search(r"```json\n(.*?)\n```", section, re.S).group(1))
        assert set(r.json()) == set(documented) and set(r.json()["values"][0]) == set(documented["values"][0])
        assert set(r.json()["values"][0]["scans"][0]) == set(documented["values"][0]["scans"][0])
        assert (await client.get("/api/s/nope/elsewhere")).status_code == 404
        assert (await client.get("/api/s/old/elsewhere")).status_code == 410
        r = await client.post("/api/search", json={"q": " jane "})
        assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
        assert all(f"`{k}`" in section or f"`{k}[]`" in section for k in r.json())
        assert set(r.json()["values"][0]["scans"][0]) == {*documented["values"][0]["scans"][0], "value"}
        short = await client.post("/api/search", json={"q": " ja "})
        assert short.status_code == 422 and short.json()["detail"]["error"] == "too_short"
        for bad in ({}, {"q": "x" * 501}, {"q": "jane", "limit": 0}, {"q": "jane", "limit": 5000}, {"q": "jane", "owner": 2}):
            assert (await client.post("/api/search", json=bad)).status_code == 422
        # Not from the page of another site, and never by an address.
        assert (await client.post("/api/search", json={"q": "jane"}, headers={"Origin": "https://evil.example"})).status_code == 403
        assert (await client.get("/api/search?q=jane")).status_code == 405
