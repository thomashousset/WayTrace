"""The categories a scan searched: recorded with it, and left out of a
comparison when one of the two scans did not search them.

A scan limited to e-mail addresses holds an empty list for everything else.
Set against a full scan, 1730 of its 1784 values were "gone, page read again
without the value": the page had been read, and nothing had looked for them.
"""
from __future__ import annotations

import json
import sys
from datetime import timedelta

import pytest

from config import settings
from services import scan_compare, scan_scope
from services.extractor import finalize, registry
from services.extractor.item_values import item_value
from tests.node_page import ROOT, needs_node, page
from tests.test_presence_proved import OTHER, W, cap, scan  # noqa: F401  (scan is a fixture)
from tests.test_scan_compare import D, NOW, _email, _page, _row, _save, client  # noqa: F401

PERSONAL = {"usernames", "messaging_handles", "bank_details"}
HOME = ('<a href="mailto:jane@acme-atelier.fr">jane@acme-atelier.fr</a> <a href="https://partner.example/x">x</a>'
        '<a href="/docs/plan.pdf">plan</a>')


# --- what is recorded -------------------------------------------------------------

def test_a_scan_records_the_categories_it_searched(scan):  # noqa: F811
    pages = [cap("20200601", W + "/", HOME), OTHER]
    _, job, _ = scan(pages)
    assert job["meta"]["categories_searched"] == [c for c in registry.names() if c not in PERSONAL]
    results, job, _ = scan(pages, categories=["subdomains", "emails", "usernames"])
    # In the order of the registry, and without what the instance leaves out.
    assert job["meta"]["categories_searched"] == [c for c in registry.names() if c in ("emails", "subdomains")]
    assert results["emails"] and not results["outgoing_links"]


def test_a_scan_with_no_page_to_read_records_them_too(scan):  # noqa: F811
    _, job, _ = scan([cap("20200601", W + "/", status="404")], categories=["emails"])
    assert job["meta"]["pages_scraped"] == 0 and job["meta"]["categories_searched"] == ["emails"]


def test_personal_data_turned_on_during_a_scan_was_not_searched(scan, monkeypatch):  # noqa: F811
    monkeypatch.setattr(settings, "personal_data_categories", True)
    _, job, _ = scan([cap("20200601", W + "/", HOME), OTHER])
    assert PERSONAL <= set(job["meta"]["categories_searched"])
    calls = iter([frozenset(PERSONAL), frozenset()])
    monkeypatch.setattr(scan_scope.registry, "switched_off", lambda: next(calls, frozenset()))
    _, job, _ = scan([])
    assert not PERSONAL & set(job["meta"]["categories_searched"])


# --- what is read back ------------------------------------------------------------

def _scan(results, *, searched=None, asked=None):
    return {"meta": {} if searched is None else {"categories_searched": searched}, "results": results,
            "categories_asked": asked}


def test_an_older_scan_says_what_it_can_and_no_more():
    every = {c: [] for c in registry.names()}
    left_to_the_instance = _scan({**every, "emails": [{"value": "a@b.fr"}]})
    assert scan_scope.searched(left_to_the_instance, "emails") is True
    assert scan_scope.searched(left_to_the_instance, "phones") is None
    # A category its version did not have.
    without = {c: [] for c in registry.names() if c != "assigned_secrets"}
    assert scan_scope.searched(_scan(without), "assigned_secrets") is False
    # Launched with a list: what is not in it was not searched. What collects
    # personal data may have been left out all the same.
    limited = _scan(every, asked=["emails", "usernames"])
    assert [scan_scope.searched(limited, c) for c in ("emails", "phones", "usernames")] == [True, False, None]
    assert scan_scope.searched(_scan({}), "emails") is None


def test_a_recorded_scan_is_taken_at_its_word():
    scan_ = _scan({"emails": [], "phones": [], "usernames": [{"value": "x"}]}, searched=["emails"], asked=["phones"])
    assert [scan_scope.searched(scan_, c) for c in ("emails", "phones", "usernames")] == [True, False, None]


