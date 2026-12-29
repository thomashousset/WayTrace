"""What a heading, a line of the timeline or a mark under the strata says it
lists is what a click on it lists: the category, the level or the
highlight open is kept."""
import copy
import html
import re

from tests.node_page import needs_node, page
from tests.test_report_query_language import JOB, SEEN, _i

# Every address the report writes in the history, pushed or rewritten.
PUSHED = """page.run("publicScanUrlId = 'q1'"); page.win.location.hash = '#/s/q1'; const pushed = [];
  page.win.history.pushState = (a, b, u) => { pushed.push(u); page.win.location.hash = u; };
  // Without an address, the entry keeps its own (_r2KeepY writes the place of the list so).
  page.win.history.replaceState = (a, b, u) => { if (u !== undefined) page.win.location.hash = u; };"""


def _job():
    job = copy.deepcopy(JOB)
    # A key of no level beside the secret one: its category is a leak by its rows.
    job["results"]["api_keys"].append(_i("AIzaFAKEFAKEFAKEFAKEFAKEFAKEFAKEFAKE00", "2010-01", "2013-05", SEEN, 2, type="Google"))
    return job


# Opens a list, groups it by the year last seen, then runs the button of each
# heading as drawn: [the count the heading says, the rows listed after].
GROUPS = """const run = (open) => { page.run("report2State.filter = ''; report2State.filterCat = null; report2State.filterTier = null; report2State.pick = null; report2State.tier = null; report2State.openCat = '__all__'");
    page.run(open); page.run("report2SetGroup('gone')");
    const said = page.run('[...new Set(_r2.groupAt)].map(g => g.n)'), html = page.el('r2-main').innerHTML;
    return { said, html };
  };"""


def _clicks(open_js, job):
    out = page(GROUPS + f"""const a = run({open_js!r}); out.said = a.said; out.html = a.html;""", job)
    calls = [html.unescape(c) for c in re.findall(r'onclick="(report2[A-Za-z]+\(&quot;gone:\d{4}&quot;\))"', out["html"])]
    assert calls, out["html"][:400]
    got = []
    for call in calls:
        res = page(GROUPS + f"""run({open_js!r}); page.win.__c = {call!r}; page.run('eval(__c)');
          out.n = page.run('_r2List().rows.length'); out.f = page.run('report2State.filter');""", job)
        got.append(res["n"])
    return out["said"], got


@needs_node
def test_only_these_lists_the_rows_of_the_heading_in_the_category_or_level_open():
    said, got = _clicks("report2OpenCat('api_keys')", _job())
    assert said == got == [1, 1]
    said, got = _clicks("report2OpenTier('LEAK')", _job())
    assert said == got == [1]


@needs_node
def test_no_heading_offers_only_these_under_a_highlight_open():
    out = page("""page.run("report2Pick(0)"); page.run("report2SetGroup('gone')"); out.html = page.el('r2-main').innerHTML;""", _job())
    assert 'class="r2-grow"' in out["html"] and "only these" not in out["html"]


@needs_node
def test_a_line_of_the_timeline_keeps_the_level_it_counted():
    out = page("""page.run("report2OpenTier('LEAK')"); out.lane = page.run("_r2List().rows.filter(f => f.category === 'api_keys').length");
      page.run("report2State.view = 'activity'; report2TlOpen('api_keys')"); out.n = page.run('_r2List().rows.length');
      out.cat = page.run('_r2InForce().cat');""", _job())
    assert out["lane"] == out["n"] == 1 and out["cat"] == "api_keys"
    # A report without highlights: its levels come from the registry, all of a category's rows at it.
    job = _job()
    job["results"]["highlights"] = []
    out = page("""page.run("report2OpenTier('LEAK')"); out.lane = page.run("_r2List().rows.filter(f => f.category === 'api_keys').length");
      page.run("report2TlOpen('api_keys')"); out.n = page.run('_r2List().rows.length'); out.f = page.run('report2State.filter');""", job)
    assert out["lane"] == out["n"] == 2 and out["f"] == ""


