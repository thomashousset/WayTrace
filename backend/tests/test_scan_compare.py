"""Comparing two scans of one domain: what appeared, what disappeared, what
changed, and, for every value one scan lacks, what can be said about why.

Two scans did not read the same pages. A value missing from the later scan
is "deleted" only in the reader's head; the comparison tells apart a page the
other scan never read again from a page it read again later without the
value, and says when it cannot tell.
"""
import json
import re
import os
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

import db
from services import scan_compare, url_inventory
from services.extractor import finalize
from store import store
from tests.node_page import needs_node, page

D = "cmp.example"
NOW = datetime.now(timezone.utc)


def _src(ts, path):
    return f"https://web.archive.org/web/{ts}/https://www.{D}{path}"


def _email(value, first, last, ts, path, occurrences=1, **extra):
    return {"value": value, "first_seen": first, "last_seen": last, "occurrences": occurrences,
            "source_url": _src(ts, path), **extra}


def _row(ts, path, status="200"):
    return {"timestamp": ts, "url": f"https://www.{D}{path}", "status": status,
            "mimetype": "text/html", "digest": "A" + ts}


def _page(ts, path):
    return {"url": f"https://www.{D}{path}", "timestamp": ts, "html": ""}


BEFORE_RESULTS = {"emails": [
    _email("a@cmp.example", "2019-03", "2019-03", "20190301000000", "/team"),
    _email("b@cmp.example", "2019-01", "2020-01", "20190101000000", "/contact", occurrences=2),
    _email("gone@cmp.example", "2018-02", "2018-02", "20180201000000", "/old"),
], "subdomains": [{"value": "www.cmp.example", "first_seen": "2018-01", "last_seen": "2020-01",
                   "occurrences": 3}]}
AFTER_RESULTS = {"emails": [
    _email("b@cmp.example", "2019-01", "2024-05", "20190101000000", "/contact", occurrences=5),
    _email("new@cmp.example", "2025-03", "2025-03", "20250301000000", "/press"),
    _email("c@cmp.example", "2015-01", "2016-06", "20150101000000", "/about"),
], "subdomains": [{"value": "www.cmp.example", "first_seen": "2018-01", "last_seen": "2020-01",
                   "occurrences": 3}]}

BEFORE_ROWS = [_row("20150201000000", "/about"), _row("20180201000000", "/old"),
               _row("20190101000000", "/contact"), _row("20190301000000", "/team"),
               _row("20241201000000", "/team")]
AFTER_ROWS = [_row("20150201000000", "/about"), _row("20190101000000", "/contact"),
              _row("20190301000000", "/team"), _row("20241201000000", "/team"),
              _row("20250201000000", "/team", "404"), _row("20250301000000", "/press")]
BEFORE_PAGES = [_page("20150201000000", "/about"), _page("20180201000000", "/old"),
                _page("20190101000000", "/contact"), _page("20190301000000", "/team")]
AFTER_PAGES = [_page("20190101000000", "/contact"), _page("20241201000000", "/team"),
               _page("20250301000000", "/press")]


async def _save(url_id, created, results, rows=None, pages=None, *, domain=D, status="completed",
                user_id=None, expires=NOW + timedelta(days=1), meta=None):
    await db.save_job(url_id=url_id, domain=domain, client_ip=None, created_at=created, expires_at=expires,
                      status=status, meta={"domain": domain, "pages_scraped": len(pages or []),
                                           "date_last_seen": "2024-12", **(meta or {})},
                      results=results, user_id=user_id)
    if rows is not None:
        inv = url_inventory.build(domain, rows, 1000)
        url_inventory.attach_pages(inv, pages or [])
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


async def _pair():
    await _save("older", NOW - timedelta(days=10), BEFORE_RESULTS, BEFORE_ROWS, BEFORE_PAGES)
    await _save("newer", NOW - timedelta(days=1), AFTER_RESULTS, AFTER_ROWS, AFTER_PAGES)


