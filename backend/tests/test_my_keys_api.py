"""GET /api/my/keys (routers/crossscan.py, value_index.mine_keys): the keys of
the asker's latest scans, which the page of the watched terms compares its list
with in the browser. Whose scans, what of them, how much, and that it takes
nothing a term could be written in."""
import gzip
import json
import re

import pytest
from httpx import ASGITransport, AsyncClient

from services import demo, value_index
from tests.test_value_index import MAIL, ROOT, SECRET, base, save, seen  # noqa: F401  (base is a fixture)

PHONE = {"value": "+33 1 99 00 12 34", "normalized": "0199001234"}


def _client():
    from main import app
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


async def _keys(client, **kw):
    r = await client.get("/api/my/keys", **kw)
    assert r.status_code == 200, r.text
    return r.json()


def _norms(answer):
    return {(s["domain"], k[0], k[1]) for s in answer["scans"] for k in s["keys"]}


@pytest.mark.asyncio
async def test_each_asker_has_the_keys_of_its_own_scans_only(base, monkeypatch):
    from routers import crossscan
    await save("one", "one.example", {"emails": [seen(value="paul@one.example")]}, owner=1)
    await save("two", "two.example", {"emails": [seen(value="lina@two.example")]}, owner=2)
    await save("anon", "anon.example", {"emails": [seen(**MAIL)]})
    async with _client() as client:
        assert _norms(await _keys(client)) == {("anon.example", "email", "jane@acme.example")}
        for owner, want in ((1, {("one.example", "email", "paul@one.example")}), (2, {("two.example", "email", "lina@two.example")}),
                            (value_index.NO_ONE, set())):
            async def _asker(request, owner=owner):
                return owner
            monkeypatch.setattr(crossscan, "_asker", _asker)
            answer = await _keys(client)
            assert _norms(answer) == want and answer["truncated"] is False
            assert (owner == value_index.NO_ONE) == (answer["scans"] == [])


@pytest.mark.asyncio
async def test_no_secret_no_hash_and_no_value_as_written(base):
    results = {"emails": [seen(**MAIL)], "phones": [seen(**PHONE)], "api_keys": [seen(type="AWS", value=SECRET)],
               "assigned_secrets": [seen(name="AWS_KEY", secret_sha8="ab12cd34")],
               "favicons": [seen(url="https://a.example/i.png", sha256="ab" * 32)], "gravatar_hashes": [seen(value="0" * 31 + "1")]}
    await save("a", "a.example", results)
    async with _client() as client:
        r = await client.get("/api/my/keys")
    body, answer = r.text, r.json()
    keys = answer["scans"][0]["keys"]
    assert {k[0] for k in keys} == {"email", "phone"}
    assert all(len(k) == 7 for k in keys)
    assert ["phone", "33199001234", "phones", 0, "2010-01", "2014-05", "in_last_capture"] in keys
    # Neither the secret, its fingerprint, the hashes, nor a value as the report writes it.
    for left_out in (SECRET, "ab12cd34", "ab" * 32, "0" * 31 + "1", "+33 1 99 00 12 34", "AWS_KEY", '"shown"', '"value"'):
        assert left_out not in body, left_out
    assert set(answer) == {"scans", "truncated"} and set(answer["scans"][0]) == {"url_id", "domain", "completed_at", "imported", "keys"}


@pytest.mark.asyncio
async def test_the_latest_first_and_said_when_cut(base, monkeypatch):
    await save("old", "old.example", {"emails": [seen(value=f"u{i}@old.example") for i in range(3)]}, hours_ago=3)
    await save("mid", "mid.example", {"emails": [seen(value=f"u{i}@mid.example") for i in range(3)]}, hours_ago=2)
    await save("new", "new.example", {"emails": [seen(value=f"u{i}@new.example") for i in range(3)]}, hours_ago=1)
    # Nothing to compare in it, and compared all the same.
    await save("bare", "bare.example", {}, hours_ago=0)
    answer = await value_index.mine_keys(None)
    assert [s["url_id"] for s in answer["scans"]] == ["bare", "new", "mid", "old"] and not answer["truncated"]
    assert [len(s["keys"]) for s in answer["scans"]] == [0, 3, 3, 3]
    monkeypatch.setattr(value_index, "MINE_SCANS", 2)
    answer = await value_index.mine_keys(None)
    assert [s["url_id"] for s in answer["scans"]] == ["bare", "new"] and answer["truncated"]
    monkeypatch.setattr(value_index, "MINE_SCANS", 200)
    monkeypatch.setattr(value_index, "MINE_ROWS", 5)
    answer = await value_index.mine_keys(None)
    assert [len(s["keys"]) for s in answer["scans"]] == [0, 3, 2] and answer["truncated"]
    monkeypatch.setattr(value_index, "MINE_ROWS", 9)
    assert not (await value_index.mine_keys(None))["truncated"]


