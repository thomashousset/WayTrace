"""The scope page: what the archive holds, what is read of it, how long it takes.

- The archive is drawn a bar a year, with the part this scan reads in the
  accent, and the period is chosen on the bars: the gesture of the strata of a
  report (a click takes a year, the same year again lifts the choice).
- The page was cut in two by a closing tag too many: everything under the
  title was laid out outside the page, against the left edge of the window.
- The sentence shown while archive.org lists the captures stayed on the page
  once it had answered.

The page's own code runs under Node, on tests/fake_page.js.
"""
import json
import os
import re
import shutil
import subprocess
from html.parser import HTMLParser
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
APP_PATH = ROOT / "frontend" / "app.js"
YEARS_PATH = ROOT / "frontend" / "years.js"
INDEX = (ROOT / "frontend" / "index.html").read_text(encoding="utf-8")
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


def _run(script: str) -> dict:
    out = subprocess.run([_node(), "-e", script], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr[-2000:]
    return json.loads(out.stdout.strip().splitlines()[-1])


# Two hosts, 2015 to 2019 with a hole in 2017.
SETUP = """
const snaps = (host, n) => Array.from({length: n}, (_, i) => ({
  timestamp: String([2015, 2016, 2018, 2019][i % 4]) + '0' + (1 + i % 9) + '01000000', url: 'http://' + host + '/p' + i}));
page.run("scopeDomain = 'a.example'; _lastSvc = {waiting: 0, max_active: 2, active: 0}");
page.win.__subs = [{subdomain: 'a.example', snapshot_count: 400, first: '2015-01', last: '2019-09'},
                   {subdomain: 'b.a.example', snapshot_count: 40, first: '2015-01', last: '2019-09'}];
page.win.__paths = [{path: '/', count: 400, snapshots: snaps('a.example', 400)},
                    {path: '/b', count: 40, snapshots: snaps('b.a.example', 40)}];
page.run("scopeSubdomains = __subs; _scopePathGroups = __paths; scopeCheckedSubs = new Set(['a.example', 'b.a.example'])");
page.run("_scopeCap = 3000");
page.el('scope-depth-rows').children = [2, 4, 5].map(i => { const tr = page.win.document.createElement('tr'); tr.id = 'depth-' + i; return tr; });
"""


def _page(body: str, **opts) -> dict:
    return _run(f"const page = require({json.dumps(str(PAGE))}).load({json.dumps(str(APP_PATH))}, {json.dumps(opts)});\n"
                + SETUP + body)


class _Depth(HTMLParser):
    """The ids found inside #view-scope .scope-page, by following the tags."""
    VOID = {"input", "br", "img", "meta", "link", "use", "path", "circle", "rect", "hr"}

    def __init__(self):
        super().__init__()
        self.stack, self.inside, self.ids = [], None, []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if self.inside is not None and a.get("id"):
            self.ids.append(a["id"])
        if tag in self.VOID:
            return
        self.stack.append(tag)
        if a.get("class") == "scope-page":
            self.inside = len(self.stack)

    def handle_startendtag(self, tag, attrs):
        pass

    def handle_endtag(self, tag):
        if self.inside is not None and len(self.stack) == self.inside:
            self.inside = None
        assert self.stack and self.stack[-1] == tag, f"</{tag}> closes <{self.stack[-1:]}> at {self.getpos()}"
        self.stack.pop()


def test_the_whole_page_is_inside_its_frame():
    p = _Depth()
    p.feed(INDEX)
    for ident in ("scope-domain", "scope-empty", "scope-adv", "scope-histogram", "scope-depth-rows", "scope-launch-btn"):
        assert ident in p.ids, f"#{ident} is laid out outside .scope-page"


@needs_node
def test_each_year_is_a_bar_with_what_is_read_of_it():
    out = _page("""
page.run('updateScopeEstimate()');
const h = page.el('scope-histogram').innerHTML;
page.done({
  years: [...h.matchAll(/data-y="(\\d+)"/g)].map(m => m[1]),
  gap: /class="yr is-gap" data-y="2017"/.test(h),
  said: /aria-label="2015: 110 archived pages, 50 read by this scan"/.test(h),
  stops: (h.match(/tabindex="0"/g) || []).length,
  line: page.text('scope-estimate'),
});
""")
    # The empty year keeps its place: a hole in an archive is a fact.
    assert out["years"] == ["2015", "2016", "2017", "2018", "2019"] and out["gap"]
    assert out["said"] and out["stops"] == 1
    assert out["line"] == "200 pages to read, 3 to 7 min. It starts right away."


@needs_node
def test_a_year_taken_on_the_bars_filters_the_scan_and_the_same_again_lifts_it():
    out = _page("""
page.run('updateScopeEstimate()');
const state = () => page.run('[scopeDayFrom, scopeDayTo, scopeMonthFrom, scopeMonthTo].join()');
const pick = (a, b) => page.win.document.getElementById('scope-histogram')._years.onPick(a, b);
const out = {};
pick(2016, 2016); out.one = state(); out.n1 = page.run('_scopeAssembleSelected().length');
out.faded = (page.el('scope-histogram').innerHTML.match(/ is-out/g) || []).length;
pick(2016, 2016); out.lifted = state();
pick(2016, 2018); out.range = state(); out.years = page.run("[...new Set(_scopeAssembleSelected().map(s => s.timestamp.slice(0, 4)))].join()");
page.run("scopeDayFrom = '20160305'; scopeDayTo = '20161120'; updateScopeEstimate()");
out.exact = page.text('scope-val-period');
page.run('resetScopeRange()'); out.reset = state(); out.exactGone = page.text('scope-val-period');
page.done(out);
""")
    assert out["one"] == "20160101,20161231,2016-01,2016-12" and out["n1"] == 50 and out["faded"] == 4
    assert out["lifted"] == ",,," and out["reset"] == ",,,"
    assert out["range"] == "20160101,20181231,2016-01,2018-12" and out["years"] == "2016,2018"
    # Whole years are read in the two lists; dates to the day are written out.
    assert out["exact"] == "2016-03-05 → 2016-11-20" and out["exactGone"] == ""


@needs_node
def test_a_path_left_out_leaves_the_bars_too():
    out = _page("""
page.win.__T.setLang('fr');
page.run("onScopePathToggle('/b', false)");
page.done({ said: /aria-label="2015\\u00a0: 100 pages archivées, 50 lues par ce scan"/.test(page.el('scope-histogram').innerHTML),
  left: page.text('scope-val-paths'), share: /91(&nbsp;|[^0-9])%/.test(page.el('scope-paths-list').innerHTML) });
""")
    assert out["said"], "the bar still counts the pages of the path left out"
    assert out["left"] == "1 rubrique" and out["share"]


@needs_node
def test_too_many_pages_is_said_beside_the_button_it_disables():
    out = _page("""
page.run('_scopeCap = 100; updateScopeEstimate()');
page.done({ line: page.text('scope-estimate'), off: page.el('scope-launch-btn').disabled,
  note: page.el('scope-cap-note').innerHTML, hidden: page.el('scope-cap-note').hidden });
""")
    assert out["line"] == "200 pages: too many for one scan." and out["off"]
    assert not out["hidden"] and "_applyBestDensity()" in out["note"]
    # No bold inside a sentence.
    assert "<strong" not in out["note"] and "<b>" not in out["note"]


@needs_node
def test_recommended_is_said_of_the_most_complete_depth_within_reach():
    """Under a ceiling that Standard passes, "recommended" stayed on Standard,
    greyed out, while Quick was ticked and said nothing."""
    out = _page("""
const reco = () => [...page.el('scope-depth-rows').children].map(r => r.querySelector('.d-reco').hidden ? 0 : 1).join('');
const out = {};
for (const cap of [3000, 100, 10]) { page.run('_scopeCap = ' + cap + '; _applyBestDensity()'); out[cap] = [reco(), page.run('scopeDensityIdx')]; }
page.done(out);
""")
    assert out == {"3000": ["010", 4], "100": ["100", 2], "10": ["000", 0]}


@needs_node
def test_the_page_opens_on_the_depth_last_launched_when_it_fits():
    """An analyst who always wants Full ticked it again on every scan. The
    depth of the last launch is kept in this browser; above the ceiling, the
    page opens on the recommended one."""
    out = _page("""
const out = {};
page.run("localStorage.setItem('wt_scope_depth', 'quick'); _applyBestDensity(true)"); out.kept = page.run('scopeDensityIdx');
page.run("localStorage.setItem('wt_scope_depth', 'full'); _scopeCap = 300; _applyBestDensity(true)"); out.over = page.run('scopeDensityIdx');
page.run("_scopeCap = 3000; _applyBestDensity()"); out.button = page.run('scopeDensityIdx');
page.done(out);
""")
    assert out == {"kept": 2, "over": 4, "button": 4}


@needs_node
@pytest.mark.parametrize("fallback,kept", [(False, "full"), (True, None)])
def test_a_launch_keeps_its_depth(fallback, kept):
    # A page that could not read the index chose no depth: nothing is kept.
    out = _run(f"""(async () => {{
const page = require({json.dumps(str(PAGE))}).load({json.dumps(str(APP_PATH))}, {{ fetch: async () => ({{ ok: true, status: 200, json: async () => ({{ url_id: 'u1' }}) }}) }});
{SETUP}
page.run('scopePickDepth(5); scopeFallback = {str(fallback).lower()}');
await page.run('launchScopedScan()');
page.done({{ kept: page.win.localStorage.getItem('wt_scope_depth') }});
}})();""")
    assert out == {"kept": kept}


@needs_node
def test_a_depth_the_ceiling_imposed_is_not_kept():
    """A site above the ceiling opens on Quick, which nobody picked. Kept at
    its launch, it opened every domain after it on Quick, where Standard fit
    and was recommended: only a depth picked on the page is kept."""
    out = _run(f"""(async () => {{
const page = require({json.dumps(str(PAGE))}).load({json.dumps(str(APP_PATH))}, {{ fetch: async () => ({{ ok: true, status: 200, json: async () => ({{ url_id: 'u1' }}) }}) }});
{SETUP}
const out = {{}};
page.run("localStorage.setItem('wt_scope_depth', 'full'); _scopeCap = 100; _applyBestDensity(true)");
out.big_opens_on = page.run('scopeDensityIdx');
await page.run('launchScopedScan()');
out.kept = page.win.localStorage.getItem('wt_scope_depth');
page.run("_scopeCap = 3000; _applyBestDensity(true)");
out.next_opens_on = page.run('scopeDensityIdx');
page.done(out);
}})();""")
    assert out == {"big_opens_on": 2, "kept": "full", "next_opens_on": 5}


@needs_node
def test_the_waiting_line_goes_when_the_archive_has_answered():
    out = _page("""
page.run("_scopeWaitStart('a.example')");
page.el('scope-elapsed').textContent = '12 s';
page.run('_scopeLoadingOff()');
page.done({ shown: page.el('scope-loading').style.display, seconds: page.text('scope-elapsed'), timer: page.run('_scopeWaitTimer') });
""")
    assert out == {"shown": "none", "seconds": "", "timer": None}


@needs_node
@pytest.mark.parametrize("source,lang,said", [
    ("wayback", "en", "Archive.org is listing the captures of this domain: from a few seconds to two minutes at most."),
    ("both", "fr", "Archive.org dresse la liste des captures de ce domaine : de quelques secondes à deux minutes au plus."),
    ("commoncrawl", "en", "Common Crawl is listing the captures of this domain."),
    ("commoncrawl", "fr", "Common Crawl dresse la liste des captures de ce domaine."),
])
def test_the_wait_names_the_archive_asked(source, lang, said):
    """Common Crawl alone asks archive.org nothing, and reads its index for
    a time of its own: the line named archive.org, and its two minutes."""
    out = _page(f"""
page.run("LANG = '{lang}'; _lastSvc = {{ sources: ['wayback', 'commoncrawl'] }}; _scopeSrcDomain = 'a.example'; scopeSource = '{source}'");
page.run("if (typeof authState !== 'undefined') Object.assign(authState, {{ loaded: true, requireAccount: false }})");
page.run("fetch = () => new Promise(() => {{}}); loadScope('a.example')");
setTimeout(() => page.done({{ said: page.text('scope-wait-l') }}), 20);
""")
    assert out["said"].replace("\xa0", " ") == said


def test_the_wait_on_the_index_is_one_line_that_says_how_long_and_holds_still():
    """While archive.org lists the captures, up to two minutes, the page
    showed a spinning ring, a sliding bar, three shimmering placeholders
    and a second line. One line says what is going on and how long it can
    take, the seconds spent follow it, and nothing moves."""
    line = re.search(r'<p class="scope-loading" id="scope-loading">(.*?)</p>', INDEX, re.S)
    assert line, "the wait is one paragraph"
    assert 'data-wait="scope.wait"' in line.group(1) and "two minutes at most" in line.group(1)
    assert 'id="scope-elapsed" aria-hidden="true"' in line.group(1)
    for gone in ('id="scope-skel"', 'id="scope-patience"'):
        assert gone not in INDEX
    app = APP_PATH.read_text(encoding="utf-8")
    fr = app[app.index("const I18N = {"):]
    assert "deux minutes au plus" in re.search(r"'scope\.wait': \"([^\"]+)\"", fr).group(1)
    assert "scope:" not in re.search(r"const PATIENCE_LINES = \{(.*?)\};", app, re.S).group(1)
    css = (ROOT / "frontend" / "styles.css").read_text(encoding="utf-8")
    rules = " ".join(m.group(0) for m in re.finditer(r"[^{}]*\.scope-(?:loading|elapsed)[^{}]*\{[^}]*\}", css))
    assert rules and "animation" not in rules and "transition" not in rules and "::before" not in rules


@needs_node
def test_the_bars_name_few_years_and_always_the_first_and_last():
    out = _run(f"""
const Y = require({json.dumps(str(YEARS_PATH))});
const rows = (a, b) => Y.fill([{{ y: a, n: 1 }}, {{ y: b, n: 1 }}]);
console.log(JSON.stringify({{ long: Y.axis(rows(1996, 2025)).map(a => a.y), short: Y.axis(rows(2019, 2021)).map(a => a.y),
  one: Y.axis(rows(2019, 2019)).map(a => a.y), none: Y.html([]) }}));
""")
    assert out["long"][0] == 1996 and out["long"][-1] == 2025 and len(out["long"]) <= 13
    # The last year never lands on the one before it.
    assert out["long"][-2] <= 2023
    assert out["short"] == [2019, 2020, 2021] and out["one"] == [2019] and out["none"] == ""


def test_the_bars_are_served_and_travel_with_the_export():
    assert '<script src="/years.js"></script>' in INDEX
    assert INDEX.index("/years.js") < INDEX.index('src="/app.js"')
    export = (ROOT / "backend" / "services" / "html_export.py").read_text(encoding="utf-8")
    assert re.search(r'_JS_FILES = \([^)]*"years\.js"', export)


@needs_node
def test_the_launch_button_stays_off_while_a_pause_is_waited_out():
    """archive.org asked for a pause: the page counts down and launches by
    itself. The button was on again at once, and each press asked once more."""
    out = _run("""
(async () => {
  const page = require(%s).load(%s, { fetch: async () => ({ ok: false, status: 503, json: async () => ({ detail: { error: 'archive_paused', retry_after: 90 } }) }) });
  page.run("scopeDomain = 'a.example'; scopeFallback = true; document.getElementById('view-scope').classList.add('active')");
  await page.run('launchScopedScan()');
  const waiting = page.el('scope-launch-btn').disabled;
  page.run('scopeWaitStop()');
  page.done({ waiting, stopped: page.el('scope-launch-btn').disabled });
})();""" % (json.dumps(str(PAGE)), json.dumps(str(APP_PATH))))
    assert out == {"waiting": True, "stopped": False}
