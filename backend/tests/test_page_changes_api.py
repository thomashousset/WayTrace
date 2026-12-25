"""/api/s/{url_id}/changes and its two companions: what changed on the pages of
a scan, from the scan itself to the answer."""
import asyncio
import json
import random
from datetime import datetime, timedelta, timezone

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

import db
from config import settings
from models import ScanConfig
from services import url_inventory
from services.extractor.captures import pack_table
from store import JobStore, store
from tests.fake_archive import FakeArchive, FakeResponse, quiet_scraper

D = "acme.example"
NOW = datetime.now(timezone.utc)
SCAN = "a1b2c3d4e5f6a7b8c9d0e1f2"
PAGE = f"http://www.{D}/team"

ALAIN, SOFIA, BOTH = f"alain@{D}", f"sofia@{D}", "Home\nOur team\n"


@pytest_asyncio.fixture
async def client(tmp_path):
    from main import app
    await store._reset_for_tests()
    await db.init_db(str(tmp_path / "wt.db"))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c
    await store._reset_for_tests()
    db._db_path = None


async def seed(url_id=SCAN, *, expires=NOW + timedelta(days=1), status="completed", texts=None, notes=None, meta=None,
                table=True, inventory=True):
    texts = texts or [BOTH + f"Alain Durand {ALAIN}\n12 March 2012", BOTH + f"Sofia Keller {SOFIA}\n13 March 2013"]
    rows = [[f"{2012 + i}0101000000", PAGE, None] for i in range(len(texts))]
    await db.save_job(
        url_id=url_id, domain=D, client_ip="9.9.9.9", created_at=NOW, expires_at=expires, status=status,
        meta={"text_lines": True, **(meta or {})}, captures=pack_table(rows) if table else None,
        results={"emails": [{"value": ALAIN, "pages": "1"}, {"value": SOFIA, "pages": "2"}, {"value": f"info@{D}", "pages": "1-2"}]})
    await db.index_scan_pages(url_id, [(ts, url, text) for (ts, url, _), text in zip(rows, texts) if text is not None])
    if inventory:
        packed = url_inventory.build(D, [
            {"timestamp": ts, "url": PAGE, "status": status_, "mimetype": "text/html", "digest": ts}
            for ts, status_ in (("20120101000000", "200"), ("20130101000000", "200"), ("20140101000000", "200"), ("20150101000000", "404"))], 100)
        packed["texts"] = notes or {}
        await db.save_scan_urls(url_id, 1, url_inventory.pack(packed))


async def _get(client, path="", **params):
    return await client.get(f"/api/s/{SCAN}/changes{path}", params=params)


@pytest.mark.asyncio
async def test_the_list_gives_the_page_its_dates_and_what_went(client):
    await seed()
    body = (await _get(client)).json()
    assert body["available"] is True and body["counts"]["changed"] == 1 and body["partial"] is False
    assert body["pages"] == [{"address": f"{D}/team", "captures": 2, "read": 2, "steps": [{
        "from": "20120101000000", "to": "20130101000000", "from_date": "2012-01-01", "to_date": "2013-01-01",
        "status": "changed", "removed": 1, "added": 1, "shared": {"removed": 0, "added": 0}, "share": body["pages"][0]["steps"][0]["share"],
        "set_aside": {"dates": 1}, "values": {"gone": 1, "new": 1}}]}]


@pytest.mark.asyncio
@pytest.mark.parametrize("address", [f"{D}/team", f"https://www.{D}/team", f"http://{D}:80/team?utm_source=x"])
async def test_a_page_is_asked_for_by_any_form_of_its_address(client, address):
    await seed()
    body = (await _get(client, "/page", address=address)).json()
    assert body["address"] == f"{D}/team"
    first, second = body["captures"]
    assert first["change"] == {"status": "first"} and first["n"] == 1
    assert second["change"]["gone"] == [f"Alain Durand {ALAIN}"] and second["change"]["new"] == [f"Sofia Keller {SOFIA}"]
    assert second["change"]["values"] == {"gone": 1, "new": 1}
    assert second["capture_url"] == f"https://web.archive.org/web/20130101000000/{PAGE}"
    assert body["archive"]["captures"] == 4 and body["archive"]["gone"]["status"] == 404


