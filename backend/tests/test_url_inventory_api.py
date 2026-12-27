"""/api/s/{url_id}/urls and its exports: the URL inventory of a scan, read.

Same rules as every route under /api/s/: the url_id is the capability, an
unknown scan is a 404, an expired one a 410, and nothing is cached on the
way. The exports neutralise spreadsheet formulas like export.csv does.
"""
import csv
import io
import os
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

import db
from services import url_inventory
from store import store

D = "api.example"
NOW = datetime.now(timezone.utc)


def _row(ts, url, status="200", mime="text/html", digest="A"):
    return {"timestamp": ts, "url": url, "status": status, "mimetype": mime, "digest": digest}


ROWS = [
    _row("20100101000000", f"http://www.{D}/team"), _row("20120101000000", f"http://www.{D}/team", "404"),
    _row("20150101000000", f"http://{D}/docs/b.pdf", mime="application/pdf"),
    _row("20160101000000", f"http://{D}/docs/b.pdf", mime="application/pdf"),
    _row("20200101000000", f"https://{D}/.env", "404"),
    _row("20240101000000", f"https://{D}/"),
    _row("20240201000000", f"https://{D}/contact"),
    # Archived headers are whatever the site sent: this one is a formula.
    _row("20230101000000", f"https://{D}/odd", mime='=HYPERLINK("http://evil.example")'),
    _row("20230101000000", f"https://-dash.{D}/"),
    _row("20230101000000", f"https://{D}/with space"),
]


async def _seed(url_id, *, status="completed", expires=NOW + timedelta(days=1), inventory=True, meta=None):
    await db.save_job(url_id=url_id, domain=D, client_ip=None, created_at=NOW, expires_at=expires,
                      status=status, meta=meta or {}, results={})
    if inventory:
        inv = url_inventory.build(D, ROWS, 1000)
        url_inventory.attach_pages(inv, [{"url": f"https://{D}/", "timestamp": "20240101000000", "html": ""}])
        await db.save_scan_urls(url_id, 1, url_inventory.pack(inv))


@pytest_asyncio.fixture
async def client(tmp_path):
    from main import app
    await store._reset_for_tests()
    await db.init_db(str(tmp_path / "wt.db"))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c
    await store._reset_for_tests()
    db._db_path = None


@pytest.mark.asyncio
async def test_the_listing_pages_through_every_address(client):
    await _seed("scanA")
    r = await client.get("/api/s/scanA/urls", params={"limit": 4})
    assert r.status_code == 200
    body = r.json()
    assert body["available"] is True and body["total"] == 8 and len(body["items"]) == 4
    assert body["summary"]["addresses"] == 8
    seen = [i["address"] for i in body["items"]]
    while body["next_cursor"]:
        body = (await client.get("/api/s/scanA/urls",
                                 params={"limit": 4, "cursor": body["next_cursor"]})).json()
        seen += [i["address"] for i in body["items"]]
    assert len(seen) == len(set(seen)) == 8
    # First seen first, by default.
    assert seen[0] == f"{D}/team"


@pytest.mark.asyncio
async def test_each_address_carries_its_dates_its_state_and_its_two_links(client):
    await _seed("scanA")
    items = (await client.get("/api/s/scanA/urls", params={"state": "removed"})).json()["items"]
    assert [i["address"] for i in items] == [f"{D}/team"]
    team = items[0]
    assert team["first_seen"] == "2010-01-01" and team["last_seen"] == "2012-01-01"
    assert team["removed_by"] == "gone" and team["gone"]["status"] == 404
    assert team["first_capture_url"] == f"https://web.archive.org/web/20100101000000/http://www.{D}/team"
    assert team["last_capture_url"] == f"https://web.archive.org/web/20120101000000/http://www.{D}/team"
    home = (await client.get("/api/s/scanA/urls", params={"q": "contact"})).json()["items"][0]
    assert home["state"] == "live" and home["downloaded"] is False
    root = (await client.get("/api/s/scanA/urls", params={"downloaded": "true"})).json()["items"]
    assert [i["address"] for i in root] == [f"{D}/"]


