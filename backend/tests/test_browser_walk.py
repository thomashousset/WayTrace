"""Defects found by walking the interface in a real Firefox (tools/e2e).

The walk itself is the proof, and each test names the journey that makes it.
What is kept here is the part that can be checked without a browser, so that
the suite says no before the walk has to."""
import json
import re

from tests.node_page import FRONTEND, PAGE, needs_node, page, run_node

APP = (FRONTEND / "app.js").read_text(encoding="utf-8")
INDEX = (FRONTEND / "index.html").read_text(encoding="utf-8")
CSS = (FRONTEND / "styles.css").read_text(encoding="utf-8")


def _later(body: str):
    """page(), for a body that waits: what follows it is in an async function."""
    return run_node(f"const page = require({json.dumps(str(PAGE))}).load({json.dumps(str(FRONTEND / 'app.js'))}, {{}});\n"
                    f"(async () => {{ const out = {{}};\n{body}\npage.done(out); }})();")


def _fn(name: str) -> str:
    start = APP.index(f"function {name}(")
    return APP[start:APP.index("\n}\n", start)]


def test_scan_pressed_on_an_empty_field_is_answered():
    # home-what-is-typed: the form kept the press to itself, so the sentence
    # written for that case ("Type a domain first.") was never said.
    form = re.search(r'<form class="home-search" onsubmit="([^"]*)"', INDEX).group(1)
    assert form.rstrip().endswith("startAdvancedScan();")
    assert "if (" not in form
    assert "Type a domain first." in _fn("startAdvancedScan")


@needs_node
def test_what_is_new_opens_on_the_first_press():
    # home-version: a finger sends "over" then "press", and the two undid each
    # other; the mouse, already over the badge, closed the notes by pressing it.
    out = page("""
page.run("showVersionMark('3.1.0')");
const open = () => page.el('home-ver').classList.contains('open');
const over = (pointerType) => page.run(`verPopHover({ pointerType: '${pointerType}' }, true)`);
over('touch'); page.run('toggleVerPop()'); out.finger = open();
page.run('toggleVerPop()'); out.again = open();
over('mouse'); out.mouse = open();
page.run('toggleVerPop()'); out.pressed = open();
page.run("verPopHover({ pointerType: 'mouse' }, false)"); out.left = open();
page.run('toggleVerPop()'); out.keyboard = open();
""")
    assert out == {"finger": True, "again": False, "mouse": True, "pressed": True, "left": False, "keyboard": True}
    assert "onmouseenter" not in re.search(r'<div class="home-ver"[^>]*>', INDEX).group(0)


@needs_node
def test_an_address_cut_short_is_an_address_no_page_has():
    # addresses-that-are-wrong: "#/s/", "#/scope/" and "#/compare/x" showed an
    # empty page, or a page waiting for an answer nobody had asked for.
    out = page("""
for (const hash of ['#/s/', '#/s', '#/scope/', '#/compare/x', '#/compare/', '#/s/abc', '#/scope/a.example', '#/compare/x/y', '#/legal']) {
  page.run(`navigate(${JSON.stringify(hash)})`);
  out[hash] = page.el('view-notfound').classList.contains('active');
}
""")
    assert [h for h, gone in out.items() if gone] == ["#/s/", "#/s", "#/scope/", "#/compare/x", "#/compare/"]


@needs_node
def test_the_keyboard_follows_to_the_page_it_opened():
    # home-to-report: Enter in the field of the home page hides that field with
    # its page, and the focus fell on nothing.
    out = page("""
const asked = [];
page.el('wt-main').focus = () => asked.push('main');
const on = (hidden) => { page.win.document.activeElement = { closest: (css) => (css === '.view:not(.active)' && hidden ? {} : null) }; };
on(true); page.run("navigate('#/legal')"); out.gone = asked.splice(0);
on(false); page.run("navigate('#/themes')"); out.bar = asked.splice(0);
""")
    assert out == {"gone": ["main"], "bar": []}


@needs_node
def test_giving_up_a_waiting_scan_is_asked_in_the_page():
    # queued-scan: the page was drawn again every two seconds, which took the
    # keyboard off its button, and the question was a dialog of the browser,
    # the only one of the interface.
    out = page("""
page.run('publicScanLastStatus = "queued"');
out.first = page.run('_stopScanHTML(false)'); out.asked = page.run('_stopScanHTML(true)');
page.run('publicScanLastStatus = "running"');
out.running = page.run('_stopScanHTML(true)');
""")
    assert "Cancel this scan" in out["first"] and "askStopScan(true)" in out["first"]
    assert "Cancel this scan?" in out["asked"] and "Keep waiting" in out["asked"] and "confirmStopScan(this)" in out["asked"]
    assert "Stop and delete what was fetched?" in out["running"]
    assert not re.search(r"(?<![\w.])(confirm|alert|prompt)\(", re.sub(r"//.*", "", APP))
    # Built once, then only its figures are written.
    queued = APP[APP.index("  if (status === 'queued') {\n    actions"):APP.index("} else if (status === 'running') {")]
    assert queued.count("body.innerHTML") == 1 and queued.index("if (!queue) {") < queued.index("body.innerHTML")