@pytest.mark.asyncio
async def test_two_captures_side_by_side_whichever_is_named_first(client):
    await seed()
    body = (await _get(client, "/diff", address=f"{D}/team", **{"from": "20130101000000", "to": "20120101000000"})).json()
    assert (body["from"]["date"], body["to"]["date"]) == ("2012-01-01", "2013-01-01")
    assert body["blocks"][0] == {"op": "same", "lines": ["Home", "Our team"]}
    assert [(r["op"], r["text"], r.get("set_aside")) for r in body["blocks"][1]["rows"]] == [
        ("removed", f"Alain Durand {ALAIN}", None), ("added", f"Sofia Keller {SOFIA}", None),
        ("removed", "12 March 2012", "dates"), ("added", "13 March 2013", "dates")]
    assert [v["value"] for v in body["values"]["gone"]] == [ALAIN] and [v["value"] for v in body["values"]["new"]] == [SOFIA]


@pytest.mark.asyncio
async def test_a_capture_without_its_text_is_said_and_nothing_is_said_of_the_rest(client):
    await seed(texts=[BOTH + "Alain Durand", None], meta={"search_partial": True})
    page = (await _get(client, "/page", address=PAGE)).json()
    assert (page["captures"][1]["text"], page["captures"][1]["why"], page["captures"][1]["change"]) == (None, "limit", None)
    body = (await _get(client, "/diff", address=PAGE, **{"from": "20120101000000", "to": "20130101000000"})).json()
    assert body["available"] is False and "blocks" not in body and "change" not in body
    assert (await _get(client)).json()["pages"] == []


@pytest.mark.asyncio
async def test_a_scan_of_an_older_version_is_compared_with_what_it_kept(client):
    """No table of captures, no note, the text on one line."""
    await seed(texts=[f"Home Our team. Alain Durand {ALAIN} is our director. We make pumps.", "Home Our team. We make pumps."],
                table=False, inventory=False, meta={"text_lines": False})
    body = (await _get(client, "/page", address=PAGE)).json()
    assert body["lines"] is False and body["archive"] is None
    assert body["captures"][1]["n"] is None and body["captures"][1]["change"]["gone"] == [f"Alain Durand {ALAIN} is our director."]
    diff = (await _get(client, "/diff", address=PAGE, **{"from": "20120101000000", "to": "20130101000000"})).json()
    assert diff["available"] is True and diff["values"] is None


ROUTES = (("", {}), ("/page", {"address": PAGE}), ("/diff", {"address": PAGE, "from": "20120101000000", "to": "20130101000000"}))


@pytest.mark.asyncio
@pytest.mark.parametrize("path,params", ROUTES)
async def test_the_same_access_as_the_report(client, path, params):
    assert (await _get(client, path, **params)).status_code == 404
    await seed(expires=NOW - timedelta(seconds=1))
    assert (await _get(client, path, **params)).status_code == 410
    await seed()
    answer = await _get(client, path, **params)
    assert answer.status_code == 200 and answer.headers["cache-control"] == "no-store"
    # Neither who asked for the scan nor where the texts are kept.
    assert "9.9.9.9" not in answer.text and "rowid" not in answer.text


@pytest.mark.asyncio
@pytest.mark.parametrize("path,params", ROUTES)
async def test_a_scan_that_has_not_ended_has_nothing_to_compare(client, path, params):
    await seed(status="running")
    body = (await _get(client, path, **params)).json()
    assert body["available"] is False and body["reason"] == "not_completed"


@pytest.mark.asyncio
@pytest.mark.parametrize("path,params,status", [
    ("/page", {"address": "http://["}, 422), ("/page", {"address": ""}, 422), ("/page", {}, 422), ("/page", {"address": "x" * 3000}, 422),
    ("/diff", {"address": PAGE, "from": "1 OR 1=1", "to": "20130101000000"}, 422),
    ("/diff", {"address": PAGE, "from": "20120101000000", "to": "20130101000000\n"}, 422),
    ("/diff", {"address": PAGE, "from": "20120101000000", "to": "20990101000000"}, 404),
    ("/diff", {"address": f"{D}/other", "from": "20120101000000", "to": "20130101000000"}, 404),
])
async def test_what_means_nothing_is_refused(client, path, params, status):
    await seed()
    assert (await _get(client, path, **params)).status_code == status


@pytest.mark.asyncio
async def test_a_page_the_scan_did_not_read_has_no_capture(client):
    await seed()
    assert (await _get(client, "/page", address=f"{D}/unknown")).json()["captures"] == []


