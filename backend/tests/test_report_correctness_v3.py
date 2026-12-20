"""Four wrong answers the review of the v3 interface found in the report.

* The URL tab of an exported report read "The inventory could not be read."
  under filters that did nothing: the file has no server to ask for the list
  (its policy forbids any request). It now embeds the removed addresses and
  those with a sensitive name, and says the rest is on the instance.
* The header counted the categories with the report opened before: it is
  drawn before renderReport2 replaces _r2 ("3 findings in 3 of 66
  categories" for a report whose scope is 68).
* An address with a broken escape ("#/s/%E0%A4%A") threw "URI malformed" in
  the middle of a view change.
* A value with "$&" or "$$" in it was rewritten in the tooltip that is there
  to show it whole: String.replace read them as patterns.

The page's own code runs under Node, on tests/fake_page.js.
"""
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

import db
from routers import public
from services import url_inventory
from store import store

ROOT = Path(__file__).resolve().parents[2]
APP_PATH = ROOT / "frontend" / "app.js"
APP = APP_PATH.read_text(encoding="utf-8")
PAGE = Path(__file__).resolve().parent / "fake_page.js"
NOW = datetime.now(timezone.utc)
D = "inv.example"


def _node():
    for cand in (os.environ.get("WT_NODE"), shutil.which("node")):
        if not cand:
            continue
        try:
            if subprocess.run([cand, "-e", "0"], capture_output=True, timeout=20).returncode == 0:
                return cand
        except (OSError, subprocess.SubprocessError):
            continue
    return None


needs_node = pytest.mark.skipif(not _node(), reason="no node binary (set WT_NODE to run the page's own code)")


