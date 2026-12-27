"""Common Crawl in a scan: the switch, the choice of source, the merged report.

- Off (the default), nothing of Common Crawl runs: a request for it is refused
  before anything is looked up or sent, and a Wayback scan sends archive.org
  exactly the requests it sends without this code (proven below with the real
  scraper on a fake archive: one index call, one request per page).
- On, a scan reads the Wayback Machine (still the default), Common Crawl
  alone, or both. A report of both counts each capture once, takes the earlier
  first_seen and the later last_seen, says which archive saw each finding,
  and only ever calls a value removed on the Wayback Machine's evidence. It
  sends archive.org the same requests as a Wayback scan of the same domain.

Common Crawl is the loopback server of tests/fake_commoncrawl.py; the Wayback
side is a stand-in index and either a stand-in download or the real scraper on
tests/fake_archive.FakeArchive. No test reaches a real host.
"""
from __future__ import annotations

import asyncio
from datetime import timedelta

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

import db
from config import settings
from models import ScanConfig
from services import archive_events, archive_rate, cc_fetch, cc_politeness as polite, cdx
from services import commoncrawl, identity, scraper
from store import JobStore
from tests.fake_archive import FakeArchive, FakeResponse, quiet_scraper
from tests.fake_commoncrawl import CrawlFile, LocalCommonCrawl, filename, index_row, page_record

DOMAIN = "acme.example"
CRAWL_2018, CRAWL_2019, CRAWL_2021 = "CC-MAIN-2018-05", "CC-MAIN-2019-30", "CC-MAIN-2021-43"


def _wb_page(path: str, ts: str, body: str) -> dict:
    return {"timestamp": ts, "url": f"https://www.{DOMAIN}{path}", "status": "200",
            "mimetype": "text/html", "digest": f"W{path}{ts}"}


def _html(*emails: str, icon: str | None = None) -> str:
    # A page that shows something even without an address: a blank one
    # proves nothing it lacks (not_the_page.EMPTY).
    head = f'<link rel="icon" href="{icon}">' if icon else ""
    return (f"<html><head>{head}<title>Acme</title></head><body><h1>Acme</h1>"
            + "".join(f"<p>Write to {e}</p>" for e in emails) + "</body></html>")


# The Wayback side: four captures.
WB = {
    ("/", "20190115000000"): _html("old@acme.example", "both@acme.example", icon="/wb.ico"),
    ("/", "20200115000000"): _html("both@acme.example", icon="/wb.ico"),
    ("/team", "20190615000000"): _html("kept@acme.example"),
    ("/team", "20200615000000"): _html(),
}
# The Common Crawl side: the same home page in July 2019 (a month the Wayback
# selection does not hold), the team page in June 2020 (a month it holds:
# dropped before download), a page only Common Crawl has, read twice, and an
# older page carrying the Wayback home page's icon before the Wayback Machine
# saw it.
CC = {
    CRAWL_2018: [("/about", "20180120000000", _html(icon="/wb.ico"))],
    CRAWL_2019: [("/", "20190710000000", _html("both@acme.example", "cconly@acme.example",
                                                icon="/cc.ico")),
                 ("/jobs", "20190711000000", _html("jobs@acme.example"))],
    CRAWL_2021: [("/team", "20200620000000", _html("kept@acme.example", "dup@acme.example")),
                 ("/jobs", "20211020000000", _html()),
                 ("/", "20211021000000", _html("kept@acme.example"))],
}


def _cc_archive():
    crawls, files = {}, {}
    for crawl, items in CC.items():
        f = CrawlFile(filename(crawl))
        rows = []
        for path, ts, html in items:
            url = f"https://www.{DOMAIN}{path}"
            off, length = f.add(page_record(url, ts, html))
            rows.append(index_row(url, ts, f.name, off, length, digest=f"C{path}{ts}"))
        crawls[crawl] = rows
        files[f.name] = bytes(f.data)
    info = [{"id": CRAWL_2021, "from": "2021-10-15", "to": "2021-10-28"},
            {"id": CRAWL_2019, "from": "2019-07-15", "to": "2019-07-24"},
            {"id": CRAWL_2018, "from": "2018-01-16", "to": "2018-01-24"}]
    return crawls, files, info


