"""Where the URL inventory is built, kept and stored, and what it costs.

- It is built from the rows of the index request the scan sends anyway, as
  they are parsed: the request count does not move.
- It is kept beside the cached index, so a scan handed its captures by the
  scope page (which never reads the index) still gets it, with no request.
- It is stored with the scan and goes with it: deleted with it, swept with
  the expired ones, and the table that holds it is added to an existing base.
"""
import asyncio
import gzip
import json
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest
import pytest_asyncio

import db
from config import settings
from models import ScanConfig
from services import archive_events, cdx, identity, url_inventory
from store import JobStore

_HEADER = ["timestamp", "original", "statuscode", "mimetype", "digest"]
DOMAIN = "inv.example"


def _index_rows():
    """An index as archive.org sends it: pages, a page that went away, a
    document, an image, and a backup nobody linked to."""
    return [
        ["20190101000000", f"http://www.{DOMAIN}/", "200", "text/html", "H1"],
        ["20240601000000", f"https://www.{DOMAIN}/", "200", "text/html", "H2"],
        ["20190301000000", f"http://www.{DOMAIN}/team", "200", "text/html", "T1"],
        ["20200301000000", f"https://www.{DOMAIN}/team", "404", "text/html", "T2"],
        ["20190501000000", f"http://www.{DOMAIN}/brochure.pdf", "200", "application/pdf", "P1"],
        ["20190501000000", f"http://www.{DOMAIN}/logo.png", "200", "image/png", "L1"],
        ["20180101000000", f"http://www.{DOMAIN}/backup/site.sql.gz", "200", "application/gzip", "B1"],
    ]


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture(autouse=True)
def _clean(monkeypatch, tmp_path):
    monkeypatch.setattr(cdx, "_CACHE_DIR", tmp_path / "cdx-cache")
    monkeypatch.setattr(identity, "_instance_id", "abc123")
    cdx.reset_state_for_tests()

    async def _no_record(*a, **k):
        return None
    monkeypatch.setattr(archive_events, "record", _no_record)
    yield
    cdx.reset_state_for_tests()


def _answers(monkeypatch, *bodies):
    """Successive index requests get `bodies`; returns the params each one
    carried (one entry per request sent)."""
    left = list(bodies)
    seen = []

    def _get(url, params=None, **kw):
        seen.append(dict(params or {}))
        body = left.pop(0)
        resp = AsyncMock()
        resp.status = 200
        resp.headers = {}
        resp.raise_for_status = MagicMock()
        resp.read = AsyncMock(return_value=json.dumps(body).encode())
        resp.__aenter__ = AsyncMock(return_value=resp)
        resp.__aexit__ = AsyncMock(return_value=False)
        return resp

    session = AsyncMock()
    session.get = MagicMock(side_effect=_get)

    class _CS:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return session

        async def __aexit__(self, *a):
            return False

    monkeypatch.setattr(cdx.aiohttp, "ClientSession", _CS)
    return seen


# --- built while the index is read ----------------------------------------------

@pytest.mark.anyio
async def test_the_index_request_brings_the_inventory_with_it(monkeypatch):
    sent = _answers(monkeypatch, [_HEADER] + _index_rows())
    result = await cdx.fetch_cdx_snapshots(DOMAIN, max_snapshots=100, deadline_seconds=30,
                                           request_timeout=10, retries=0)
    assert len(sent) == 1                                   # nothing more was asked
    # The usable captures are what they were; the inventory saw every row.
    assert {s["url"] for s in result["snapshots"]} == {
        f"http://www.{DOMAIN}/", f"https://www.{DOMAIN}/", f"http://www.{DOMAIN}/team"}
    inv = url_inventory.unpack(result["urls_packed"])
    entries = {e[0]: e for e in inv["entries"]}
    assert set(entries) == {f"{DOMAIN}/", f"{DOMAIN}/team", f"{DOMAIN}/brochure.pdf",
                            f"{DOMAIN}/logo.png", f"{DOMAIN}/backup/site.sql.gz"}
    assert entries[f"{DOMAIN}/team"][url_inventory.COL["state"]] == "removed"
    assert entries[f"{DOMAIN}/backup/site.sql.gz"][url_inventory.COL["sensitive"]] == "db_dump"
    assert inv["summary"]["rows_read"] == 7 and inv["summary"]["sampling"] == "monthly"

    # Kept beside the cached index, in a file of its own: the preflight
    # reads the index and never pays for the inventory.
    main = json.loads(gzip.decompress(cdx._cache_path(DOMAIN).read_bytes()))
    assert "urls_packed" not in main and len(main["snapshots"]) == 3
    held = await cdx.cached_inventory(DOMAIN)
    assert held is not None and held[0] == result["urls_packed"] and held[1] >= 0
    # Served from the cache, the index comes without it.
    again = await cdx.fetch_cdx_snapshots(DOMAIN, max_snapshots=100, deadline_seconds=30,
                                          request_timeout=10, retries=0)
    assert len(sent) == 1 and "urls_packed" not in again


