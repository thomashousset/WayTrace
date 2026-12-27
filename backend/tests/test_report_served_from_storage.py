"""A stored report is answered from its stored bytes, and its exports are streamed.

Measured through the application on a synthetic 6 MB report (20 000 findings):
one view held the event loop for 157 ms (the results parsed out of the row,
walked by the framework, serialised again, then compressed), a search 13 ms
and a deletion 16 ms, both for having read and parsed the whole results to
look at two fields. The JSON export built 7.4 MB in one piece there too.

Now: 4 ms for the view, nothing measurable for the search and the deletion.
What these tests pin down is that the answers themselves did not change.
"""
import csv
import gzip
import io
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

import db
from config import settings
from main import app
from routers import public
from store import store


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest_asyncio.fixture
async def client(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "database_url", str(tmp_path / "wt.db"))
    await store._reset_for_tests()
    await db.init_db(settings.database_url)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c
    await store._reset_for_tests()
    db._db_path = None


RESULTS = {
    "emails": [
        {"value": "zoé@société.example", "first_seen": "2019-03", "last_seen": "2024-06",
         "occurrences": 4, "source_url": "https://web.archive.org/web/2019/http://ex.com/"},
        {"value": "=cmd|' /C calc'!A0", "first_seen": "2020-01", "last_seen": "2020-01", "occurrences": 1},
    ],
    "phones": [],
    "subdomains": [{"value": "api.ex.com", "first_seen": "2018-01", "last_seen": "2021-01",
                    "nested": {"deep": ["a", {"b": None}], "quote": 'he said "hi"\n'}}],
    "highlights": [],
}
META = {"domain": "ex.com", "pages_scraped": 12, "pages_indexed": 12, "search_partial": False,
        "note": "café   séparateur"}


async def _store(url_id="report1", *, results=RESULTS, meta=META, status="completed", days=7):
    now = datetime.now(timezone.utc)
    await db.save_job(url_id=url_id, domain="ex.com", client_ip="9.9.9.9", created_at=now,
                      expires_at=now + timedelta(days=days), status=status, meta=meta,
                      results=results, completed_at=now)


# --- the report ---------------------------------------------------------------

@pytest.mark.anyio
async def test_the_report_is_the_same_document_as_before(client):
    await _store()
    r = await client.get("/api/s/report1")
    assert r.status_code == 200 and r.headers["content-type"] == "application/json"
    # What the route answered before: the public view of the parsed row.
    row = await db.get_job_by_url_id("report1")
    expected = {**public._public_view(row), "owned": False, "can_publish": True}
    assert r.json() == expected
    assert list(r.json()) == list(expected)                 # and in the same order
    assert "client_ip" not in r.text and "user_id" not in r.text


@pytest.mark.anyio
async def test_the_results_are_not_parsed_to_answer(client, monkeypatch):
    await _store()
    await db.index_scan_pages("report1", [("20200101000000", "http://ex.com/", "hello world")])
    parsed = []
    monkeypatch.setattr(db, "_row_to_job", lambda row: parsed.append(1) or {})
    assert (await client.get("/api/s/report1")).status_code == 200
    assert (await client.get("/api/s/report1/search?q=hello")).json()["count"] == 1
    assert (await client.delete("/api/s/report1")).status_code == 200
    assert parsed == []
    assert (await client.get("/api/s/report1")).status_code == 404


@pytest.mark.anyio
async def test_the_exception_text_of_a_failed_scan_stays_out_of_the_answer(client):
    await _store("failed1", status="failed", results=None,
                 meta={"domain": "ex.com", "error": "unexpected",
                       "error_detail": "RuntimeError: /srv/app/secret.py line 3"})
    body = (await client.get("/api/s/failed1")).json()
    assert body["status"] == "failed" and body["results"] is None
    assert body["meta"] == {"domain": "ex.com", "error": "unexpected"}


