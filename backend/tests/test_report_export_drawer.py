"""The export drawer takes the findings one chooses, and says how many there are
of each; the names a screen reader reads follow the language of the page."""
import json
import re
from pathlib import Path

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
def test_a_report_takes_the_kept_findings_and_a_list_what_is_listed():
    out = page(PICKS + """const keep = (v, s, n) => { page.win.__m = [[{ category: 'emails', value: v }], { state: s, note: n }]; page.run('_r2.case.setAll(...__m)'); };
      page.el('exp-aside').checked = true; const go = (f, p) => { page.win.__f = f; page.win.__p = p; if (p) page.run('selectExportPick(__p)'); page.run('selectExportFormat(__f)');
        return [page.run('buildExportData().map(f => f.value)'), picks(page).map(x => x[0] + (x[2] ? '*' : '')).join(), page.el('exp-notes-row').hidden, page.el('exp-aside-row').hidden, page.el('exp-org-row').hidden, page.el('exp-tlp').value]; };
      out.before = go('report'); keep('a@a.example', 'kept', 'call her'); keep('b@a.example', 'aside', '');
      out.report = go('report'); out.json = go('json'); out.stix = go('stix'); out.misp = go('misp'); out.all = go('report', 'all'); out.still = go('csv');
      page.run("report2State.selected = new Set([2]); openExportDrawer('stix', 'ticked')"); out.ticked = go('stix');""", JOB)
    assert out["before"] == [["a@a.example", "b@a.example", "x.a.example"], "all*", True, True, False, ""]
    # The kept ones, with the note to add; a list stays what it was.
    assert out["report"] == [["a@a.example"], "kept*,all", False, True, False, ""]
    assert out["json"][:2] == [["a@a.example", "b@a.example", "x.a.example"], "kept,all*"] and out["json"][2:5] == [True, True, True]
    # An exchange is marked unless one says otherwise; MISP has no author to give.
    assert out["stix"][5] == out["misp"][5] == "amber" and out["stix"][4] is False and out["misp"][4] is True
    # What was set aside stays out of a report of everything, and the box says so.
    assert out["all"] == [["a@a.example", "x.a.example"], "kept,all*", False, False, False, ""]
    assert out["still"][0] == ["a@a.example", "b@a.example", "x.a.example"]
    assert out["ticked"][:2] == [["x.a.example"], "kept,ticked*,all"]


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
    for name in ("report", "stix", "misp"):
        assert f"openExportDrawer(&quot;{name}&quot;)" in out["menu"]
    assert "report2ExportTicked()" in out["bar"]
    head = "const page = require(%r).load(%r, { preload: %s });\npage.run('renderPublicScan(window.__WAYTRACE_PRELOAD__)');\n"
    saved = run_node(head % (str(PAGE), str(FRONTEND / "app.js"), json.dumps(JOB))
                     + "page.done(page.win.document.querySelector('#view-results .results-actions').innerHTML);")
    assert "openExportDrawer()" in saved and "/api/" not in saved


def test_every_name_of_the_page_can_be_translated():
    left = []
    for tag in re.findall(r"<[a-z]+\b[^>]*>", INDEX):
        if re.search(r'\saria-label="[^"]+"', tag) and "data-i18n-aria" not in tag:
            left.append(re.search(r'aria-label="([^"]+)"', tag).group(1))
    # Written by the page itself (applyThemeLabel).
    assert left == ["Switch to light"]
