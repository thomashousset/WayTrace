"""The report stays usable from a keyboard and a screen reader.

Found by the review of the v3 interface:

* under 640 px, or zoomed to 400 %, the three view tabs lost their name:
  their word was hidden with display: none, which takes it out of the
  accessibility tree, and a reader heard "tab, selected" (WCAG 4.1.2);
* the control a person had just used was drawn again by its own action
  (a filter chip, a presence tab, a period list, the button of the summary)
  and the focus fell back to <body>: the next Tab started from the top of
  the page (2.4.3);
* on a phone the sheet of the categories covered the page without being a
  dialog: no Escape, Tab walked into the page under it, the focus never came
  back to its button;
* the count of results was in status regions drawn together with their text,
  which are in general not announced (4.1.3).
"""
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
APP = (ROOT / "frontend" / "app.js").read_text(encoding="utf-8")
CSS = (ROOT / "frontend" / "styles.css").read_text(encoding="utf-8")
INDEX = (ROOT / "frontend" / "index.html").read_text(encoding="utf-8")


def _fn(name: str) -> str:
    m = re.search(r"^(?:async )?function " + re.escape(name) + r"\(", APP, re.M)
    assert m, name
    return APP[m.start():APP.index("\n}\n", m.start()) + 2]


def _phone_css() -> str:
    """The phone block of the report (several blocks share the query)."""
    for m in re.finditer(r"@media \(max-width: 639px\)", CSS):
        block = CSS[m.start():CSS.index("\n    }\n", m.start())]
        if ".r2-views" in block:
            return block
    raise AssertionError("no phone block for the report")


# --- the view tabs ------------------------------------------------------------

def test_the_view_tabs_are_words_at_every_width():
    tabs = re.findall(r'<button id="r2-vbtn-[a-z]+"[^>]*>.*?</button>', INDEX)
    assert len(tabs) == 7
    for tab in tabs:
        assert 'role="tab"' in tab and 'aria-controls="r2-main"' in tab
        assert re.search(r'data-i18n="[^"]+">[\w ]+<', tab) and "<svg" not in tab
    # Where they do not fit, the seven of them go on to another line, none is
    # hidden and none runs past the edge.
    assert re.search(r"^ *\.r2-views \{ display: flex; flex-wrap: wrap;", CSS, re.M)
    narrow = re.search(r"@media \(max-width: 767px\) \{\s*\.r2-views \{([^}]*)\}", CSS)
    assert narrow and "flex: 1 1 100%;" in narrow.group(1) and "overflow-x" not in narrow.group(1)
    assert 'id="r2-main" role="tabpanel"' in INDEX
    # One tab in the Tab order, the arrows for the others.
    assert 'onkeydown="report2ViewKey(event)"' in INDEX
    assert "b.tabIndex = on ? 0 : -1" in _fn("report2Render")
    assert "aria-labelledby" in _fn("report2Render")
    assert "ArrowRight" in _fn("report2ViewKey") and "'Home'" in _fn("report2ViewKey")


# --- the focus, through a rebuild ---------------------------------------------

# Each renderer that draws a control again notes where the focus was before
# and gives it back after; each such control carries its key.
RENDERERS = {
    "report2Render": [],
    "report2RenderSummary": [],
    "report2RenderTokens": ['data-fk="tok:'],
    "report2RenderPeriod": ['id="r2-period-from"', 'id="r2-period-to"'],
    "report2RenderRail": ['data-fk="pres:', 'data-fk="cat:', 'data-fk="tier:', 'data-fk="rail-all"', 'data-fk="rail-empty"'],
    "report2RenderMain": [],
    "_urlsDrawList": ['data-fk="umore"'],
}


@pytest.mark.parametrize("name", sorted(RENDERERS))
def test_a_renderer_gives_the_focus_back_to_the_control_it_drew_again(name):
    body = _fn(name)
    assert "const fk = _r2FocusKey();" in body
    assert "_r2Refocus(fk)" in body
    for key in RENDERERS[name]:
        assert key in body, f"{name}: {key}"