def test_the_categories_another_one_fills_are_all_known(monkeypatch):
    """Each category searched alone, on the synthetic site of tools/capture:
    where it does not show what it shows in a full scan, FILLED_WITH says why."""
    monkeypatch.setattr(settings, "personal_data_categories", True)
    monkeypatch.syspath_prepend(str(ROOT / "tools" / "capture"))
    import synthetic
    rows = [r for r in synthetic.index(synthetic.DOMAIN) if r["status"] == "200" and "html" in r["mimetype"]][::9]
    pages = [synthetic.page(r["url"], r["timestamp"]) for r in rows]

    def values(categories, name):
        results = finalize.extract_all([dict(p) for p in pages], synthetic.DOMAIN, categories)
        if categories is None or "analytics_trackers" in categories:
            finalize.merge_analytics_ids(results)
        return {str(item_value(name, i)) for i in results[name]}
    full = finalize.extract_all([dict(p) for p in pages], synthetic.DOMAIN)
    finalize.merge_analytics_ids(full)
    differ = set()
    for name in registry.names():
        if name == "analytics_ids":
            continue        # emptied into analytics_trackers
        here = {str(item_value(name, i)) for i in full[name]}
        if values([name], name) != here:
            differ.add(name)
            assert values([name, *scan_scope.FILLED_WITH.get(name, ())], name) == here, name
    assert differ == set(scan_scope.FILLED_WITH)
    sys.modules.pop("synthetic", None)


# --- the comparison ---------------------------------------------------------------

EVERY = {c: [] for c in registry.names()}
SEARCHED = [c for c in registry.names() if c not in PERSONAL]
PHONE = {"value": "+33142685300", "raw": "01 42 68 53 00", "first_seen": "2019-01", "last_seen": "2019-01",
         "occurrences": 1, "source_url": f"https://web.archive.org/web/20190101000000/https://www.{D}/contact"}
ROWS = [_row("20190101000000", "/contact"), _row("20240101000000", "/contact")]
READ = [_page("20190101000000", "/contact"), _page("20240101000000", "/contact")]


def _mail(n=1):
    return [_email(f"m{i}@{D}", "2019-01", "2024-01", "20190101000000", "/contact") for i in range(n)]


@pytest.mark.asyncio
async def test_what_one_scan_did_not_search_is_named_and_not_counted(client):  # noqa: F811
    await _save("full", NOW - timedelta(days=9), {**EVERY, "emails": _mail(), "phones": [PHONE]}, ROWS, READ,
                meta={"categories_searched": SEARCHED})
    await _save("mail", NOW - timedelta(days=1), {**EVERY, "emails": _mail()}, ROWS, READ,
                meta={"categories_searched": ["emails"]})
    found = (await client.get("/api/s/full/compare", params={"with": "mail"})).json()["findings"]
    totals = found["totals"]
    assert (totals["appeared"], totals["disappeared"], totals["changed"], totals["unchanged"]) == (0, 0, 0, 1)
    assert list(found["categories"]) == ["emails"] and found["compared"] == 1
    # By name, without a word of the values.
    assert found["not_searched"]["after"] == [c for c in registry.names() if c != "emails"]
    assert set(found["not_searched"]["before"]) == PERSONAL
    assert PHONE["value"] not in json.dumps(found)
    alone = (await client.get("/api/s/full/compare", params={"with": "mail", "category": "phones"})).json()["findings"]
    assert alone["not_searched"] == {"before": [], "after": ["phones"]} and alone["compared"] == 0


@pytest.mark.asyncio
async def test_an_older_scan_with_nothing_there_may_not_have_looked(client):  # noqa: F811
    await _save("old", NOW - timedelta(days=9), {**EVERY, "emails": _mail()}, ROWS, READ)
    await _save("new", NOW - timedelta(days=1), {**EVERY, "emails": _mail(2), "phones": [PHONE]}, ROWS, READ,
                meta={"categories_searched": SEARCHED})
    body = (await client.get("/api/s/old/compare", params={"with": "new"})).json()
    found = body["findings"]["categories"]
    assert body["before"]["categories_recorded"] is False and body["after"]["categories_recorded"] is True
    assert found["phones"]["appeared"][0]["absence"] == "maybe_not_searched"
    # It has addresses: it did look for them.
    assert found["emails"]["appeared"][0]["absence"] == "reread_after"
    assert body["findings"]["totals"]["absence"]["appeared"]["maybe_not_searched"] == 1


