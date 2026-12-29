"""Back, the steps from value to value, and the keyboard of a report (3.4, L2).

Found by the review of the 3.3 interface:

* a filter pressed in a detail that covered the list opened the next list at
  the place of the previous one, and Back left that one somewhere else: the
  browser put back a place after the page had moved;
* on a phone, "What changed on it, capture by capture" closed the detail and
  left the list where it was: the step back that takes the detail out of the
  history (_r2LayerClosed) undid the link;
* after a step from one value to another, Back closed the whole detail, while
  the link "Back to …" went back one value: two backs, two things;
* once the detail was closed, nothing told which of 37 look-alike lines had
  just been read;
* "h" pressed on a choice of the scan opened My scans and lost the choice, a
  letter acted under a dialog, "?" opened the panel of a report on every
  page (WCAG 2.1.4); h and n are gone, "/" goes to the field of the view;
* a line of the table took four stops of Tab, three of them named alike on
  200 lines, the one that opens the detail last;
* after a change of page the keyboard was on main, which a reader reads whole.

Then by the review of these changes:

* after the arrow to the next row, the first Back closed nothing, and Forward
  after Back took one more step back;
* from 640 to 1179 px the detail covers the list too, and Back left the
  report while the link went back one value;
* the place kept was read once the next list was drawn: a shorter one had
  already moved it.
"""
import re
from pathlib import Path

from tests.node_page import needs_node, page
from tests.test_report_detail import JOB, OPEN

ROOT = Path(__file__).resolve().parents[2]
APP = (ROOT / "frontend" / "app.js").read_text(encoding="utf-8")

# The history of the page, and a window as wide as a phone or a desk, or in
# between (768 px: wider than a phone, narrower than a detail beside the list).
HISTORY = """const pushed = [], went = [], replaced = []; page.win.history.state = null;
  page.win.history.pushState = (s) => { pushed.push(s); page.win.history.state = s; };
  page.win.history.replaceState = (s) => { replaced.push(s); page.win.history.state = s; };
  page.win.history.back = () => { went.push(-1); };
  page.win.history.go = (n) => { went.push(n); };
  const width = (phone) => { page.win.matchMedia = (q) => ({ matches: phone ? q === '(max-width: 639px)' : q !== '(max-width: 639px)', addEventListener() {}, addListener() {} }); };
  const tablet = () => { page.win.matchMedia = (q) => ({ matches: q === '(min-width: 640px)', addEventListener() {}, addListener() {} }); };
  const id = (v) => { page.win.__v = v; return page.run('_r2.findings.find(f => f.value === __v).id'); };
  const at = () => page.run('_r2.openIdx == null ? null : _r2.findings[_r2.openIdx].value');
  const popTo = (s) => { page.win.history.state = s; page.run('_r2Popped()'); };
"""


@needs_node
def test_the_list_left_for_another_is_found_where_it_was():
    out = page(HISTORY + """const went_to = []; page.win.scrollTo = (o) => went_to.push(o.top);
      page.win.location.hash = '#/s/d1'; page.run("publicScanUrlId = 'd1'"); page.win.scrollY = 660;
      page.run("report2AddQuery('host:staging.a.example', true)");
      out.left = [pushed.length, pushed[0], page.win.history.scrollRestoration];
      // The entry it left holds the place; Back to it puts the list there again.
      page.win.history.state = { wtY: 660 }; page.win.location.hash = '#/s/d1'; page.el('view-results').classList.add('active');
      went_to.length = 0; out.restored = [page.run('_r2RestoreFromUrl()'), went_to];""", JOB)
    assert out["left"] == [1, None, "manual"]
    assert out["restored"] == [True, [660]]


@needs_node
def test_the_place_kept_is_the_one_before_the_next_list_is_drawn():
    # A shorter list: the browser pulls the page up to its end as soon as it is
    # drawn, and says so by a scroll a moment later. On a phone the list is
    # drawn during the step back over the detail, before the place is kept.
    out = page(OPEN + HISTORY + """page.win.location.hash = '#/s/d1'; page.run("publicScanUrlId = 'd1'");
      page.win.__clamp = () => { page.win.scrollY = 120; };
      page.run('const __draw = report2Render; report2Render = function () { __draw.apply(this, arguments); __clamp(); }');
      const left = (phone) => { width(phone); if (phone) open('10.12.4.17'); replaced.length = 0;
        page.win.scrollY = 900; page.run('_r2Scrolled()');
        page.run("report2AddQuery('host:staging.a.example', true)"); page.run('_r2Scrolled()');
        if (phone) popTo(null);
        return replaced.map(s => s && s.wtY).filter(y => y != null); };
      out.desk = left(false); out.phone = left(true);""", JOB)
    assert out == {"desk": [900], "phone": [900]}


