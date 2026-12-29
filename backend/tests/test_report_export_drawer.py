"""The export drawer takes the findings one chooses, and says how many there are
of each; the names a screen reader reads follow the language of the page."""
import json
import re
from pathlib import Path

import pytest

from tests.node_page import FRONTEND, PAGE, needs_node, page, run_node

INDEX = (Path(__file__).resolve().parents[2] / "frontend" / "index.html").read_text(encoding="utf-8")


def _i(value, presence="present"):
    return {"value": value, "first_seen": "2010-01", "last_seen": "2012-06", "occurrences": 2, "presence": presence, "presence_at": "2013-01-01"}


JOB = {"url_id": "u1", "domain": "a.example", "status": "completed", "created_at": "2026-12-22T03:00:00", "meta": {"pages_scraped": 3},
       "results": {"emails": [_i("a@a.example"), _i("b@a.example", "removed")], "subdomains": [_i("x.a.example", "removed")], "highlights": []}}


# The choices offered: which findings, how many, and the one that is on.
PICKS = """const picks = (page) => [...page.el('exp-picks').innerHTML.matchAll(/value="(\\w+)" (checked)?[^]*?exp-opt-n">([^<]*)</g)].map(m => [m[1], m[3], !!m[2]]);\n"""


@needs_node
def test_it_exports_what_the_report_lists_and_says_so():
    """It said "No filters active" over a filtered report, and exported it whole."""
    out = page(PICKS + """const go = () => { page.run("selectExportFormat('json')");
        return [page.run('buildExportData().map(f => f.value)'), picks(page), (page.el('exp-cat-list').innerHTML.match(/"checkbox" checked/g) || []).length]; };
      out.all = go(); page.run("report2SetPresence('removed')"); out.removed = go();
      page.run("report2Filter('b@')"); out.search = go(); page.run('report2ClearAll()');
      page.run("toggleExportCat('emails', false)"); out.unticked = go();
      page.run('renderV2InLegacyView(__job)'); out.fresh = go();""", JOB)
    assert out["all"] == [["a@a.example", "b@a.example", "x.a.example"], [["all", "3", True]], 2]
    assert sorted(out["removed"][0]) == ["b@a.example", "x.a.example"] and out["removed"][1] == [["listed", "2", True], ["all", "3", False]]
    assert out["search"][0] == ["b@a.example"] and out["search"][1][0] == ["listed", "1", True]
    assert out["unticked"][0] == ["x.a.example"] and out["unticked"][2] == 1
    assert out["fresh"] == out["all"], "another report starts with every category"


@needs_node
def test_the_findings_chosen_stay_where_they_are_whatever_the_format():
    """Three keys ticked, then Export from the head of the report or with e:
    the drawer took what the filters listed, and a report took the kept ones.
    A format chosen made the findings jump under the eyes, and 9 indicators
    went to MISP for 3 ticked."""
    out = page(PICKS + """const keep = (v, s, n) => { page.win.__m = [[{ category: 'emails', value: v }], { state: s, note: n }]; page.run('_r2.case.setAll(...__m)'); };
      const go = (f) => { page.win.__f = f; page.run('selectExportFormat(__f)'); return [page.run('buildExportData().map(f => f.value)').sort(), picks(page).map(x => x[0] + (x[2] ? '*' : '')).join()]; };
      keep('a@a.example', 'kept', 'call her');
      out.plain = ['report', 'stix', 'csv', 'markdown'].map(go);
      page.run("report2SetPresence('removed')"); out.listed = ['report', 'json'].map(go);
      page.run('report2State.selected = new Set([2]); openExportDrawer()'); out.ticked = ['report', 'misp', 'csv'].map(go);
      page.run("selectExportPick('kept')"); out.kept = ['json', 'report'].map(go);
      page.run('closeExportDrawer(); openExportDrawer()'); out.again = go('report');""", JOB)
    every = ["a@a.example", "b@a.example", "x.a.example"]
    assert out["plain"] == [[every, "kept,all*"]] * 4, "the kept ones are offered, not taken for a report"
    assert out["listed"] == [[["b@a.example", "x.a.example"], "listed*,kept,all"]] * 2
    assert out["ticked"] == [[["x.a.example"], "ticked*,listed,kept,all"]] * 3, "ticked first, from wherever the drawer is opened"
    assert out["kept"] == [[["a@a.example"], "ticked,listed,kept*,all"]] * 2, "a choice holds from one format to the next"
    assert out["again"] == [["x.a.example"], "ticked*,listed,kept,all"], "and is made again at the next opening"