@pytest.mark.asyncio
async def test_a_comparison_never_reads_the_text_of_another_scan(client):
    await seed("b" * 24, texts=["The other scan", "Its second capture"])
    await seed()
    where = [w for w, _, _ in await db.list_scan_pages("b" * 24)]
    assert where and await db.read_scan_pages(SCAN, where) == {}
    assert "other scan" not in (await _get(client, "/page", address=PAGE)).text


@pytest.mark.asyncio
async def test_the_server_answers_others_while_it_compares(client):
    """Two pages of 40 000 characters with no line in common, compared in a
    thread."""
    rng = random.Random(1)
    texts = ["\n".join(" ".join(f"{rng.random():.6f}" for _ in range(3)) for _ in range(1300)) for _ in range(12)]
    await seed(texts=texts)
    task = asyncio.ensure_future(_get(client, "/page", address=PAGE))
    longest = 0.0
    loop = asyncio.get_running_loop()
    while not task.done():
        before = loop.time()
        await asyncio.sleep(0.001)
        longest = max(longest, loop.time() - before)
    assert (await task).status_code == 200 and longest < 1.0


# --- from the scan to the answer ----------------------------------------------------

@pytest.mark.asyncio
async def test_a_scan_keeps_what_the_comparison_needs(tmp_path, monkeypatch):
    """The real pipeline: three captures downloaded, one of them an anti-robot
    screen, and one more with the content of the first."""
    import routers.scan as scan_module
    import store as store_module
    from services import cdx, scraper
    from services.page_changes import changed_pages, page
    quiet_scraper(monkeypatch)
    fresh = JobStore()
    for module in (store_module, scan_module, scraper):
        monkeypatch.setattr(module, "store", fresh)
    monkeypatch.setattr(settings, "database_url", str(tmp_path / "wt.db"))
    await db.init_db(settings.database_url)

    async def _no_favicons(*a, **k):
        return 0
    monkeypatch.setattr(scan_module, "hash_favicons", _no_favicons)
    monkeypatch.setattr(settings, "scrape_delay_min", 0.0)
    monkeypatch.setattr(settings, "scrape_delay_max", 0.0)
    old = f"<h1>Team</h1><p>Alain Durand</p><p>{ALAIN}</p><p>Password: Zq8vLm2pXw</p>"
    bodies = {"20120101000000": old, "20140101000000": "<title>Just a moment...</title><p>One moment</p>",
              "20150101000000": "<h1>Team</h1><p>Sofia Keller</p><p>Zq8vLm2pXw was the old one</p>"}

    def _answer(n, url):
        stamp = next(ts for ts in bodies if ts in url)
        return FakeResponse(200, {"Content-Type": "text/html"}, body=f"<html><body>{bodies[stamp]}</body></html>".encode())
    FakeArchive(_answer, latency=0.0).install(monkeypatch, scraper)
    rows = [{"timestamp": ts, "url": PAGE, "status": "200", "mimetype": "text/html", "digest": digest}
            for ts, digest in (("20120101000000", "A"), ("20130101000000", "A"), ("20140101000000", "B"), ("20150101000000", "C"))]

    try:
        res = await fresh.create_job(D, "9.9.9.9")
        packed = url_inventory.build_packed(D, rows, 100)

        async def _cached(domain, *a, **k):
            return {"snapshots": rows}

        async def _inventory(domain, *a, **k):
            return packed, None, 0
        monkeypatch.setattr(scan_module, "cached_index", _cached)
        monkeypatch.setattr(scan_module, "_inventory_of_selection", _inventory)
        await scan_module.run_scan(res["job_id"], ScanConfig(), selected_snapshots=[{"timestamp": r["timestamp"], "url": PAGE} for r in rows])
        head = await db.get_job_head(res["url_id"])
        assert head["status"] == "completed" and head["meta"]["text_lines"] is True
        body = await page(head, f"{D}/team")
        assert [(c["id"][:4], c["text"], c["why"], (c["change"] or {}).get("status")) for c in body["captures"]] == [
            ("2012", "kept", None, "first"), ("2013", "same_content", None, "same"),
            ("2014", None, "challenge", None), ("2015", "kept", None, "changed")]
        change = body["captures"][3]["change"]
        assert change["from"].startswith("2013") and change["passed_over"] == 1
        assert "Alain Durand" in change["gone"] and "Sofia Keller" in change["new"]
        # The password named by the first page is not given back by the last.
        assert "Zq8vLm2pXw" not in json.dumps(body) and "**** was the old one" in change["new"]
        assert (await changed_pages(head))["counts"]["changed"] == 1
    finally:
        db._db_path = None