def test_the_controls_drawn_inside_the_panels_carry_a_key():
    assert 'data-fk="hl:' in _fn("report2MarksHTML")
    assert 'data-fk="group"' in _fn("_r2OrderHTML") and 'data-fk="copym"' in _fn("_r2ListHead")
    assert 'data-fk="uchip:' in _fn("_urlsChips")
    assert 'data-fk="uchip:${name}"' in _fn("_urlsRail") and 'data-fk="uth:' in _fn("_urlTh")
    urls = _fn("report2UrlsHTML")
    for key in ('data-fk="usel:status"', 'data-fk="usel:sort"', 'data-fk="uclear"'):
        assert key in urls, key
    assert 'data-fk="uproof:' in _fn("_urlRow")
    assert 'data-fk="outmode:links"' in _fn("report2CatBlock")


@pytest.mark.parametrize("name,fallback", [
    ("report2FeedAll", ".r2-ev')[R2_LOG]"),
    ("report2FavAll", ".r2-favico')[6]"),
    ("report2PeriodReset", "'#r2-period-from'"),
    ("urlsClear", "'[data-fk=\"usel:status\"]'"),
    ("urlsMore", "#u-list > tr.u-row"),
    ("report2DropToken", "'#r2-filter'"),
    ("report2AddQuery", "'#r2-main .r2-name'"),
    ("report2Follow", "'#fd-body .fd-hero-value'"),
    ("report2Back", "'#fd-body .fd-hero-value'"),
    ("closeFindingDrawer", "'#r2-main .r2-name'"),
    ("cmpExpand", "shown[0]"),
    ("compareAll", "querySelector('summary')"),
])
def test_a_control_gone_after_its_own_action_hands_the_focus_on(name, fallback):
    body = _fn(name)
    assert "_r2Refocus(null, " in body and fallback in body


def test_a_busy_button_is_not_disabled_while_it_holds_the_focus():
    # A disabled button drops the focus, which is what "Show more" did.
    for name in ("urlsMore", "compareAll"):
        body = _fn(name)
        assert "aria-disabled" in body and ".disabled = true" not in body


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


_DOM = r"""
class El {
  constructor(tag, attrs) { this.tagName = tag.toUpperCase(); this.attrs = attrs || {}; this.isConnected = true; this.disabled = false;
    this._tab = 'tabindex' in this.attrs ? Number(this.attrs.tabindex) : -1; this.id = this.attrs.id || ''; }
  get tabIndex() { return this._tab; } set tabIndex(v) { this._tab = v; this.attrs.tabindex = String(v); }
  getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; }
  closest(sel) { return sel === '[data-fk]' && this.attrs['data-fk'] ? this : null; }
  matches(sel) { return sel.split(',').map(x => x.trim()).some(x => x.split('[')[0].toUpperCase() === this.tagName); }
  focus() { if (this.isConnected && !this.disabled && (this.tagName !== 'DIV' || 'tabindex' in this.attrs)) document.activeElement = this; }
}
let live = [];
const document = { body: new El('body'), activeElement: null,
  getElementById(id) { return live.find(e => e.id === id) || null; },
  querySelector(sel) { const m = /^\[data-fk="(.+)"\]$/.exec(sel); if (m) return live.find(e => e.attrs['data-fk'] === m[1]) || null;
    return live.find(e => '#' + e.id === sel) || null; } };
document.activeElement = document.body;
function draw(...els) { live.forEach(e => { e.isConnected = false; }); live = els;
  if (!document.activeElement.isConnected) document.activeElement = document.body; }
"""