@pytest.mark.anyio
async def test_the_captures_that_repeat_an_earlier_one_are_kept_apart(monkeypatch):
    """Rows the index already sends: no status and no type, so never chosen
    for download, but a digest that tells which content was still there."""
    def again(ts, path, digest):
        return [ts, f"https://www.{DOMAIN}{path}", "-", "warc/revisit", digest]
    first = [_HEADER] + _index_rows()[:3] + [again("20210301000000", "/team", "T1")] \
        + [["a-long-resume-key-exceeding-20-chars-xyz"]]
    sent = _answers(monkeypatch, first, [again("20220301000000", "/team", "T1")] + _index_rows()[3:])
    result = await cdx.fetch_cdx_snapshots(DOMAIN, max_snapshots=100, deadline_seconds=30,
                                           request_timeout=10, retries=0, use_cache=True)
    assert len(sent) == 2                                   # the two pages of the index, as before
    assert result["revisits"] == [
        {"timestamp": ts, "url": f"https://www.{DOMAIN}/team", "digest": "T1"}
        for ts in ("20210301000000", "20220301000000")]
    assert not {"warc/revisit"} & {s["mimetype"] for s in result["snapshots"]}
    # A scan handed its captures finds them in the cached index.
    assert (await cdx.cached_index(DOMAIN))["revisits"] == result["revisits"]


@pytest.mark.anyio
async def test_the_rows_of_a_resume_page_are_counted_too(monkeypatch):
    first = [_HEADER] + _index_rows()[:3] + [["a-long-resume-key-exceeding-20-chars-xyz"]]
    second = _index_rows()[3:]
    sent = _answers(monkeypatch, first, second)
    result = await cdx.fetch_cdx_snapshots(DOMAIN, max_snapshots=100, deadline_seconds=30,
                                           request_timeout=10, retries=0)
    assert len(sent) == 2
    inv = url_inventory.unpack(result["urls_packed"])
    assert inv["summary"]["rows_read"] == 7 and inv["summary"]["addresses"] == 5


@pytest.mark.anyio
async def test_set_to_zero_nothing_is_built_or_kept(monkeypatch):
    monkeypatch.setattr(settings, "url_inventory_max", 0)
    _answers(monkeypatch, [_HEADER] + _index_rows())
    result = await cdx.fetch_cdx_snapshots(DOMAIN, max_snapshots=100, deadline_seconds=30,
                                           request_timeout=10, retries=0)
    assert "urls_packed" not in result
    assert await cdx.cached_inventory(DOMAIN) is None


@pytest.mark.anyio
async def test_a_domain_with_nothing_archived_has_an_empty_inventory(monkeypatch):
    _answers(monkeypatch, [])
    result = await cdx.fetch_cdx_snapshots(DOMAIN, max_snapshots=100, deadline_seconds=30,
                                           request_timeout=10, retries=0)
    inv = url_inventory.unpack(result["urls_packed"])
    assert inv["entries"] == [] and inv["summary"]["addresses"] == 0


def test_forgetting_a_domain_and_the_purge_take_the_inventory_too(tmp_path):
    packed = url_inventory.build_packed(DOMAIN, [], 10)
    cdx._save_cache_sync(DOMAIN, {"snapshots": [], "total_found": 0, "urls_packed": packed})
    cdx._save_cache_sync(DOMAIN, {"snapshots": [], "total_found": 0, "urls_packed": packed}, "urlkey")
    names = sorted(p.name for p in cdx._CACHE_DIR.iterdir())
    assert names == [f"{DOMAIN}.json.gz", f"{DOMAIN}~inventory.json.gz",
                     f"{DOMAIN}~urlkey.json.gz", f"{DOMAIN}~urlkey~inventory.json.gz"]
    assert cdx._forget_domain_sync(DOMAIN) == 4
    cdx._save_cache_sync(DOMAIN, {"snapshots": [], "total_found": 0, "urls_packed": packed})
    old = time.time() - 30 * 86400
    for p in cdx._CACHE_DIR.iterdir():
        os.utime(p, (old, old))
    assert cdx.purge_cache_sync()["removed"] == 2
    # An index written again without one does not keep the previous one.
    cdx._save_cache_sync(DOMAIN, {"snapshots": [], "total_found": 0, "urls_packed": packed})
    cdx._save_cache_sync(DOMAIN, {"snapshots": [], "total_found": 0})
    assert [p.name for p in cdx._CACHE_DIR.iterdir()] == [f"{DOMAIN}.json.gz"]