JOB_URLS = {**JOB, "meta": {**JOB["meta"], "urls": {"available": True, "addresses": 4}}}


@needs_node
def test_every_format_is_in_the_drawer_and_a_file_of_the_whole_scan_says_so():
    """The addresses were filed under "The whole scan", the findings forced on
    "The whole scan 2,270", and the file held the addresses the filters of the
    inventory left: the drawer said the opposite of what was saved."""
    out = page(PICKS + """const pk = () => picks(page).map(x => x[0] + (x[2] ? '*' : '')).join();
      const off = () => [...page.el('exp-picks').innerHTML.matchAll(/value="(\\w+)"[^>]* disabled/g)].map(m => m[1]);
      const said = () => (page.el('exp-picks').innerHTML.match(/class="exp-say">([^<]*)/) || [])[1] || '';
      out.groups = page.run('_exportGroups().map(([h, l]) => [h, l.map(([k]) => k)])');
      page.run('report2State.selected = new Set([0, 2]); openExportDrawer()');
      out.go = ['csv', 'html', 'urlscsv', 'archive', 'json'].map(f => { page.win.__f = f; page.run('selectExportFormat(__f)'); return [f, page.run('_exportHref()'), pk(), off(), said(), page.el('exp-cats').hidden]; });
      page.run("selectExportPick('all')"); out.all = ['csv', 'json', 'markdown', 'stix'].map(f => { page.win.__f = f; page.run('selectExportFormat(__f)'); return [f, page.run('_exportHref()'), page.el('exp-cats').hidden]; });
      page.run("report2State.urls.kind = ['document']; renderExportFormats(); selectExportFormat('urlstxt')"); out.urls = page.run('_exportHref()');
      out.html = page.el('exp-format-group').innerHTML;""", JOB_URLS)
    assert out["groups"] == [["exp.read", ["report", "csv"]], ["exp.tools", ["json", "stix", "misp", "markdown"]],
                             ["exp.urls", ["urlscsv", "urlstxt"]], ["exp.pick.all", ["html", "jsonl", "archive"]]]
    # Two ticked, then a file of the whole scan: all of it, and why.
    assert out["go"][0] == ["csv", "", "ticked*,all", [], "", False]
    for f, href in (("html", "/api/s/u1/export.html"), ("archive", "")):
        assert next(g for g in out["go"] if g[0] == f) == [f, href, "ticked,all*", ["ticked"], "This format holds the whole scan.", True]
    # The addresses are no findings: none is taken, and the line says so.
    assert next(g for g in out["go"] if g[0] == "urlscsv") == ["urlscsv", "/api/s/u1/urls.csv", "ticked,all", ["ticked", "all"],
                                                               "This format holds the addresses of the inventory, not the findings.", True]
    assert out["go"][-1] == ["json", "", "ticked*,all", [], "", False], "the ticked ones are taken again"
    # The whole scan in JSON or CSV is the file of the server; what only the page writes stays the page's.
    assert out["all"] == [["csv", "/api/s/u1/export.csv", True], ["json", "/api/s/u1/export.json", True],
                          ["markdown", "", False], ["stix", "", False]]
    assert out["urls"] == "/api/s/u1/urls.txt?kind=document"
    # Both files of the addresses say that the filters narrow them.
    assert out["html"].count("with the filters in force") == 2
    assert out["html"].index("Written report") < out["html"].index("STIX 2.1") < out["html"].index("URLs (CSV)") < out["html"].index("Offline copy (HTML)") < out["html"].index("WayTrace archive")


@needs_node
def test_json_and_csv_say_when_they_are_the_files_of_the_server():
    """In "The whole scan" JSON was an object by category and CSV had the
    columns of the server, under the same words as the array and the
    columns the page writes for a selection."""
    out = page("""const said = () => ['json', 'csv'].map(k => page.run(`document.querySelector('#exp-format-group input[value=${k}] + span > small').textContent`));
      page.run("openExportDrawer('stix')"); out.whole = said();
      page.run("report2State.selected = new Set([0]); selectExportFormat('stix')"); out.ticked = said();""", JOB)
    assert out["whole"] == ["The file of the server: the scan, its pages and its findings by category",
                            "The file of the server: one row per finding, with its sources and its captures"]
    assert out["ticked"] == ["The findings with their fields", "One row per finding, for a spreadsheet"]