@pytest.mark.asyncio
async def test_what_appeared_disappeared_and_changed_and_why(client):
    await _pair()
    # Asked from the newer report: the older scan is still `before`.
    r = await client.get("/api/s/newer/compare", params={"with": "older"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["before"]["url_id"] == "older" and body["after"]["url_id"] == "newer"
    emails = body["findings"]["categories"]["emails"]
    assert emails["totals"]["appeared"] == 2 and emails["totals"]["disappeared"] == 2
    assert emails["totals"]["changed"] == 1 and emails["totals"]["unchanged"] == 0
    why = {i["value"]: i["absence"] for i in emails["appeared"] + emails["disappeared"]}
    # Archived after the older scan's index: it could not have been found.
    assert why["new@cmp.example"] == "newer_than_scan"
    # The older scan read /about, but only before this value's last sighting.
    assert why["c@cmp.example"] == "reread_before"
    # The newer scan read /team again, later, and did not find it there.
    assert why["a@cmp.example"] == "reread_after"
    # The newer scan never read /old: its absence says nothing.
    assert why["gone@cmp.example"] == "not_reread"
    change = emails["changed"][0]
    assert change["value"] == "b@cmp.example"
    assert change["changes"] == {"last_seen": ["2020-01", "2024-05"], "occurrences": [2, 5]}
    # Unchanged categories are counted, not listed.
    assert body["findings"]["categories"]["subdomains"]["totals"]["unchanged"] == 1
    totals = body["findings"]["totals"]
    assert totals["absence"]["disappeared"]["not_reread"] == 1
    assert totals["absence"]["appeared"]["newer_than_scan"] == 1
    # How far the two scans read the same pages.
    assert body["coverage"] == {"known": True, "read_by_both": 2, "read_only_before": 2,
                                "read_only_after": 1}


@pytest.mark.asyncio
async def test_the_url_inventories_are_compared_too(client):
    await _pair()
    urls = (await client.get("/api/s/older/compare", params={"with": "newer"})).json()["urls"]
    assert urls["available"] is True
    assert urls["transitions"] == {"live->removed": 1}
    changed = {c["address"]: c["changes"] for c in urls["changed"]}
    assert changed[f"{D}/team"]["state"] == ["live", "removed"]
    assert [(a["address"], a["absence"]) for a in urls["appeared"]] == [(f"{D}/press", "newer_than_scan")]
    assert [(a["address"], a["absence"]) for a in urls["disappeared"]] == [(f"{D}/old", "not_listed")]
    assert urls["totals"]["unchanged"] == 2
    assert urls["index"]["before"]["index_last"] == "2024-12" and urls["index"]["after"]["index_last"] == "2025-03"


@pytest.mark.asyncio
async def test_scans_without_a_record_of_their_reading_say_they_cannot_tell(client):
    # Two scans from before the inventory: no record of the pages they read.
    await _save("old1", NOW - timedelta(days=10), BEFORE_RESULTS)
    await _save("old2", NOW - timedelta(days=1), AFTER_RESULTS)
    body = (await client.get("/api/s/old1/compare", params={"with": "old2"})).json()
    emails = body["findings"]["categories"]["emails"]
    why = {i["value"]: i["absence"] for i in emails["appeared"] + emails["disappeared"]}
    assert why["gone@cmp.example"] == "unknown" and why["a@cmp.example"] == "unknown"
    # Still known without the record: archived after the older scan's last month.
    assert why["new@cmp.example"] == "newer_than_scan"
    assert body["urls"] == {"available": False, "missing": "both"}
    assert body["coverage"] == {"known": False}
    assert body["before"]["reads_recorded"] is False


@pytest.mark.asyncio
async def test_one_category_and_a_short_list(client):
    await _pair()
    body = (await client.get("/api/s/older/compare",
                             params={"with": "newer", "category": "emails", "limit": 1})).json()
    assert list(body["findings"]["categories"]) == ["emails"] and "urls" not in body
    emails = body["findings"]["categories"]["emails"]
    assert len(emails["appeared"]) == 1 and emails["totals"]["appeared"] == 2 and emails["truncated"]
    only_urls = (await client.get("/api/s/older/compare", params={"with": "newer", "category": "urls"})).json()
    assert "findings" not in only_urls and only_urls["urls"]["available"]


@pytest.mark.asyncio
async def test_what_cannot_be_compared_is_refused(client):
    await _pair()
    await _save("elsewhere", NOW, BEFORE_RESULTS, domain="other.example")
    await _save("running", NOW, {}, status="running")
    await _save("expired", NOW - timedelta(days=30), {}, expires=NOW - timedelta(days=1))

    async def status_of(a, b, **params):
        r = await client.get(f"/api/s/{a}/compare", params={"with": b, **params})
        return r.status_code, r.json().get("detail")
    code, detail = await status_of("older", "elsewhere")
    assert code == 422 and detail["error"] == "different_domains"
    code, detail = await status_of("older", "running")
    assert code == 409 and detail == {"error": "not_completed", "url_id": "running",
                                      "message": "Only completed scans can be compared."}
    assert (await status_of("older", "older"))[0] == 422
    assert (await status_of("older", "nope"))[0] == 404
    assert (await status_of("nope", "older"))[0] == 404
    assert (await status_of("older", "expired"))[0] == 410
    assert (await status_of("older", "newer", category="nothing"))[0] == 422
    r = await client.get("/api/s/older/compare")
    assert r.status_code == 422                                # `with` is required
    r = await client.get("/api/s/older/compare", params={"with": "newer"})
    assert r.headers["cache-control"] == "no-store"


@pytest.mark.asyncio
async def test_the_comparable_scans_are_the_ones_the_guardrail_would_give(client):
    await _pair()
    await _save("elsewhere", NOW, {}, domain="other.example")
    await _save("failed", NOW, {}, status="failed")
    await _save("expired", NOW - timedelta(days=30), {}, expires=NOW - timedelta(days=1))
    await _save("someone-elses", NOW, {}, user_id=7)
    body = (await client.get("/api/s/newer/comparable")).json()
    assert body["domain"] == D
    assert [s["url_id"] for s in body["scans"]] == ["older"]
    assert body["scans"][0]["has_urls"] is True and body["scans"][0]["pages_scraped"] == 4
    # A scan owned by an account lists nothing to whoever is not that account.
    owned = (await client.get("/api/s/someone-elses/comparable")).json()
    assert owned["scans"] == []
    assert (await client.get("/api/s/nope/comparable")).status_code == 404
    assert (await client.get("/api/s/expired/comparable")).status_code == 410


def test_the_absence_of_a_value_without_a_source_page_is_unknown():
    other = {"inventory": {"pages": {}, "summary": {"index_last": "2024-12"}}, "meta": {}}
    assert scan_compare._absence({"first_seen": "2020-01", "last_seen": "2020-01"}, {}, other,
                                 later_side=False) == "unknown"
    assert scan_compare._absence({"first_seen": "2020-01", "last_seen": "2020-01",
                                  "source_url": "not a capture"}, {}, other, later_side=False) == "unknown"


def _scan(emails, *, pages=None, read=None, judged=True):
    """A side of a comparison: `read` maps each address read to the last
    capture of it that was read."""
    return {"meta": {"last_read": "2024-06-01", "categories_searched": ["emails"]} if judged else {}, "results": {"emails": emails}, "pages": pages,
            "inventory": {"pages": {f"{D}{p}": [ts, ts] for p, ts in (read or {}).items()},
                          "entries": [], "summary": {"index_last": "2024-12"}}}


def _why(scan, other):
    found = scan_compare.compare(scan, other)["findings"]["categories"]["emails"]["disappeared"]
    return found[0]["absence"]


def test_a_value_is_looked_for_where_it_was_last_seen():
    # First on /contact in 2012, on /team until 2020.
    item = {**_email("a@cmp.example", "2012-01", "2020-05", "20120101000000", "/contact"), "pages": "1-2"}
    table = [["20120101000000", f"https://www.{D}/contact", None], ["20200501000000", f"https://www.{D}/team", None]]
    scan = _scan([item], pages=table)
    assert _why(scan, _scan([], read={"/contact": 20240101000000})) == "not_reread"
    assert _why(scan, _scan([], read={"/team": 20190101000000})) == "reread_before"
    # To the day: a capture of the same month, earlier than the last sighting.
    assert _why(scan, _scan([], read={"/team": 20200430000000})) == "reread_before"
    assert _why(scan, _scan([], read={"/team": 20200502000000})) == "reread_after"


def test_a_scan_that_counted_otherwise_does_not_change_every_value():
    def emails(**k):
        return [_email("a@cmp.example", "2012-01", "2020-05", "20120101000000", "/contact", **k)]
    def changes(old, new, **older):
        out = scan_compare.compare(_scan(old, **older), _scan(new))["findings"]["categories"]["emails"]
        return out["changed"][0]["changes"] if out["changed"] else None
    judged = emails(occurrences=2, presence="present", presence_at="2020-05-02")
    assert changes(emails(occurrences=9), judged, judged=False) is None
    # The later one corrects what the older one said of the same captures.
    assert changes(emails(presence="removed"), judged, judged=False) is None
    assert changes(emails(), emails(presence="removed", presence_at="2021-03-04"), judged=False) is None
    assert changes(emails(occurrences=1, presence="unread"), judged) == {
        "occurrences": [1, 2], "presence": ["unread", "present"]}


def test_a_change_the_older_scan_could_not_see_is_still_one():
    """Its index stops in 2024-12: what a later capture shows is of the site,
    whatever the way each scan dates."""
    def compared(old, new, *, before=None, after=None):
        found = scan_compare.compare(_scan(old, **(before or {"judged": False})), _scan(new, **(after or {})))["findings"]
        emails = found["categories"]["emails"]
        assert emails["totals"]["changed"] + emails["totals"]["unchanged"] == 1
        return found["dates_compared"], emails["changed"][0]["changes"] if emails["changed"] else None

    def seen(last, **k):
        return [_email("a@cmp.example", "2012-01", last, "20120101000000", "/contact", **k)]
    old = seen("2020-05", occurrences=9)
    assert compared(old, seen("2025-02", presence="present", presence_at="2025-02-01")) == (
        False, {"last_seen": ["2020-05", "2025-02"]})
    for state in ("removed", "page_gone"):
        assert compared(old, seen("2020-05", presence=state, presence_at="2025-02-01")) == (
            False, {"presence": [None, state]})
    # In a month its index covers, it is the method that differs.
    assert compared(old, seen("2024-12", presence="removed", presence_at="2024-12-31")) == (False, None)
    # Already said removed; the page went away since.
    assert compared(seen("2020-05", presence="removed"), seen("2020-05", presence="page_gone", presence_at="2025-02-01")
                    ) == (False, None)
    # Two scans of one method are compared in full, two of 3.0 included.
    assert compared(old, seen("2019-01"), after={"judged": False}) == (
        True, {"last_seen": ["2020-05", "2019-01"], "occurrences": [9, 1]})


def test_an_older_scan_is_known_by_the_captures_it_did_not_keep():
    item = [_email("a@cmp.example", "2012-01", "2020-05", "20120101000000", "/contact")]
    old, new = _scan(item, judged=False), _scan(item, pages=[["20120101000000", f"https://www.{D}/contact", None]])
    out = scan_compare.compare(old, new)
    assert (out["before"]["captures_recorded"], out["after"]["captures_recorded"]) == (False, True)
    assert out["findings"]["dates_compared"] is False
    # Without an index, what came after the day it was made.
    old["inventory"], old["created_at"] = None, "2026-11-20T10:00:00Z"
    later = [{**item[0], "last_seen": "2026-11"}], [{**item[0], "last_seen": "2026-12"}]
    changed = [scan_compare.compare(old, _scan(e))["findings"]["totals"]["changed"] for e in later]
    assert changed == [0, 1]
    # A scan that had no page to read is not one of an older version.
    assert scan_compare.compare(_scan([], judged=False), new)["findings"]["dates_compared"] is True


def test_two_versions_of_the_extraction_prove_no_change_of_the_site():
    """The same page, read twice by two versions: what only one of them
    recognises did not come nor go."""
    def of(scan, version):
        return {**scan, "meta": {**scan["meta"], **({"extractor": version} if version else {})}}
    item = {**_email("a@cmp.example", "2012-01", "2020-05", "20120101000000", "/team"), "occurrences": 4, "presence": "present"}
    has, lacks = _scan([item], read={"/team": 20200502000000}), _scan([], read={"/team": 20200502000000})
    for one, other, why in ((None, None, "reread_after"), (2, 2, "reread_after"), (None, 2, "other_extractor"), (3, 2, "other_extractor")):
        assert _why(of(has, one), of(lacks, other)) == why
        found = scan_compare.compare(of(lacks, one), of(has, other))["findings"]["categories"]["emails"]["appeared"]
        assert found[0]["absence"] == why
    # What the pages say by themselves stays said.
    assert _why(of(has, None), of(_scan([]), 2)) == "not_reread"
    later = {**item, "first_seen": "2025-02", "last_seen": "2025-02"}
    out = scan_compare.compare(lacks, of(_scan([later], read={"/team": 20250202000000}), 2))
    assert out["findings"]["categories"]["emails"]["appeared"][0]["absence"] == "newer_than_scan"
    assert (out["before"]["extractor"], out["after"]["extractor"]) == (None, 2)
    # Counted on more captures by the version that recognises more forms.
    more = {**item, "occurrences": 9, "first_seen": "2010-01"}
    out = scan_compare.compare(has, of(_scan([more]), 2))["findings"]
    assert out["dates_compared"] is False and out["totals"]["changed"] == 0
    assert scan_compare.compare(has, _scan([more]))["findings"]["totals"]["changed"] == 1


@needs_node
def test_the_page_folds_what_another_version_may_explain():
    item = _email("a@cmp.example", "2012-01", "2020-05", "20120101000000", "/team")
    old, new = _scan([], read={"/team": 20200502000000}), _scan([item], read={"/team": 20200502000000})
    new["meta"]["extractor"] = 2
    made = [scan_compare.compare(old, new), scan_compare.compare(new, new)]
    out = page(f"""page.win.__d = {json.dumps(made)};
      out.html = page.run("__d.map(_cmpHTML)"); out.fr = page.run("LANG = 'fr'; _cmpHTML(__d[0])");""")
    assert "two versions of WayTrace" in out["html"][0] and "two versions of WayTrace" not in out["html"][1]
    assert "older version of WayTrace" not in out["html"][0]
    row = re.search(r"<tr data-g=[^>]*>(?:(?!</tr>).)*a@cmp\.example", out["html"][0])
    assert " hidden" in row.group(0) and "Show 1 values that a difference between two versions" in out["html"][0]
    assert "deux versions de WayTrace" in out["fr"]


@needs_node
def test_the_page_says_that_the_two_scans_do_not_date_alike():
    item = [_email("a@cmp.example", "2012-01", "2020-05", "20120101000000", "/contact")]
    old, new = _scan(item, judged=False), _scan(item)
    made = [scan_compare.compare(*pair) for pair in ((old, new), (new, old), (new, new))]
    out = page(f"""page.win.__d = {json.dumps(made)};
      out.html = page.run("__d.map(_cmpHTML)"); out.fr = page.run("LANG = 'fr'; _cmpHTML(__d[0])");""")
    said = ["older version of WayTrace" in h for h in out["html"]]
    assert said == [True, True, False]
    assert "The earlier scan was made with" in out["html"][0] and "The later scan was made with" in out["html"][1]
    assert "version antérieure de WayTrace" in out["fr"]


def test_a_value_written_in_two_ways_is_one_value():
    """A finding shows the first writing it was met in, and two scans do not
    read the same first page. The link a site had in http then in https, the
    phone number written two ways, the comment a cache dates anew were each
    "taken off", on proof of a later reading, and "new"."""
    def body(link, home, phone, at):
        return (f'<html><head><link rel="canonical" href="{home}/contact">'
                f'<link rel="alternate" type="application/rss+xml" href="{home}/feed.xml"></head><body>'
                f'<a href="{link}://partner.org/page">p</a><a href="{home}/docs/bilan.pdf">bilan</a>'
                f'<iframe src="{link}://player.partner.org/v"></iframe><p>Tel : <a href="tel:{phone}">{phone}</a></p>'
                f'<!-- Performance optimized by W3 Total Cache. Learn more about it on its own page, served from disk, '
                f'generated {at} --></body></html>')
    old = {"timestamp": "20120601000000", "url": f"http://{D}/contact",
           "html": body("http", f"http://{D}", "01 42 68 53 00", "2012-06-01 10:11:12")}
    new = {"timestamp": "20200601000000", "url": f"https://www.{D}/contact",
           "html": body("https", f"https://www.{D}", "+33 1 42 68 53 00", "2020-06-01 08:09:10")}

    def side(*pages):
        inventory = url_inventory.build(D, [_row(p["timestamp"], "/contact") for p in (old, new)], 100)
        accum = finalize.new_accum()
        read = [dict(p) for p in pages]
        for page in read:
            finalize.process_page(page, D, accum, None)
        results = finalize.finalize_accum(accum)
        return {"meta": {"domain": D, "last_read": "2020-06-01"}, "results": results,
                "pages": finalize.capture_table(accum), "inventory": url_inventory.attach_pages(inventory, read)}
    both, last = side(old, new), side(new)
    for before, after in ((both, last), (last, both)):
        found = scan_compare.compare(before, after)["findings"]
        for category in ("outgoing_links", "linked_documents", "iframe_sources", "rss_feeds", "phones", "html_comments"):
            totals = found["categories"][category]["totals"]
            assert (totals["appeared"], totals["disappeared"]) == (0, 0), category
        assert found["totals"]["appeared"] == found["totals"]["disappeared"] == 0
    # And shown as the later scan writes it.
    changed = scan_compare.compare(both, last)["findings"]["categories"]["outgoing_links"]["changed"]
    assert [c["value"] for c in changed] == ["https://partner.org/page"]


def test_a_document_has_its_host_in_the_later_scan_only():
    def document(**k):
        return {"url": "/robots.txt", "first_seen": "2015-01", "last_seen": "2015-01", "occurrences": 1, **k}

    def appeared(judged):
        before, after = _scan([], judged=judged), _scan([])
        before["results"] = {"linked_documents": [document()]}
        after["results"] = {"linked_documents": [document(), document(address=f"http://blog.{D}/robots.txt")]}
        return scan_compare.compare(before, after)["findings"]["totals"]["appeared"]
    assert appeared(judged=False) == 0
    assert appeared(judged=True) == 1


def test_a_token_has_its_fingerprint_in_the_later_scan_only():
    def token(value):
        return {"token": value, "first_seen": "2015-01", "last_seen": "2015-01", "occurrences": 1}

    def totals(old, new, judged):
        before, after = _scan([], judged=judged), _scan([])
        before["results"], after["results"] = {"jwt_tokens": [token(old)]}, {"jwt_tokens": [token(new)]}
        found = scan_compare.compare(before, after)["findings"]["totals"]
        return found["appeared"], found["disappeared"]
    assert totals("eyJhbGci...", "eyJhbGci... #f04948c1", judged=False) == (0, 0)
    assert totals("eyJhbGci... #00000000", "eyJhbGci... #f04948c1", judged=True) == (1, 1)


@needs_node
def test_each_count_is_called_by_what_it_counts():
    item = [_email("a@cmp.example", "2012-01", "2020-05", "20120101000000", "/contact")]
    more = [{**item[0], "occurrences": 5}]
    made = [scan_compare.compare(_scan(item, judged=j), _scan(more, judged=j)) for j in (True, False)]
    out = page(f"""page.win.__d = {json.dumps(made)};
      out.en = page.run("__d.map(d => _cmpHTML(d))"); out.fr = page.run("LANG = 'fr'; __d.map(d => _cmpHTML(d))");
      out.address = page.run("_cmpChange({{ captures: [3, 4] }})");""")
    def plain(html):
        return html.replace("&nbsp;", " ").replace("\u00a0", " ")
    out = {"en": [plain(h) for h in out["en"]], "fr": [plain(h) for h in out["fr"]], "address": plain(out["address"])}
    # Captures read that show it, the word of the report; in two scans of 3.0,
    # which counted a value several times a page, the times it was met.
    assert "captures 1 → 5" in out["en"][0] and "captures 1 → 5" in out["fr"][0]
    assert "occurrences 1 → 5" in out["en"][1] and "occurrences 1 → 5" in out["fr"][1]
    assert "captures 3 → 4" in out["address"]
    assert "occurrence" not in (out["en"][0] + out["fr"][0]).lower()
    # The months of the pages it chose, which are not those of its values.
    assert "Period of the pages" in out["en"][0] and "Values seen" not in out["en"][0]


def test_a_page_read_on_the_bare_domain_says_nothing_of_www():
    """The other scan read http://cmp.example/, a page for sale, after the
    last sighting on https://www.cmp.example/: it did not read that page."""
    item = {**_email("a@cmp.example", "2019-03", "2019-03", "20190301000000", "/"), "pages": "1"}
    scan = _scan([item], pages=[["20190301000000", f"https://www.{D}/", None]])
    bare = _scan([], pages=[["20190401000000", f"http://{D}/", None]], read={"/": 20190401000000})
    assert _why(scan, bare) == "not_reread"
    www = _scan([], pages=[["20190401000000", f"https://www.{D}/", None]], read={"/": 20190401000000})
    assert _why(scan, www) == "reread_after"


def test_a_header_is_read_again_only_on_a_capture_downloaded():
    """The other scan downloaded the page in 2014 only, and counted a capture of
    2023 with the same content: the headers of 2023 were never read."""
    header = {"header": "server", "value": "nginx/1.14.0", "type": "server", "first_seen": "2018-01", "last_seen": "2018-01",
              "occurrences": 1, "source_url": f"https://web.archive.org/web/20180101000000/https://www.{D}/"}
    scan = {**_scan([]), "results": {"http_headers": [header]}, "meta": {"last_read": "2024-06-01", "categories_searched": ["http_headers"]}}
    other = {**_scan([]), "results": {"http_headers": []}, "meta": {"last_read": "2024-06-01", "categories_searched": ["http_headers"]}}
    other["inventory"]["pages"] = {f"{D}/": [20140101000000, 20230101000000]}
    found = scan_compare.compare(scan, other)["findings"]["categories"]["http_headers"]["disappeared"]
    assert [v["absence"] for v in found] == ["reread_before"]
    # A value of the page itself was there to be read in 2023.
    item = {**_email("a@cmp.example", "2018-01", "2018-01", "20180101000000", "/")}
    other = _scan([])
    other["inventory"]["pages"] = {f"{D}/": [20140101000000, 20230101000000]}
    assert _why(_scan([item]), other) == "reread_after"


@pytest.mark.parametrize("category,old,new", [
    # A structured address once kept in lower case, now as the site writes it.
    ("addresses", {"value": "12 bis quai des forges, 69007, lyon", "street": "12 bis quai des forges"},
     {"value": "12 bis Quai des Forges, 69007, Lyon", "street": "12 bis Quai des Forges"}),
    # A tenant once shown by an address made up for it, now by itself.
    ("auth_providers", {"platform": "okta", "tenant": "acme", "pivot_url": "https://acme.okta.com/admin/dashboard"},
     {"platform": "okta", "tenant": "acme"}),
    ("auth_providers", {"platform": "cognito", "tenant": "eu-west-3_abcdef123", "pivot_url": "https://x.example/"},
     {"platform": "cognito", "tenant": "eu-west-3_AbCdEf123"}),
    ("auth_providers", {"platform": "workos", "pivot_url": "https://dashboard.workos.example/"}, {"platform": "workos"}),
])
def test_a_value_shown_otherwise_by_a_later_version_is_one_value(category, old, new):
    seen = {"first_seen": "2020-01", "last_seen": "2020-01", "occurrences": 1}
    before, after = ({**_scan([]), "results": {category: [{**item, **seen}]}} for item in (old, new))
    totals = scan_compare.compare(before, after)["findings"]["totals"]
    assert (totals["appeared"], totals["disappeared"], totals["unchanged"]) == (0, 0, 1)


def test_the_captures_of_the_other_scan_are_read_once(monkeypatch):
    """A value gone was looked for in the whole table of the other scan, which
    holds every capture: a thousand values over a few thousand captures took
    seconds of a request."""
    values, captures = 1000, 3000
    table = [["20180101000000", f"https://www.{D}/p{i}", None] for i in range(values)]
    emails = [{**_email(f"u{i}@{D}", "2018-01", "2018-01", "20180101000000", f"/p{i}"), "pages": str(i + 1)}
              for i in range(values)]
    other = _scan([], pages=[[f"2023{i % 12 + 1:02d}01000000", f"https://www.{D}/q{i}", None] for i in range(captures)]
                  + [["20230601000000", f"https://www.{D}/p{i}", None] for i in range(values)],
                  read={f"/p{i}": 20230601000000 for i in range(values)})
    calls = []
    address_of = scan_compare.ui.address_of
    monkeypatch.setattr(scan_compare.ui, "address_of", lambda url: calls.append(url) or address_of(url))
    gone = scan_compare.compare(_scan(emails, pages=table), other, only="emails")["findings"]["totals"]["absence"]
    assert gone["disappeared"]["reread_after"] == values
    assert len(calls) <= 2 * (captures + values) + values
