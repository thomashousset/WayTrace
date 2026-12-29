"""The search of the text of the pages counts every page it finds, and dates
the word on each address: the first and the last capture that hold it.

The answer gave the 50 best pages, and the screen said "50 pages" for a word
on 120 of them. The pages of another scan in the same base never count.
"""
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
from db import count_scan_pages, index_scan_pages, init_db, save_job, search_scan_pages
from main import app
from store import store
from tests.node_page import FRONTEND, PAGE, needs_node, run_node


@pytest_asyncio.fixture(autouse=True)
async def fresh_db(tmp_path, monkeypatch):
    p = str(tmp_path / "wt.db")
    monkeypatch.setattr(settings, "database_url", p)
    await init_db(p)
    await store._reset_for_tests()
    yield p
    db._db_path = None


@pytest_asyncio.fixture
async def client():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


async def _scan(url_id: str, rows: list[tuple[str, str, str]]) -> None:
    now = datetime.now(timezone.utc)
    await save_job(url_id=url_id, domain="shop.example", client_ip="1.1.1.1", created_at=now,
                   expires_at=now + timedelta(days=7), status="completed", meta={}, results={})
    await index_scan_pages(url_id, rows)


def _ts(year: int, n: int) -> str:
    return f"{year}{1 + n % 12:02d}{1 + n % 28:02d}120000"