@pytest.fixture(autouse=True)
def _isolated(monkeypatch, tmp_path):
    monkeypatch.setattr(cdx, "_CACHE_DIR", tmp_path / "cdx-cache")
    for key in ("cc_index_rate_per_minute", "cc_index_rate_max", "cc_data_rate_per_minute",
                "cc_data_rate_max"):
        monkeypatch.setattr(settings, key, 100000)
    monkeypatch.setattr(identity, "_instance_id", "abc123")

    async def _agent():
        return "WayTrace-tests"
    monkeypatch.setattr(identity, "current_user_agent", _agent)

    async def _no_record(*a, **k):
        return None
    monkeypatch.setattr(archive_events, "record", _no_record)
    polite.reset()
    commoncrawl.reset_state_for_tests()
    cdx.reset_state_for_tests()
    yield
    polite.reset()


@pytest_asyncio.fixture
async def base(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "database_url", str(tmp_path / "wt.db"))
    await db.init_db(settings.database_url)
    yield
    db._db_path = None


@pytest.fixture
def pipeline(monkeypatch):
    """The real run_scan; the Wayback index and download stood in, and
    everything they were asked for written down."""
    import routers.scan as scan_module
    import store as store_module
    fresh = JobStore()
    monkeypatch.setattr(store_module, "store", fresh)
    monkeypatch.setattr(scan_module, "store", fresh)
    monkeypatch.setattr(cc_fetch, "store", fresh)
    state = {"index_calls": 0, "wb_downloads": [], "favicons": [], "index_fails": False}

    async def _favicons(items, domain):
        # What the hashing builds its archive.org address from.
        state["favicons"].append(sorted((i.get("url"), i.get("first_seen"), i.get("source_url"))
                                        for i in items))
        for i in items:
            i["md5"] = "m"
        return 0
    monkeypatch.setattr(scan_module, "hash_favicons", _favicons)

    async def _index(domain, **kw):
        state["index_calls"] += 1
        if state["index_fails"]:
            raise RuntimeError("CDX API unreachable after 2 attempts: TimeoutError()")
        return {"snapshots": [_wb_page(p, ts, "") for (p, ts) in WB], "total_found": len(WB)}
    monkeypatch.setattr(scan_module, "fetch_cdx_snapshots", _index)

    async def _scrape(selected, job_id, on_page=None, stats=None, deadline=None):
        pages = []
        for s in selected:
            path = "/" + s["url"].split(DOMAIN + "/", 1)[1]
            state["wb_downloads"].append((s["url"], s["timestamp"]))
            page = {"url": s["url"], "timestamp": s["timestamp"], "html": WB[(path, s["timestamp"])]}
            if on_page:
                await on_page(page)
            pages.append(page)
        if stats is not None:
            stats.update({"budget_exhausted": False, "dropped": 0, "requested": len(selected),
                          "requests": len(selected), "connections": 1})
        return pages
    monkeypatch.setattr(scan_module, "scrape_snapshots", _scrape)
    return scan_module, fresh, state


def _point_at(monkeypatch, server):
    monkeypatch.setattr(commoncrawl, "INDEX_ORIGIN", server.origin)
    monkeypatch.setattr(commoncrawl, "DATA_ORIGIN", server.origin)
    allowed = lambda url: isinstance(url, str) and url.startswith(server.origin + "/")  # noqa: E731
    monkeypatch.setattr(polite.INDEX, "url_allowed", allowed)
    monkeypatch.setattr(polite.DATA, "url_allowed", allowed)


async def _run(scan_module, fresh, source="wayback"):
    config = ScanConfig(source=source)
    res = await fresh.create_job(DOMAIN, "9.9.9.9", config=config)
    await scan_module.run_scan(res["job_id"], config)
    return await db.get_job_by_url_id(res["url_id"])


def _by_value(results, cat="emails"):
    return {e["value"]: e for e in results[cat]}


def _common_crawl_must_not_run(monkeypatch):
    def _refuse(*a, **k):
        raise AssertionError("Common Crawl was asked")
    monkeypatch.setattr(commoncrawl, "read_index", _refuse)
    monkeypatch.setattr(commoncrawl, "read_index_shared", _refuse)
    monkeypatch.setattr(cc_fetch, "fetch_pages", _refuse)
    monkeypatch.setattr(polite, "request", _refuse)


# --- off: nothing of it runs -------------------------------------------------------------