# --- carried through the scan, and stored ----------------------------------------

@pytest_asyncio.fixture
async def base(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "database_url", str(tmp_path / "wt.db"))
    await db.init_db(settings.database_url)
    yield
    db._db_path = None


@pytest.fixture
def pipeline(monkeypatch):
    """The real run_scan, with the index answer and the download stood in."""
    import routers.scan as scan_module
    import store as store_module
    fresh = JobStore()
    monkeypatch.setattr(store_module, "store", fresh)
    monkeypatch.setattr(scan_module, "store", fresh)

    async def _no_favicons(*a, **k):
        return 0
    monkeypatch.setattr(scan_module, "hash_favicons", _no_favicons)
    state = {"index": None, "asked": 0, "downloaded": []}

    async def _index(domain, **kw):
        state["asked"] += 1
        if state["index"] is None:
            raise AssertionError("the index was asked for")
        return state["index"]
    monkeypatch.setattr(scan_module, "fetch_cdx_snapshots", _index)

    async def _scrape(selected, job_id, on_page=None, stats=None, deadline=None):
        pages = []
        for s in selected:
            page = {"url": s["url"], "timestamp": s["timestamp"],
                    "html": "<html><body><p>hello</p></body></html>"}
            state["downloaded"].append(s["url"])
            if on_page:
                await on_page(page)
            pages.append(page)
        if stats is not None:
            stats.update({"budget_exhausted": False, "dropped": 0, "requested": len(selected),
                          "requests": len(selected), "connections": 1})
        return pages
    monkeypatch.setattr(scan_module, "scrape_snapshots", _scrape)
    return scan_module, fresh, state


def _parsed_rows():
    return cdx.parse_cdx_rows([_HEADER] + _index_rows())


def _live_answer():
    rows = _parsed_rows()
    return {"snapshots": [r for r in rows if cdx.is_usable_capture(r)], "total_found": 3,
            "urls_packed": url_inventory.build_packed(DOMAIN, rows, 1000)}


async def _run(scan_module, fresh, **kw):
    res = await fresh.create_job(DOMAIN, "9.9.9.9")
    await scan_module.run_scan(res["job_id"], kw.get("config", ScanConfig()),
                               selected_snapshots=kw.get("selected"))
    return res["url_id"], await db.get_job_by_url_id(res["url_id"])


@pytest.mark.asyncio
async def test_a_scan_stores_its_inventory_and_says_what_it_did(base, pipeline):
    scan_module, fresh, state = pipeline
    state["index"] = _live_answer()
    url_id, job = await _run(scan_module, fresh)
    assert job["status"] == "completed"
    urls = job["meta"]["urls"]
    assert urls["available"] is True and urls["addresses"] == 5 and urls["kept"] == 5
    assert urls["by_state"]["removed"] == 1 and urls["sensitive"] == 1
    assert urls["index_age_seconds"] is None                # just read
    stored = url_inventory.unpack(await db.get_scan_urls(url_id))
    downloaded = {k for k in stored["pages"]}
    assert downloaded == {f"{DOMAIN}/", f"{DOMAIN}/team"}   # the pages the scan read
    assert urls["downloaded"] == 2


@pytest.mark.asyncio
async def test_a_scan_handed_its_captures_uses_the_inventory_of_the_cached_index(base, pipeline):
    scan_module, fresh, state = pipeline
    cdx._save_cache_sync(DOMAIN, _live_answer())
    selected = [{"timestamp": "20190301000000", "url": f"http://www.{DOMAIN}/team"}]
    url_id, job = await _run(scan_module, fresh, selected=selected)
    assert state["asked"] == 0                              # no index request
    urls = job["meta"]["urls"]
    assert urls["available"] is True and urls["addresses"] == 5
    assert isinstance(urls["index_age_seconds"], int)
    stored = url_inventory.unpack(await db.get_scan_urls(url_id))
    assert set(stored["pages"]) == {f"{DOMAIN}/team"}


@pytest.mark.asyncio
async def test_without_a_cached_index_a_handed_scan_has_none_and_asks_for_none(base, pipeline):
    scan_module, fresh, state = pipeline
    selected = [{"timestamp": "20190301000000", "url": f"http://www.{DOMAIN}/team"}]
    url_id, job = await _run(scan_module, fresh, selected=selected)
    assert state["asked"] == 0
    assert job["meta"]["urls"] == {"available": False, "reason": "no_index"}
    assert await db.get_scan_urls(url_id) is None


