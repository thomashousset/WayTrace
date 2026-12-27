"""A scan written in a file and opened again (services/scan_archive.py): the
report it gives is the one it was made from, view by view."""
from __future__ import annotations

import asyncio
import gzip
import hashlib
import io
import json
import re

import httpx
import pytest

import db
from config import settings
from services import scan_archive, scan_archive_schema as schema
from tests import cli_harness


def _client():
    from main import app
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


@pytest.fixture(scope="module")
def scanned(tmp_path_factory):
    """(database, url_id, archive bytes) of a scan of the synthetic site."""
    patch, folder = pytest.MonkeyPatch(), tmp_path_factory.mktemp("archive")
    try:
        synthetic, _ = cli_harness.install(patch, folder)
        code, _, err = cli_harness.run("scan", synthetic.DOMAIN, "-q", "-o", folder / "a.jsonl")
        assert code == 0, err
        code, out, _ = cli_harness.run("list", "--format", "json")
        url_id = json.loads(out)[0]["url_id"]
        code, out, err = cli_harness.run("export", url_id, "-f", "waytrace")
        assert code == 0, err
        yield folder / "waytrace.db", url_id, out
    finally:
        patch.undo()


@pytest.fixture
def base(tmp_path, scanned, monkeypatch):
    """A copy of that database, open."""
    source, url_id, data = scanned
    import sqlite3
    path = tmp_path / "waytrace.db"
    with sqlite3.connect(source) as a, sqlite3.connect(path) as b:
        a.backup(b)
    monkeypatch.setattr(settings, "database_url", str(path))
    monkeypatch.setattr(db, "_db_path", str(path))
    asyncio.run(db.init_db(str(path)))
    return url_id, data


async def _import(client, data: bytes):
    return await client.post("/api/import", content=data, headers={"Content-Type": "application/gzip"})


def forge(data: bytes, edit) -> bytes:
    """The archive with its records changed by ``edit``, totals and checksum
    made right again: what somebody who knows the format can write."""
    records = [json.loads(line) for line in gzip.decompress(data).splitlines()]
    records = edit(records) or records
    many = {"captures": "rows", "findings": "items", "addresses": "rows"}
    has = {r.get("record") for r in records}
    counts = {k: sum(len(r[f]) for r in records if r.get("record") == k and isinstance(r.get(f), list)) for k, f in many.items()}
    counts["captures"] = counts["captures"] if "captures" in has else None
    counts["addresses"] = counts["addresses"] if "inventory" in has else None
    counts |= {"pages": sum(r.get("record") == "page" for r in records), "icons": sum(r.get("record") == "icon" for r in records)}
    lines = []
    for r in records:
        if r.get("record") == "totals" and "forged" not in r:
            r = {**r, "counts": counts}
        r.pop("forged", None)
        if r.get("record") == "end":
            r = {"record": "end", "sha256": hashlib.sha256(b"".join(lines)).hexdigest()}
        lines.append(json.dumps(r).encode() + b"\n")
    return gzip.compress(b"".join(lines), 1)


def _views(url_id: str) -> list[str]:
    root = f"/api/s/{url_id}"
    return [root, f"{root}/export.json", f"{root}/export.jsonl", f"{root}/export.csv", f"{root}/export.html",
            f"{root}/urls?limit=500", f"{root}/urls.csv", f"{root}/urls.txt", f"{root}/changes", f"{root}/search?q=contact",
            f"{root}/favicons/0"]