@pytest_asyncio.fixture
async def client(base):
    from main import app
    from store import store
    await store._reset_for_tests()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c
    await store._reset_for_tests()


def test_the_switch_is_off_by_default():
    from config import Settings
    assert Settings(_env_file=None).commoncrawl_enabled is False
    assert ScanConfig().source == "wayback"


@pytest.mark.asyncio
@pytest.mark.parametrize("source", ["commoncrawl", "both"])
async def test_off_a_request_for_common_crawl_is_refused_before_anything(client, monkeypatch, source):
    monkeypatch.setattr(settings, "commoncrawl_enabled", False)
    _common_crawl_must_not_run(monkeypatch)
    import routers.scan as scan_module

    async def _no_index(*a, **k):
        raise AssertionError("the Wayback index was asked")
    monkeypatch.setattr(scan_module, "fetch_cdx_snapshots", _no_index)
    from store import store
    before = store.total_scans_run
    for route in ("/api/scan", "/api/scan/preflight"):
        r = await client.post(route, json={"domain": DOMAIN, "config": {"source": source}})
        assert r.status_code == 422, route
        assert r.json()["detail"]["error"] == "commoncrawl_disabled"
    assert store.total_scans_run == before and not store.active and not store.waiting


@pytest.mark.asyncio
async def test_service_status_lists_the_sources(client, monkeypatch):
    monkeypatch.setattr(settings, "commoncrawl_enabled", False)
    body = (await client.get("/api/service-status")).json()
    assert body["service"]["sources"] == ["wayback"] and "commoncrawl" not in body
    monkeypatch.setattr(settings, "commoncrawl_enabled", True)
    body = (await client.get("/api/service-status")).json()
    assert body["service"]["sources"] == ["wayback", "commoncrawl"]
    assert body["commoncrawl"]["state"] == "ok"


@pytest.mark.asyncio
@pytest.mark.parametrize("switch", [False, True])
async def test_a_wayback_scan_asks_archive_org_what_it_always_did(base, monkeypatch, switch):
    """The proof that this support costs archive.org nothing: the real
    scraper on a fake archive, one request per page and one index call,
    whether the switch is off or on, and Common Crawl never asked."""
    monkeypatch.setattr(settings, "commoncrawl_enabled", switch)
    _common_crawl_must_not_run(monkeypatch)
    import routers.scan as scan_module
    import store as store_module
    fresh = JobStore()
    monkeypatch.setattr(store_module, "store", fresh)
    monkeypatch.setattr(scan_module, "store", fresh)
    quiet_scraper(monkeypatch)
    monkeypatch.setattr(scraper, "store", fresh)
    for key, value in (("scrape_delay_min", 0.0), ("scrape_delay_max", 0.0),
                       ("archive_rate_per_minute", 100000), ("archive_rate_max", 100000)):
        monkeypatch.setattr(settings, key, value)
    archive_rate.reset()
    index_calls = []

    async def _index(domain, **kw):
        index_calls.append(kw.get("collapse"))
        return {"snapshots": [_wb_page(p, ts, "") for (p, ts) in WB], "total_found": len(WB)}
    monkeypatch.setattr(scan_module, "fetch_cdx_snapshots", _index)
    favicon_calls = []

    async def _favicons(items, domain):
        favicon_calls.append(len(items))
        return 0
    monkeypatch.setattr(scan_module, "hash_favicons", _favicons)

    def plan(n, url):
        path, ts = url.split(DOMAIN, 1)[1], url.split("/web/", 1)[1][:14]
        return FakeResponse(body=WB[(path, ts)].encode())
    archive = FakeArchive(plan, latency=0).install(monkeypatch, scraper)

    job = await _run(scan_module, fresh)
    assert job["status"] == "completed"
    assert index_calls == ["timestamp:6"]
    assert sorted(url for _t, url in archive.sent) == sorted(
        f"https://web.archive.org/web/{ts}id_/https://www.{DOMAIN}{p}" for (p, ts) in WB)
    assert favicon_calls == [1]
    meta = job["meta"]
    assert "sources" not in meta and "commoncrawl" not in meta
    assert all("sources" not in e for e in job["results"]["emails"])
    assert meta["pages_scraped"] == len(WB) and len(archive.sent) == len(WB)


# --- Common Crawl alone ----------------------------------------------------------------------