@needs_node
def test_the_page_under_a_layer_is_not_moved_back_by_the_browser():
    out = page(OPEN + HISTORY + """width(true); open('10.12.4.17'); out = [pushed, page.win.history.scrollRestoration];""", JOB)
    assert out == [[{"wtOver": 1}], "manual"]


@needs_node
def test_on_a_phone_the_link_to_its_page_is_followed_after_the_step_back():
    out = page(OPEN + HISTORY + """width(true); page.win.location.hash = '#/s/d1?cat=internal_ips'; const html = open('10.12.4.17');
      const a = /<a href="([^"]+)" onclick="PageHistory\\.leave\\(event\\)">/.exec(html); out.href = a && a[1].replace(/&amp;/g, '&');
      let stopped = false; page.win.__ev = { currentTarget: { getAttribute: () => out.href }, preventDefault() { stopped = true; } };
      page.run('PageHistory.leave(__ev)');
      out.at_once = [stopped, page.win.location.hash, page.el('finding-drawer').classList.contains('open'), went.slice()];
      popTo(null); out.after = page.win.location.hash;""", JOB)
    assert out["href"] and "view=changes" in out["href"]
    # Not followed by the browser: the step back would undo it.
    assert out["at_once"] == [True, "#/s/d1?cat=internal_ips", False, [-1]]
    assert out["after"] == out["href"]


@needs_node
def test_on_a_desk_the_link_to_its_page_is_a_link():
    out = page(OPEN + HISTORY + """width(false); open('10.12.4.17'); let stopped = false;
      page.win.__ev = { currentTarget: { getAttribute: () => '#/s/d1?view=changes' }, preventDefault() { stopped = true; } };
      page.run('PageHistory.leave(__ev)'); out = [stopped, page.el('finding-drawer').classList.contains('open')];""", JOB)
    assert out == [False, True]


@needs_node
def test_on_a_phone_back_takes_the_steps_from_value_to_value_back_one_by_one():
    out = page(OPEN + HISTORY + """width(true); open('10.12.4.17');
      page.win.__a = id('10.12.4.30'); page.win.__b = id('staging.a.example');
      page.run('report2Follow(__a)'); page.run('report2Follow(__b)'); out.pushed = pushed.slice();
      // The link "Back to …" takes the step Back takes.
      page.run('report2Back()'); out.link = [went.slice(), at()];
      popTo({ wtOver: 2 }); out.back1 = [at(), page.el('fd-back').hidden];
      popTo({ wtOver: 1 }); out.back2 = [at(), page.el('fd-back').hidden, page.el('finding-drawer').classList.contains('open')];
      popTo(null); out.back3 = page.el('finding-drawer').classList.contains('open');""", JOB)
    assert out["pushed"] == [{"wtOver": 1}, {"wtOver": 2}, {"wtOver": 3}]
    assert out["link"] == [[-1], "staging.a.example"]
    assert out["back1"] == ["10.12.4.30", False]
    assert out["back2"] == ["10.12.4.17", True, True]
    assert out["back3"] is False


@needs_node
def test_back_over_several_steps_at_once_reaches_the_value_it_was_at():
    # A long press on Back lists the entries: one of them, two steps back.
    out = page(OPEN + HISTORY + """width(true); open('10.12.4.17');
      page.win.__a = id('10.12.4.30'); page.win.__b = id('staging.a.example');
      page.run('report2Follow(__a)'); page.run('report2Follow(__b)');
      popTo({ wtOver: 1 }); out.back = [at(), page.el('fd-back').hidden];
      popTo(null); out.closed = !page.el('finding-drawer').classList.contains('open');""", JOB)
    assert out == {"back": ["10.12.4.17", True], "closed": True}