def test_every_view_of_the_report_is_the_same(base):
    url_id, data = base

    async def go():
        async with _client() as c:
            r = await _import(c, data)
            assert r.status_code == 200, r.text
            new = r.json()["url_id"]
            assert new != url_id and r.headers["cache-control"] == "no-store"
            for one, other in zip(_views(url_id), _views(new)):
                a, b = await c.get(one), await c.get(other)
                assert a.status_code == b.status_code == 200, one
                if one.endswith(("export.html", "export.json", "export.jsonl", url_id)):
                    continue
                assert a.text.replace(url_id, new) == b.text, one if len(a.text) > 5000 else (a.text, b.text)
            a, b = (await c.get(f"/api/s/{url_id}")).json(), (await c.get(f"/api/s/{new}")).json()
            assert a["results"] == b["results"] and a["pages"] == b["pages"]
            assert a["created_at"] == b["created_at"] and a["completed_at"] == b["completed_at"]
            mark = b["meta"].pop("imported")
            assert a["meta"] == b["meta"]
            assert mark["left_out"] == 0 and mark["not_kept"] == {} and mark["again"] is False
            assert re.fullmatch("[0-9a-f]{64}", mark["sha256"])
            # The pages of one address, and two of its captures side by side.
            page = max(((await c.get(f"/api/s/{url_id}/changes")).json())["pages"], key=lambda p: p["captures"])["address"]
            h1, h2 = [(await c.get(f"/api/s/{i}/changes/page", params={"address": page})).json() for i in (url_id, new)]
            assert h1["captures"] == h2["captures"] and len(h1["captures"]) > 1
            return b
    b = asyncio.run(go())
    assert b["results"]["highlights"] and b["results"]["favicons"]


def test_nothing_of_whoever_ran_the_scan_is_in_the_file(base, monkeypatch):
    url_id, _ = base

    async def go():
        conn = await db.get_db()
        await conn.execute("UPDATE jobs SET client_ip = '203.0.113.77', user_id = 4242, notify_email = 'who@asked.example',"
                           " job_id = 'job-of-the-scan', meta = json_set(meta, '$.error_detail', '/srv/private/path')")
        await conn.commit()
        await conn.close()
        out = io.BytesIO()
        await scan_archive.write(url_id, out)
        return gzip.decompress(out.getvalue()).decode()
    text = asyncio.run(go())
    for secret in (url_id, "203.0.113.77", "4242,", "who@asked.example", "job-of-the-scan", "/srv/private"):
        assert secret not in text


def test_what_an_extractor_writes_an_archive_may_hold():
    """No field of a finding is left out of a file: every category of the
    contract, and the corpus the extractors are measured on."""
    from services.extractor import extract_all, finalize
    from services.extractor.captures import capture_table  # noqa: F401
    from tests import extractor_corpus
    from tests.test_category_contract import CONTRACT, DOMAIN
    pages = [(DOMAIN, *(p if isinstance(p, tuple) else (p, None))) for p, _ in CONTRACT.values()]
    pages += [(extractor_corpus.DOMAIN, html, None) for html in extractor_corpus.build(0.05).values()]
    problems, seen = [], set()
    for n, (domain, html, headers) in enumerate(pages):
        results = extract_all([{"url": f"https://www.{domain}/p{n}", "timestamp": "20190304050607", "html": html,
                                "response_headers": headers}], domain)
        for category, items in results.items():
            for item in items:
                seen.add(category)
                assert schema.clean_finding(category, item, 1, problems.append) is not None
    assert problems == []
    assert len(seen) >= len(finalize.ALL_CATEGORIES) - 6


def test_what_a_scan_says_of_itself_is_known_or_left_out_on_purpose():
    """A field added to `meta` would be left out of every file without a word:
    the count of what is left out is in the file, and nobody reads it."""
    from tests.test_schema import META
    assert set(META) - {"demo"} == set(schema._META) | (schema.DERIVED_META - {"error_detail"})
    problems = []
    kept = schema.clean_meta({"extractor": 2, "site_files": {
        "files": 3, "by_kind": {"script": 2, "robots": 1}, "pages_left_out": 3, "candidates": 9, "left_out": {"library": 4},
        "reason": None, "read": {"script": 2}}}, problems.append)
    assert set(kept) == {"extractor", "site_files"} and problems == []
    for wrong in ({"extractor": True}, {"extractor": "2"}, {"site_files": {"read": {"exe": 1}}}, {"site_files": {"reason": "<b>"}}, {"site_files": []}):
        assert schema.clean_meta(wrong, problems.append) == {}
    for item in ({"read_in": []}, {"read_in": ["page"]}, {"read_in": ["script", "script"]}, {"read_in": "script"}, {"named": "x"},
                 {"named": [{"a": 1}]}):
        assert set(schema.clean_finding("emails", {"value": "a@b.example", **item}, 1, problems.append)) == {"value"}
    for said in ({"url": ["javascript:alert(1)"]}, {"email": "x"}, {"other": ["x"]}, {"email": []}, ["x"]):
        assert set(schema.clean_finding("persons", {"name": "A B", "declared": said}, 1, problems.append)) == {"name"}