@pytest.mark.anyio
async def test_a_scan_with_neither_meta_nor_results_is_still_a_document(client):
    await _store("bare", meta=None, results=None, status="failed")
    body = (await client.get("/api/s/bare")).json()
    assert body["meta"] is None and body["results"] is None and body["can_publish"] is True


@pytest.mark.anyio
async def test_the_report_is_compressed_once_and_only_when_asked(client):
    await _store("big", results={"emails": [{"value": f"person{i}@ex.com"} for i in range(500)]})
    async with client.stream("GET", "/api/s/big", headers={"Accept-Encoding": "gzip"}) as r:
        raw = b"".join([chunk async for chunk in r.aiter_raw()])
        assert r.headers["content-encoding"] == "gzip"
        assert "accept-encoding" in r.headers["vary"].lower()
    plain = gzip.decompress(raw)                            # one layer, not two
    assert len(raw) < len(plain) / 3
    assert len(json.loads(plain)["results"]["emails"]) == 500

    async with client.stream("GET", "/api/s/big", headers={"Accept-Encoding": "identity"}) as r:
        identity = b"".join([chunk async for chunk in r.aiter_raw()])
        assert "content-encoding" not in r.headers
    assert identity == plain


@pytest.mark.anyio
async def test_expired_and_unknown_scans_answer_as_before(client):
    await _store("old", days=-1)
    assert (await client.get("/api/s/old")).status_code == 410
    assert (await client.get("/api/s/old/search?q=x")).status_code == 410
    assert (await client.get("/api/s/old/export.json")).status_code == 410
    assert (await client.get("/api/s/old/export.csv")).status_code == 410
    assert (await client.get("/api/s/old/export.html")).status_code == 410
    for path in ("", "/search?q=x", "/export.json", "/export.csv", "/export.html"):
        assert (await client.get(f"/api/s/nope{path}")).status_code == 404


def test_the_body_builder_keeps_field_order_and_handles_no_extra():
    job = {"url_id": "u", "domain": "ex.com", "status": "completed", "created_at": "c",
           "expires_at": "e", "completed_at": "d", "is_published": 0, "published_at": None,
           "meta": {"a": 1, "error_detail": "x"}, "user_id": 7, "results": b'{"emails": []}'}
    body, compressed = public._stored_scan_body(job, {"owned": True}, False)
    assert not compressed
    assert list(json.loads(body)) == [*public._PUBLIC_FIELDS, "owned"]
    assert json.loads(body)["meta"] == {"a": 1}
    bare, _ = public._stored_scan_body({**job, "results": None}, {}, False)
    assert json.loads(bare)["results"] is None and "user_id" not in json.loads(bare)


# --- the exports ---------------------------------------------------------------

def _old_json_export(url_id, row, exported_at):
    return json.dumps({
        "tool": "WayTrace", "domain": row.get("domain"), "url_id": url_id,
        "exported_at": exported_at, "completed_at": row.get("completed_at"),
        "meta": public._public_meta(row.get("meta")), "results": row.get("results") or {},
    }, ensure_ascii=False, indent=2)


@pytest.mark.anyio
@pytest.mark.parametrize("results", [
    RESULTS, {}, None, {"emails": []}, {"emails": [], "phones": [{"value": "+33 1"}]},
    {"only": [{"value": "é"}]},
], ids=["full", "empty", "none", "one-empty", "two", "accent"])
async def test_the_json_export_is_the_same_text_as_before(client, results):
    await _store("exp", results=results)
    r = await client.get("/api/s/exp/export.json")
    assert r.status_code == 200
    assert r.headers["content-type"] == "application/json; charset=utf-8"
    assert re.fullmatch(r'attachment; filename="waytrace-ex\.com-\d{4}-\d\d-\d\d\.json"',
                        r.headers["content-disposition"])
    exported_at = json.loads(r.text)["exported_at"]
    assert r.text == _old_json_export("exp", await db.get_job_by_url_id("exp"), exported_at)


