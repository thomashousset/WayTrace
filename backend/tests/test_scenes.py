"""The strata outside a report: home, a scan under way, the list of scans.

- Home draws a site that does not exist, the same one every time.
- A running scan is drawn from what it has read and from nothing else: bare
  ground before the first page, layers that move when something new was read,
  and nothing touched when the answer of the server is the same as before.
- The list of scans shows the outline of each one, all on the same years; a
  scan made before outlines were kept has its line without one.

The page's own code runs under Node, on tests/fake_page.js.
"""
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
APP_PATH = ROOT / "frontend" / "app.js"
PAGE = Path(__file__).resolve().parent / "fake_page.js"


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


def _run(body: str, **given) -> dict:
    script = (f"const page = require({json.dumps(str(PAGE))}).load({json.dumps(str(APP_PATH))}, {{}});\n"
              + "".join(f"page.win.{k} = {json.dumps(v)};\n" for k, v in given.items()) + body)
    out = subprocess.run([_node(), "-e", script], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr[-2000:]
    return json.loads(out.stdout.strip().splitlines()[-1])


# A drawing that can be read back: the few things Strata and Scenes ask of a
# box, with the paths of its SVG kept as objects.
_BOX = """
window.__box = () => {
  const path = (m) => { const p = { dataset: { k: m[1] }, d: m[2], setAttribute(k, v) { this[k] = v; box.moved += 1; } }; return p; };
  const parse = (h) => [...h.matchAll(/<path class="st-l" data-k="(\\d+)" d="([^"]*)"/g)].map(path);
  const plot = { attrs: {}, setAttribute(k, v) { this.attrs[k] = v; }, addEventListener() {}, querySelector() { return null; } };
  const box = {
    html: '', drawn: 0, moved: 0, paths: [], cls: new Set(),
    set innerHTML(v) { this.html = v; this.drawn += 1; this.paths = parse(v); this.svg = /class="st-fig"/.test(v) ? svg : null; },
    get firstElementChild() { return this.html ? {} : null; },
    classList: { toggle(c, on) { if (on) box.cls.add(c); else box.cls.delete(c); } },
    querySelector(s) { return s === '.st-fig' ? this.svg : s === '.st-plot' ? (this.html ? plot : null) : null; },
  };
  const svg = { isConnected: true, querySelectorAll() { return box.paths; }, set innerHTML(v) { box.redone = (box.redone || 0) + 1; box.paths = parse(v); } };
  box.plot = plot;
  return box;
};
"""
_BARE = {"captures": 900, "pages": 400, "from": "2009-01", "to": "2024-10", "step": 1, "rows": []}
_SOME = {**_BARE, "rows": [[0, 60, 40], [70, 189, 25]]}
_MORE = {**_BARE, "rows": [[0, 60, 48], [30, 90, 12], [70, 189, 33]]}


# --- home --------------------------------------------------------------------

@needs_node
def test_the_example_is_the_same_site_every_time_and_a_believable_one():
    out = _run("""
const rows = page.run('Scenes.siteRows()');
const m = page.run('Strata.compute(Scenes.siteRows())');
const at = (y, mo) => m.total[y * 12 + mo - 1 - m.lo];
page.done({ same: JSON.stringify(rows) === JSON.stringify(page.run('Scenes.siteRows()')), n: rows.length,
  sound: rows.every(r => r.b >= r.a && r.a >= m.lo && r.b <= m.hi),
  years: [Math.floor(m.lo / 12), Math.floor(m.hi / 12)], layers: m.layers.length,
  sizes: Object.fromEntries(m.layers.map(l => [Math.floor(l.from / 12), l.size])),
  before: at(2020, 8), after: at(2020, 11) });
""")
    assert out["same"] and out["sound"]
    assert 500 < out["n"] < 2000 and out["years"] == [2003, 2025] and out["layers"] == 23
    # A redesign brings more than any ordinary year; the intranet closes at once.
    ordinary = [n for y, n in out["sizes"].items() if y not in ("2003", "2010", "2013", "2014", "2015", "2016", "2017")]
    assert out["sizes"]["2010"] > 3 * max(ordinary) and out["sizes"]["2017"] > 3 * max(ordinary)
    assert out["after"] < out["before"] - 100


@needs_node
def test_the_marks_of_the_example_are_words_and_not_buttons():
    out = _run("""
page.run("Scenes.home(document.getElementById('home-strata'))");
const en = page.el('home-strata').innerHTML;
page.run("LANG = 'fr'; Scenes.home(document.getElementById('home-strata'))");
page.done({ en, fr: page.el('home-strata').innerHTML });
""")
    assert out["en"].count('class="st-pin ') == 3 and "<button" not in out["en"]
    for word in ("Site redesign", "AWS key published", "Intranet taken down"):
        assert word in out["en"]
    # Said in words, as an example, to who does not see it.
    assert re.search(r'role="img" aria-label="Example, a site that does not exist, from April 2003', out["en"])
    assert "Refonte du site" in out["fr"] and "Exemple, un site fictif. Période\u00a0: avril 2003 à octobre 2025." in out["fr"]


# --- a scan under way --------------------------------------------------------

@needs_node
def test_nothing_is_drawn_before_a_page_is_read():
    out = _run("""
page.run(__src);
const go = (h) => { page.win.__h = h; return page.run("(() => { const b = __box(); const d = Scenes.live(b, {url_id: 'j' + Math.random(), live_history: __h}, 0); return { d, html: b.html, bare: b.cls.has('is-bare') }; })()"); };
page.done({ index: go(undefined), chosen: go(__bare) });
""".replace("__src", json.dumps(_BOX)).replace("__bare", json.dumps(_BARE)))
    # While the index is read, not even the years are known.
    assert out["index"]["d"] is False and out["index"]["bare"] and "<path" not in out["index"]["html"]
    assert not re.search(r">\d{4}<", out["index"]["html"])
    # Once the pages are chosen, the years they cover and still no layer.
    assert out["chosen"]["d"] is False and out["chosen"]["bare"] and "<path" not in out["chosen"]["html"]
    assert ">2009<" in out["chosen"]["html"] and ">2024<" in out["chosen"]["html"]


@needs_node
def test_the_drawing_moves_and_is_not_drawn_again():
    out = _run("""
page.run(__src);
page.run("window.__frames = []; requestAnimationFrame = f => { __frames.push(f); return __frames.length; }; cancelAnimationFrame = () => {};");
page.win.__bare = __BARE; page.win.__some = __SOME; page.win.__more = __MORE;
page.run("var b = __box(); var draw = (h, share) => Scenes.live(b, {url_id: 'one', live_history: h}, share);");
const at = () => page.run("({ drawn: b.drawn, moved: b.moved, waiting: __frames.length, paths: b.paths.map(p => p.d), aria: b.plot.attrs['aria-label'] })");
page.run("draw(__bare, 0)"); const bare = at();
page.run("var first = draw(__some, 0.2)"); const asked = at();
page.run("var clock = 0; while (__frames.length) __frames.shift()(clock += 300)"); const some = at();
page.run("draw(JSON.parse(JSON.stringify(__some)), 0.3)"); const same = at();
page.run("draw(__more, 0.5); __frames.shift()(5000); __frames.shift()(5300)"); const half = at();
page.run("while (__frames.length) __frames.shift()(9000)"); const more = at();
page.done({ first: page.run('first'), bare, asked, some, same, half, more });
""".replace("__src", json.dumps(_BOX)).replace("__BARE", json.dumps(_BARE)).replace("__SOME", json.dumps(_SOME)).replace("__MORE", json.dumps(_MORE)))
    assert out["first"] is True
    # One drawing for the whole scan; everything after is a move.
    assert all(out[k]["drawn"] == 1 for k in ("bare", "asked", "some", "same", "half", "more"))
    assert out["asked"]["waiting"] == 1 and len(out["some"]["paths"]) == 2
    # The same answer a second later: not a frame asked for, not a path touched.
    assert out["same"]["waiting"] == 0 and out["same"]["moved"] == out["some"]["moved"]
    # On the way, then there: a new layer has come between the two others.
    assert len(out["more"]["paths"]) == 3 and out["half"]["paths"] != out["more"]["paths"]
    assert out["more"]["aria"] == "Drawing under way: 93 values read so far, on pages from January 2009 to October 2024."


@needs_node
def test_the_height_follows_the_share_of_the_pages_read():
    out = _run("""
page.run(__src); page.win.__some = __SOME;
const top = (share) => page.run(`(() => { const b = __box(); Scenes.live(b, {url_id: 'h${share}', live_history: __some}, ${share}); return Math.min(...b.paths.flatMap(p => p.d.match(/ (\\\\d+)/g).map(Number))); })()`);
page.done({ early: top(0), late: top(0.8), end: top(1) });
""".replace("__src", json.dumps(_BOX)).replace("__SOME", json.dumps(_SOME)))
    # In the drawing's units, 0 is the top: half height at first, all of it at the end.
    assert 450 <= out["early"] <= 550 and out["end"] == 0 and out["early"] > out["late"] > 0


@needs_node
def test_a_hostile_summary_draws_nothing_it_should_not():
    out = _run("""
page.run(__src);
const go = (h) => { page.win.__h = h; return page.run("(() => { const b = __box(); Scenes.live(b, {url_id: 'x' + Math.random(), live_history: __h}, 0.5); return b.html; })()"); };
page.done({ out: [
  go({ from: '2010-01', to: '2012-01', step: '"><img src=x>', rows: [['<b>', 1, 1], [0, 5, '<i>'], [0, 4, 3]] }),
  go({ from: '"><script>', to: '2012-01', step: 1, rows: [[0, 1, 1]] }),
  go({ from: '2012-01', to: '2010-01', step: 1, rows: 'x' }), go('x'), go(null)] });
""".replace("__src", json.dumps(_BOX)))
    assert all("<img" not in h and "<script" not in h and "<b>" not in h for h in out["out"])
    assert out["out"][0].count("<path") == 1                # the one sound row


# --- the running page, whole -------------------------------------------------

def _job(**more):
    return {"url_id": "u1", "domain": "acme.example", "status": "running", "created_at": "2026-12-24T06:00:00Z",
            "step": "Scraping 400 archived pages...", "timings": {"index_seconds": 41}, "live_history": _BARE, **more}


@needs_node
def test_the_steps_say_what_they_came_to():
    out = _run("""
page.run("window.__facts = {}; window.__root = { querySelector: s => (__facts[s] = __facts[s] || {}) };");
page.run("_stepFacts(__root, __job.live_history)");
const facts = page.run("Object.values(__facts).map(f => f.textContent)");
page.run("__facts = {}; _stepFacts(__root, { captures: null, pages: 30, from: '2010-03', to: '2010-03' })");
page.done({ facts, handed: page.run("Object.values(__facts).map(f => f.textContent)"), meta: page.run("_runMetaHTML(__job)") });
""", __job=_job())
    assert out["facts"] == ["900 captures listed", "400 pages, January 2009 to October 2024"]
    # A scan handed its captures listed none: the line stays empty.
    assert out["handed"][0] == ""
    assert re.fullmatch(r"Running for .+, launched at \d\d:\d\d\.", out["meta"])


@needs_node
def test_waiting_failed_and_gone_say_it_in_words():
    out = _run("""
const body = () => page.el('public-scan-body').innerHTML, head = () => page.text('public-scan-domain');
page.run("renderPublicScan({url_id: 'q', domain: 'a.example', status: 'queued', position: 2, total_in_queue: 3, eta_seconds: 180})");
const queued = body(), stands = page.win.document.getElementById('public-scan-body').querySelector('.pub-queue');
const place = ['.pub-state-num', '.pub-state-eta'].map(c => stands.querySelector(c).textContent).join(' ');
page.run("renderPublicScan({url_id: 'f', domain: 'a.example', status: 'failed', meta: {error: 'cdx_timeout'}})");
const failed = body(), meta = page.text('public-scan-meta');
page.run("renderPublicScan({url_id: 'f', domain: 'a.example', status: 'failed', meta: {error: 'cdx_refused'}})");
const refused = body();
page.run("renderPublicScanExpired()");
const expired = [head(), body()];
page.run("LANG = 'fr'; (_noScanShown || renderPublicScanNotFound)()");
page.done({ queued, place, failed, meta, refused, expired, fr: head(), left: page.run('_lastScanPayload') });
""")
    assert "2 of 3" in out["place"] and "3 min" in out["place"]
    assert "Scan failed" in out["failed"] and "#/scope/a.example" in out["failed"] and out["meta"] == ""
    assert "#/scope/" not in out["refused"]                 # nothing to try again
    assert out["expired"][0] == "This scan has expired" and "kept for a limited time" in out["expired"][1]
    # A change of language keeps the page it was on, and no older scan comes back.
    assert out["fr"] == "Ce scan a expiré" and out["left"] is None


# --- my scans ----------------------------------------------------------------

_SCANS = [
    {"url_id": "r1", "domain": "acme.example", "status": "running", "created_at": "2026-12-24T06:00:00Z"},
    {"url_id": "n1", "domain": "acme.example", "status": "completed", "created_at": "2026-12-23T06:00:00Z", "findings": 913,
     "pages": 117, "first": "2004-03", "last": "2025-06",
     "strata": {"from": "2004-03", "to": "2025-06", "step": 12, "rows": [[0, 4, 12], [6, 21, 90]]}},
    {"url_id": "s1", "domain": "small.example", "status": "completed", "created_at": "2026-12-22T06:00:00Z", "findings": 5,
     "pages": 3, "first": "2019-01", "last": "2019-08",
     "strata": {"from": "2019-01", "to": "2019-08", "step": 1, "rows": [[0, 7, 5]]}},
    {"url_id": "o1", "domain": "acme.example", "status": "completed", "created_at": "2026-12-01T06:00:00Z", "findings": 794,
     "pages": 115, "first": "2004-03", "last": "2025-01", "strata": None},
    {"url_id": "f1", "domain": "<b>x</b>.example", "status": "failed", "created_at": "2026-11-01T06:00:00Z",
     "findings": None, "pages": None, "first": None, "last": None, "strata": None},
    {"url_id": "e1", "domain": "empty.example", "status": "completed", "created_at": "2026-10-01T06:00:00Z",
     "findings": None, "pages": 0, "first": None, "last": None, "strata": None},
]


def _cells(row: str) -> dict:
    return {m.group(1).split()[-1]: re.sub(r"<[^>]*>", "", m.group(2)).strip()
            for m in re.finditer(r'<td role="cell" class="([^"]*)"[^>]*>(.*?)</td>', row, re.S)}


@needs_node
def test_one_table_the_scans_of_a_domain_together():
    out = _run("page.done({ html: page.run('_histTable(__scans)') });", __scans=_SCANS)
    html = out["html"]
    assert re.findall(r'<th [^>]*>([^<]+)</th>', html) == [
        "Domain", "By year", "Period", "Values", "Pages", "Status", "Scanned"]
    rows = html.split('<tr role="row" class="hist-row')[1:]
    assert [re.search(r'href="#/s/(\w+)"', r).group(1) for r in rows] == ["r1", "n1", "o1", "s1", "f1", "e1"]
    # Its name is written once and said on every line, with the date.
    assert rows[0].count("acme.example") >= 1 and "is-again" not in rows[0][:12]
    for r in rows[1:3]:
        assert r.startswith(" is-again") and re.search(r'<span class="sr-only">acme\.example, [^<]*2026', r)
    newest = _cells(rows[1])
    assert newest["c-period"] == "2004 – 2025" and newest["c-values"].startswith("913") and newest["c-pages"].startswith("117")
    assert _cells(rows[3])["c-period"] == "2019"
    assert _cells(rows[0])["c-status"] == "Running" and 'class="ring"' in rows[0]


@needs_node
def test_a_scan_without_an_outline_keeps_a_whole_line():
    out = _run("page.done({ html: page.run('_histTable(__scans)') });", __scans=_SCANS)
    rows = out["html"].split('<tr role="row" class="hist-row')[1:]
    assert rows[1].count("strata-mini") == 1 and rows[3].count("strata-mini") == 1
    old = _cells(rows[2])
    assert "strata" not in rows[2] and old["c-outline"] == "" and old["c-values"].startswith("794")
    # A failure offers to try again; its domain is text, never markup.
    assert "Try again" in rows[4] and "<b>x" not in rows[4] and "&lt;b&gt;x" in rows[4]
    assert _cells(rows[4])["c-values"] == "" and _cells(rows[5])["c-values"].startswith("0")
    # Each button names the scan it deletes, as the link of its line does.
    labels = [re.search(r'myscans-del" title="[^"]*" aria-label="([^"]*)"', r).group(1) for r in rows]
    assert labels[1] == "Delete the acme.example scan of 23 Dec 2026 " + labels[1][-5:] and len(set(labels)) == len(labels)


@needs_node
def test_all_the_outlines_share_the_years_of_the_table():
    out = _run("""
const axis = page.run("Scenes.years(__scans.map(s => s.strata))");
const xs = (i) => page.run(`Scenes.outline(__scans[${i}].strata, Scenes.years(__scans.map(s => s.strata)), 'x')`).match(/d="M[^"]*"/g).join('').match(/[ML](\\d+) (\\d+)/g).map(p => p.slice(1).split(' ').map(Number)).filter(p => p[1] < 1000).map(p => p[0]);
const small = xs(2);
page.done({ axis: [axis.lo / 12, (axis.hi + 1) / 12], small: [Math.min(...small), Math.max(...small)], none: page.run("Scenes.years([null, undefined])") });
""", __scans=_SCANS)
    assert out["axis"] == [2004, 2026] and out["none"] is None
    # 2019 is the sixteenth of twenty-two years: its block stands there, a year wide.
    lo, hi = out["small"]
    assert 660 <= lo <= 690 and 715 <= hi <= 740