@needs_node
def test_a_file_of_the_whole_scan_is_not_the_format_of_the_next_opening():
    """An offline copy saved, then three values ticked and Export pressed in
    their bar: the drawer opened on the offline copy, "Selected 3" greyed,
    and Download saved the whole report."""
    out = page(PICKS + """const go = () => [page.run('exportFormat'), picks(page).filter(x => x[2]).map(x => x[0])];
      page.run("openExportDrawer(); selectExportFormat('html'); closeExportDrawer(); report2State.selected = new Set([0, 2]); openExportDrawer()"); out.html = go();
      page.run("selectExportFormat('urlscsv'); closeExportDrawer(); openExportDrawer()"); out.urls = go();
      page.run("selectExportFormat('misp'); closeExportDrawer(); openExportDrawer()"); out.misp = go();""", JOB_URLS)
    assert out["html"] == ["report", ["ticked"]] and out["urls"] == ["report", ["ticked"]]
    assert out["misp"] == ["misp", ["ticked"]], "a format of the findings is kept"


@needs_node
@pytest.mark.parametrize("job, left", [({"meta": {"demo": True}}, ["archive"]), ({"can_publish": False}, ["archive"])])
def test_the_archive_is_not_that_of_the_sample_nor_of_a_scan_one_only_reads(job, left):
    groups = page("out = page.run('_exportGroups().map(([h, l]) => l.map(([k]) => k))');", {**JOB, **job, "meta": {**JOB["meta"], **job.get("meta", {})}})
    assert groups[2] == ["html", "jsonl"] and not set(left) & {k for g in groups for k in g}


@needs_node
def test_one_box_takes_the_case_file_with_any_format_or_leaves_it():
    """« Y joindre mon dossier (1) » in the menu, « Joindre mes notes (1) » in the
    drawer: two names for one thing, and the second left the states in."""
    out = page("""page.win.__m = [[{ category: 'emails', value: 'a@a.example' }], { state: 'kept', note: 'call her' }]; page.run('_r2.case.setAll(...__m)');
      page.run('openExportDrawer()');
      const box = () => [page.el('exp-case-row').hidden, page.el('exp-case').disabled, page.el('exp-case-l').textContent];
      out.shown = ['report', 'csv', 'html', 'urlscsv', 'archive'].map(f => { page.win.__f = f; page.run('selectExportFormat(__f)'); return [f, ...box()]; });
      page.el('exp-case').checked = true; page.run("selectExportFormat('csv'); selectExportPick('kept')");
      out.csv = page.run("formatExport(buildExportData(), 'csv', _exportWithCase())").split('\\n')[0];
      out.input = page.run('[_exportInput().notes, !!_exportInput().review(_r2.findings[0])]');
      page.el('exp-case').checked = false;
      out.csv_off = page.run("formatExport(buildExportData(), 'csv', _exportWithCase())").split('\\n')[0];
      out.input_off = page.run('[_exportInput().notes, !!_exportInput().review(_r2.findings[0])]');""", JOB)
    # In its place whatever the format, greyed for one that cannot carry it:
    # hidden, the list of the formats moved under the pointer.
    assert out["shown"] == [["report", False, False, "Add my review (1)"], ["csv", False, False, "Add my review (1)"], ["html", False, False, "Add my review (1)"],
                            ["urlscsv", False, True, "Add my review (0)"], ["archive", False, True, "Add my review (0)"]]
    assert out["csv"].endswith(",review,review_note") and out["input"] == [True, True]
    assert "review" not in out["csv_off"] and out["input_off"] == [False, False]


def test_the_box_of_the_case_file_is_with_the_findings_in_view():
    """With eleven formats, "Add my case file (n)", ticked by default, was
    under the fold at every width: the notes left with the file unseen."""
    drawer = INDEX[INDEX.index('id="export-drawer"'):]
    first = drawer[:drawer.index("</fieldset>")]
    assert 'id="exp-picks"' in first and 'id="exp-case-row"' in first