@needs_node
def test_forward_over_a_step_taken_back_is_undone():
    out = page(OPEN + HISTORY + """width(true); open('10.12.4.17');
      page.win.__a = id('10.12.4.30'); page.win.__b = id('staging.a.example');
      page.run('report2Follow(__a)'); page.run('report2Follow(__b)');
      popTo({ wtOver: 2 }); out.back = at(); went.length = 0;
      popTo({ wtOver: 3 }); out.forward = [at(), went.slice()];
      popTo({ wtOver: 2 }); out.landed = at();
      popTo({ wtOver: 1 }); out.back2 = [at(), page.el('fd-back').hidden];""", JOB)
    assert out == {"back": "10.12.4.30", "forward": ["10.12.4.30", [-1]], "landed": "10.12.4.30", "back2": ["10.12.4.17", True]}


# The rows of the table on screen, for the arrows of the detail (report2Step).
ROWS = """const rows = ['10.12.4.17', 'staging.a.example', '10.12.4.30'].map(v => { const r = page.win.document.createElement('tr');
    page.win.__v = v; r.dataset.i = String(page.run('_r2.idx.get(_r2.findings.find(f => f.value === __v))'));
    r.classList.replace = (a, b) => { r.classList.remove(a); r.classList.add(b); }; return r; });
  const qs = page.win.document.querySelector, qsa = page.win.document.querySelectorAll;
  page.win.document.querySelectorAll = (s) => (s.startsWith('#r2-main .r2-row') ? rows : qsa(s));
  page.win.document.querySelector = (s) => { const m = /^#r2-main \\.r2-row\\[data-i="(\\d+)"\\]$/.exec(s); return m ? rows.find(r => r.dataset.i === m[1]) || null : qs(s); };
"""


@needs_node
def test_after_the_arrow_to_the_next_row_one_back_closes_the_detail():
    # The way back starts again from the row the arrow opens: the entries of
    # the steps before it leave the history, once, however fast it is pressed.
    out = page(OPEN + HISTORY + ROWS + """width(true); open('10.12.4.17'); page.win.__a = id('staging.a.example');
      page.run('report2Follow(__a)'); page.run('report2Step(1)'); page.run('report2Step(1)');
      out.step = [at(), went.slice(), page.el('fd-back').hidden];
      popTo({ wtOver: 1 }); out.landed = page.el('finding-drawer').classList.contains('open');
      popTo(null); out.back = page.el('finding-drawer').classList.contains('open');""", JOB)
    assert out == {"step": ["10.12.4.30", [-1], True], "landed": True, "back": False}


@needs_node
def test_wider_than_a_phone_a_detail_over_the_list_takes_the_steps_back_too():
    out = page(OPEN + HISTORY + """tablet(); open('10.12.4.17'); page.win.__a = id('10.12.4.30');
      page.run('report2Follow(__a)'); out.pushed = pushed.slice();
      page.run('report2Back()'); out.link = went.slice();
      popTo({ wtOver: 1 }); out.back = at();
      popTo(null); out.closed = !page.el('finding-drawer').classList.contains('open');""", JOB)
    assert out == {"pushed": [{"wtOver": 1}, {"wtOver": 2}], "link": [-1], "back": "10.12.4.17", "closed": True}


@needs_node
def test_on_a_desk_the_link_goes_back_by_itself():
    out = page(OPEN + HISTORY + """width(false); open('10.12.4.17'); page.win.__a = id('10.12.4.30');
      page.run('report2Follow(__a)'); page.run('report2Back()'); out = [pushed, went, at()];""", JOB)
    assert out == [[], [], "10.12.4.17"]


@needs_node
def test_a_detail_closed_after_steps_takes_all_of_them_out_of_the_history():
    out = page(OPEN + HISTORY + """width(true); open('10.12.4.17'); page.win.__a = id('10.12.4.30'); page.win.__b = id('staging.a.example');
      page.run('report2Follow(__a)'); page.run('report2Follow(__b)'); page.run('closeFindingDrawer()'); out = went;""", JOB)
    assert out == [-3]


