"""The captures of a scan are stored with it, served with it, and leave with it.

The table the ``pages`` of the findings number (test_captures_per_value.py)
has a row of its own in the database, so the listings of scans do not carry
it. Checked here on a real database and the real routes, command line
included, along with what a scan saved before the table existed answers.
"""
from __future__ import annotations

import csv
import io
import json
from datetime import datetime, timedelta, timezone

import pytest
from httpx import ASGITransport, AsyncClient

import db
from config import settings
from services.extractor import extract_all, finalize
from services.extractor.captures import pack_table, table_json
from tests.test_captures_per_value import BOB, D, JANE, page_of, read


def _one(results: dict, category: str, **fields) -> dict:
    return next(e for e in results[category] if all(e.get(k) == v for k, v in fields.items()))


@pytest.fixture
async def client(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "database_url", str(tmp_path / "wt.db"))
    await db.init_db(settings.database_url)
    from main import app
    from store import store
    await store._reset_for_tests()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c
    await store._reset_for_tests()


async def _store(url_id: str, results: dict, table: list | None, days: int = 14) -> None:
    now = datetime.now(timezone.utc)
    await db.save_job(url_id=url_id, domain=D, client_ip=None, created_at=now, completed_at=now,
                      expires_at=now + timedelta(days=days), status="completed",
                      meta={"domain": D, "pages_scraped": 3}, results=results,
                      captures=pack_table(table) if table is not None else None)


def _sample() -> tuple[dict, list]:
    return read([page_of("2012", f"https://www.{D}/contact", JANE), page_of("2014", f"https://www.{D}/équipe", BOB),
                  page_of("2018", f"https://www.{D}/contact", JANE),
                  {**page_of("2011", f"https://vieux.{D}/"), "html": None}])


@pytest.mark.anyio
@pytest.mark.parametrize("encoding", ["identity", "gzip"])
async def test_the_scan_answers_with_its_captures(client, encoding):
    results, table = _sample()
    await _store("new", results, table)
    r = await client.get("/api/s/new", headers={"Accept-Encoding": encoding})
    assert r.headers.get("content-encoding") == ("gzip" if encoding == "gzip" else None) or len(r.content) < 1024
    body = r.json()
    assert body["pages"] == table and body["pages"][1][1].endswith("/équipe")
    assert _one(body["results"], "emails", value=JANE)["pages"] == "1,3"
    assert list(body).index("pages") == list(body).index("results") + 1


@pytest.mark.anyio
async def test_a_scan_saved_before_has_neither_and_every_export_works(client):
    old = {"emails": [{"value": JANE, "first_seen": "2012-01", "last_seen": "2018-01", "occurrences": 2,
                       "source_url": "https://web.archive.org/web/20120101000000/https://x/", "source_page_id": 7}]}
    await _store("old", old, None)
    body = (await client.get("/api/s/old")).json()
    assert "pages" not in body and "pages" not in body["results"]["emails"][0]
    assert "pages" not in (await client.get("/api/s/old/export.json")).json()
    head, line = [json.loads(x) for x in (await client.get("/api/s/old/export.jsonl")).text.splitlines()]
    assert head["pages"] is None and line["pages"] is None and line["last_source_url"] is None
    rows = list(csv.DictReader(io.StringIO((await client.get("/api/s/old/export.csv")).text)))
    assert rows[0]["source"].startswith("https://web.archive.org/") and rows[0]["occurrences"] == "2"
    assert rows[0]["last_source"] == rows[0]["captures"] == ""
    html = await client.get("/api/s/old/export.html")
    assert html.status_code == 200 and '"pages": [[' not in html.text


@pytest.mark.anyio
async def test_the_exports_carry_the_captures(client):
    results, table = _sample()
    await _store("new", results, table)
    report = (await client.get("/api/s/new/export.json")).json()
    assert report["pages"] == table
    head, *lines = [json.loads(x) for x in (await client.get("/api/s/new/export.jsonl")).text.splitlines()]
    # Every line after the first is still a finding, as readers were told.
    assert head["pages"] == table and {x["record"] for x in lines} == {"finding"} and head["findings"] == len(lines)
    jane = next(x for x in lines if x["value"] == JANE)
    last = f"https://web.archive.org/web/20180000000000/https://www.{D}/contact"
    assert jane["pages"] == "1,3" and jane["last_source_url"] == last and "pages" not in jane["attrs"]
    text = (await client.get("/api/s/new/export.csv")).text
    assert text.splitlines()[0].split(",")[6:12] == ["last_source", "captures", "presence", "presence_at", "proof", "property"]
    rows = {r["value"]: r for r in csv.DictReader(io.StringIO(text))}
    assert (rows[JANE]["last_source"], rows[JANE]["captures"]) == (last, "2")
    assert (rows[f"vieux.{D}"]["last_source"], rows[f"vieux.{D}"]["captures"]) == ("", "0")
    html = (await client.get("/api/s/new/export.html")).text
    assert f'"pages": {json.dumps(table, ensure_ascii=False)}' in html