@needs_node
def test_the_marking_and_what_a_format_makes_are_said_under_it():
    """For MISP, the line on to_ids and TLP:AMBER by default were under the
    eleven formats, out of sight."""
    out = page("""const moved = []; Object.defineProperty(page.win.document.querySelector('#exp-format-group input:checked'), 'parentNode', { value: { after: (e) => moved.push(e.id) } });
      page.run("openExportDrawer(); selectExportFormat('misp', true)");
      out.moved = moved; out.shown = ['exp-opts', 'exp-say', 'exp-tlp-row', 'exp-org-row'].map(id => !page.el(id).hidden);
      page.run("selectExportFormat('csv', true)"); out.csv = !page.el('exp-opts').hidden;""", JOB)
    assert out["moved"] and set(out["moved"]) == {"exp-opts"}, "under the format chosen"
    assert out["shown"] == [True, True, True, False] and out["csv"] is False


@needs_node
def test_one_drawer_at_a_time_and_on_a_phone_a_step_of_the_history():
    """Just after « Retenue », Export > Report opened the drawer under the
    detail of the value, Download and Print under it. On a phone Back undid
    the step before instead of closing it (tools/e2e: back-with-something-open)."""
    out = page("""const from = page.el('v2-download-btn');
      page.run('openFindingDrawer(_r2.findings[0].id)'); page.win.document.activeElement = from; page.run('openExportDrawer()');
      out.one = [page.el('finding-drawer').classList.contains('open'), page.el('export-drawer').classList.contains('open'), page.run('_lastFocusBeforeDrawer') === from];
      const row = page.el('a-row'); page.win.document.activeElement = row; page.run('openFindingDrawer(_r2.findings[1].id)');
      out.other = [page.el('finding-drawer').classList.contains('open'), page.el('export-drawer').classList.contains('open'), page.run('_lastFocusBeforeDrawer') === row];
      page.run('closeFindingDrawer()');
      const h = page.win.history, steps = []; h.pushState = (st) => { steps.push('push'); h.state = st; }; h.back = h.go = () => { steps.push('back'); h.state = null; };
      page.win.matchMedia = (q) => ({ matches: /max-width: 639px/.test(q), addEventListener() {} });
      page.run('openExportDrawer()'); out.covered = page.run('_r2Covered()'); page.run('closeExportDrawer()'); out.steps = steps;""", JOB)
    assert out["one"] == [False, True, True], "the detail closes, and the way back is the button that opened the export"
    assert out["other"] == [True, False, True], "and the other way: a value opened beside the export closes it, the focus kept on the value"
    assert out["covered"] is True and out["steps"] == ["push", "back"], "a step of its own, taken back when it closes"


@needs_node
def test_a_list_exported_says_the_state_the_proof_the_tag_and_the_level():
    """Filtered on what was removed and exported, the CSV said nowhere that it
    was, and left the level empty for what the report calls Background."""
    import csv
    import io
    job = {**JOB, "results": {**JOB["results"], "meta_info": [{"property": "og:url", "content": "https://a.example/", "first_seen": "2010-01",
                                                                "last_seen": "2012-06", "occurrences": 1, "proof": "https://web.archive.org/web/20130101000000/https://a.example/"}]}}
    out = page("""out = ['csv', 'json'].map(k => { page.win.__k = k; return page.run('formatExport(_r2.findings, __k)'); });""", job)
    rows = {r["value"]: r for r in csv.DictReader(io.StringIO(out[0].lstrip("\ufeff")))}
    assert [rows["b@a.example"][k] for k in ("presence", "presence_at")] == ["removed", "2013-01-01"]
    meta = rows["https://a.example/"]
    assert (meta["property"], meta["proof"], meta["severity"]) == ("og:url", "https://web.archive.org/web/20130101000000/https://a.example/", "BACKGROUND")
    assert next(f for f in json.loads(out[1]) if f["category"] == "meta_info")["severity"] == "BACKGROUND"