@pytest.mark.asyncio
async def test_an_index_cached_before_inventories_existed_says_so(base, pipeline):
    scan_module, fresh, state = pipeline
    answer = _live_answer()
    del answer["urls_packed"]
    state["index"] = {**answer, "cached_at": time.time() - 60, "collapse": "timestamp:6"}
    _url_id, job = await _run(scan_module, fresh)
    assert job["meta"]["urls"] == {"available": False, "reason": "old_index"}


@pytest.mark.asyncio
async def test_an_answer_with_every_row_and_no_inventory_gets_one_built(base, pipeline):
    # What the offline capture tool's stand-in for archive.org returns.
    scan_module, fresh, state = pipeline
    state["index"] = {"snapshots": _parsed_rows(), "total_found": 7}
    _url_id, job = await _run(scan_module, fresh)
    assert job["meta"]["urls"]["available"] is True and job["meta"]["urls"]["addresses"] == 5


@pytest.mark.asyncio
async def test_set_to_zero_a_scan_keeps_none(base, pipeline, monkeypatch):
    scan_module, fresh, state = pipeline
    monkeypatch.setattr(settings, "url_inventory_max", 0)
    state["index"] = _live_answer()
    url_id, job = await _run(scan_module, fresh)
    assert job["meta"]["urls"] == {"available": False, "reason": "disabled"}
    assert await db.get_scan_urls(url_id) is None


@pytest.mark.asyncio
async def test_a_domain_without_a_page_still_gets_its_inventory(base, pipeline):
    scan_module, fresh, state = pipeline
    rows = cdx.parse_cdx_rows([_HEADER, ["20190501000000", f"http://{DOMAIN}/a.pdf", "200",
                                         "application/pdf", "P"]])
    state["index"] = {"snapshots": [], "total_found": 0,
                      "urls_packed": url_inventory.build_packed(DOMAIN, rows, 100)}
    url_id, job = await _run(scan_module, fresh)
    assert job["meta"]["pages_scraped"] == 0
    assert job["meta"]["urls"]["by_kind"]["document"] == 1
    assert await db.get_scan_urls(url_id) is not None


@pytest.mark.asyncio
async def test_a_damaged_inventory_never_costs_the_scan(base, pipeline):
    scan_module, fresh, state = pipeline
    state["index"] = {**_live_answer(), "urls_packed": b"not gzip"}
    _url_id, job = await _run(scan_module, fresh)
    assert job["status"] == "completed"
    assert job["meta"]["urls"] == {"available": False, "reason": "error"}


# --- stored, and gone with the scan -----------------------------------------------

def _now():
    return datetime.now(timezone.utc)


@pytest.mark.asyncio
async def test_the_inventory_goes_with_its_scan(base):
    for url_id, expires in (("keep", _now() + timedelta(days=1)), ("old", _now() - timedelta(days=1)),
                            ("del", _now() + timedelta(days=1))):
        await db.save_job(url_id=url_id, domain=DOMAIN, client_ip=None, created_at=_now(),
                          expires_at=expires, status="completed", meta={}, results={})
        await db.save_scan_urls(url_id, 1, b"blob-" + url_id.encode())
    await db.save_scan_urls("orphan", 1, b"left behind by a save that failed")
    assert await db.delete_job("del") is True
    assert await db.get_scan_urls("del") is None
    await db.delete_expired_jobs()
    assert await db.get_scan_urls("old") is None and await db.get_scan_urls("orphan") is None
    assert await db.get_scan_urls("keep") == b"blob-keep"


@pytest.mark.asyncio
async def test_an_existing_base_gets_the_table_and_keeps_its_scans(tmp_path):
    path = str(tmp_path / "before.db")
    await db.init_db(path)
    await db.save_job(url_id="s1", domain=DOMAIN, client_ip=None, created_at=_now(),
                      expires_at=_now() + timedelta(days=1), status="completed",
                      meta={"pages_scraped": 3}, results={"emails": []})
    # As the previous version left it: version 22, no inventory table.
    conn = await db.get_db()
    await conn.execute("DROP TABLE scan_urls")
    await conn.execute("PRAGMA user_version = 22")
    await conn.commit()
    await conn.close()
    await db.init_db(path)
    conn = await db.get_db()
    version = (await (await conn.execute("PRAGMA user_version")).fetchone())[0]
    tables = {r[0] for r in await (await conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table'")).fetchall()}
    await conn.close()
    # The latest version: migrations after 23 apply on top (24 adds jobs.source).
    assert version == db.MIGRATIONS[-1][0] and "scan_urls" in tables
    assert (await db.get_job_by_url_id("s1"))["meta"] == {"pages_scraped": 3}
    # And a second start changes nothing.
    await db.init_db(path)
    await db.save_scan_urls("s1", 1, b"x")
    assert await db.get_scan_urls("s1") == b"x"
    db._db_path = None