@pytest.mark.skipif(not _node(), reason="no node binary (set WT_NODE to run the page's own code)")
def test_the_focus_comes_back_to_the_control_of_the_same_key():
    script = "\n".join([
        _DOM, _fn("_r2FocusKey"), _fn("_r2FocusLost"), _fn("_r2Focus"), _fn("_r2FkEl"), _fn("_r2Refocus"),
        "const out = {};",
        # A chip of the inventory, drawn again by its own click.
        "let chip = new El('button', {'data-fk': 'uchip:state:removed'}); draw(chip, new El('button', {'data-fk': 'uchip:state:live'}));",
        "chip.focus(); let fk = _r2FocusKey();",
        "let again = new El('button', {'data-fk': 'uchip:state:removed'}); draw(new El('button', {'data-fk': 'uchip:state:live'}), again);",
        "out.lost = _r2FocusLost(); _r2Refocus(fk); out.same = document.activeElement === again; out.key = fk;",
        # A select found again by its id.
        "let sel = new El('select', {id: 'r2-period-from'}); draw(sel); sel.focus(); fk = _r2FocusKey();",
        "let sel2 = new El('select', {id: 'r2-period-from'}); draw(sel2); _r2Refocus(fk); out.byId = document.activeElement === sel2;",
        # Gone after its own action: the fallback, made focusable when it is not.
        "let btn = new El('button', {'data-fk': 'hl-more'}); draw(btn); btn.focus(); fk = _r2FocusKey();",
        "let first = new El('div', {}); draw(first); _r2Refocus(fk, first); out.fallback = document.activeElement === first && first.attrs.tabindex === '-1';",
        # A focus that survived the render is left where it is.
        "let a = new El('input', {id: 'r2-filter'}), b = new El('button', {'data-fk': 'x'}); draw(a, b); a.focus();",
        "_r2Refocus('x', b); out.kept = document.activeElement === a;",
        # A disabled control is not given the focus; nor a key this file never writes.
        "let d = new El('button', {'data-fk': 'pres:gone'}); d.disabled = true; draw(d); _r2Refocus('pres:gone'); out.disabled = document.activeElement === document.body;",
        "out.odd = _r2FkEl('x\"] , body, [y=\"') === null;",
        "console.log(JSON.stringify(out));",
    ])
    out = json.loads(subprocess.run([_node(), "-e", script], capture_output=True, text=True, check=True).stdout)
    assert out == {"lost": True, "same": True, "key": "uchip:state:removed", "byId": True,
                   "fallback": True, "kept": True, "disabled": True, "odd": True}


def test_a_category_chosen_from_the_sheet_leaves_the_focus_on_its_button():
    body = _fn("report2OpenCat")
    assert "const fromSheet = _r2SheetOpen();" in body
    assert "if (fromRail && !fromSheet)" in body


# --- the sheet of a phone -----------------------------------------------------

def test_the_sheet_of_the_categories_is_a_dialog_while_it_is_open():
    body = _fn("report2Sheet")
    # Escape and the Tab trap come with wtDialogOpened, as for the keyboard
    # help; wtDialogClosed gives the focus back to the button that opened it.
    assert "wtDialogOpened(rail, () => report2Sheet(false)" in body
    assert "wtDialogClosed(rail)" in body
    assert "setAttribute('role', 'dialog')" in body and "setAttribute('aria-modal', 'true')" in body
    assert "removeAttribute('role')" in body
    assert "aria-labelledby', 'r2-sheet-title'" in body and 'id="r2-sheet-title"' in _fn("report2RenderRail")
    assert "r2-catbtn" in body
    keys = _fn("wtDialogOpened") + APP[APP.index("document.addEventListener('keydown', (e) => {\n  const top = _dialogStack"):][:900]
    assert "Escape" in keys and "'Tab'" in keys


# --- the announcements --------------------------------------------------------

def test_the_counts_are_said_by_one_region_that_lives_as_long_as_the_page():
    assert re.search(r'<div class="sr-only" id="r2-live" role="status" aria-live="polite" aria-atomic="true"></div>', INDEX)
    # Outside every part of the report that is drawn again.
    live = INDEX.index('id="r2-live"')
    for drawn in ('id="r2-main"', 'id="r2-summary"', 'id="r2-rail"'):
        tag = INDEX.index(drawn)
        assert INDEX.index(">", tag) < live
    announce = _fn("_r2Announce")
    assert "textContent" in announce and "innerHTML" not in announce
    for name in ("report2RenderSummary", "report2RenderMain", "_urlsDrawList", "report2ShowMore"):
        assert "_r2Announce(" in _fn(name), name
    # No status region is drawn with its text any more.
    for name in ("report2RenderSummary", "report2RenderMain", "report2UrlsHTML", "_r2MoreHTML"):
        assert 'role="status"' not in _fn(name), name
    # Opening a report says nothing.
    view = _fn("renderV2InLegacyView")
    assert "_r2Quiet = true;" in view and "finally { _r2Quiet = false; }" in view


