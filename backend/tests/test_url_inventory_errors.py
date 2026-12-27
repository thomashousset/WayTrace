"""The inventory of addresses on screen, its exports and its errors: what is
exported is what is listed, and a refusal of the server loses nothing that
was loaded."""
import copy
import json

from tests.node_page import FRONTEND, PAGE, needs_node, run_node
from tests.test_report_query_language import JOB


def _job():
    job = copy.deepcopy(JOB)
    job["meta"]["urls"] = {"available": True, "index_first": "2004-03-07", "index_last": "2025-06-01"}
    return job


def _opened(body, answers):
    """The report open on the inventory; /urls answers each of *answers* in turn
    (a status, or a number of addresses with a next page)."""
    return run_node(f"""const answers = {json.dumps(answers)}; let asked = 0;
      const urls = (n, next) => Array.from({{ length: n }}, (_, k) => ({{ address: 'http://a.example/p' + (asked * 1000 + k), state: 'live', captures: 1 }}));
      const answer = () => {{ const a = answers[Math.min(asked, answers.length - 1)]; asked += 1;
        return typeof a === 'number' ? {{ ok: false, status: a, json: async () => ({{}}) }}
          : {{ ok: true, status: 200, json: async () => ({{ items: urls(a.n), next_cursor: a.next || null, total: 500 }}) }}; }};
      const page = require({json.dumps(str(PAGE))}).load({json.dumps(str(FRONTEND / "app.js"))}, {{ hash: '#/s/q1', fetch: async (u) => /\\/urls\\?/.test(u) ? answer() : {{ ok: false, status: 404, json: async () => ({{}}) }} }});
      const wait = (ms) => new Promise(r => setTimeout(r, ms));
      let out = {{}};
      (async () => {{ page.run("publicScanUrlId = 'q1'"); page.win.__job = {json.dumps(_job())}; page.run('renderV2InLegacyView(__job)');
        page.el('view-results').classList.add('active'); await wait(10);
        {body}
        out.asked = asked; page.done(out); }})();""")


@needs_node
def test_a_refused_next_page_keeps_the_addresses_loaded():
    out = _opened("""page.run("report2SetView('urls')"); await wait(20);
      await page.run('urlsMore(null)'); await wait(20);
      out.n = page.run('_urls.items.length'); out.error = page.run('_urls.error'); out.list = page.el('u-list').innerHTML;""",
                  [{"n": 100, "next": "c2"}, 429])
    assert out["n"] == 100 and out["error"] == "" and "could not be read" not in out["list"]


@needs_node
def test_a_refused_list_is_asked_again():
    out = _opened("""page.run("report2SetView('urls')"); await wait(20); out.first = page.run('_urls.error');
      page.run("report2SetView('cats')"); page.run("report2SetView('urls')"); await wait(20);
      out.n = page.run('_urls.items.length'); out.error = page.run('_urls.error');""", [503, {"n": 3}])
    assert out["first"] and out["asked"] == 2 and out["n"] == 3 and out["error"] == ""


@needs_node
def test_the_exports_follow_the_filters_back_and_an_order_is_no_filter():
    out = _opened("""page.run("report2SetView('urls')"); await wait(20); page.run("urlsToggle('state', 'removed')");
      out.on = [page.el('v2-exp-urlscsv').href, page.el('v2-exp-urls-filtered').hidden];
      page.win.location.hash = '#/s/q1?v=urls'; page.run('_r2RestoreFromUrl()');
      out.back = [page.el('v2-exp-urlscsv').href, page.el('v2-exp-urls-filtered').hidden];
      page.run("report2State.urls.sort = 'address'; _urlsExportLinks()");
      out.sorted = [page.el('v2-exp-urlscsv').href, page.el('v2-exp-urls-filtered').hidden];""", [{"n": 3}])
    assert out["on"] == ["/api/s/q1/urls.csv?state=removed", False]
    assert out["back"] == ["/api/s/q1/urls.csv", True]
    assert out["sorted"] == ["/api/s/q1/urls.csv?sort=address", True]