@needs_node
def test_the_keys_work_on_the_values_just_ticked():
    # report-selection: the box ticked last has the focus, and it was taken for
    # a field one types in. The panel promises v, r and x "on the selection".
    out = page("""
page.run("allFindings = []");
for (const [tag, type] of [['INPUT', 'checkbox'], ['INPUT', 'radio'], ['BUTTON', 'button'], ['INPUT', 'text'], ['INPUT', 'search'], ['TEXTAREA', ''], ['SELECT', '']]) {
  page.win.__at = { tagName: tag, type }; out[tag + ' ' + type] = page.run('_isTyping(__at)');
}
out.nothing = page.run('_isTyping(null)');
""")
    assert [k for k, typing in out.items() if typing] == ["INPUT text", "INPUT search", "TEXTAREA ", "SELECT "]
    assert "const isTyping = _isTyping(document.activeElement);" in APP


def test_the_rest_of_a_list_takes_the_keyboard_with_it():
    # detail-follow-and-back: "Show all" draws the whole detail again, itself
    # included, and the focus fell on nothing.
    body = _fn("report2NearAll")
    assert body.index("renderFindingDrawer(f)") < body.index("_r2Refocus(null, list()[had]")


@needs_node
def test_what_is_open_over_a_page_leaves_with_it():
    # back-with-something-open: Back from a report with a detail open led to the
    # history, and the detail stayed over it. On a phone it covers the screen.
    out = page("""
page.win.matchMedia = () => ({ matches: page.win.__wide, addEventListener() {} });
const drawer = page.el('finding-drawer').classList, exp = page.el('export-drawer').classList, keys = page.el('kb-overlay').classList;
const go = (hash, wide) => { page.win.__wide = wide; drawer.add('open'); exp.add('open'); keys.add('visible'); page.win.__h = hash; page.run('_closeOverPage(__h)');
  return [drawer.contains('open'), exp.contains('open') || keys.contains('visible')]; };
out.away = go('#/history', true); out.other = go('#/s/another', true);
out.beside = go('#/s/r?cat=emails', true); out.over = go('#/s/r?cat=emails', false);
""", {"url_id": "r", "domain": "a.example", "status": "completed", "meta": {}, "results": {"emails": [{"value": "a@a.example", "first_seen": "2012-01", "last_seen": "2013-01"}]}})
    assert out == {"away": [False, False], "other": [False, False], "beside": [True, False], "over": [False, False]}


def test_the_sheet_of_the_categories_is_as_tall_as_the_window():
    # report-filters, on a phone: the column of the rail is "align-self: start",
    # which a fixed box follows too. The sheet took the height of its list,
    # nothing in it scrolled, and the categories past the first screen could
    # not be reached.
    assert "align-self: start" in CSS[CSS.index("\n    .r2-rail {"):][:300]
    sheets = re.findall(r"\.r2-rail(?:\.is-open)? \{([^}]*position: fixed[^}]*)\}", CSS)
    assert len(sheets) == 2
    for rule in sheets:
        assert "align-self: stretch" in rule and "max-height: none" in rule


@needs_node
def test_a_setting_saved_or_reset_keeps_the_keyboard():
    # settings: "Save" and "reset" hide themselves once done, with the focus.
    out = _later("""
const row = page.el('row'), field = page.el('field'), reset = page.el('reset');
row.querySelector = (css) => (css === '.config-reset' ? reset : css === 'input, select' ? field : page.el('other'));
row.contains = (e) => e === reset; row.dataset = { key: 'k' };
page.win.document.querySelector = () => row; page.win.document.activeElement = reset;
field.focus = () => { out.on = 'field'; };
page.run("_cfgFlat = { k: { key: 'k', type: 'int', value: 5, default: 5, min: 0, max: 9, overridden: false } }");
await page.run("_cfgSyncRows(['k'], { k: 5 })"); out.hidden = reset.hidden;
""")
    assert out == {"on": "field", "hidden": True}