def test_the_fields_the_registry_documents_are_known():
    from services.extractor import registry
    for name, spec in registry.REGISTRY.items():
        # "`tier` (`secret`, `public`)": the names outside the parentheses.
        said = set(re.findall(r"`([a-z_0-9]+)`", re.sub(r"\([^)]*\)", "", spec.other_fields)))
        assert said <= schema.fields_of(name), (name, said - schema.fields_of(name))
    assert set(schema.EXTRA_FIELDS) <= set(registry.names())
    # And the other way: a field an extractor adds is in the table, but for
    # those SCHEMA.md describes in a section of their own (the icon of a
    # favicon, what the index answers for an address).
    elsewhere = {"favicons": {"image"}, "endpoints": {"index_answer", "index_codes"},
                 "linked_documents": {"index_answer", "index_codes", "copy_at", "copy_kind", "copy_url"}}
    for name, extra in schema.EXTRA_FIELDS.items():
        said = set(re.findall(r"`([a-z_0-9]+)`", re.sub(r"\([^)]*\)", "", registry.REGISTRY[name].other_fields)))
        assert set(extra) - elsewhere.get(name, set()) <= said, (name, set(extra) - elsewhere.get(name, set()) - said)


# --- what becomes of it afterwards -------------------------------------------

def test_an_imported_scan_never_passes_for_one_made_here(base, monkeypatch):
    url_id, data = base

    async def go():
        async with _client() as c:
            new = (await _import(c, data)).json()["url_id"]
            head = await db.get_job_head(new)
            domain = head["domain"]
            assert head["is_published"] == 0 and head["user_id"] is None
            both = {s["url_id"]: s for s in (await c.get("/api/local-scans")).json()["scans"]}
            assert both[new]["imported"] is True and both[url_id]["imported"] is False
            others = (await c.get(f"/api/s/{url_id}/comparable")).json()["scans"]
            assert [s["imported"] for s in others if s["url_id"] == new] == [True]
            compared = (await c.get(f"/api/s/{url_id}/compare", params={"with": new})).json()
            assert sorted((compared["before"]["imported"], compared["after"]["imported"])) == [False, True]
            assert compared["findings"]["totals"]["unchanged"] and not compared["findings"]["totals"]["appeared"]
            # The original goes: the domain is one nobody scanned here.
            monkeypatch.setattr(settings, "example_scan_domain", domain)
            assert (await c.get("/api/example-scan")).json()["url_id"] == url_id
            assert (await db.find_recent_scan_for_domain(domain, None))["url_id"] == url_id
            await c.delete(f"/api/s/{url_id}")
            assert await db.find_recent_scan_for_domain(domain, None) is None
            assert (await c.get("/api/example-scan")).json()["url_id"] == "demo"
            assert await db.last_scan_created_at() is None
    asyncio.run(go())


def test_the_values_shared_by_the_scans_say_which_come_from_a_file(base):
    url_id, data = base
    other = forge(data, lambda records: records[0].update(domain="other-site.example"))

    async def go():
        async with _client() as c:
            new = (await _import(c, other)).json()["url_id"]
            found = (await c.get(f"/api/s/{url_id}/elsewhere")).json()
            assert found["values"] and all(s["imported"] and s["url_id"] == new for v in found["values"] for s in v["scans"])
            back = (await c.get(f"/api/s/{new}/elsewhere")).json()
            assert back["values"] and not any(s["imported"] for v in back["values"] for s in v["scans"])
            email = (await c.get(f"/api/s/{url_id}")).json()["results"]["emails"][0]["value"]
            said = (await c.post("/api/search", json={"q": email})).json()["values"][0]["scans"]
            assert {s["url_id"]: s["imported"] for s in said} == {url_id: False, new: True}
    asyncio.run(go())