@pytest.mark.asyncio
async def test_a_common_crawl_scan_asks_archive_org_nothing(base, pipeline, monkeypatch):
    monkeypatch.setattr(settings, "commoncrawl_enabled", True)
    scan_module, fresh, state = pipeline
    crawls, files, info = _cc_archive()
    async with LocalCommonCrawl(crawls, files, info=info, piece=50) as server:
        _point_at(monkeypatch, server)
        job = await _run(scan_module, fresh, "commoncrawl")
    assert job["status"] == "completed", job["meta"]
    assert state["index_calls"] == 0 and state["wb_downloads"] == [] and state["favicons"] == []
    meta = job["meta"]
    assert meta["sources"] == ["commoncrawl"] and meta["source"] == "commoncrawl"
    cc_meta = meta["commoncrawl"]
    assert cc_meta["pages_scraped"] == 6 and cc_meta["pages_failed"] == 0
    assert cc_meta["requests"]["data"] == 6 and cc_meta["requests"]["index"] >= 1
    assert cc_meta["searchable"] is True
    # As docs/SCHEMA.md lists it (tests/test_schema.py holds the same table).
    from tests.test_schema import META, META_COMMONCRAWL
    assert set(cc_meta) == set(META_COMMONCRAWL)
    assert all(isinstance(cc_meta[k], spec["types"]) for k, spec in META_COMMONCRAWL.items())
    assert set(meta) <= set(META)
    assert meta["urls"] == {"available": False, "reason": "commoncrawl"}
    assert meta["requests_sent"] == 0          # archive.org
    emails = _by_value(job["results"])
    assert emails["kept@acme.example"]["sources"] == {
        "commoncrawl": {"first_seen": "2020-06", "last_seen": "2021-10", "occurrences": 2}}
    # jobs@ was on /jobs in 2019, and /jobs was read again in 2021 without it:
    # one Common Crawl capture proves no removal.
    assert "presence" not in emails["jobs@acme.example"]
    assert emails["jobs@acme.example"]["source_url"].startswith(f"{server.origin}/{CRAWL_2019}-index?")
    row = await _source_column(job["url_id"])
    assert row == "commoncrawl"


async def _source_column(url_id: str):
    conn = await db.get_db()
    try:
        cur = await conn.execute("SELECT source FROM jobs WHERE url_id = ?", (url_id,))
        return (await cur.fetchone())[0]
    finally:
        await conn.close()


# --- both ------------------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_a_report_of_both_archives_counts_each_capture_once(base, pipeline, monkeypatch):
    monkeypatch.setattr(settings, "commoncrawl_enabled", True)
    scan_module, fresh, state = pipeline
    crawls, files, info = _cc_archive()
    async with LocalCommonCrawl(crawls, files, info=info) as server:
        _point_at(monkeypatch, server)
        job = await _run(scan_module, fresh, "both")
        downloaded = [path for kind, path in server.requests if kind == "data"]
    assert job["status"] == "completed", job["meta"]
    meta = job["meta"]
    assert meta["sources"] == ["wayback", "commoncrawl"]
    # The June 2020 team page is in the Wayback selection: not downloaded.
    assert meta["commoncrawl"]["dropped_as_duplicate"] == 1 and len(downloaded) == 5
    assert meta["snapshots_analyzed"] == 4 + 5 and meta["pages_scraped"] == 9
    emails = _by_value(job["results"])
    both = emails["both@acme.example"]
    assert (both["first_seen"], both["last_seen"], both["occurrences"]) == ("2019-01", "2020-01", 3)
    assert both["sources"] == {
        "wayback": {"first_seen": "2019-01", "last_seen": "2020-01", "occurrences": 2},
        "commoncrawl": {"first_seen": "2019-07", "last_seen": "2019-07", "occurrences": 1}}
    assert both["source_url"].startswith("https://web.archive.org/web/20190115000000/")
    assert emails["cconly@acme.example"]["sources"].keys() == {"commoncrawl"}
    assert "dup@acme.example" not in emails          # only on the dropped duplicate