@pytest.mark.asyncio
async def test_an_older_scan_launched_with_a_list_is_read_from_it(client):  # noqa: F811
    import db
    await _save("old", NOW - timedelta(days=9), {**EVERY, "emails": _mail()}, ROWS, READ)
    await _save("new", NOW - timedelta(days=1), {**EVERY, "emails": _mail(), "phones": [PHONE]}, ROWS, READ,
                meta={"categories_searched": SEARCHED})
    conn = await db.get_db()
    for stored, expected in (('{"categories": ["emails"]}', True), ('{"categories": null}', False), ("[1]", False),
                             ("not json", False)):
        await conn.execute("UPDATE jobs SET config_json = ? WHERE url_id = 'old'", (stored,))
        await conn.commit()
        found = (await client.get("/api/s/old/compare", params={"with": "new"})).json()["findings"]
        assert ("phones" in found["not_searched"]["before"]) is expected, stored
        assert ("phones" in found["categories"]) is not expected, stored
    await conn.close()


def test_a_category_filled_by_one_nobody_searched_is_not_called_taken_off():
    def side(searched, *links):
        return {"meta": {"domain": D, "categories_searched": searched, "last_read": "2024-01-01"},
                "results": {**EVERY, "outgoing_links": [
                    {"url": u, "first_seen": "2019-01", "last_seen": "2019-01", "occurrences": 1,
                     "source_url": PHONE["source_url"]} for u in links]},
                "pages": [], "inventory": {"pages": {f"{D}/contact": [20240101000000, 20240101000000]}, "entries": [],
                                           "summary": {"index_last": "2024-01"}}}
    # With social_profiles the link is there; without, it stays among the others.
    full, links = side(SEARCHED, "https://a.example/"), side(["outgoing_links"], "https://a.example/", "https://x.com/acme")
    found = scan_compare.compare(full, links)["findings"]["categories"]["outgoing_links"]
    assert [(v["value"], v["absence"]) for v in found["appeared"]] == [("https://x.com/acme", "maybe_not_searched")]
    found = scan_compare.compare(side(["outgoing_links"]), links)["findings"]["categories"]["outgoing_links"]
    assert {v["absence"] for v in found["appeared"]} == {"reread_after"}


# --- the page ---------------------------------------------------------------------

COMPARED = {
    "domain": D, "before": {"url_id": "a"}, "after": {"url_id": "b"}, "coverage": {"known": False},
    "findings": {"totals": {"appeared": 0, "disappeared": 0, "changed": 0, "unchanged": 1}, "compared": 1,
                 "categories": {"emails": {"totals": {"unchanged": 1}}},
                 "not_searched": {"before": ["usernames"], "after": ["usernames", "phones", "analytics_ids", "api_keys"]}}}


@needs_node
def test_the_page_names_them_by_scan():
    out = page(f"""page.win.__d = {json.dumps(COMPARED)};
      out.en = page.run("_cmpHTML(__d)");
      out.fr = page.run("LANG = 'fr'; _cmpNotSearched(__d.findings.not_searched)");
      out.none = page.run("_cmpNotSearched({{ before: [], after: [] }}) + _cmpNotSearched(undefined)");
      out.common = page.run("LANG = 'en'; __d.findings.compared = 0; __d.findings.categories = {{}}; _cmpFindings(__d.findings)");""")
    rows = "".join(out["en"].split('id="cmp-notsearched"')[1:])
    assert "Categories not searched" in rows
    later, both = rows.index("By the later scan"), rows.index("By either scan")
    assert later < rows.index("API keys") < rows.index("Phone numbers") < both
    label = page("out.l = page.run(\"catLabel('usernames')\");")["l"]
    assert rows.index(label) > both and rows.count(label) == 1
    # Shown inside another category wherever it has values: not named apart.
    assert "Analytics IDs" not in rows and "By the earlier scan" not in rows
    assert "Par le scan le plus récent" in out["fr"] and "Par aucun des deux" in out["fr"]
    assert out["none"] == ""
    assert "searched no category in common" in out["common"] and "No finding differs" not in out["common"]
    assert "No finding differs in the categories both scans searched." in out["en"]