@pytest.mark.asyncio
async def test_an_imported_scan_is_marked_an_expired_or_unindexed_one_is_not_there(base):
    await save("here", "here.example", {"emails": [seen(**MAIL)]})
    await save("file", "file.example", {"emails": [seen(**MAIL)]}, meta={"imported": {"at": "2026-01-02T03:04:05Z"}})
    await save("gone", "gone.example", {"emails": [seen(**MAIL)]}, days_left=-1)
    await save("later", "later.example", {"emails": [seen(**MAIL)]}, index=False)
    answer = await value_index.mine_keys(None)
    assert {s["url_id"]: s["imported"] for s in answer["scans"]} == {"here": False, "file": True}


@pytest.mark.asyncio
async def test_it_takes_nothing_and_is_kept_by_no_cache(base):
    from main import app
    await save("a", "a.example", {"emails": [seen(**MAIL)]})
    # No parameter: no term can be put in it, not even by mistake.
    assert app.openapi()["paths"]["/api/my/keys"]["get"].get("parameters", []) == []
    async with _client() as client:
        r = await client.get("/api/my/keys")
        assert r.headers["cache-control"] == "no-store"
        assert (await client.get("/api/my/keys?q=jane@acme.example")).json() == r.json()
        assert (await client.post("/api/my/keys")).status_code == 405


@pytest.mark.asyncio
async def test_the_sample_report_is_not_among_them(base):
    """Its base is apart, and nothing indexes it."""
    await (await demo.connect()).close()
    await save("a", "a.example", {"emails": [seen(**MAIL)]})
    async with _client() as client:
        assert [s["url_id"] for s in (await _keys(client))["scans"]] == ["a"]


@pytest.mark.asyncio
async def test_what_a_scan_weighs(base):
    """The results of the sample, saved as a scan of this instance: 153 keys,
    some 13 KB as JSON, under 3 KB as the server sends them, compressed. The
    200 latest scans of an account weigh a few megabytes at most."""
    scan = next(s for s in json.loads(gzip.decompress(demo._FILE.read_bytes()))["scans"] if s["url_id"] == "demo")
    await save("s" * 24, scan["domain"], scan["results"], meta=scan["meta"])
    async with _client() as client:
        r = await client.get("/api/my/keys", headers={"Accept-Encoding": "identity"})
        packed = await client.get("/api/my/keys", headers={"Accept-Encoding": "gzip"})
    assert 140 <= len(r.json()["scans"][0]["keys"]) <= 170 and 11_000 < len(r.content) < 15_000, len(r.content)
    assert packed.headers["content-encoding"] == "gzip" and int(packed.headers["content-length"]) < 3_000


def test_the_document_says_it():
    api = (ROOT / "docs" / "API.md").read_text(encoding="utf-8")
    section = api[api.index("### GET /api/my/keys"):api.index("## Watched terms")]
    documented = json.loads(re.search(r"```json\n(.*?)\n```", section, re.S).group(1))
    assert set(documented) == {"scans", "truncated"} and set(documented["scans"][0]) == {"url_id", "domain", "completed_at", "imported", "keys"}
    assert all(len(k) == 7 for k in documented["scans"][0]["keys"])
    assert f"{value_index.MINE_SCANS} latest" in section and f"{value_index.MINE_ROWS:,}".replace(",", " ") in section
    # An instance without accounts: whoever reaches it reads the keys of all its scans.
    assert "without accounts" in section and "127.0.0.1" in section
