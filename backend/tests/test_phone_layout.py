"""What a report, its axes and its words become on a screen 390px wide.

The layout itself is judged by looking (tools/capture); this holds what can be
counted: labels that do not run into each other whatever the years, dates and
French marks that no line cuts, facts that fold instead of going away, and an
order of the rows that is the one the page names.
"""
import copy
import json
import re

from tests.node_page import FRONTEND, module, needs_node, page
from tests.test_report_query_language import JOB

CSS = (FRONTEND / "styles.css").read_text(encoding="utf-8")
LABEL = 32          # a year in the 12px of an axis


def css_rules(css=CSS):
    """Each rule of a stylesheet with the at-rules around it: (at-rules, selector, declarations)."""
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    out, stack, last = [], [], 0
    for m in re.finditer(r"[{}]", css):
        if m.group() == "{":
            stack.append((css[last:m.start()].strip(), m.end()))
        else:
            head, start = stack.pop()
            if not head.startswith("@"):
                out.append((tuple(h for h, _ in stack), head, css[start:m.start()]))
        last = m.end()
    return out


def _hidden_under_640(name):
    """The selectors that hide *name* in a report table on a screen under 640px:
    the cell they end on, not one they only look for."""
    return [part.strip() for at, sel, body in css_rules() if re.search(r"display:\s*none", body)
            and not any("print" in a or "min-width" in a for a in at)
            for part in sel.split(",") if re.search(rf"\b{name}\b", part.split()[-1]) and ("findings" in part or ".dt" in part)]


def _clear(boxes, least=4):
    boxes = sorted(boxes)
    return all(b[0] - a[1] >= least for a, b in zip(boxes, boxes[1:]))


@needs_node
def test_the_years_under_the_strata_never_touch_whatever_the_bounds():
    axes = module("strata.js", """out = [];
      for (let span = 2; span <= 40; span++) for (const from of [0, 5, 11]) for (const to of [0, 6, 11]) {
        const lo = 1996 * 12 + from, hi = (1996 + span) * 12 + to;
        const m = M.compute([{ a: lo, b: hi }]);
        out.push(M.axis(m));
      }""")
    for width, gutter, narrow in ((390, 16, True), (761, 24, False), (1440, 32, False)):
        for ticks in axes:
            boxes = []
            for k in ticks:
                if narrow and not k["end"] and (k.get("minor") or k.get("late")):
                    continue            # styles.css hides them in a box under 760px
                left = {"l": gutter, "r": width - gutter - LABEL}.get(k["end"], k["x"] * width - LABEL / 2)
                boxes.append((left, left + LABEL))
            assert _clear(boxes), (width, [k["t"] for k in ticks])


@needs_node
def test_the_years_under_the_bars_never_touch_on_a_phone():
    axes = module("years.js", """out = [];
      for (let n = 2; n <= 60; n++) out.push({ n, ticks: M.axis(Array.from({ length: n }, (_, i) => ({ y: 1970 + i }))) });""")
    box = 358
    for a in axes:
        kept = [k for k in a["ticks"] if not k["minor"]]
        boxes = []
        for k in kept:
            mid = (k["i"] + .5) / a["n"] * box
            left = 0 if k["i"] == 0 else box - LABEL if k["i"] == a["n"] - 1 else mid - LABEL / 2
            boxes.append((left, left + LABEL))
        assert kept[0]["i"] == 0 and kept[-1]["i"] == a["n"] - 1
        assert _clear(boxes, 2), (a["n"], [k["y"] for k in kept])


@needs_node
def test_both_dates_of_a_row_are_one_piece_and_a_value_seen_once_has_one():
    out = page("out = page.el('r2-main').innerHTML;", JOB)
    cells = re.findall(r'<td class="c-first t-date">(.*?)</td><td class="c-last t-date"( data-from="[^"]*")?>(.*?)</td>', out)
    assert cells
    for first, piece, last in cells:
        last = re.sub(r"<[^>]+>", "", last)
        assert piece == ("" if first == last else f' data-from="{first}"')
    assert re.search(r'td\.c-last\[data-from\]::before \{ content: attr\(data-from\)', CSS)


@needs_node
def test_a_phone_says_every_fact_of_the_head():
    job = copy.deepcopy(JOB)
    job["expires_at"] = "2027-01-07T10:00:00"
    job["meta"] = {**(job.get("meta") or {}), "snapshots_analyzed": 10, "pages_scraped": 10, "total_snapshots_found": 100,
                   "unique_paths": 7, "extraction": {"favicons_not_hashed": 45}}
    out = page("out.meta = page.el('res-meta').innerHTML;", job)["meta"]
    head, details = out.split('<details class="r2-scandetails">')
    # The archive, the day of the scan and the day it expires: nothing of the
    # line is left to a fold, nor hidden under 640px.
    assert "Wayback Machine" in head and "Scanned " in head and "expires 7 Jan 2027" in head
    assert "rm-fold" not in out and "rm-2" not in out
    assert not re.search(r"\.rm-(2|fold)\b", CSS)
    # The counts that took the line are in the details.
    assert "<dt>Distinct pages archived</dt><dd>7</dd>" in details and "distinct" not in head
    # What a finding shows less of is in the details, on any screen.
    assert "45" not in head and re.search(r'<p class="rm-explain">45 [^<]*</p>', details)


