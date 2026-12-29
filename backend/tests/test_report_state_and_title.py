"""What a report remembers: the filter, its own address, and its name.

- Typing a filter makes the rail count the matches of each category, which
  invites a click on one. That click emptied the filter. It now narrows the
  search to the category.
- Category, filter, presence tab and view lived in memory: a reload lost them,
  a link could not carry them, and Back left the report. They are written in
  the fragment of the address, after "?", and read back from it.
- Every report tab was called "WayTrace · OSINT recon…". It is now named after
  the domain, never after the scan id, which is the key to the scan.

The address is typed by anyone, and a category name ends up inside inline
handlers, so what is read from it is checked before it is kept.
"""
import re
from pathlib import Path

FRONTEND = Path(__file__).resolve().parents[2] / "frontend"
APP = (FRONTEND / "app.js").read_text(encoding="utf-8")


def _fn(name: str) -> str:
    start = APP.index(f"function {name}(")
    return APP[start:APP.index("\n}\n", start)]


def test_opening_a_category_no_longer_empties_the_filter():
    body = _fn("report2OpenCat")
    assert "report2State.filter = ''" not in body
    assert "report2State.filterCat" in body


def test_the_filtered_view_can_be_narrowed_and_widened_again():
    main = _fn("report2RenderMain")
    assert "report2State.filterCat" in main
    # Narrowed to a category, the search is said once, by the token of the
    # category, which widens it again: no line under the bar repeats it.
    assert "filter.in" in main and "filter.widen" not in APP and "r2-filterall" not in APP
    # The cross of the field empties it, wherever the list is.
    index = (Path(__file__).resolve().parents[2] / "frontend" / "index.html").read_text(encoding="utf-8")
    assert re.search(r'id="r2-filterx" onclick="report2FilterClear\(\)"[^>]*data-i18n-aria="filter.clear"', index)
    # An empty filter cannot stay narrowed to a category nobody sees.
    assert "if (!_r2Query()) report2State.filterCat = null;" in _fn("report2Filter")


def test_the_router_ignores_what_follows_the_question_mark():
    assert ".split('?')[0].split('/')" in _fn("navigate")


def test_the_state_is_written_without_navigating():
    sync = _fn("_r2SyncUrl")
    assert "'pushState' : 'replaceState'" in sync
    # Assigning location.hash would fire hashchange and load the scan again.
    assert "location.hash =" not in sync
    # A downloaded report has no router under it.
    assert "IS_EXPORT" in sync


def test_only_what_differs_from_a_fresh_report_is_written():
    q = _fn("_r2UrlQuery")
    # A report opens on all its findings (it opened on the first category of
    # the rail, which looked like the whole report): '__all__' is the default.
    for default in ("s.view === 'activity'", "s.presence !== 'all'", "s.openCat !== '__all__'",
                    "!s.period", "s.sort.col === 'level' && s.sort.dir === 'asc'"):
        assert default.lstrip("!") in q


def test_what_is_read_from_the_address_is_checked():
    read = _fn("_r2ReadUrlState")
    # Category names: lower-case identifiers only. They are written into
    # onclick="…('name')" further down, so a quote must never get through.
    pattern = re.search(r"/\^(\[[^/]+)\$/", read).group(1)
    assert pattern == "[a-z0-9_]{1,40}"
    assert "Object.keys(R2_STATE).includes(p.get('p'))" in read
    # A view and a grouping are taken from the list of those that exist.
    assert "R2_VIEWS.some(v => v[1] === p.get('view')) ? p.get('view') : 'cats'" in read
    assert "_r2GroupOk(p.get('g')) ? p.get('g') : ''" in read
    assert "R2_GROUPS.includes(v) || /^f:[\\w.-]{1,60}$/.test(v || '')" in _fn("_r2GroupOk")
    assert ".slice(0, 500)" in read


def test_back_and_forward_inside_a_report_do_not_reload_it():
    restore = _fn("_r2RestoreFromUrl")
    assert "r.id !== publicScanUrlId" in restore and "report2Render()" in restore
    listener = APP[APP.index("window.addEventListener('hashchange'"):]
    listener = listener[:listener.index("});")]
    assert listener.index("_r2RestoreFromUrl()") < listener.index("_go(location.hash)")


def test_a_freshly_loaded_report_reads_its_address():
    body = _fn("renderV2InLegacyView")
    assert "_r2ReadUrlState(r.query)" in body
    assert body.index("report2State.presence = 'all';") < body.index("_r2ReadUrlState(r.query)") < body.index("renderReport2(info, findings, job)")


def test_the_tab_is_named_after_the_domain_and_never_after_the_scan_id():
    title = _fn("_reportTabTitle")
    assert "job.domain" in title and "url_id" not in title
    assert "_reportTabTitle();" in _fn("report2Render")


def test_leaving_a_scan_gives_the_tab_its_plain_title_back():
    nav = _fn("navigate")
    assert re.search(r"if \(view !== 'scan-public'\) \{[^}]*_defaultTitle\(\);", nav)


def test_every_new_label_exists_in_both_languages():
    en = APP[APP.index("const I18N_EN"):]
    en = en[:en.index("\n};")]
    fr = APP[APP.index("const I18N = {"):]
    fr = fr[:fr.index("\n};")]
    for key in ("filter.in", "filter.clear"):
        assert f"'{key}':" in en and f"'{key}':" in fr, key


# The page's own code, under Node.
from tests.node_page import needs_node, page  # noqa: E402

_VIEWS = """
page.run(`const _qs = document.querySelector;
  document.querySelector = s => s === '.view.active'
    ? ['home', 'history', 'legal', 'scope', 'notfound'].map(v => document.getElementById('view-' + v)).find(e => e.classList.contains('active')) || null
    : _qs(s);
  document.getElementById('view-history').querySelector('h1').textContent = 'My scans';
  document.getElementById('view-legal').querySelector('h1').textContent = 'Legal notice and terms of use';`);
const title = (hash) => { page.win.location.hash = hash; page.run('navigate(location.hash)'); return page.win.document.title; };
"""


@needs_node
def test_each_page_names_itself_in_its_tab():
    # Eight pages had the one title, in the tabs and in the browser history.
    out = page(_VIEWS + """
out.home = title('#/'); out.history = title('#/history'); out.legal = title('#/legal');
out.scope = title('#/scope/WWW.Acme-Industries.example');
""")
    assert out["home"] == "WayTrace · OSINT recon through the Wayback Machine"
    assert out["history"] == "My scans · WayTrace"
    assert out["legal"] == "Legal notice and terms of use · WayTrace"
    assert out["scope"] == "acme-industries.example · WayTrace"


@needs_node
def test_the_page_text_and_the_highlights_name_their_view():
    out = page("""
page.run("_r2.job = { domain: 'acme-industries.example' }; _r2.findings = [];");
for (const v of ['text', 'marks']) { page.run(`report2State.view = '${v}'; _reportTabTitle()`); out[v] = page.win.document.title; }
""")
    assert out["text"] == "acme-industries.example · 0 findings · Page text · WayTrace"
    assert out["marks"] == "acme-industries.example · 0 findings · Highlights · WayTrace"