def test_it_is_kept_and_deleted_like_any_scan(base, monkeypatch):
    from datetime import datetime, timedelta, timezone
    url_id, data = base
    monkeypatch.setattr(settings, "scan_retention_days", 3)

    async def rows(new):
        conn = await db.get_db()
        try:
            tables = ("jobs", "scan_urls", "scan_favicons", "scan_captures", "scan_pages_range", "scan_index", "scan_pages_fts")
            return {t: (await (await conn.execute(f"SELECT COUNT(*) FROM {t} WHERE url_id = ?", (new,))).fetchone())[0]
                    for t in tables}
        finally:
            await conn.close()

    async def go():
        async with _client() as c:
            for how in ("deleted", "expired"):
                new = (await _import(c, data)).json()["url_id"]
                ends = datetime.fromisoformat((await db.get_job_head(new))["expires_at"].replace("Z", "+00:00"))
                assert abs(ends - datetime.now(timezone.utc) - timedelta(days=3)) < timedelta(minutes=1)
                assert all((await rows(new)).values())
                if how == "deleted":
                    assert (await c.delete(f"/api/s/{new}")).status_code == 200
                else:
                    await db.expire_job_now(new)
                    await db.delete_expired_jobs()
                assert not any((await rows(new)).values()), how
            assert all((await rows(url_id)).values())
    asyncio.run(go())


def test_an_imported_scan_can_be_written_again_and_says_so(base):
    url_id, data = base

    async def go():
        async with _client() as c:
            new = (await _import(c, data)).json()["url_id"]
            r = await c.get(f"/api/s/{new}/export.waytrace")
            assert r.headers["content-type"] == "application/gzip" and "content-encoding" not in r.headers
            assert r.headers["content-disposition"].endswith('.waytrace"') and int(r.headers["content-length"]) == len(r.content)
            again = (await _import(c, r.content)).json()["url_id"]
            one, two = [(await c.get(f"/api/s/{i}")).json() for i in (new, again)]
            assert one["results"] == two["results"]
            assert two["meta"]["imported"]["again"] is True
            assert two["meta"]["imported"]["sha256"] == r.headers["x-waytrace-checksum"]
    asyncio.run(go())


def test_personal_data_stay_out_where_the_instance_leaves_them_out(base, monkeypatch):
    _, data = base

    def edit(records):
        captures = sum(len(r["rows"]) for r in records if r["record"] == "captures")
        assert captures
        at = max(i for i, r in enumerate(records) if r["record"] == "findings") + 1
        records.insert(at, {"record": "findings", "category": "usernames",
                            "items": [{"value": "jdoe", "source": "path", "first_seen": "2015-01", "occurrences": 1, "pages": "1"}]})
        records[1]["meta"]["categories_searched"].append("usernames")
    forged = forge(data, edit)

    async def kept():
        async with _client() as c:
            new = (await _import(c, forged)).json()["url_id"]
            job = (await c.get(f"/api/s/{new}")).json()
            return (len(job["results"]["usernames"]), job["meta"]["imported"]["not_kept"],
                    "usernames" in job["meta"]["categories_searched"])
    monkeypatch.setattr(settings, "personal_data_categories", False)
    assert asyncio.run(kept()) == (0, {"usernames": 1}, False)
    monkeypatch.setattr(settings, "personal_data_categories", True)
    assert asyncio.run(kept()) == (1, {}, True)


def test_a_scan_from_before_captures_and_inventories_goes_through(base):
    """What 2.x stored: no table of captures, no inventory, one link a value."""
    async def go():
        from datetime import datetime, timedelta, timezone
        now = datetime.now(timezone.utc)
        await db.save_job(url_id="an-old-scan-of-2-point-4", domain="old.example", client_ip=None, created_at=now,
                          expires_at=now + timedelta(days=1), completed_at=now, status="completed",
                          meta={"domain": "old.example", "snapshots_analyzed": 4, "pages_scraped": 3, "quality": "x"},
                          results={"emails": [{"value": "a@old.example", "first_seen": "2010-01", "last_seen": "2011-02",
                                               "occurrences": 2, "source_page_id": 1, "presence": "removed",
                                               "source_url": "https://web.archive.org/web/20100102030405/http://old.example/"}],
                                   "highlights": []})
        out = io.BytesIO()
        made = await scan_archive.write("an-old-scan-of-2-point-4", out)
        assert made["counts"] == {"captures": None, "findings": 1, "addresses": None, "icons": 0, "pages": 0}
        assert made["left_out"] == 1            # a field of meta nothing knows any more
        out.seek(0)
        async with _client() as c:
            new = (await _import(c, out.getvalue())).json()["url_id"]
            job = (await c.get(f"/api/s/{new}")).json()
            assert "pages" not in job and job["results"]["emails"][0]["value"] == "a@old.example"
            assert job["meta"]["imported"]["left_out"] == 1
            urls = (await c.get(f"/api/s/{new}/urls")).json()
            assert urls["available"] is False and urls["reason"] == "not_recorded"
            assert (await c.get(f"/api/s/{new}/changes")).json()["available"] is False
    asyncio.run(go())