@needs_node
def test_a_server_that_does_not_answer_is_not_a_panel_switched_off():
    # server-cut: with the server stopped, the settings said that the panel was
    # disabled on this instance.
    out = _later("""
for (const [name, answer] of [['cut', null], ['broken', 502], ['off', 404]]) {
  page.win.fetch = async () => { if (!answer) throw new TypeError('NetworkError'); return { ok: false, status: answer, json: async () => ({}) }; };
  await page.run('renderConfigPage()'); out[name] = [!page.el('config-disabled').hidden, !page.el('config-noanswer').hidden];
}
""")
    assert out == {"cut": [False, True], "broken": [False, True], "off": [True, False]}


@needs_node
def test_a_change_of_language_reaches_the_pages_drawn_by_the_script():
    # language-everywhere: the comparison, the settings, the layout of the
    # appearance page and the line about an earlier scan kept their language,
    # and the open detail of a report was closed.
    out = page("""
page.run("LANG = 'fr'");
const drawn = {}, on = (id) => { page.win.document.querySelector = (css) => (css === '.view.active' ? { id } : null); page.run('relocalizeActiveView()'); };
page.run("_cmpHTML = (d) => t('cmp.title') + d.domain; _cmp.data = { domain: 'a.example' }; _cfgDraw = () => { window.__drawn = LANG; }; _cfgData = { groups: [] };");
on('view-compare'); out.compare = page.el('cmp-body').innerHTML;
on('view-themes'); out.themes = page.el('themes-display').innerHTML.includes('Colonnes');
on('view-config'); out.config = page.win.__drawn;
page.run("_scopePrev = { url_id: 'x', completed_at: '2026-01-01T00:00:00Z' }; _scopePreviousShow()"); out.before = page.text('scope-prev');
""")
    assert out["compare"].endswith("a.example") and "ompar" in out["compare"]
    assert out["themes"] is True and out["config"] == "fr"
    assert out["before"].startswith("Vous avez analysé ce domaine")
    report = _fn("relocalizeActiveView")
    assert report.index("renderReport2(") < report.index("openFindingDrawer(_r2.findings[detail].id)")


@needs_node
def test_another_list_is_read_from_its_first_line():
    # report-long-lists: from the end of a long category, the next one opened
    # on its own end.
    out = page("""
const at = (id, top, bottom) => { page.el(id).getBoundingClientRect = () => ({ top, bottom }); };
const went = []; page.win.scrollTo = (o) => went.push(o.top); page.win.scrollY = 5000;
page.win.getComputedStyle = () => ({ position: 'sticky' });
at('r2-query', 48, 130);
at('r2-main', -900, 700); page.run('_r2SyncUrl(true)'); out.below = went.splice(0);
at('r2-main', -900, 700); page.run('_r2SyncUrl(false)'); out.same = went.splice(0);
at('r2-main', 480, 2000); page.run('_r2SyncUrl(true)'); out.above = went.splice(0);
""")
    assert out == {"below": [3970], "same": [], "above": []}


def test_deleting_a_scan_keeps_the_keyboard_in_the_list():
    # history: the question took the place of the button and the list was drawn
    # again after the answer; the focus fell on nothing three times over.
    assert _fn("askDeleteMyScan").rstrip().endswith("box.querySelector('.myscans-del-no')?.focus();")
    assert _fn("cancelDeleteMyScan").rstrip().endswith("box.querySelector('.myscans-del')?.focus();")
    done = _fn("confirmDeleteMyScan")
    assert done.index("await renderMyScans();") < done.index("_r2FocusLost()")


@needs_node
def test_a_late_answer_does_not_write_over_the_search_made_after_it():
    # answers-out-of-order: the pages of the first word came back under the
    # second one.
    out = _later("""
const waiting = {}; page.run("publicScanUrlId = 'r'");
page.win.fetch = (u) => new Promise(done => { waiting[/q=(.*)$/.exec(u)[1]] = (n) => done({ ok: true, json: async () => ({ total: n, address_count: n, addresses: Array(n).fill({ url: 'http://a.example/', captures: 1, first: '20120101000000', last: '20120101000000' }) }) }); });
const field = page.el('pagesearch-input'), box = page.el('pagesearch-results');
field.value = 'first'; const one = page.run('runPageSearch()'); field.value = 'second'; const two = page.run('runPageSearch()');
waiting.second(1); await two; out.shown = (box.innerHTML.match(/ps-row"/g) || []).length;
waiting.first(3); await one; out.after = (box.innerHTML.match(/ps-row"/g) || []).length;
""")
    assert out == {"shown": 1, "after": 1}