@pytest.mark.asyncio
async def test_only_the_wayback_machine_proves_a_removal(base, pipeline, monkeypatch):
    monkeypatch.setattr(settings, "commoncrawl_enabled", True)
    scan_module, fresh, state = pipeline
    crawls, files, info = _cc_archive()
    async with LocalCommonCrawl(crawls, files, info=info) as server:
        _point_at(monkeypatch, server)
        job = await _run(scan_module, fresh, "both")
    emails = _by_value(job["results"])
    # On the home page in January 2019, read again by the Wayback Machine in
    # January 2020 without it: removed, as in a Wayback scan.
    assert emails["old@acme.example"]["presence"] == "removed"
    # kept@ left /team in the Wayback capture of June 2020, but Common Crawl
    # saw it on the home page in October 2021, which the Wayback Machine did
    # not read again: no claim.
    assert "presence" not in emails["kept@acme.example"]
    # both@ was on the home page in July 2019 (Common Crawl) and January 2020
    # (Wayback): the last capture the Wayback Machine has of it shows it.
    assert emails["both@acme.example"]["presence"] == "present"
    assert emails["both@acme.example"]["presence_at"] == "2020-01-15"
    # cconly@ was on the home page in July 2019 per Common Crawl, and the
    # Wayback Machine read that page in January 2020 without it.
    assert emails["cconly@acme.example"]["presence"] == "removed"
    # jobs@: Common Crawl only, its later Common Crawl capture lacks it.
    assert "presence" not in emails["jobs@acme.example"]


@pytest.mark.asyncio
async def test_both_archives_ask_archive_org_what_a_wayback_scan_asks(base, pipeline, monkeypatch):
    monkeypatch.setattr(settings, "commoncrawl_enabled", True)
    scan_module, fresh, state = pipeline
    await _run(scan_module, fresh, "wayback")
    wayback_only = (state["index_calls"], sorted(state["wb_downloads"]), list(state["favicons"]))
    state.update({"index_calls": 0, "wb_downloads": [], "favicons": []})
    crawls, files, info = _cc_archive()
    async with LocalCommonCrawl(crawls, files, info=info) as server:
        _point_at(monkeypatch, server)
        job = await _run(scan_module, fresh, "both")
    assert job["status"] == "completed"
    # Same index call, same pages, same favicon hashing (the Common Crawl
    # icon is not looked up on the Wayback Machine).
    assert (state["index_calls"], sorted(state["wb_downloads"]), state["favicons"]) == wayback_only
    assert [u for u, _f, _s in wayback_only[2][0]] == [f"https://www.{DOMAIN}/wb.ico"]
    # The hash found lands on the finding, and nothing private is left.
    icons = {f["url"].rsplit("/", 1)[1]: f for f in job["results"]["favicons"]}
    assert icons["wb.ico"]["md5"] == "m" and "md5" not in icons["cc.ico"]
    # Its earliest sighting is Common Crawl's, and so is its link; the
    # hashing was given the Wayback view of it all the same.
    assert icons["wb.ico"]["first_seen"] == "2018-01"
    assert not icons["wb.ico"]["source_url"].startswith("https://web.archive.org/")
    assert wayback_only[2][0][0][1] == "2019-01"
    assert wayback_only[2][0][0][2].startswith("https://web.archive.org/web/20190115000000/")
    assert all("_wb_source_url" not in f and "_of" not in f for f in icons.values())


@pytest.mark.asyncio
async def test_the_files_of_the_site_cost_neither_archive_one_request_more(base, pipeline, monkeypatch, tmp_path):
    """The pages that leave for a script are not looked for in Common Crawl
    instead: the captures it is asked for are chosen beside the ones of an
    ordinary scan."""
    monkeypatch.setattr(settings, "commoncrawl_enabled", True)
    scan_module, fresh, state = pipeline
    script = (f"https://www.{DOMAIN}/js/app.js", "20190901000000")
    for i in range(16):
        # Months and pages Common Crawl has too, among them.
        monkeypatch.setitem(WB, (("/jobs", "/about", "/team", "/")[i % 4], f"20{10 + i // 2}{'07' if i % 2 else '10'}20000000"), _html(f"p{i}@acme.example"))
    html = list(WB)
    monkeypatch.setitem(WB, ("/js/app.js", script[1]), 'fetch("https://api-int.acme.example/v2")')

    async def _index(domain, **kw):
        state["index_calls"] += 1
        return {"snapshots": [_wb_page(p, ts, "") for (p, ts) in html], "total_found": len(html), "files": [
            {"timestamp": script[1], "url": script[0], "digest": "J", "mimetype": "application/javascript"}]}
    monkeypatch.setattr(scan_module, "fetch_cdx_snapshots", _index)
    asked = {}
    for files in (False, True):
        state.update({"index_calls": 0, "wb_downloads": [], "favicons": []})
        # Neither index is in the cache of the first of the two.
        monkeypatch.setattr(cdx, "_CACHE_DIR", tmp_path / f"cache-{files}")
        commoncrawl.reset_state_for_tests()
        crawls, warcs, info = _cc_archive()
        async with LocalCommonCrawl(crawls, warcs, info=info) as server:
            _point_at(monkeypatch, server)
            config = ScanConfig(source="both", site_files=files)
            res = await fresh.create_job(DOMAIN, "9.9.9.9", config=config)
            await scan_module.run_scan(res["job_id"], config)
            job = await db.get_job_by_url_id(res["url_id"])
            assert files or script not in state["wb_downloads"]
            asked[files] = state["index_calls"], len(state["wb_downloads"]), sorted(server.requests)
        assert job["status"] == "completed"
    assert asked[True] == asked[False] and asked[False][2]
    assert script in state["wb_downloads"] and job["meta"]["site_files"]["read"] == {"script": 1}
    assert any(i["value"] == "api-int.acme.example" and i["read_in"] == ["script"] for i in job["results"]["subdomains"])