def test_what_is_new_in_a_scan_goes_through_and_a_file_of_format_1_still_opens(base):
    """The host of a route, an account only cited, the note of a file read
    beside the pages, the captures they took: written and read back, nothing
    left out. A file written before them opens as it did."""
    _, data = base

    async def go():
        from datetime import datetime, timedelta, timezone
        now, seen = datetime.now(timezone.utc), {"first_seen": "2020-01", "last_seen": "2020-02", "occurrences": 1}
        results = {"endpoints": [{"path": "/v2/users", "host": "api.new.example", **seen}],
                   "assets": [{"path": "/backup/db.sql.gz", "type": "archive", "host": "files.new.example", **seen}],
                   "auth_providers": [{"platform": "auth0", "tenant": "acme", "host": "acme.eu.idp.example", **seen}],
                   "job_boards": [{"platform": "lever", "slug": "other", "cited": True, **seen}],
                   "highlights": []}
        meta = {"domain": "new.example", "snapshots_analyzed": 4, "pages_scraped": 3, "pages_missing": 1, "index_partial": "interrupted",
                "site_files": {"files": 1, "read": {"script": 1}, "captures": 2}}
        await db.save_job(url_id="a-scan-with-what-is-new", domain="new.example", client_ip=None, created_at=now, expires_at=now + timedelta(days=1),
                          completed_at=now, status="completed", meta=meta, results=results)
        out = io.BytesIO()
        made = await scan_archive.write("a-scan-with-what-is-new", out)
        assert made["left_out"] == 0
        assert json.loads(gzip.decompress(out.getvalue()).split(b"\n")[0])["format"] == scan_archive.FORMAT
        async with _client() as c:
            new = (await _import(c, out.getvalue())).json()["url_id"]
            job = (await c.get(f"/api/s/{new}")).json()
            assert job["meta"]["imported"]["left_out"] == 0
            assert {k: job["meta"][k] for k in ("pages_missing", "index_partial")} == {"pages_missing": 1, "index_partial": "interrupted"}
            assert job["meta"]["site_files"]["captures"] == 2
            assert [job["results"][c][0]["host"] for c in ("endpoints", "assets", "auth_providers")] == ["api.new.example", "files.new.example", "acme.eu.idp.example"]
            assert job["results"]["job_boards"][0]["cited"] is True
            old = (await _import(c, forge(data, lambda records: records[0].update(format=1))))
            assert old.status_code == 200, old.text
    asyncio.run(go())
    file = ["https://new.example/js/app.js", [["20200101000000", "file"], ["20200102000000", "same", "20200101000000", None]]]
    assert schema.note_fits(file)


def test_a_scan_of_both_archives_goes_through(base):
    _, data = base

    def edit(records):
        records[1]["meta"].update(source="both", sources=["wayback", "commoncrawl"], commoncrawl={"available": True, "selected": 3})
        rows = next(r for r in records if r["record"] == "captures")["rows"]
        rows[0][2] = f"https://index.commoncrawl.org/CC-MAIN-2015-06-index?url=x&output=json&from={rows[0][0]}"

    async def go():
        async with _client() as c:
            new = (await _import(c, forge(data, edit))).json()["url_id"]
            conn = await db.get_db()
            row = await (await conn.execute("SELECT source FROM jobs WHERE url_id = ?", (new,))).fetchone()
            await conn.close()
            assert row[0] == "both"
    asyncio.run(go())