@needs_node
def test_a_line_of_the_timeline_is_one_step_of_the_history():
    job = _job()
    out = page(PUSHED + """page.run("report2Pick(0)"); page.run("report2State.view = 'activity'"); pushed.length = 0;
      page.run("report2TlOpen('api_keys')"); out.pick = [pushed.slice(), page.win.location.hash];
      page.run("report2State.pick = null; report2OpenTier('LEAK')"); page.run("report2State.view = 'activity'"); pushed.length = 0;
      page.run("report2TlOpen('api_keys')"); out.tier = [pushed.slice(), page.win.location.hash];""", job)
    assert out["pick"] == [["#/s/q1?cat=api_keys"], "#/s/q1?cat=api_keys&hl=0"]
    assert out["tier"] == [["#/s/q1?cat=api_keys"], "#/s/q1?cat=api_keys&q=level%3Aleak&in=api_keys"]


@needs_node
def test_a_mark_of_leaks_lists_those_first_seen_that_month():
    job = _job()
    job["results"]["highlights"].append({"severity": "LEAK", "category": "api_keys", "title": "1 Google key",
                                         "values": ["AIzaFAKEFAKEFAKEFAKEFAKEFAKEFAKEFAKE00"]})
    out = page("""page.run("report2OpenCat('api_keys')"); page.run('_r2LeakMark(2012 * 12 + 8)');
      out.rows = page.run('_r2List().rows.map(f => f.value)'); out.cat = page.run('_r2InForce().cat');""", job)
    assert out["rows"] == ["AKIAFAKEFAKE0000FAKE"] and out["cat"] == "api_keys"


@needs_node
def test_no_mark_of_leaks_under_a_highlight_open():
    # A second key of the same month, of a highlight of its own: a mark lists by a search, which a highlight does not narrow.
    job = _job()
    job["results"]["api_keys"].append(_i("AKIAFAKEFAKE1111FAKE", "2012-09", "2012-09", SEEN, 2, type="AWS", tier="secret"))
    job["results"]["highlights"].append({"severity": "LEAK", "category": "api_keys", "title": "1 other key", "values": ["AKIAFAKEFAKE1111FAKE"]})
    out = page("""out.all = page.el('r2-strata').innerHTML; page.run("report2Pick(0)"); out.pick = page.el('r2-strata').innerHTML;""", job)
    assert "2 leaks first seen in September 2012" in out["all"]
    assert "st-mark" not in out["pick"] and "st-lane" not in out["pick"]


@needs_node
def test_the_drawing_says_what_a_layer_is_and_names_its_marks():
    """The report lacked the sentence of the home page, and the red marks had
    no name without a pointer over them."""
    out = page("""const at = () => ({ head: (page.el('r2-strata').innerHTML.match(/class="st-head">.*?<p>([^<]*)</) || [])[1], word: (page.el('r2-strata').innerHTML.match(/class="st-lane-h"[^>]*>([^<]*)</) || [])[1],
        form: page.run('Display.form(t)').match(/<legend>([^<]*)<\\/legend>/g), years: page.run("[t('dsp.col.trace'), t('rp.col.trace')]") });
      out.en = at(); page.run("LANG = 'fr'; report2RenderStrata()"); out.fr = at(); out.home = page.run("t('home.ex.p')");""", _job())
    assert out["en"]["head"] == "One layer per year: what the site published that year, and how much of it was left afterwards."
    assert html.unescape(out["fr"]["head"]) == out["home"]
    assert (out["en"]["word"], out["fr"]["word"]) == ("Leaks", "Fuites")
    assert "<legend>Chart</legend>" in out["en"]["form"] and "<legend>Graphique</legend>" in out["fr"]["form"]
    # The column has one name, in Display as for a screen reader on its head.
    assert (out["en"]["years"], out["fr"]["years"]) == (["Years"] * 2, ["Années"] * 2)