def _page(body: str, **opts) -> dict:
    """Run `body` against app.js loaded on the fake page; it ends with
    console.log(JSON.stringify(...)) of what the test reads."""
    # The exit: a page left alone keeps polling, and Node would wait for it.
    script = (f"const page = require({json.dumps(str(PAGE))}).load({json.dumps(str(APP_PATH))}, "
              f"{json.dumps(opts)});\n" + body + "\nprocess.exit(0);")
    out = subprocess.run([_node(), "-e", script], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr[-2000:]
    return json.loads(out.stdout.strip().splitlines()[-1])


def _item(value, **extra):
    return {"value": value, "first_seen": "2020-01", "last_seen": "2024-05", "occurrences": 2,
            "source_url": "https://web.archive.org/web/20200101000000/https://a.example/", "source_page_id": 1, **extra}


def _job(results, meta=None, **extra):
    return {"url_id": "id" + str(abs(hash(json.dumps(results, sort_keys=True))) % 10 ** 8), "domain": "a.example",
            "status": "completed", "created_at": "2026-12-01T10:00:00", "completed_at": "2026-12-01T10:05:00",
            "results": results, "meta": meta or {"snapshots_analyzed": 10, "pages_scraped": 10,
                                                 "total_snapshots_found": 100}, **extra}


# --- the header ---------------------------------------------------------------

@needs_node
def test_the_header_counts_the_categories_of_the_report_it_heads():
    plain = _job({"emails": [_item("a@a.example")]})
    personal = _job({"usernames": [_item("jdoe")], "bank_details": [_item("FR76 0000")],
                     "emails": [_item("b@a.example")]})
    body = """
const said = (id) => page.text(id).match(/in (\\d+) of (\\d+) categories/);
page.win.__a = %s; page.win.__b = %s;
const out = {};
// First report of the session: _r2 still empty when the header is drawn.
page.run('renderV2InLegacyView(__b)');
out.first = said('res-meta').slice(1); out.scope = page.run('_r2ScopeCats().length');
// Then a report without personal data, after one with.
page.run('renderV2InLegacyView(__a)');
out.after = said('res-meta').slice(1); out.scope2 = page.run('_r2ScopeCats().length');
console.log(JSON.stringify(out));
""" % (json.dumps(plain), json.dumps(personal))
    out = _page(body)
    assert out["first"] == ["3", str(out["scope"])]
    assert out["after"] == ["1", str(out["scope2"])]
    assert out["scope"] == out["scope2"] + 2          # usernames and bank details count only with findings


# --- the router ---------------------------------------------------------------

@needs_node
def test_a_broken_escape_in_the_address_is_an_unknown_address():
    body = """
const out = {};
for (const h of ['#/s/%E0%A4%A', '#/compare/%E0%A4%A/x', '#/scope/%ZZ']) {
  try { page.run(`navigate(${JSON.stringify(h)})`); out[h] = page.el('view-notfound').classList.contains('active'); }
  catch (e) { out[h] = String(e && e.message); }
}
page.run(`navigate('#/s/abc%20def')`); out.good = page.run('publicScanUrlId');
console.log(JSON.stringify(out));
"""
    out = _page(body)
    assert out == {"#/s/%E0%A4%A": True, "#/compare/%E0%A4%A/x": True, "#/scope/%ZZ": True, "good": "abc def"}


# --- the dollar signs ---------------------------------------------------------

@needs_node
def test_a_value_with_dollar_signs_is_shown_whole_in_its_tooltip():
    v = "https://cdn.example/app.js?v=$$1&x=$&&y=$`z$'" + "q" * 80
    body = """
const v = %s;
const html = page.run(`_r2Cut(${JSON.stringify(v)}, 40)`);
const title = /title="([^"]*)"/.exec(html)[1].replace(/&amp;/g, '&').replace(/&#39;/g, "'").replace(/&quot;/g, '"');
page.run(`report2State.filter = ${JSON.stringify('$&x$$')}`);
const tok = page.run(`report2RenderTokens(); document.getElementById('r2-tokens').innerHTML`);
console.log(JSON.stringify({ title, tok }));
""" % json.dumps(v)
    out = _page(body)
    assert out["title"] == "Full value: " + v
    label = re.search(r'aria-label="([^"]*)"', out["tok"]).group(1)
    assert label.endswith("&quot;$&amp;x$$&quot;"), label


def test_no_value_from_a_page_is_used_as_a_replacement_string():
    # The fills that carry text from a page, a user or the server hand it
    # over through a function.
    for needle in ("t('cut.t').replace('{v}', () => s)", ".replace('{q}', () => report2State.filter.trim())",
                   "t('rp.remove_filter').replace('{f}', () => k + ' ' + v)",
                   "t('guide.bad_h').replace('{d}', () =>", "t('scope.left.words').replace('{w}', () =>",
                   "t('urls.proof.gone').replace('{s}', () =>"):
        assert needle in APP, needle


# --- the URL tab of an export ---------------------------------------------------

def _row(ts, url, status="200"):
    return {"timestamp": ts, "url": url, "status": status, "mimetype": "text/html", "digest": "A"}


ROWS = [
    _row("20100101000000", f"http://www.{D}/team"), _row("20120101000000", f"http://www.{D}/team", "404"),
    _row("20110101000000", f"http://www.{D}/old"), _row("20130101000000", f"http://www.{D}/old", "410"),
    _row("20200101000000", f"https://{D}/.env", "404"),
    _row("20200101000000", f"https://{D}/backup.sql"), _row("20240101000000", f"https://{D}/backup.sql"),
    _row("20240101000000", f"https://{D}/"), _row("20240201000000", f"https://{D}/contact"),
]


@pytest_asyncio.fixture
async def client(tmp_path):
    from main import app
    await store._reset_for_tests()
    await db.init_db(str(tmp_path / "wt.db"))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c
    await store._reset_for_tests()
    db._db_path = None


async def _seed(url_id, inventory=True):
    inv = url_inventory.build(D, ROWS, 1000)
    await db.save_job(url_id=url_id, domain=D, client_ip=None, created_at=NOW, expires_at=NOW + timedelta(days=1),
                      status="completed", meta={"urls": {"available": True, **inv["summary"]}}, results={})
    if inventory:
        await db.save_scan_urls(url_id, 1, url_inventory.pack(inv))


def _preload(html: str) -> dict:
    return json.loads(re.search(r"window\.__WAYTRACE_PRELOAD__ = (\{.*?\});</script>", html, re.S).group(1))


@pytest.mark.asyncio
async def test_the_export_embeds_the_removed_and_sensitive_addresses(client, monkeypatch):
    await _seed("scanU")
    x = _preload((await client.get("/api/s/scanU/export.html")).text)["urls_excerpt"]
    addresses = [i["address"] for i in x["items"]]
    # Removed first, the most recent removal first, then the sensitive ones,
    # most recently seen first; nothing else.
    assert addresses == [f"{D}/old", f"{D}/team", f"{D}/backup.sql", f"{D}/.env"]
    assert x["removed"] == 2 and x["sensitive"] == 2
    # What the tab draws of an address, not the whole entry.
    assert set(x["items"][0]) <= set(public._EXPORT_URL_FIELDS) and "codes" not in x["items"][0]
    # Bounded.
    monkeypatch.setattr(public, "_EXPORT_URLS", 2)
    x = _preload((await client.get("/api/s/scanU/export.html")).text)["urls_excerpt"]
    assert [i["address"] for i in x["items"]] == [f"{D}/old", f"{D}/team"] and x["sensitive"] == 2


@pytest.mark.asyncio
async def test_an_export_without_an_inventory_has_no_excerpt(client):
    await _seed("scanV", inventory=False)
    assert "urls_excerpt" not in _preload((await client.get("/api/s/scanV/export.html")).text)


@needs_node
def test_the_url_tab_of_an_export_asks_nothing_and_shows_what_it_holds():
    meta = {"snapshots_analyzed": 3, "pages_scraped": 3, "total_snapshots_found": 9,
            "urls": {"available": True, "addresses": 40, "rows_read": 90, "index_first": "2010-01-01",
                     "index_last": "2024-02-01", "by_state": {"removed": 2, "live": 38}, "by_kind": {"page": 40}}}
    item = {"address": "inv.example/old", "url": "http://www.inv.example/old", "kind": "page", "state": "removed",
            "removed_by": "gone", "first_seen": "2011-01-01", "last_seen": "2013-01-01", "captures": 2,
            "statuses": [{"status": 200, "from": "2011-01-01", "to": "2011-01-01", "captures": 1}],
            "last_ok": "2011-01-01", "gone": {"date": "2013-01-01", "status": 410,
                                               "capture_url": "https://web.archive.org/web/20130101000000/http://www.inv.example/old"},
            "first_capture_url": "https://web.archive.org/web/20110101000000/http://www.inv.example/old",
            "last_capture_url": "https://web.archive.org/web/20130101000000/http://www.inv.example/old"}
    with_list = _job({"emails": [_item("a@a.example")]}, meta, urls_excerpt={"items": [item], "removed": 1, "sensitive": 0})
    without = _job({"emails": [_item("a@a.example")]}, meta)
    body = """
const out = {};
page.run('renderV2InLegacyView(__WAYTRACE_PRELOAD__); report2SetView("urls")');
out.main = page.el('r2-main').innerHTML; out.list = page.el('u-list').innerHTML;
page.win.__other = %s;
page.run('renderV2InLegacyView(__other); report2SetView("urls")');
out.none = page.el('r2-main').innerHTML;
out.fetched = page.fetched;
console.log(JSON.stringify(out));
""" % json.dumps(without)
    out = _page(body, preload=with_list)
    assert out["fetched"] == []           # nothing at all: the file's policy would refuse it anyway
    assert "could not be read" not in out["main"] + out["list"] + out["none"]
    assert "This offline copy holds 1 of the 40 addresses" in out["main"]
    assert "inv.example/old" in out["list"] and "u-filters" not in out["main"]
    assert "The list of addresses is not in this offline copy" in out["none"] and 'id="u-list"' not in out["none"]