@needs_node
def test_the_ways_in_are_on_the_page_not_only_under_a_key():
    """The drawer opened with "e" and nothing else: out of reach of a phone."""
    out = page("""out.menu = page.win.document.querySelector('#view-results .results-actions').innerHTML;
      page.run("report2State.selected = new Set([0]); report2RenderSelbar()"); out.bar = page.el('r2-selbar').innerHTML;""", JOB)
    # The button of the head and that of the selection open the drawer, which
    # holds every format: no menu of its own, no format beside it.
    assert 'id="v2-download-btn" aria-haspopup="dialog" onclick="openExportDrawer()"' in out["menu"] and "/api/" not in out["menu"]
    assert "openExportDrawer()" in out["bar"] and not re.search(r">\s*(?:<svg[^>]*>.*?</svg>\s*)?(?:CSV|JSON)\s*<", out["bar"])
    head = "const page = require(%r).load(%r, { preload: %s });\npage.run('renderPublicScan(window.__WAYTRACE_PRELOAD__)');\n"
    saved = run_node(head % (str(PAGE), str(FRONTEND / "app.js"), json.dumps(JOB))
                     + "page.done(page.win.document.querySelector('#view-results .results-actions').innerHTML);")
    assert "openExportDrawer()" in saved and "/api/" not in saved


@needs_node
@pytest.mark.parametrize("lang, word", [("en", "review"), ("fr", "classement")])
def test_the_case_file_has_one_name_from_the_box_to_the_saved_file(lang, word):
    """The box said "Joindre mon classement", the archive "Vos statuts", and
    once saved "avec votre dossier"; the box said the decisions of the cards
    went in the offline copy only, and the archive takes them too."""
    out = page("""out = ['cf.export', 'arc.case', 'arc.case_d', 'arc.saved_case', 'cf.export_d'].map(k => { page.win.__k = k; return page.run('t(__k)'); });""", lang=lang)
    assert all(word in s.lower() for s in out[:4]), out
    assert "archive" in out[4]


def test_every_name_of_the_page_can_be_translated():
    left = []
    for tag in re.findall(r"<[a-z]+\b[^>]*>", INDEX):
        if re.search(r'\saria-label="[^"]+"', tag) and "data-i18n-aria" not in tag:
            left.append(re.search(r'aria-label="([^"]+)"', tag).group(1))
    # Written by the page itself (applyThemeLabel).
    assert left == ["Switch to light"]


_SAVE = """const page = require(%(page)s).load(%(app)s, {});
page.win.__job = %(job)s; page.run('renderV2InLegacyView(__job)');
page.run(`var __saved = [], __parts = [], __asked = [];
  _exportSave = (h, n) => __saved.push([h, n || '']);
  Blob = class { constructor(p) { __parts.push(p.join('')); } };
  URL.createObjectURL = () => 'blob:x'; URL.revokeObjectURL = () => {};
  ScanArchive.save = () => __asked.push('archive');
  fetch = async (u) => ({ ok: true, headers: { get: (k) => (k === 'Content-Disposition' ? 'attachment; filename="a.example-u1.csv"' : 'text/csv') },
    text: async () => 'category,value\\\\r\\\\nemails,a@a.example\\\\r\\\\n' });`);
(async () => { const out = {};
  page.run("openExportDrawer('csv')"); await page.run('downloadExport()'); out.plain = page.run('__saved.splice(0)');
  page.win.__m = [[{ category: 'emails', value: 'a@a.example' }], { state: 'kept', note: 'call her' }]; page.run('_r2.case.setAll(...__m)');
  page.run("openExportDrawer('csv')"); page.el('exp-case').checked = true; await page.run('downloadExport()');
  out.annotated = [page.run('__saved.splice(0)'), page.run('__parts.splice(0)')];
  page.run("selectExportFormat('archive')"); await page.run('downloadExport()');
  out.archive = [page.run('__asked'), page.el('export-drawer').classList.contains('open')];
  page.done(out); })().catch(e => { console.error(e); process.exit(1); });"""


@needs_node
def test_the_whole_scan_is_saved_as_the_server_writes_it_with_the_case_file_when_asked():
    """Export > CSV gave the file of the server: the drawer gives the same one
    for the whole scan, from its own link, and writes the case file in it
    only when its box is ticked. The archive is said in its own panel."""
    out = run_node(_SAVE % {"page": json.dumps(str(PAGE)), "app": json.dumps(str(FRONTEND / "app.js")), "job": json.dumps(JOB)})
    assert out["plain"] == [["/api/s/u1/export.csv", ""]], "the link itself: the browser saves what the server sends, as it sends it"
    (saved, parts) = out["annotated"]
    assert saved == [["blob:x", "a.example-u1.csv"]]
    assert parts == ["\ufeffcategory,value,review,review_note\r\nemails,a@a.example,kept,call her\r\n"]
    assert out["archive"] == [["archive"], False], "one panel at a time"