@pytest.mark.asyncio
async def test_the_filters_and_sorts(client):
    await _seed("scanA")

    async def addresses(**params):
        r = await client.get("/api/s/scanA/urls", params=params)
        assert r.status_code == 200, r.text
        return [i["address"] for i in r.json()["items"]]
    assert await addresses(kind="document") == [f"{D}/docs/b.pdf"]
    assert await addresses(status="404") == [f"{D}/team", f"{D}/.env"]
    assert await addresses(status="4xx", sensitive="true") == [f"{D}/.env"]
    assert await addresses(state="never_ok,removed") == [f"{D}/team", f"{D}/.env"]
    assert await addresses(**{"from": "2015", "to": "2016-06"}) == [f"{D}/docs/b.pdf"]
    assert (await addresses(sort="-last_seen"))[0] == f"{D}/contact"
    assert (await addresses(sort="captures"))[-1] in (f"{D}/team", f"{D}/docs/b.pdf")


@pytest.mark.asyncio
@pytest.mark.parametrize("params", [
    {"state": "deleted"}, {"kind": "video"}, {"status": "4x4"}, {"from": "last year"},
    {"sort": "size"}, {"cursor": "abc"}, {"cursor": "-1"},
])
async def test_a_filter_that_means_nothing_is_refused(client, params):
    await _seed("scanA")
    r = await client.get("/api/s/scanA/urls", params=params)
    assert r.status_code == 422


@pytest.mark.asyncio
async def test_the_same_access_rules_as_the_report(client):
    await _seed("old", expires=NOW - timedelta(days=1))
    assert (await client.get("/api/s/nope/urls")).status_code == 404
    assert (await client.get("/api/s/old/urls")).status_code == 410
    assert (await client.get("/api/s/nope/urls.csv")).status_code == 404
    assert (await client.get("/api/s/old/urls.txt")).status_code == 410
    await _seed("scanA")
    r = await client.get("/api/s/scanA/urls")
    assert r.headers["cache-control"] == "no-store"
    assert r.headers["x-robots-tag"] == "noindex, nofollow, noarchive"
    assert r.headers["referrer-policy"] == "no-referrer"


@pytest.mark.asyncio
async def test_a_scan_without_an_inventory_says_why(client):
    await _seed("running", status="running", inventory=False)
    await _seed("before", inventory=False)
    await _seed("handed", inventory=False, meta={"urls": {"available": False, "reason": "no_index"}})
    for url_id, reason in (("running", "not_completed"), ("before", "not_recorded"), ("handed", "no_index")):
        body = (await client.get(f"/api/s/{url_id}/urls")).json()
        assert body["available"] is False and body["reason"] == reason and body["items"] == []
    r = await client.get("/api/s/handed/urls.csv")
    assert r.status_code == 404 and r.json()["detail"] == {"error": "no_inventory", "reason": "no_index"}


@pytest.mark.asyncio
async def test_the_csv_export_neutralises_formulas(client):
    await _seed("scanA")
    r = await client.get("/api/s/scanA/urls.csv")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    assert "attachment" in r.headers["content-disposition"] and ".urls.csv" in r.headers["content-disposition"]
    assert r.content.startswith("\ufeff".encode())
    rows = list(csv.DictReader(io.StringIO(r.content.decode("utf-8-sig"))))
    assert len(rows) == 8
    by_address = {row["address"].lstrip("'"): row for row in rows}
    assert by_address[f"{D}/odd"]["mimetypes"].startswith("'=")
    assert by_address[f"-dash.{D}/"]["address"].startswith("'-")
    team = by_address[f"{D}/team"]
    assert team["state"] == "removed" and team["gone_status"] == "404"
    assert team["statuses"] == "200:2010-01-01..2010-01-01(1) 404:2012-01-01..2012-01-01(1)"
    # The filters apply to the export too.
    only = await client.get("/api/s/scanA/urls.csv", params={"sensitive": "true"})
    assert len(list(csv.DictReader(io.StringIO(only.text)))) == 1


@pytest.mark.asyncio
async def test_the_plain_list_is_one_url_per_line(client):
    await _seed("scanA")
    r = await client.get("/api/s/scanA/urls.txt")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/plain")
    lines = r.text.splitlines()
    assert f"http://www.{D}/team" in lines and f"https://{D}/" in lines
    # A URL with a space in it would be two arguments to the next tool.
    assert not any(" " in line for line in lines) and len(lines) == 7
    assert all(line.startswith(("http://", "https://")) for line in lines)
    r = await client.get("/api/s/scanA/urls.txt", params={"state": "removed"})
    assert r.text == f"http://www.{D}/team\n"
