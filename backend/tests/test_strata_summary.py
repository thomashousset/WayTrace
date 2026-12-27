"""A scan's history in a few hundred numbers (services/strata.py).

The page of a running scan draws the site from what has been read so far, and
the list of scans shows the outline of each one. Both are given counts of
values per pair of months, never the values, and the months are grouped when
there are too many pairs, so the answer stays small on any scan.
"""
import asyncio
import json
import os
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

import db
from config import settings
from main import app
from services import strata
from store import store


@pytest.fixture
def anyio_backend():
    return "asyncio"


def test_values_are_counted_by_first_and_last_month():
    out = strata.summary([("2004-03", "2005-01"), ("2004-03", "2005-01"), ("2004-05", "2004-05")], 100)
    assert out == {"from": "2004-03", "to": "2005-01", "step": 1, "rows": [[0, 10, 2], [2, 2, 1]]}


def test_what_has_no_date_is_left_out_and_a_missing_end_is_the_start():
    out = strata.summary([(None, None), ("", ""), ("n/a", "2010-01"), ("2010-13", None), (12, 13),
                          ("2010-02", None), ("2011-01", "2010-06")], 100)
    assert out["rows"] == [[0, 0, 1], [11, 11, 1]]
    assert strata.summary([(None, None)], 100) is None


def test_a_large_history_is_grouped_until_it_fits():
    spans = [(f"{2000 + i // 12:04d}-{i % 12 + 1:02d}", f"{2010 + j // 12:04d}-{j % 12 + 1:02d}")
             for i in range(0, 100, 3) for j in range(0, 100, 3)]
    out = strata.summary(spans, 200)
    assert out["step"] in (3, 6, 12) and len(out["rows"]) <= 200
    # Grouped, not dropped, and still between the same two months.
    assert sum(n for _, _, n in out["rows"]) == len(spans)
    assert (out["from"], out["to"]) == ("2000-01", "2018-04")
    assert len(json.dumps(strata.summary(spans * 50, 200))) < 4000


def test_a_yearly_cell_is_a_calendar_year():
    spans = [("2009-11", "2010-02")] + [(f"2010-{m:02d}", "2010-12") for m in range(1, 13)]
    out = strata.summary(spans, 2)
    assert out["step"] == 12 and out["rows"] == [[0, 1, 1], [1, 1, 12]]


def test_the_period_to_read_is_known_before_any_value():
    assert strata.live({}, None, ("2004-03", "2025-06")) == {
        "from": "2004-03", "to": "2025-06", "step": 1, "rows": []}


def test_a_value_both_archives_hold_is_one_value_over_both_spans():
    ours = {"emails": {"a": {"first_seen": "2012-01", "last_seen": "2014-01"}}}
    theirs = {"emails": {"a": {"first_seen": "2010-01", "last_seen": "2013-01"},
                         "b": {"first_seen": "2011-01", "last_seen": "2011-01"}}}
    out = strata.live(ours, theirs)
    assert (out["from"], out["to"]) == ("2010-01", "2014-01")
    assert out["rows"] == [[0, 48, 1], [12, 12, 1]]


def test_highlights_are_not_values():
    out = strata.stored({"emails": [{"value": "a@b.example", "first_seen": "2012-01", "last_seen": "2012-03"}],
                         "highlights": [{"text": "x", "first_seen": "1999-01"}]})
    assert out == {"from": "2012-01", "to": "2012-03", "step": 1, "rows": [[0, 2, 1]]}


# --- through the application -------------------------------------------------

@pytest_asyncio.fixture
async def client(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "database_url", str(tmp_path / "wt.db"))
    monkeypatch.setattr(settings, "max_active_per_ip", 50)
    await store._reset_for_tests()
    await db.init_db(settings.database_url)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c
    await store._reset_for_tests()
    db._db_path = None


async def _poll(client, url_id, until, tries=400):
    for _ in range(tries):
        body = (await client.get(f"/api/s/{url_id}")).json()
        if until(body):
            return body
        await asyncio.sleep(0.02)
    raise AssertionError(f"scan never reached the expected state, last answer: {body}")


@pytest.mark.anyio
async def test_a_running_scan_can_be_drawn_and_a_finished_one_keeps_its_outline(client, monkeypatch):
    import routers.scan as scan_module
    first, rest = asyncio.Event(), asyncio.Event()

    async def _scrape(selected, job_id, on_page=None, stats=None, deadline=None):
        await first.wait()
        out = []
        for i, snap in enumerate(selected):
            page = {**snap, "error": None,
                    "html": f"<html><body><a href='mailto:p{i}@drawn.example.com'>x</a></body></html>"}
            await on_page(page)
            out.append(page)
        await rest.wait()
        return out

    async def _no_favicons(*a, **k):
        return 0
    monkeypatch.setattr(scan_module, "scrape_snapshots", _scrape)
    monkeypatch.setattr(scan_module, "hash_favicons", _no_favicons)

    selected = [{"timestamp": f"20{10 + i % 15:02d}0301000000", "url": f"http://drawn.example.com/p{i}"}
                for i in range(30)]
    url_id = (await client.post("/api/scan", json={
        "domain": "drawn.example.com", "selected_snapshots": selected})).json()["url_id"]
    try:
        # The pages are chosen and none is read: a period, no value.
        bare = (await _poll(client, url_id, lambda b: b.get("live_history")))["live_history"]
        assert (bare["from"], bare["to"], bare["rows"]) == ("2010-03", "2024-03", [])
        # Handed its captures, the scan listed none itself.
        assert bare["pages"] == 30 and bare["captures"] is None
        first.set()
        body = await _poll(client, url_id, lambda b: (b.get("live_history") or {}).get("rows"))
        assert body["status"] == "running"
        # The drawing and the counts are of the same pages.
        assert sum(n for _, _, n in body["live_history"]["rows"]) == sum(body["live_counts"].values())
        assert (body["live_history"]["from"], body["live_history"]["to"]) == ("2010-03", "2024-03")
    finally:
        first.set()
        rest.set()
    done = await _poll(client, url_id, lambda b: b["status"] in ("completed", "failed"))
    assert done["status"] == "completed"
    kept = done["meta"]["strata"]
    assert sum(n for _, _, n in kept["rows"]) == done["meta"]["total_findings"]
    # "completed" is said before the row is written: wait for the row.
    for _ in range(400):
        row = next(s for s in (await client.get("/api/local-scans")).json()["scans"] if s["url_id"] == url_id)
        if row["status"] == "completed":
            break
        await asyncio.sleep(0.02)
    assert row["strata"] == kept and (row["first"], row["last"]) == ("2010-03", "2024-03")


@pytest.mark.anyio
async def test_a_scan_from_before_the_outline_is_listed_without_one(client):
    now = datetime.now(timezone.utc)
    await db.save_job(url_id="old", domain="old.example.com", client_ip="9.9.9.9", created_at=now,
                      expires_at=now + timedelta(days=7), status="completed", results={},
                      meta={"total_findings": 4, "pages_scraped": 2, "date_first_seen": "2016-02",
                            "date_last_seen": "2021-09"})
    await db.save_job(url_id="bad", domain="bad.example.com", client_ip="9.9.9.9", created_at=now,
                      expires_at=now + timedelta(days=7), status="failed", results=None,
                      meta={"strata": "not an outline", "date_first_seen": 2016})
    rows = {s["url_id"]: s for s in (await client.get("/api/local-scans")).json()["scans"]}
    assert rows["old"]["strata"] is None and rows["old"]["first"] == "2016-02"
    assert rows["bad"]["strata"] is None and rows["bad"]["first"] is None
