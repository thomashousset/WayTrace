"""The export opened with "e" takes the rows the report lists, and says which;
the names a screen reader reads follow the language of the page."""
import re
from pathlib import Path

from tests.node_page import needs_node, page

INDEX = (Path(__file__).resolve().parents[2] / "frontend" / "index.html").read_text(encoding="utf-8")


def _i(value, presence="present"):
    return {"value": value, "first_seen": "2010-01", "last_seen": "2012-06", "occurrences": 2, "presence": presence, "presence_at": "2013-01-01"}


JOB = {"url_id": "u1", "domain": "a.example", "status": "completed", "created_at": "2026-12-22T03:00:00", "meta": {"pages_scraped": 3},
       "results": {"emails": [_i("a@a.example"), _i("b@a.example", "removed")], "subdomains": [_i("x.a.example", "removed")], "highlights": []}}


@needs_node
def test_it_exports_what_the_report_lists_and_says_so():
    """It said "No filters active" over a filtered report, and exported it whole."""
    out = page("""const go = () => { page.run('renderExportCategories(); renderExportFiltersHint()');
        return [page.run('buildExportData().map(f => f.value)'), page.el('exp-filters-hint').textContent, (page.el('exp-cat-list').innerHTML.match(/"checkbox" checked/g) || []).length]; };
      out.all = go(); page.run("report2SetPresence('removed')"); out.removed = go();
      page.run("report2Filter('b@')"); out.search = go(); page.run('report2ClearAll()');
      page.run("toggleExportCat('emails', false)"); out.unticked = go();
      page.run('renderV2InLegacyView(__job)'); out.fresh = go();""", JOB)
    assert out["all"] == [["a@a.example", "b@a.example", "x.a.example"], "No filters active (will export all selected categories)", 2]
    assert sorted(out["removed"][0]) == ["b@a.example", "x.a.example"] and out["removed"][1] == "Only what the report lists with its filters: 2 of 3 findings."
    assert out["search"][0] == ["b@a.example"] and "1 of 3" in out["search"][1]
    assert out["unticked"][0] == ["x.a.example"] and out["unticked"][2] == 1
    assert out["fresh"] == out["all"], "another report starts with every category"


def test_every_name_of_the_page_can_be_translated():
    left = []
    for tag in re.findall(r"<[a-z]+\b[^>]*>", INDEX):
        if re.search(r'\saria-label="[^"]+"', tag) and "data-i18n-aria" not in tag:
            left.append(re.search(r'aria-label="([^"]+)"', tag).group(1))
    # Written by the page itself (applyThemeLabel), and the same word in both.
    assert left == ["Switch to light", "Palettes"]
