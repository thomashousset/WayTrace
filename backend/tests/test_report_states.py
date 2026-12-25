"""What the report says became of a value: the server's word, its date and its
proof, and what an older report is still given to say."""
import copy

from tests.node_page import needs_node, page
from tests.test_report_query_language import JOB, _i
from tests.test_report_workbench import PAGES

DATED = {**copy.deepcopy(JOB), "pages": PAGES, "results": {"emails": [
    _i("here@a.example", "2004-03", "2025-06", pages="1-2,6", presence="present", presence_at="2025-06-01", proof=6),
    _i("out@a.example", "2004-03", "2006-01", pages="1-2", presence="removed", presence_at="2015-01-01", proof=4),
    _i("lost@a.example", "2012-09", "2012-09", pages="3", presence="page_gone", presence_at="2013-02-01",
       proof="https://web.archive.org/web/20130201000000/http://www.a.example/debug.php"),
    _i("later@a.example", "2006-01", "2006-01", pages="2", presence="unread", presence_at="2006-01-01", proof=2, unread=1),
    _i("maybe@a.example", "2004-03", "2004-03", pages="1", presence="unread", presence_at="2015-01-01", proof=4, unread=3),
    _i("silent@a.example", "2004-03", "2025-06"),
    _i("old@a.example", "2004-03", "2004-03", pages="1", presence="quiet", presence_at="2004-03-07", proof=1),
    _i("footer@a.example", "2004-03", "2006-01", pages="1-2", presence="removed", presence_at="2015-01-01", proof=4, quiet_pages=2),
]}}
SAY = """const at = (v) => `_r2.findings.find(f => f.value === '${v}@a.example')`;
for (const v of ['here', 'out', 'lost', 'later', 'maybe', 'silent', 'old', 'footer'])
  out[v] = [page.run(`_r2State(${at(v)})`), page.run(`_r2StateSay(${at(v)})`), page.run(`_r2Proof(${at(v)})`)];"""


@needs_node
def test_each_state_says_its_dates_and_leads_to_its_proof():
    out = page(SAY, DATED)
    assert out["here"][:2] == ["live", "Still there on 2025-06-01, the last known capture of its page."]
    assert out["out"] == ["removed", "Last seen in 2006-01, missing on 2015-01-01.",
                          "https://web.archive.org/web/20150101000000/http://www.a.example/"]
    assert out["lost"][0] == "page_gone" and out["lost"][2].endswith("/20130201000000/http://www.a.example/debug.php")
    assert out["later"][1] == "On its page on 2006-01-01, when it was last read. 1 later capture not read."
    # Read again without it: missing then, whatever came after.
    assert out["maybe"][1] == "Last seen in 2004-03, missing on 2015-01-01, when its page was last read. 3 later captures not read."


@needs_node
def test_a_page_nobody_captured_since_is_not_still_there():
    out = page(SAY, DATED)
    assert out["old"][:2] == ["quiet", "There on 2004-03-07, the last known capture of its page. Not captured since."]
    assert out["footer"][1] == "Last seen in 2006-01, missing on 2015-01-01. 2 older pages still showed it when last captured."


@needs_node
def test_a_dated_report_never_guesses_from_the_last_month():
    # Seen in the last month of the scan, and the server says nothing of it.
    assert page(SAY, DATED)["silent"][0] == "gone"


@needs_node
def test_a_removal_is_placed_at_its_proof_not_at_the_last_sight():
    out = page("out = page.run('(() => { const y = _r2YearCounts(_r2.findings); return y.down.map((n, i) => [y.lo + i, n]).filter(x => x[1]); })()');", DATED)
    assert out == [[2015, 2]]


@needs_node
def test_only_the_states_of_the_report_are_offered():
    out = page("out = page.el('r2-rail').innerHTML;", DATED)
    for key in ("live", "removed", "page_gone", "unread", "gone"):
        assert f'data-fk="pres:{key}"' in out, key
    old = page("out = page.el('r2-rail').innerHTML;", JOB)
    assert 'data-fk="pres:page_gone"' not in old and 'data-fk="pres:unread"' not in old
    assert 'data-fk="pres:removed"' in old


@needs_node
def test_a_proof_that_is_not_an_address_makes_no_link():
    job = copy.deepcopy(DATED)
    job["results"]["emails"][2]["proof"] = "javascript:alert(1)"
    job["results"]["emails"][1]["proof"] = 9999
    out = page("""page.run("openFindingDrawer(_r2.findings.find(f => f.value === 'lost@a.example').id)"); out.a = page.el('fd-body').innerHTML;
      page.run("openFindingDrawer(_r2.findings.find(f => f.value === 'out@a.example').id)"); out.b = page.el('fd-body').innerHTML;""", job)
    assert "javascript:" not in out["a"] and "See the capture" not in out["b"]
