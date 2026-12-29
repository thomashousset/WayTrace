"""The timeline and the URL inventory speak the language of the findings.

- The timeline drew the values on record a second time, under the strata that
  already show them, and wrote its log as sentences. It is a table now: what
  appeared and what was proved gone, then a line a category; the log has a
  column for the date, the event, the page, how many values and their
  categories, a line an event (test_report_timeline_events.py).
- Whatever is drawn leads somewhere: a year of a category lists its values, a
  bar of the first lines narrows the log.
- The inventory has the rail and the years of the report. "Plus capturée
  depuis 2009" read as "captured more since"; it says "Sans capture depuis".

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
APP = APP_PATH.read_text(encoding="utf-8")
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


def _v(value, first, last, removed=False):
    return {"value": value, "first_seen": first, "last_seen": last, "occurrences": 1, "source_page_id": 1,
            "source_url": f"https://web.archive.org/web/{first.replace('-', '')}15000000/https://a.example/p",
            **({"presence": "removed"} if removed else {})}


JOB = {"url_id": "tl1", "domain": "a.example", "status": "completed",
       "created_at": "2026-12-01T10:00:00", "completed_at": "2026-12-01T10:05:00",
       "results": {"emails": [_v("old@a.example", "2012-03", "2015-06", True), _v("b@a.example", "2015-01", "2024-01")],
                   "subdomains": [_v("x.a.example", "2015-02", "2020-06", True)]},
       "meta": {"snapshots_analyzed": 10, "pages_scraped": 10, "total_snapshots_found": 100,
                "urls": {"available": True, "addresses": 5, "index_first": "2012-03-01", "index_last": "2024-01-31",
                         "by_state": {"live": 3, "gone_quiet": 2}, "by_kind": {"page": 4, "document": 1},
                         "sensitive": 1, "downloaded": 2,
                         "years": [{"year": "2012", "captures": 4, "removed": 0, "went_quiet": 0},
                                   {"year": "2014", "captures": 9, "removed": 2, "went_quiet": 1}]}}}


def _page(body: str, lang: str = "en") -> dict:
    script = (f"const page = require({json.dumps(str(PAGE))}).load({json.dumps(str(APP_PATH))}, {{}});\n"
              f"page.win.__T.setLang({json.dumps(lang)});\npage.win.__job = {json.dumps(JOB)};\n"
              "page.run('renderV2InLegacyView(__job)');\nconst main = () => page.el('r2-main').innerHTML;\n" + body)
    out = subprocess.run([_node(), "-e", script], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr[-2000:]
    return json.loads(out.stdout.strip().splitlines()[-1])


LOG = """
const log = () => { const m = main(), a = m.indexOf('id="tl-log"');
  return [...m.slice(a).matchAll(/<tr class="r2-ev tl-evrow is-(\\w+)[^"]*"><td[^>]*>(.*?)<\\/td>/g)].map(x => x[1] + ' ' + x[2].replace(/<[^>]*>/g, '')); };
"""


@needs_node
def test_the_log_is_a_table_and_each_event_has_its_capture():
    out = _page(LOG + """
page.run("report2SetView('activity')");
const m = main(), tail = m.slice(m.indexOf('id="tl-log"'));
page.done({ log: log(), heads: [...tail.matchAll(/<th scope="col"[^>]*>(?:<span[^>]*>)?([^<]*)/g)].map(x => x[1]),
  links: (tail.match(/href="https:\\/\\/web\\.archive\\.org\\/web\\//g) || []).length,
  repeated: /On record/.test(m), moves: (m.match(/class="tl-moves"/g) || []).length });
""")
    # No first view is proved, and no capture a removal: the report knows the
    # month each value was last seen, and the first capture of each.
    assert out["log"] == ["down 2020-06", "down 2015-06", "first 2015-02-15", "first 2015-01-15", "first 2012-03-15"]
    assert out["heads"][:5] == ["Date", "Event", "Page", "Values", "Categories"]
    assert out["links"] == 3 and out["moves"] == 2
    assert not out["repeated"], "the strata over the page already show the values on record"


@needs_node
def test_a_bar_narrows_the_log_and_the_same_bar_widens_it():
    out = _page(LOG + """
page.run("report2SetView('activity')");
const out = {};
page.run("report2TlLog('up', 2015, true)"); out.year = log();
page.run("report2TlLog('up', 2015, true)"); out.again = log().length;
page.run("report2TlLog('down', null)"); out.down = log();
page.run("report2TlLog(null, 2013)"); out.none = /No event of this kind/.test(main());
page.run("report2TlLog('<x>', 'y')"); out.bad = page.run('JSON.stringify(report2State.log)');
page.done(out);
""")
    assert out["year"] == ["first 2015-02-15", "first 2015-01-15"] and out["again"] == 5
    assert out["down"] == ["down 2020-06", "down 2015-06"] and out["none"]
    assert out["bad"] == '{"kind":"","year":""}'


@needs_node
def test_a_year_of_a_category_lists_its_values():
    out = _page("""
page.run("report2SetView('activity')");
const box = /<i data-y="2015"[^>]*title="Emails, 2015: 2"/.test(main());
page.run("report2TlYear({ target: { dataset: { y: '2015' } } }, 'emails')");
page.done({ box, view: page.run('report2State.view'), cat: page.run('report2State.openCat'), period: page.run('report2State.period') });
""")
    assert out["box"] and out["view"] == "cats" and out["cat"] == "emails"
    assert out["period"] == {"from": 2015, "to": 2015}


@needs_node
def test_the_inventory_has_the_rail_and_the_years_of_the_report():
    out = _page("""
page.run("report2SetView('urls')");
const out = {}, rail = () => page.el('r2-rail').innerHTML, years = () => page.el('r2-strata').innerHTML;
out.all = /class="r2-rall on"[^>]*>.*?All addresses.*?>5</.test(rail());
out.state = /data-fk="uchip:state:gone_quiet" aria-pressed="false"[^>]*>.*?Not captured since.*?>2</.test(rail());
out.years = [...years().matchAll(/class="yr[^"]*" data-y="(\\d+)"/g)].map(m => m[1]);
out.marks = [...years().matchAll(/data-mark="(\\d+)"/g)].map(m => m[1]);
page.run("urlsToggle('state', 'gone_quiet')"); page.run("urlsSet('downloaded', 'true')"); page.run('urlsYears(2012, 2014)');
out.params = page.run('_urlsParams().toString()'); out.address = page.run('_r2UrlQuery()');
out.pressed = /data-fk="uchip:state:gone_quiet" aria-pressed="true"/.test(rail()) && /data-fk="uchip:downloaded" aria-pressed="true"/.test(rail());
page.run('urlsYears(2012, 2014)'); out.lifted = page.run('_urlsParams().toString()');
page.run('urlsAll()'); out.none = page.run('_urlsParams().toString()');
page.run("_urlsReadParams(new URLSearchParams('ur=true&uf=2012')).downloaded") === 'true' && (out.read = true);
page.run("report2SetView('cats')"); out.back = /class="strata/.test(years());
page.done(out);
""")
    assert out["all"] and out["state"]
    # 2013 has no capture and keeps its place; 2014 saw two addresses go.
    assert out["years"] == ["2012", "2013", "2014"] and out["marks"] == ["2014"]
    assert out["params"] == "state=gone_quiet&from=2012&to=2014&downloaded=true"
    assert "ur=true" in out["address"] and out["pressed"] and out["read"]
    assert out["lifted"] == "state=gone_quiet&downloaded=true" and out["none"] == ""
    assert out["back"], "the strata come back with the findings"


@needs_node
def test_the_head_of_a_column_sorts_and_says_so():
    out = _page("""
page.run("report2SetView('urls')");
const th = () => (/<th scope="col" class="u-caps t-right" aria-sort="(\\w+)">.*?urlsSet\\('sort', &quot;(-?\\w+)&quot;\\)/.exec(main()) || []).slice(1);
const out = { rest: th() };
page.run("urlsSet('sort', '-captures')"); out.down = th();
page.run("urlsSet('sort', 'captures')"); out.up = th();
page.done(out);
""")
    assert out == {"rest": ["none", "-captures"], "down": ["descending", "captures"], "up": ["ascending", "-captures"]}


@needs_node
def test_an_address_not_captured_lately_reads_the_right_way_round():
    out = _page("""
page.done({ tag: page.run("_urlStateTag({ state: 'gone_quiet', last_ok: '2009-12-17' })"),
  removed: page.run("_urlRow({ address: 'a.example/x', state: 'removed', removed_by: 'gone', last_ok: '2013-01-02', gone: { status: 404, date: '2014-03-04', capture_url: 'https://web.archive.org/web/2014/x' }, last_ok_capture_url: 'https://web.archive.org/web/2013/x', first_seen: '2012-01-01', last_seen: '2014-03-04' }, 0, null, null)") });
""", lang="fr")
    assert "Pas recapturée depuis le 2009-12-17" in out["tag"] and "Plus capturée" not in APP
    # The dates open the captures they name.
    assert 'data-fk="uproof:0"' in out["removed"] and "Page disparue" in out["removed"]
    # The host of the report steps back, the path is what differs.
    assert '<span class="u-host is-own">a.example</span>/x' in out["removed"]


@needs_node
def test_an_address_takes_the_words_and_the_signs_of_the_findings():
    # /.git/config was “Page gone” in the findings and “Removed” here, where
    # it meant the reverse; “··” was both “not captured lately” and undetermined.
    for lang in ("en", "fr"):
        out = _page("""
const tag = (u) => page.run(`_urlStateTag(${JSON.stringify(u)})`);
const rp = (k) => page.run(`[t(R2_STATE.${k}.label), R2_STATE.${k}.cls]`);
const sign = (html) => (/glyph glyph-(\\w+)/.exec(html) || [])[1];
const word = (html) => html.replace(/<[^>]*>/g, '');
const pairs = { live: [{ state: 'live' }, 'live'], quiet: [{ state: 'gone_quiet', last_ok: '2009-12-17' }, 'quiet'],
  gone: [{ state: 'removed', removed_by: 'gone' }, 'page_gone'] };
const out = {};
for (const [k, [u, st]] of Object.entries(pairs)) out[k] = [word(tag(u)), sign(tag(u)), ...rp(st)];
out.redirect = sign(tag({ state: 'removed', removed_by: 'redirect' }));
out.chips = page.run("_urlsChips('state', URL_STATES, { removed: 1, live: 1, gone_quiet: 1, never_ok: 1 })");
out.marks = page.run("[t('urls.y.gone1'), t('urls.y.gone'), t('urls.exp.offline')]");
page.done(out);
""", lang=lang)
        for k in ("live", "quiet", "gone"):
            seen, sign, word, cls = out[k]
            assert seen == word and sign == cls, (lang, k, out[k])
        assert out["redirect"] == "pagegone" and "glyph-undet" not in out["chips"] and "glyph-removed" not in out["chips"]
        assert "200" not in out["chips"]
        # The marks under the years open Page gone: they say it, and of the offline copy too.
        assert out["gone"][2].lower() in out["marks"][0], (lang, out["marks"])
        assert not re.search(r"removed|retiré", " ".join(out["marks"]), re.I), (lang, out["marks"])
    # ... and they draw its cross, not the ring of a value removed.
    css = (ROOT / "frontend" / "styles.css").read_text(encoding="utf-8")
    mark = re.search(r"\.yr-mark::before \{([^}]*)\}", css).group(1)
    cross = re.search(r"\.glyph-pagegone \{[^}]*(background: [^;]*);", css).group(1)
    assert cross in mark and "border" not in mark


def test_no_list_of_the_two_views_is_a_card():
    css = (ROOT / "frontend" / "styles.css").read_text(encoding="utf-8")
    for gone in ("r2-tlsec {", ".u-pside", ".chip-btn", ".r2-ev {"):
        assert gone not in css, gone
    assert not re.search(r'r2-tlsec card', APP)