@pytest.mark.anyio
async def test_the_command_line_writes_the_same_files(client):
    import waytrace
    results, table = _sample()
    await _store("new", results, table)
    report = (await client.get("/api/s/new/export.json")).json()
    written = b"".join(waytrace.render(report, "csv")).decode("utf-8")
    # The file a browser downloads opens with the mark of UTF-8; a pipe does not.
    assert "\ufeff" + written == (await client.get("/api/s/new/export.csv")).text
    assert json.loads(b"".join(waytrace.render(report, "json")))["pages"] == table
    assert json.loads(next(iter(waytrace.render(report, "jsonl"))))["pages"] == table
    assert '"pages": [["2012' in b"".join(waytrace.render(report, "html")).decode("utf-8")


@pytest.mark.anyio
async def test_the_exports_say_whether_a_value_is_still_there_and_on_what_proof(client):
    pages = [page_of("20150101", f"https://www.{D}/contact", JANE), page_of("20180314", f"https://www.{D}/contact", "x"),
             page_of("20190101", f"https://www.{D}/equipe", BOB)]
    results, table = extract_all(pages, D), read(pages)[1]
    gone = f"https://web.archive.org/web/20200101000000/https://www.{D}/equipe"
    _one(results, "emails", value=BOB).update(presence="page_gone", presence_at="2020-01-01", proof=gone, unread=2)
    await _store("new", results, table)
    proof = f"https://web.archive.org/web/20180314000000/https://www.{D}/contact"
    rows = {r["value"]: r for r in csv.DictReader(io.StringIO((await client.get("/api/s/new/export.csv")).text))}
    assert [rows[JANE][k] for k in ("presence", "presence_at", "proof")] == ["removed", "2018-03-14", proof]
    assert [rows[BOB][k] for k in ("presence", "presence_at", "proof")] == ["page_gone", "2020-01-01", gone]
    lines = {x["value"]: x for x in map(json.loads, (await client.get("/api/s/new/export.jsonl")).text.splitlines()[1:])}
    assert [lines[JANE][k] for k in ("presence", "presence_at", "proof_url", "unread")] == [
        "removed", "2018-03-14", proof, None]
    assert [lines[BOB][k] for k in ("presence", "proof_url", "unread")] == ["page_gone", gone, 2]
    assert not {"presence_at", "proof", "unread"} & set(lines[BOB]["attrs"])
    # The JSON keeps what the scan wrote: the number of a capture it read.
    assert _one((await client.get("/api/s/new/export.json")).json()["results"], "emails", value=JANE)["proof"] == 2


async def _rows(table: str) -> list[str]:
    conn = await db.get_db()
    try:
        return [r[0] for r in await (await conn.execute(f"SELECT url_id FROM {table}")).fetchall()]
    finally:
        await conn.close()


@pytest.mark.anyio
async def test_the_captures_leave_with_their_scan(client):
    results, table = _sample()
    await _store("gone", results, table)
    await _store("kept", results, table)
    await _store("late", results, table, days=-1)
    assert (await client.delete("/api/s/gone")).status_code == 200
    assert sorted(await _rows("scan_captures")) == ["kept", "late"]
    assert await db.delete_expired_jobs() == 1
    assert await _rows("scan_captures") == ["kept"]
    assert (await client.get("/api/s/kept")).json()["pages"] == table


@pytest.mark.anyio
async def test_the_listings_of_scans_do_not_carry_them(client):
    results, table = _sample()
    await _store("new", results, table)
    for answer in (await client.get("/api/local-scans"), await client.get("/api/s/new/comparable")):
        assert answer.status_code == 200 and "contact" not in answer.text
    assert "captures" not in await db.get_job_head("new")


@pytest.mark.anyio
async def test_a_database_from_before_gains_the_table_and_keeps_its_scans(tmp_path):
    path = str(tmp_path / "old.db")
    await db.init_db(path)
    await _store("old", {"emails": []}, None)
    conn = await db.get_db()
    await conn.execute("DROP TABLE scan_captures")
    await conn.execute("PRAGMA user_version = 25")
    await conn.commit()
    await conn.close()
    for _ in range(2):          # and a second start changes nothing
        await db.init_db(path)
        raw = await db.get_job_raw("old")
        assert raw["captures"] is None and raw["results"] == b'{"emails": []}'
    await _store("new", {"emails": []}, [["20120101000000", "https://x/", None]])
    assert json.loads(table_json((await db.get_job_raw("new"))["captures"])) == [["20120101000000", "https://x/", None]]


def test_a_scan_that_has_just_ended_shows_them_before_it_is_saved():
    from routers.public import _live_to_payload
    live = {"url_id": "u1", "domain": D, "status": "completed", "created_at": "2026-12-22T05:00:00Z", "id": "j1",
            "results": {"emails": []}, "pages": None}
    assert "pages" not in _live_to_payload(live)
    assert _live_to_payload({**live, "pages": [["2012", "https://x/", None]]})["pages"] == [["2012", "https://x/", None]]


def test_the_preview_of_a_running_scan_has_no_numbers():
    from routers.scan import _live_preview
    accum = finalize.new_accum()
    finalize.process_page(page_of("2012", f"https://www.{D}/", JANE), D, accum, None)
    top = _live_preview(accum, None)["emails"]["top"][0]
    assert top["value"] == JANE and "pages" not in top and "source_page_id" not in top