# --- the rest of the review ---------------------------------------------------

def test_a_row_box_says_which_value_it_selects():
    rows = _fn("_r2Rows")
    assert "t('rp.sel.v').replace('{v}', () => _r2Short(f.value, 60))" in rows
    assert "'rp.sel.v': 'Select: {v}'" in APP and "'rp.sel.v': 'Sélectionner : {v}'" in APP


def test_the_values_seen_with_one_are_buttons():
    drawer = _fn("_fdRow")
    assert '<button type="button" class="fd-cooccur-item" onclick="report2Follow(${Number(x.id)})">' in drawer
    # From there, a way back to the value one came from.
    assert "openFindingDrawer(id)" in _fn("report2Follow") and "openFindingDrawer(id)" in _fn("report2Back")
    assert '<div class="fd-cooccur-item"' not in drawer


def test_the_detail_is_a_dialog_and_the_menus_are_lists_of_links():
    assert re.search(r'<aside id="finding-drawer"[^>]*role="dialog"', INDEX)
    assert 'role="menu"' not in APP and 'role="menuitem"' not in APP


def test_the_detail_opened_puts_the_keyboard_on_the_value_not_on_all_of_it():
    # a11y: the focus fell on Close, and the next Tab on the scrolling body,
    # whose name is every word of the detail.
    assert '<div class="fd-body" id="fd-body" tabindex="-1">' in INDEX
    assert '<code class="fd-hero-value" tabindex="-1">' in _fn("renderFindingDrawer")
    assert "querySelector('.fd-hero-value')?.focus()" in _fn("openFindingDrawer")
    assert "querySelector('#fd-body .fd-hero-value')?.focus()" in _fn("report2Open")
    assert "tl-close-btn')?.focus()" not in _fn("openFindingDrawer") + _fn("report2Open")
    # From the value, as from Close before, j and k go on; from the body too,
    # which a click on its text now gives the keyboard to (review-click-then-j).
    # Drawn again, the detail keeps the keyboard on its value.
    assert "&& !document.activeElement.matches('.fd-hero-value, #fd-body'))) {" in APP
    assert "if (held) _r2Focus(body.querySelector('.fd-hero-value'));" in _fn("renderFindingDrawer")
    # The value shows the ring the keyboard put there: a [tabindex="-1"] has
    # none (review-keyboard).
    assert CSS.index('[tabindex="-1"]:focus { outline: none; }') < CSS.index(".fd-hero-value:focus-visible { outline: 2px solid var(--focus); outline-offset: 2px; }")


def test_a_filter_of_the_detail_is_named_by_the_word_it_shows():
    # WCAG 2.5.3: "filter" on screen, "List them in the table: …" to a voice.
    assert "aria-label=\"${escAttr(t('pv.filter.t')" in _fn("_fdGroupsHTML")
    assert "'pv.filter.t': \"Filter: {q}\"" in APP and "'pv.filter.t': \"Filtrer : {q}\"" in APP
    # The one of the watched terms too, beside the others of the same detail.
    assert "'tm.only': \"Filter: holds {t}\"" in APP and "'tm.only': \"Filtrer : contient {t}\"" in APP
    assert "'pv.filter': \"filter\"" in APP and "'pv.filter': \"filtrer\"" in APP


def test_the_last_three_texts_have_their_french():
    fr = APP[APP.index("const I18N = {"):]
    fr = fr[:fr.index("\n};")]
    for key in ("'Switch to light':", "'Switch to dark':", "'filter by domain…':"):
        assert key in fr, key