@needs_node
def test_the_line_just_read_stays_marked_until_the_next_one_opens():
    out = page(OPEN + """open('10.12.4.17'); const i = page.run('_r2.openIdx'); page.run('closeFindingDrawer()'); page.run('report2RenderMain()');
      out.kept = [page.run('_r2.wasIdx') === i, /class="r2-row[^"]* was-open" data-i="(\\d+)"/.exec(page.el('r2-main').innerHTML)[1] == i];
      open('10.12.4.30'); page.run('report2RenderMain()'); out.next = [page.run('_r2.wasIdx'), / was-open"/.test(page.el('r2-main').innerHTML)];""", JOB)
    assert out == {"kept": [True, True], "next": [None, False]}
    css = (ROOT / "frontend" / "styles.css").read_text(encoding="utf-8")
    rule = re.search(r"\.dt tbody tr\.was-open \{([^}]*)\}", css).group(1)
    assert "--row-bg:" in rule and "border-left" not in rule and "box-shadow" not in rule


KEYS = """const results = page.el('view-results'), btn = { tagName: 'BUTTON', closest: (c) => (c.includes('#view-results') ? {} : null) };
  const out_of = { tagName: 'INPUT', type: 'radio', closest: () => null }, box = { ...btn, tagName: 'INPUT', type: 'checkbox' }, field = { ...btn, tagName: 'INPUT', type: 'text' };
  page.win.__at = null; const here = (el) => { page.win.__at = el; return page.run('_r2KeysHere(__at)'); };"""


@needs_node
def test_the_letters_act_on_the_report_and_nowhere_else():
    out = page(KEYS + """
      out.other_page = here(page.win.document.body);
      results.classList.add('active');
      out.report = [here(page.win.document.body), here(null), here(btn), here(box)];
      out.not_there = [here(field), here(out_of)];
      page.run("_dialogStack.push({ el: {}, close() {} })"); out.dialog = here(btn);""")
    assert out == {"other_page": False, "report": [True, True, True, True], "not_there": [False, False], "dialog": False}


def test_h_and_n_are_no_longer_letters_of_the_page():
    keys = APP[APP.index("/* ===== KEYBOARD SHORTCUTS ===== */"):APP.index("/* ===== INIT ===== */")]
    assert "_r2KeysHere(document.activeElement)" in keys
    assert not re.search(r"key === '[hn]'", keys)
    # "/" goes to the field the view on screen has, not to one it hides.
    assert "#report2 input:is([type=text], [type=search])" in keys and "getClientRects().length" in keys


@needs_node
def test_a_line_of_the_table_is_one_stop_of_tab_after_its_box():
    for lang, word in (("en", "Details of "), ("fr", "Détails de ")):
        html = page("page.run(\"report2OpenCat('internal_ips')\"); out.html = page.el('r2-main').innerHTML;", JOB, lang=lang)["html"]
        row = re.search(r'<tr class="r2-row[^>]*>.*?</tr>', html, re.S).group(0)
        stops = re.findall(r"<(?:button|a|input)\b[^>]*>", row)
        assert [s for s in stops if 'tabindex="-1"' not in s] == [s for s in stops if 'class="r2-sel"' in s or 'class="r2-open"' in s]
        assert re.search(f'aria-label="{word}10\\.12\\.4\\.(17|30)"', row), row
        assert ("web.archive.org" in row) and ("nouvel onglet" in row if lang == "fr" else "new tab" in row)


@needs_node
def test_the_keyboard_goes_on_from_the_title_of_the_page_it_opened():
    out = page("""const asked = [];
      page.el('wt-main').focus = () => asked.push('main');
      const h1 = { tabIndex: 0, focus() { asked.push('h1'); page.win.document.activeElement = h1; } };
      page.el('view-legal').querySelector = (c) => (c === 'h1' ? h1 : null);
      page.win.document.activeElement = { closest: (c) => (c === '.view:not(.active)' ? {} : null) };
      page.run("navigate('#/legal')"); out.legal = [asked.splice(0), h1.tabIndex];
      page.win.document.activeElement = { closest: (c) => (c === '.view:not(.active)' ? {} : null) };
      page.el('view-themes').querySelector = () => null;
      page.run("navigate('#/themes')"); out.none = asked.splice(0);""")
    assert out == {"legal": [["h1"], -1], "none": ["main"]}