# 120 captures that hold the word, on five addresses, the oldest address not
# being the first indexed; then pages without it: words that only look like
# it, and older captures of an address that did not have it yet.
_ADDR = {"/wholesale": (2009, 50), "/": (2004, 40), "/contact": (2012, 20), "/about": (2015, 7), "/legal": (2020, 3)}
ROWS = [(_ts(year + n // 12, n), "http://shop.example" + path, f"Our wholesale terms, page {n}.")
        for path, (year, count) in _ADDR.items() for n in range(count)]
DECOYS = [(_ts(2010, n), "http://shop.example/blog", f"A whole sale, wholesal, unwholesale, issue {n}.") for n in range(15)]
DECOYS += [(_ts(2001, n), "http://shop.example/contact", "Write to us.") for n in range(4)]
DECOYS += [(_ts(2011, n), "http://shop.example/news", "Nothing to see here.") for n in range(10)]


@pytest.mark.asyncio
async def test_the_number_is_every_page_and_not_the_fifty_shown(client):
    await _scan("big", ROWS + DECOYS)
    body = (await client.get("/api/s/big/search", params={"q": "wholesale"})).json()
    assert body["count"] == 50 and len(body["results"]) == 50
    assert body["total"] == 120 and body["address_count"] == 5
    assert all("<mark>" in r["snippet"] and "/blog" not in r["url"] for r in body["results"])
    # The oldest first, each with its exact first and last capture.
    want = sorted((("http://shop.example" + path, [ts for ts, url, _ in ROWS if url.endswith("example" + path)])
                   for path in _ADDR), key=lambda x: min(x[1]))
    assert body["addresses"] == [{"address": url[7:], "url": url, "last_url": url, "captures": len(ts), "first": min(ts),
                                  "last": max(ts)} for url, ts in want]
    assert [a["url"][19:] for a in body["addresses"]] == ["/", "/wholesale", "/contact", "/about", "/legal"]


@pytest.mark.asyncio
async def test_one_address_gives_its_captures_by_date(client):
    await _scan("one", ROWS + DECOYS)
    body = (await client.get("/api/s/one/search", params={"q": "wholesale", "url": "http://shop.example/wholesale",
                                                          "limit": 200})).json()
    stamps = sorted(ts for ts, url, _ in ROWS if url.endswith("/wholesale"))
    assert [r["timestamp"] for r in body["results"]] == stamps
    assert {r["url"] for r in body["results"]} == {"http://shop.example/wholesale"}
    assert all("<mark>wholesale</mark>" in r["snippet"] for r in body["results"])
    assert body["url"] == "http://shop.example/wholesale" and body["count"] == 50 and "addresses" not in body
    # An address that holds no such page, and one of the decoys, have none.
    for url in ("http://shop.example/news", "http://shop.example/blog", "http://other.example/"):
        assert (await client.get("/api/s/one/search", params={"q": "wholesale", "url": url})).json()["results"] == []


@pytest.mark.asyncio
async def test_an_address_gives_two_hundred_captures_at_most():
    await _scan("many", [(_ts(2000 + n // 12, n), "http://shop.example/", f"wholesale {n}") for n in range(230)])
    got = await search_scan_pages("many", "wholesale", limit=1000, url="http://shop.example/")
    assert len(got) == 200 and got == sorted(got, key=lambda r: r["timestamp"])
    assert (await count_scan_pages("many", "wholesale"))["addresses"][0]["captures"] == 230


@pytest.mark.asyncio
async def test_another_scan_of_the_same_base_never_counts(client):
    # Before, between and after: its rowids border those of the scan asked.
    await _scan("before", [(_ts(2001, n), "http://shop.example/", "wholesale before") for n in range(9)])
    await _scan("asked", ROWS[:30])
    await _scan("after", [(_ts(1999, n), "http://shop.example/wholesale", "wholesale after") for n in range(9)]
                + [(_ts(1998, 0), "http://elsewhere.example/", "wholesale elsewhere")])
    body = (await client.get("/api/s/asked/search", params={"q": "wholesale"})).json()
    assert body["total"] == 30 and body["address_count"] == 1
    assert body["addresses"] == [{"address": "shop.example/wholesale", "url": "http://shop.example/wholesale",
                                  "last_url": "http://shop.example/wholesale", "captures": 30,
                                  "first": min(ts for ts, _, _ in ROWS[:30]), "last": max(ts for ts, _, _ in ROWS[:30])}]
    got = (await client.get("/api/s/asked/search", params={"q": "wholesale", "url": "http://shop.example/wholesale",
                                                           "limit": 200})).json()["results"]
    assert len(got) == 30 and not any("after" in r["snippet"] for r in got)
    for url in ("http://shop.example/", "http://elsewhere.example/"):
        assert (await client.get("/api/s/asked/search", params={"q": "wholesale", "url": url})).json()["results"] == []
    # A scan with no page kept, and a word of no page.
    await _scan("empty", [])
    assert await count_scan_pages("empty", "wholesale") == {"total": 0, "address_count": 0, "addresses": []}
    assert await count_scan_pages("asked", "zzznowhere") == {"total": 0, "address_count": 0, "addresses": []}
    assert await count_scan_pages("asked", " , ") == {"total": 0, "address_count": 0, "addresses": []}


@pytest.mark.asyncio
async def test_the_forms_of_an_address_are_one_address(client):
    # http and https, www or not, a default port: one address, dated from the
    # first of all its captures to the last, as the inventory counts them.
    forms = [("20040307120000", "http://www.shop.example/terms"), ("20090325120000", "http://shop.example:80/terms"),
             ("20170216120000", "https://www.shop.example/terms"), ("20250627120000", "https://shop.example/terms"),
             ("20060925120000", "http://shop.example/terms")]
    # Kept apart, as by the inventory: the case of the path, a trailing slash,
    # another host of the domain.
    apart = [("20050101120000", "http://shop.example/Terms"), ("20100101120000", "https://shop.example/terms/"),
             ("20030101120000", "http://blog.shop.example/terms"), ("20030101120000", "http://www.blog.shop.example/terms")]
    await _scan("forms", [(ts, url, "wholesale terms") for ts, url in forms + apart])
    body = (await client.get("/api/s/forms/search", params={"q": "wholesale"})).json()
    assert body["total"] == 9 and body["address_count"] == 4
    assert body["addresses"] == [
        {"address": "blog.shop.example/terms", "url": "http://blog.shop.example/terms", "last_url": "http://blog.shop.example/terms",
         "captures": 2, "first": "20030101120000", "last": "20030101120000"},
        {"address": "shop.example/terms", "url": "http://www.shop.example/terms", "last_url": "https://shop.example/terms",
         "captures": 5, "first": "20040307120000", "last": "20250627120000"},
        {"address": "shop.example/Terms", "url": "http://shop.example/Terms", "last_url": "http://shop.example/Terms",
         "captures": 1, "first": "20050101120000", "last": "20050101120000"},
        {"address": "shop.example/terms/", "url": "https://shop.example/terms/", "last_url": "https://shop.example/terms/",
         "captures": 1, "first": "20100101120000", "last": "20100101120000"}]
    # Any form of it gives the captures of them all, by date, each with its own.
    for url in ("http://www.shop.example/terms", "https://shop.example:443/terms"):
        got = (await client.get("/api/s/forms/search", params={"q": "wholesale", "url": url})).json()["results"]
        assert [(r["timestamp"], r["url"]) for r in got] == sorted(forms), url
    got = (await client.get("/api/s/forms/search", params={"q": "wholesale", "url": "http://shop.example/Terms"})).json()
    assert [r["url"] for r in got["results"]] == ["http://shop.example/Terms"]
    assert got["url"] == "http://shop.example/Terms" and not {"total", "address_count", "addresses"} & set(got)
    got = await search_scan_pages("forms", "wholesale", url="http://blog.shop.example/terms")
    assert sorted(r["url"] for r in got) == ["http://blog.shop.example/terms", "http://www.blog.shop.example/terms"]
    assert await search_scan_pages("forms", "wholesale", url="http://shop.example/terms?x=1") == []


@pytest.mark.asyncio
async def test_a_word_written_without_spaces_is_counted_the_same():
    # The words of Japanese are found in the text itself (no MATCH), alone or
    # with a word that goes to MATCH: the count is that of the pages found.
    pages = [(_ts(2006 + n // 12, n), f"http://shop.example/{'menu' if n % 3 else 'about'}",
              f"当店は京都市中京区にある寿司と蕎麦の店です WASABI {n}") for n in range(70)]
    pages += [(_ts(2005, n), "http://shop.example/menu", "当店は天ぷらの店です wasabi") for n in range(8)]
    await _scan("ja", pages)
    for q, n in (("寿司", 70), ("wasabi 寿司", 70), ("寿司 wasabi", 70), ("天ぷら", 8), ("wasabi", 78)):
        found = await count_scan_pages("ja", q)
        assert found["total"] == n, q
        assert sum(a["captures"] for a in found["addresses"]) == n, q
        assert found["total"] == len(await search_scan_pages("ja", q, limit=200)), q
    menu = [ts for ts, url, text in pages if url.endswith("/menu") and "寿司" in text]
    found = await count_scan_pages("ja", "寿司")
    assert {a["url"][19:]: (a["captures"], a["first"], a["last"]) for a in found["addresses"]}["/menu"] == (
        len(menu), min(menu), max(menu))
    # One address, by date, on that path too.
    got = await search_scan_pages("ja", "寿司", limit=200, url="http://shop.example/menu")
    assert [r["timestamp"] for r in got] == sorted(menu)
    assert all("<mark>寿司</mark>" in r["snippet"] for r in got)


@pytest.mark.asyncio
async def test_the_addresses_listed_are_the_oldest_and_their_number_is_said(monkeypatch):
    monkeypatch.setattr(db, "FTS_MAX_ADDRESSES", 3)
    await _scan("cut", ROWS)
    found = await count_scan_pages("cut", "wholesale")
    assert found["total"] == 120 and found["address_count"] == 5
    assert [a["url"][19:] for a in found["addresses"]] == ["/", "/wholesale", "/contact"]


# The page: the number of pages and of addresses, the table, a line opened.
def _page(body: str, lang: str = "en"):
    return run_node(f"const page = require({json.dumps(str(PAGE))}).load({json.dumps(str(FRONTEND / 'app.js'))}, {{}});\n"
                    f"page.run(\"LANG = {lang!r}\");\n"
                    f"(async () => {{ const out = {{}};\n{body}\npage.done(out); }})();")


_ANSWER = """
const asked = [], hits = (url, n, from) => Array.from({ length: n }, (_, k) => ({ url, timestamp: String(from + k) + '0101120000', snippet: 'our <mark>wholesale</mark> terms' }));
const answers = { list: { total: 120, address_count: 2, results: hits('http://shop.example/', 50, 1960),
  addresses: [{ address: 'shop.example/', url: 'http://www.shop.example/', last_url: 'https://shop.example/', captures: 80, first: '20040307120000', last: '20160405120000' },
              { address: 'shop.example/wholesale', url: 'http://shop.example/wholesale', last_url: 'http://shop.example/wholesale', captures: 40, first: '20090102120000', last: '20131224120000' }] } };
page.win.fetch = async (u) => { asked.push(String(u)); const one = /[?&]url=([^&]*)/.exec(String(u));
  return { ok: true, json: async () => (one ? { url: decodeURIComponent(one[1]), results: hits(decodeURIComponent(one[1]), 3, 2009) } : answers.list) }; };
page.run("publicScanUrlId = 'r'");
// The words of the field of the bar.
page.run("report2State.filter = 'wholesale'");
"""


@needs_node
@pytest.mark.parametrize("lang, said", [("en", "120 pages, 2 addresses"), ("fr", "120 pages, 2 adresses")])
def test_the_page_says_every_page_found_and_lists_the_addresses(lang, said):
    out = _page(_ANSWER + """
await page.run('runPageSearch()');
const html = page.el('pagesearch-results').innerHTML;
out.count = /<div class="ps-count">([^<]*)</.exec(html)[1];
out.rows = (html.match(/class="ps-row"/g) || []).length;
out.dates = [...html.matchAll(/<a href="([^"]*)"[^>]*>(\\d{4}-\\d\\d-\\d\\d)</g)].map(m => [m[2], m[1]]);
out.labels = [...html.matchAll(/class="ps-open"[^>]*title="([^"]*)"[^>]*>.*?<span>([^<]*)<\/span>/g)].map(m => [m[1], m[2]]);
out.fifty = html.includes('50 pages');
answers.list = { total: 1, address_count: 1, results: hits('http://shop.example/', 1, 2004), addresses: [answers.list.addresses[0]] };
await page.run('runPageSearch()');
out.one = /<div class="ps-count">([^<]*)</.exec(page.el('pagesearch-results').innerHTML)[1];
answers.list = { total: 0, address_count: 0, results: [], addresses: [] };
await page.run('runPageSearch()');
out.none = page.text('pagesearch-results');
""", lang)
    assert out["count"] == said and not out["fifty"]
    assert out["rows"] == 2
    web = "https://web.archive.org/web/"
    # Each date opens the capture it is the date of, in its own form.
    assert out["dates"] == [["2004-03-07", web + "20040307120000/http%3A%2F%2Fwww.shop.example%2F"],
                            ["2016-04-05", web + "20160405120000/https%3A%2F%2Fshop.example%2F"],
                            ["2009-01-02", web + "20090102120000/http%3A%2F%2Fshop.example%2Fwholesale"],
                            ["2013-12-24", web + "20131224120000/http%3A%2F%2Fshop.example%2Fwholesale"]]
    # The line is named after the address, not one of its forms.
    assert out["labels"] == [["shop.example/", "shop.example/"], ["shop.example/wholesale", "shop.example/wholesale"]]
    assert out["one"] == {"en": "1 page, 1 address", "fr": "1 page, 1 adresse"}[lang]
    assert out["none"] == {"en": "No pages matched.", "fr": "Aucune page ne correspond."}[lang]


@needs_node
def test_an_address_opens_on_its_dated_captures_asked_once():
    out = _page(_ANSWER + """
await page.run('runPageSearch()');
const btn = page.el('btn'), row = page.el('ps-c1');
row.hidden = true;
await page.run("pageSearchOpen(document.getElementById('btn'), 1)");
out.open = [row.hidden, btn.getAttribute('aria-expanded')];
out.asked = asked.slice(1);
out.dates = [...row.innerHTML.matchAll(/class="ps-hit-date">([^<]*)</g)].map(m => m[1]);
out.marks = (row.innerHTML.match(/<mark>wholesale<\\/mark>/g) || []).length;
out.links = [...row.innerHTML.matchAll(/class="ps-hit" href="([^"]*)"/g)].map(m => m[1]);
out.more = page.text('ps-c1');
await page.run("pageSearchOpen(document.getElementById('btn'), 1)");
out.closed = [row.hidden, btn.getAttribute('aria-expanded')];
await page.run("pageSearchOpen(document.getElementById('btn'), 1)");
out.again = [row.hidden, asked.length];
""")
    assert out["open"] == [False, "true"]
    assert out["asked"] == ["/api/s/r/search?q=wholesale&url=http%3A%2F%2Fshop.example%2Fwholesale&limit=200"]
    assert out["dates"] == ["2009-01-01", "2010-01-01", "2011-01-01"] and out["marks"] == 3
    assert out["links"][0] == "https://web.archive.org/web/20090101120000/http%3A%2F%2Fshop.example%2Fwholesale"
    # Three of the 40 captures came back: it says so.
    assert out["more"].endswith("3 of 40 shown")
    assert out["closed"] == [True, "false"]
    assert out["again"] == [False, 2]


@needs_node
def test_an_address_opened_before_another_search_keeps_out_of_it():
    out = _page(_ANSWER + """
await page.run('runPageSearch()');
let release; const late = new Promise(r => { release = r; });
const real = page.win.fetch;
page.win.fetch = async (u) => { await late; return real(u); };
const row = page.el('ps-c0'); row.hidden = true;
const opening = page.run("pageSearchOpen(document.getElementById('btn'), 0)");
page.win.fetch = real;
page.run("report2State.filter = 'other'");
await page.run('runPageSearch()');
const before = row.innerHTML;
release(); await opening;
out.kept = row.innerHTML === before;
// A failure says so, and the next opening asks again.
page.win.fetch = async () => ({ ok: false, status: 429, json: async () => ({}) });
const row2 = page.el('ps-c1'); row2.hidden = true;
await page.run("pageSearchOpen(document.getElementById('btn'), 1)");
out.failed = page.text('ps-c1');
page.win.fetch = real;
await page.run("pageSearchOpen(document.getElementById('btn'), 1)");
await page.run("pageSearchOpen(document.getElementById('btn'), 1)");
out.retried = (row2.innerHTML.match(/class="ps-hit"/g) || []).length;
""")
    assert out == {"kept": True, "failed": "Search failed.", "retried": 3}


@needs_node
def test_a_table_opens_on_the_scan_it_is_of_and_another_report_clears_it():
    out = _page(_ANSWER + """
await page.run('runPageSearch()');
// Another scan shown: the line still asks the scan of its table.
page.run("publicScanUrlId = 's'");
const row = page.el('ps-c1'); row.hidden = true;
await page.run("pageSearchOpen(document.getElementById('btn'), 1)");
out.asked = asked.slice(1);
page.run("publicScanUrlId = 'r'");
// The same report opened again keeps its search; another one clears it.
page.run("navigate('#/s/r')");
out.same = [page.run('_pageSearch.q'), /ps-row/.test(page.el('pagesearch-results').innerHTML)];
let release; const late = new Promise(r => { release = r; });
const real = page.win.fetch;
page.win.fetch = async (u) => { if (/[?&]url=/.test(String(u))) await late; return real(u); };
const row0 = page.el('ps-c0'); row0.hidden = true;
const opening = page.run("pageSearchOpen(document.getElementById('btn'), 0)");
page.run("navigate('#/s/s')");
out.other = [page.run('_pageSearch.q'), page.el('pagesearch-results').innerHTML];
const before = row0.innerHTML;
release(); await opening;
out.kept = row0.innerHTML === before;
""")
    assert out["asked"] == ["/api/s/r/search?q=wholesale&url=http%3A%2F%2Fshop.example%2Fwholesale&limit=200"]
    assert out["same"] == ["wholesale", True]
    assert out["other"] == ["", ""] and out["kept"]