def _old_csv_export(results):
    from services.extractor.item_values import item_value
    output = io.StringIO()
    writer = csv.writer(output)
    # The last columns came later: a scan saved before them leaves seven of them empty.
    writer.writerow(["category", "value", "first_seen", "last_seen", "occurrences", "source",
                     "last_source", "captures", "presence", "presence_at", "proof", "property",
                     "absent_before_at", "absent_before_url"])
    for cat in sorted(results):
        items = results[cat]
        if not isinstance(items, list):
            continue
        for item in items:
            if not isinstance(item, dict):
                continue
            value = item_value(cat, item)
            if value is None:
                continue
            writer.writerow([public._csv_safe(c) for c in (
                cat, value, item.get("first_seen", ""), item.get("last_seen", ""),
                item.get("occurrences", 1), item.get("source_url", ""), "", "", "", "", "", item.get("property"), "", "")])
    return output.getvalue()


@pytest.mark.anyio
async def test_the_csv_export_is_the_same_text_as_before_across_its_pieces(client, monkeypatch):
    monkeypatch.setattr(public, "_CSV_ROWS_PER_PIECE", 7)
    results = {**RESULTS, "emails": RESULTS["emails"] + [
        {"value": f"p{i}@ex.com", "first_seen": "2020-01", "last_seen": "2021-01", "occurrences": i}
        for i in range(40)]}
    await _store("exp", results=results)
    r = await client.get("/api/s/exp/export.csv")
    assert r.status_code == 200 and r.headers["content-type"] == "text/csv; charset=utf-8"
    # With the mark by which a spreadsheet reads it as UTF-8.
    assert r.text == "\ufeff" + _old_csv_export(results)
    assert r.text.count("\n") > 40 and "'=cmd|" in r.text       # still neutralised


@pytest.mark.anyio
async def test_the_exports_of_a_scan_without_results_are_empty_not_broken(client):
    await _store("exp", results=None, status="failed")
    assert json.loads((await client.get("/api/s/exp/export.json")).text)["results"] == {}
    assert (await client.get("/api/s/exp/export.csv")).text.removeprefix("\ufeff").strip() == \
        "category,value,first_seen,last_seen,occurrences,source,last_source,captures," \
        "presence,presence_at,proof,property,absent_before_at,absent_before_url"
    assert (await client.get("/api/s/exp/export.html")).status_code == 200


@pytest.mark.anyio
async def test_the_html_export_still_carries_the_findings(client):
    await _store("exp")
    r = await client.get("/api/s/exp/export.html")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/html")
    assert "api.ex.com" in r.text and "9.9.9.9" not in r.text


# --- the listing ---------------------------------------------------------------

@pytest.mark.anyio
async def test_the_listing_of_scans_can_be_paged_through(client):
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    for i in range(5):
        await db.save_job(url_id=f"u{i}", domain=f"site{i}.example.com", client_ip="9.9.9.9",
                          created_at=start + timedelta(minutes=i),
                          expires_at=datetime.now(timezone.utc) + timedelta(days=7),
                          status="completed", meta={}, results={})
    # The answer the interface reads is unchanged: a list under "scans".
    whole = (await client.get("/api/local-scans")).json()
    assert [s["url_id"] for s in whole["scans"]] == ["u4", "u3", "u2", "u1", "u0"]
    assert whole["next_before"] is None

    seen, before = [], None
    for _ in range(10):
        page = (await client.get("/api/local-scans", params={"limit": 2, **({"before": before} if before else {})})).json()
        seen += [s["url_id"] for s in page["scans"]]
        before = page["next_before"]
        if before is None:
            break
    assert seen == ["u4", "u3", "u2", "u1", "u0"]

    found = (await client.get("/api/local-scans", params={"q": "SITE3"})).json()
    assert [s["url_id"] for s in found["scans"]] == ["u3"]