@pytest.mark.asyncio
async def test_a_wayback_index_failure_leaves_a_common_crawl_report(base, pipeline, monkeypatch):
    monkeypatch.setattr(settings, "commoncrawl_enabled", True)
    scan_module, fresh, state = pipeline
    state["index_fails"] = True
    crawls, files, info = _cc_archive()
    async with LocalCommonCrawl(crawls, files, info=info) as server:
        _point_at(monkeypatch, server)
        job = await _run(scan_module, fresh, "both")
    assert job["status"] == "completed"
    meta = job["meta"]
    assert meta["sources"] == ["commoncrawl"] and meta["sources_failed"] == {"wayback": "cdx_timeout"}
    assert meta["commoncrawl"]["pages_scraped"] == 6


@pytest.mark.asyncio
async def test_a_common_crawl_scan_whose_index_is_down_fails_with_its_own_code(base, pipeline, monkeypatch):
    from aiohttp import web
    monkeypatch.setattr(settings, "commoncrawl_enabled", True)
    monkeypatch.setattr(settings, "cc_max_retries", 0)
    scan_module, fresh, state = pipeline

    def down(kind, n, request):
        return web.Response(status=500, text="oops")
    async with LocalCommonCrawl({}, {}, script=down) as server:
        _point_at(monkeypatch, server)
        job = await _run(scan_module, fresh, "commoncrawl")
    assert job["status"] == "failed" and job["meta"]["error"] == "commoncrawl_unreachable"
    assert state["index_calls"] == 0


# --- reuse and migration ---------------------------------------------------------------------

@pytest.mark.asyncio
async def test_a_scan_is_only_reused_for_the_same_archive(base):
    now = db.datetime.now(db.timezone.utc)
    await db.save_job(url_id="cc1", domain=DOMAIN, client_ip=None, created_at=now,
                      expires_at=now + timedelta(days=1), status="completed", meta={}, results={},
                      source="commoncrawl")
    assert await db.find_recent_scan_for_domain(DOMAIN, None) is None
    assert (await db.find_recent_scan_for_domain(DOMAIN, None, "commoncrawl"))["url_id"] == "cc1"
    await db.save_job(url_id="wb1", domain=DOMAIN, client_ip=None, created_at=now,
                      expires_at=now + timedelta(days=1), status="completed", meta={}, results={})
    assert (await db.find_recent_scan_for_domain(DOMAIN, None))["url_id"] == "wb1"
    assert await db.find_recent_scan_for_domain(DOMAIN, None, "both") is None