@needs_node
def test_the_default_order_is_named_and_a_column_sorts_for_real():
    out = page("""const n = () => page.run("_r2List().rows.map(f => [_r2Rank(f), _r2Captures(f)])");
      const head = () => (page.el('r2-main').innerHTML.match(/aria-sort="(ascending|descending)"/g) || []).length;
      out.first = { sort: page.run("report2State.sort"), rows: n(), arrows: head(), by: /<option value="level" selected>/.test(page.run('_r2OrderHTML()')) };
      page.run("report2Sort('occ')"); out.occ = { rows: n(), arrows: head(), url: page.run("_r2UrlQuery()") };""", JOB)
    first, occ = out["first"], out["occ"]
    assert first["sort"] == {"col": "level", "dir": "asc"} and first["by"]
    ranks = [r for r, _ in first["rows"]]
    assert ranks == sorted(ranks)
    # No column carries an arrow for an order that is not its own.
    assert first["arrows"] == 0 and occ["arrows"] == 1
    counts = [c for _, c in occ["rows"]]
    assert counts == sorted(counts, reverse=True)
    assert "sort=-occ" in occ["url"]


@needs_node
def test_a_change_of_presence_is_said_in_words():
    out = page("""out.en = page.run("_cmpChange({ presence: ['present', 'unread'] })"); page.run("LANG = 'fr'");
      out.fr = page.run("_cmpChange({ presence: ['quiet', 'page_gone'], occurrences: [24, 10] })");""", JOB)
    said = {k: v.replace("&nbsp;", " ").replace("\u00a0", " ") for k, v in out.items()}
    assert "Still there → Not read again" in said["en"]
    assert "Pas recapturée → Page disparue" in said["fr"] and "24 → 10" in said["fr"]


@needs_node
def test_no_french_line_starts_with_a_mark():
    out = page(r"""out.all = page.run("Object.keys(I18N.fr).filter(k => / [:;?!»]|« /.test(String(I18N.fr[k])))");
      out.notes = page.run("LANG = 'fr'; CHANGELOG_NOTES.map(_verNotes).flat().filter(x => / [:;?!»]|« /.test(x))");""")
    assert out["all"] == [] and out["notes"] == []


def test_a_touch_screen_is_not_shown_a_key_to_press():
    block = CSS[CSS.index(".input:placeholder-shown"):]
    block = block[block.index("@media (pointer: coarse)"):]
    assert ".field > .kbd, .r2-kbhint { display: none; }" in block[:block.index("\n    }\n")]


@needs_node
def test_no_button_opens_the_filters_where_there_are_none():
    # The sheet would open out of sight, and keep the keyboard: the button
    # stays in its place, out of reach.
    out = page("""out.views = {}; for (const v of ['cats', 'cards', 'text', 'changes', 'urls', 'activity', 'marks']) {
      page.run(`report2SetView('${v}')`); out.views[v] = page.run("document.querySelector('#r2-catbtn').inert"); }""", JOB)
    assert out["views"] == {"cats": False, "cards": True, "text": True, "changes": True, "urls": True, "activity": False, "marks": True}
    assert re.search(r"^ *#report2\.is-alone \.r2-rail \{ display: none; \}", CSS, re.M)


def test_a_phone_says_the_category_of_each_row_of_a_list_of_several():
    """Under 640px a list of every category said what each value was only
    by its look: the category and the count were hidden in every list."""
    assert _hidden_under_640("c-cat") and all("is-onecat" in sel for sel in _hidden_under_640("c-cat"))
    # A row without its category (one category, or grouped by category) keeps no count.
    assert _hidden_under_640("c-occ") and all(":not(:has(> td.c-cat))" in sel for sel in _hidden_under_640("c-occ"))
    phone = [(sel, body) for at, sel, body in css_rules() if "(max-width: 639px)" in " ".join(at)]
    # Dim beside the shape of its level, whose colour stays a fact; the count at the end of its line,
    # and only there: with no category before it, it opened the second line.
    assert any(sel.endswith("td.c-cat .lvl") and "color: var(--text-dim)" in body for sel, body in phone)
    moved = [sel for sel, body in phone if sel.endswith("td.c-occ") and "order: 3" in body]
    assert moved and all(":where(:has(> td.c-cat))" in sel for sel in moved), moved
    # The width of the English state column is the table's: on a line of words
    # it sent the dates of "Page gone" to a line of their own.
    widths = [at for at, sel, body in css_rules() if sel.startswith(":lang(en)") and "c-state" in sel and "width" in body]
    assert widths and all("(min-width: 1200px)" in " ".join(at) for at in widths)


# The history of the page: what is pushed, and each step back.
HISTORY = """const pushed = [], backs = []; page.win.history.state = null;
  page.win.history.pushState = (s) => { pushed.push(s); page.win.history.state = s; };
  page.win.history.back = page.win.history.go = () => { backs.push(page.win.history.state); };
  const width = (phone) => { page.win.matchMedia = (q) => ({ matches: phone && q === '(max-width: 639px)', addEventListener() {}, addListener() {} }); };"""


@needs_node
def test_only_a_detail_over_the_page_is_a_step_back():
    # Docked beside the list from 1180 px (_fdDocked), it leaves the report in view.
    for px, step in ((390, True), (768, True), (1024, True), (1440, False)):
        out = page(HISTORY + f"""page.win.matchMedia = (q) => {{ const m = /\\((min|max)-width: (\\d+)px\\)/.exec(q);
            return {{ matches: !!m && (m[1] === 'min' ? {px} >= +m[2] : {px} <= +m[2]), addEventListener() {{}}, addListener() {{}} }}; }};
          page.run("openFindingDrawer(_r2.findings[0].id)"); out.pushed = pushed;""", JOB)
        assert out["pushed"] == ([{"wtOver": 1}] if step else []), px


@needs_node
def test_the_step_of_a_detail_open_before_a_reload_is_taken_back():
    out = page(HISTORY + f"""width(true); page.win.history.state = {{ wtOver: 1 }}; page.win.__job = {json.dumps(JOB)};
      page.run('renderV2InLegacyView(__job)'); out.backs = backs.length;""")
    assert out["backs"] == 1