@pytest.mark.asyncio
async def test_a_base_at_version_23_gets_the_column_and_keeps_its_scans(tmp_path):
    path = str(tmp_path / "v23.db")
    await db.init_db(path)
    now = db.datetime.now(db.timezone.utc)
    await db.save_job(url_id="old", domain=DOMAIN, client_ip=None, created_at=now,
                      expires_at=now + timedelta(days=1), status="completed", meta={"a": 1}, results={})
    conn = await db.get_db()
    await conn.execute("ALTER TABLE jobs DROP COLUMN source")
    await conn.execute("PRAGMA user_version = 23")
    await conn.commit()
    await conn.close()
    await db.init_db(path)
    conn = await db.get_db()
    version = (await (await conn.execute("PRAGMA user_version")).fetchone())[0]
    cols = {r[1] for r in await (await conn.execute("PRAGMA table_info(jobs)")).fetchall()}
    await conn.close()
    # Up to the latest migration (25 added the kept favicons).
    assert version == db.MIGRATIONS[-1][0] >= 24 and "source" in cols
    # The scan from before reads as a Wayback one, and is reused as such.
    assert (await db.find_recent_scan_for_domain(DOMAIN, None))["url_id"] == "old"
    await db.save_job(url_id="new", domain=DOMAIN, client_ip=None, created_at=now,
                      expires_at=now + timedelta(days=1), status="completed", meta={}, results={},
                      source="both")
    assert (await db.find_recent_scan_for_domain(DOMAIN, None, "both"))["url_id"] == "new"
    await db.init_db(path)                       # a second start changes nothing
    db._db_path = None


@pytest.mark.asyncio
async def test_a_live_scan_is_attached_to_only_for_the_same_archive():
    s = JobStore()
    await s.create_job(DOMAIN, "1.1.1.1", config=ScanConfig(source="commoncrawl"))
    assert await s.find_live_job_for_domain(DOMAIN, None, "wayback") is None
    assert await s.find_live_job_for_domain(DOMAIN, None, "commoncrawl") is not None
    assert await s.find_live_job_for_domain(DOMAIN, None) is not None   # no filter: as before


# --- the preflight ----------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_the_preflight_says_what_each_archive_holds(client, monkeypatch):
    monkeypatch.setattr(settings, "commoncrawl_enabled", True)
    import routers.scan as scan_module

    async def _index(domain, **kw):
        return {"snapshots": [_wb_page(p, ts, "") for (p, ts) in WB], "total_found": len(WB)}
    monkeypatch.setattr(scan_module, "fetch_cdx_snapshots", _index)
    crawls, files, info = _cc_archive()
    async with LocalCommonCrawl(crawls, files, info=info) as server:
        _point_at(monkeypatch, server)
        r = await client.post("/api/scan/preflight", json={"domain": DOMAIN, "config": {"source": "both"}})
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["html_snapshots"] == len(WB)                 # the Wayback view, as before
        assert body["suggested_config"]["source"] == "both"
        wb, cc = body["sources"]["wayback"], body["sources"]["commoncrawl"]
        assert wb["html_snapshots"] == 4 and wb["date_range"] == {"first": "2019-01", "last": "2020-06"}
        assert cc["available"] is True and cc["html_snapshots"] == 6 and cc["partial"] is False
        assert {c["id"] for c in cc["crawls"]} == {CRAWL_2018, CRAWL_2019, CRAWL_2021}
        asked = sum(server.counts.values())
        # The scan that follows reads its index from what the preflight kept.
        r = await client.post("/api/scan/preflight", json={"domain": DOMAIN,
                                                           "config": {"source": "commoncrawl"}})
        assert r.status_code == 200 and r.json()["html_snapshots"] == 6
        assert sum(server.counts.values()) == asked


@pytest.mark.asyncio
async def test_a_paused_common_crawl_is_reported_not_raised(client, monkeypatch):
    monkeypatch.setattr(settings, "commoncrawl_enabled", True)
    for _ in range(5):
        polite.INDEX.breaker.record_failure()
    async with LocalCommonCrawl({}, {}) as server:
        _point_at(monkeypatch, server)
        r = await client.post("/api/scan/preflight", json={"domain": DOMAIN,
                                                           "config": {"source": "commoncrawl"}})
        assert sum(server.counts.values()) == 0
    assert r.status_code == 200
    cc = r.json()["sources"]["commoncrawl"]
    assert cc["available"] is False and cc["error"] == "commoncrawl_paused"


@pytest.mark.asyncio
async def test_captures_picked_one_by_one_stay_a_wayback_thing(client, monkeypatch):
    monkeypatch.setattr(settings, "commoncrawl_enabled", True)
    r = await client.post("/api/scan", json={
        "domain": DOMAIN, "config": {"source": "both"},
        "selected_snapshots": [{"timestamp": "20200101000000", "url": f"https://{DOMAIN}/"}]})
    assert r.status_code == 422 and r.json()["detail"]["error"] == "selection_unsupported"
