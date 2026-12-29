"""What the page shows of the other scans (frontend/crossscan.js): beside a
value, in its detail, in the filters, in the search; and the search of a value
in every scan, on the page that lists them."""
import html
import json
import re

from services.html_export import build_standalone_html
from tests.node_page import FRONTEND, PAGE, module, needs_node, page, run_node
from tests.test_report_query_language import JOB


def _there(domain, at=0, category="emails", **more):
    return {"url_id": "id-" + domain.split(".")[0], "domain": domain, "completed_at": "2026-12-20T06:02:44Z", "category": category, "at": at,
            "first_seen": "2009-03", "last_seen": "2016-02", "presence": "removed", "presence_at": "2017-01", **more}


# jane@a.example is on two other sites, the key on one of them.
ANSWER = {"url_id": "q1", "domain": "a.example", "available": True,
          "values": [{"category": "emails", "at": 0, "domains": 2, "scans": [_there("b.example", 3), _there("c.example", presence="present")]},
                     {"category": "api_keys", "at": 0, "domains": 1, "scans": [_there("b.example", 7, "assigned_secrets")]}],
          "domains": [{"domain": "b.example", "values": 2}, {"domain": "c.example", "values": 1}]}
NONE = {**ANSWER, "values": [], "domains": []}


def _opened(body, answers, lang="en", job=JOB, hash_="#/s/q1"):
    """The report open on *job*, /elsewhere answering each of *answers* in turn."""
    app = str(FRONTEND / "app.js")
    return run_node(f"""const answers = {json.dumps(answers)}; let asked = 0;
      const elsewhere = () => {{ const a = answers[Math.min(asked, answers.length - 1)]; asked += 1; return a ? {{ ok: true, status: 200, json: async () => a }} : {{ ok: false, status: 500, json: async () => ({{}}) }}; }};
      const page = require({json.dumps(str(PAGE))}).load({json.dumps(app)}, {{ hash: {json.dumps(hash_)}, fetch: async (u) => /\\/elsewhere$/.test(u) ? elsewhere() : {{ ok: false, status: 404, json: async () => ({{}}) }} }});
      const wait = (ms) => new Promise(r => setTimeout(r, ms));
      const main = () => page.el('r2-main').innerHTML, rail = () => page.el('r2-rail').innerHTML, detail = () => page.el('fd-body').innerHTML;
      const ask = (q) => {{ page.win.__q = q; page.run('report2State.filter = __q'); return page.run('_r2List().rows.map(f => f.value).sort()'); }};
      let out = {{}};
      (async () => {{ page.run('LANG = {json.dumps(lang)}'); page.run("publicScanUrlId = 'q1'"); page.win.__job = {json.dumps(job)}; page.run('renderV2InLegacyView(__job)'); await wait(20);
        {body}
        page.done(out); }})();""")


OPEN = "page.run(\"openFindingDrawer(_r2.findings.find(f => f.value === '%s').id)\");"


@needs_node
def test_a_value_says_where_else_it_is_and_its_detail_leads_there():
    out = _opened(OPEN % "jane@a.example" + "out = [main(), detail()];", [ANSWER])
    marks = re.findall(r'class="r2-rev r2-across">(.*?)</span>', out[0])
    assert marks == ["also on b.example", "also on 2 other sites"] or marks == ["also on 2 other sites", "also on b.example"]
    section = out[1][out[1].index("In your other scans"):]
    section = section[:section.index("</section>")]
    assert 'href="#/s/id-b?at=emails.3"' in section and 'href="#/s/id-c?at=emails.0"' in section
    assert "2009-03 – 2016-02" in section and "Removed" in section and "Still there" in section
    assert "report2AddQuery(&quot;scan:=b.example&quot;, true)" in section
    # Which scan of the domain, by its day; a filter named by the word it shows.
    assert section.count('</a><span class="fd-why">scan of 20 Dec 2026</span>') == 2
    assert 'aria-label="Filter: what this report has in common with b.example">filter</button>' in section
    # Before the links that go outside.
    assert out[1].index("In your other scans") < out[1].index("Look elsewhere")


@needs_node
def test_nothing_shows_when_nothing_is_shared_or_nothing_is_known():
    for answers in ([NONE], [None]):
        out = _opened(OPEN % "jane@a.example" + "out = [main() + rail() + detail(), page.run(\"_r2GroupOptions('__list__')\")];", answers)
        assert "other scan" not in out[0] and "r2-across" not in out[0] and 'value="scan"' not in out[1]
    # A value found nowhere else has no section either.
    out = _opened(OPEN % "old@gmail.com" + "out = detail();", [ANSWER])
    assert "In your other scans" not in out


@needs_node
def test_a_value_known_there_under_another_category_says_which():
    out = _opened(OPEN % "AKIAFAKEFAKE0000FAKE" + "out = detail();", [ANSWER], lang="fr")
    assert "Dans vos autres scans" in out and '<span class="fd-why">Mots de passe et secrets</span>' in out
    assert '</a><span class="fd-why">scan du 20 déc. 2026</span>' in out


@needs_node
def test_the_search_the_filters_and_the_groups_follow():
    out = _opened("""for (const q of ['scan:*', 'scan:b.example', 'scan:=c.example', 'scan:c', '-scan:* cat:emails', 'scan:b.example,c.example level:leak', 'scan:/^[bc]\\\\./', 'scan:nope']) out[q] = ask(q);
      out.errors = page.run('_r2Q.errors.map(e => e.why)'); ask(''); page.run('report2Render()'); out.rail = rail();
      page.run("report2SetGroup('scan')"); out.groups = main().match(/<span class="r2-gl">.*?<\\/span>/g); out.quiet = /r2-across/.test(main()); out.help = page.run("t('rp.q.help_h')");""", [ANSWER])
    both = ["AKIAFAKEFAKE0000FAKE", "jane@a.example"]
    assert out["scan:*"] == out["scan:b.example"] == both and out["scan:=c.example"] == out["scan:c"] == ["jane@a.example"]
    assert out["-scan:* cat:emails"] == ["old@gmail.com"] and out["scan:b.example,c.example level:leak"] == ["AKIAFAKEFAKE0000FAKE"]
    assert out["scan:/^[bc]\\./"] == both
    # A name no other scan has holds nothing back and is said.
    assert out["errors"] == ["scan_name"] and len(out["scan:nope"]) == 6
    lines = re.findall(r'data-fk="scan:\w+".*?<span class="r2-rname">(.*?)</span><span class="r2-c">(\d+)</span>', out["rail"])
    assert lines == [("Any of them", "2"), ("b.example", "2"), ("c.example", "1")]
    # It names the other domains of the reader: a print leaves it out by this class.
    assert '<div class="r2-rgroup r2-rscan"' in out["rail"]
    # A value under each site that has it, and the mark not said twice.
    assert [re.sub("<.*?>", "", g) for g in out["groups"]] == ["b.example", "c.example", "In no other scan"] and not out["quiet"]
    assert "scan:*" in out["help"]


@needs_node
def test_a_scan_that_has_just_ended_is_asked_about_again():
    not_yet = {**NONE, "available": False}
    out = _opened("out.before = /r2-across/.test(main()); await wait(2300); out.after = /r2-across/.test(main()); out.asked = asked;", [not_yet, ANSWER])
    assert out == {"before": False, "after": True, "asked": 2}


@needs_node
def test_a_report_opens_on_the_value_its_address_names():
    body = "out = { shown: page.run('_r2List().rows.map(f => f.value)'), q: page.run('report2State.filter'), cat: page.run('report2State.openCat'), detail: /fd-hero-value/.test(detail()), at: page.run('report2State.at') };"
    out = _opened(body, [NONE], hash_="#/s/q1?at=emails.0")
    assert out["shown"] == ["jane@a.example"] and out["q"] == "val:=jane@a.example" and out["detail"] and out["at"] is None
    # A secret is not written in the address: its category is opened.
    out = _opened(body, [NONE], hash_="#/s/q1?at=api_keys.0")
    assert out["shown"] == ["AKIAFAKEFAKE0000FAKE"] and out["q"] == "" and out["cat"] == "api_keys" and out["detail"]
    for odd in ("emails.99", "highlights.0", "constructor.0", "__proto__.1", "emails", "emails.-1", "x');alert(1)//.0"):
        out = _opened(body, [NONE], hash_="#/s/q1?at=" + odd)
        assert len(out["shown"]) == 6 and not out["detail"], odd


@needs_node
def test_a_saved_copy_asks_nothing_names_no_other_domain_and_says_why():
    app = str(FRONTEND / "app.js")
    out = run_node(f"""const page = require({json.dumps(str(PAGE))}).load({json.dumps(app)}, {{ preload: {json.dumps(JOB)} }}); let out = {{}};
      page.win.__job = {json.dumps(JOB)}; page.run('renderV2InLegacyView(__job)'); page.run('Crossscan.load(__job)');
      page.win.__q = 'scan:*'; page.run('report2State.filter = __q'); out.n = page.run('_r2List().rows.length'); out.why = page.run('_r2QueryError(_r2Q.errors[0])');
      page.run("report2State.filter = ''"); page.run('report2Render()'); page.run('openFindingDrawer(1)');
      out.html = page.el('r2-main').innerHTML + page.el('r2-rail').innerHTML + page.el('fd-body').innerHTML; out.asked = page.fetched; page.done(out);""")
    assert out["n"] == 6 and out["why"] == "a saved copy cannot see your other scans"
    assert "other scan" not in out["html"] and not [u for u in out["asked"] or [] if "elsewhere" in u]
    html = build_standalone_html(JOB)
    assert "body.wt-export .q-scan { display: none; }" in html and "const Crossscan" in html


# --- a value in every scan --------------------------------------------------------

FOUND = {"query": "jane", "count": 3, "truncated": False, "searched": 5, "waiting": 0, "cut": 0, "values": [
    {"value": "jane@a.example", "kind": "email", "category": "emails", "scans": [{**_there("b.example", 3), "value": "jane@a.example"}, {**_there("a.example"), "value": "jane@a.example"}]},
    {"value": "<img src=x onerror=alert(1)>jane", "kind": "person", "category": "persons", "scans": [{**_there("evil'\"><b>.example", category="persons"), "value": "x"}]}]}


def _listed(answer, q="jane", lang="en"):
    body = f"page.win.__d = {json.dumps(answer)}; out = page.run('Crossscan.html({json.dumps(q)}, __d, {json.dumps(answer is None)})');"
    return page(body, None, lang)


@needs_node
def test_the_scans_that_have_a_value_are_listed_under_it():
    out = _listed(FOUND)
    rows = re.findall(r'<tr role="row" class="find-row.*?</tr>', out)
    assert len(rows) == 3
    assert '<mark>jane</mark>@a.example' in rows[0] and 'href="#/s/id-b?at=emails.3"' in rows[0] and "Removed" in rows[0]
    # Said once for the eye, again for whoever listens to the page.
    assert '<span class="sr-only">jane@a.example</span>' in rows[1] and "<code>" not in rows[1]
    assert "<img" not in out and "<b>" not in out


@needs_node
def test_what_was_not_searched_is_said():
    out = _listed({**FOUND, "values": [], "count": 0, "searched": 1, "waiting": 2, "cut": 1})
    assert "No value has “jane” in 1 scan." in out and "Paths, titles and libraries are not searched" in out
    assert "2 older scans are still being read" in out and "1 scan has more values" in out
    assert "The first 3 lines" in _listed({**FOUND, "truncated": True})
    assert "0 scan." in _listed({**FOUND, "values": [], "count": 0, "searched": 0}, lang="fr")
    assert 'role="alert"' in _listed(None) and _listed(FOUND, q="ja") == ""


@needs_node
def test_what_is_typed_goes_in_the_body_of_the_request_and_as_it_was_typed():
    app = str(FRONTEND / "app.js")
    out = run_node(f"""const sent = []; const page = require({json.dumps(str(PAGE))}).load({json.dumps(app)}, {{ fetch: async (u, o) => {{ sent.push([String(u), (o || {{}}).body || '']);
        return {{ ok: true, status: 200, json: async () => /search/.test(u) ? {json.dumps(FOUND)} : {{ scans: [], next_before: null }} }}; }} }});
      (async () => {{ sent.length = 0; page.run("_histFilter(' AKIAFake ')"); await new Promise(r => setTimeout(r, 400));
        page.done({{ sent, drawn: /find-row/.test(page.el('ms-found').innerHTML), shown: page.el('ms-found').hidden }}); }})();""")
    assert ["/api/search", '{"q":"AKIAFake"}'] in out["sent"] and out["drawn"] and not out["shown"]
    assert [u for u, _ in out["sent"] if "local-scans" in u] == ["/api/local-scans?limit=50&q=akiafake"]


@needs_node
def test_the_answer_is_read_by_place_not_by_value():
    out = module("crossscan.js", """const a = { value: 'x' }, b = { value: 'x' }, F = [{ metadata: a, value: 'x' }, { metadata: b, value: 'x' }];
      const go = (v) => { const r = M.read({ values: v, domains: [{ domain: 'b.example', values: 1 }] }, { emails: [a, b] }, F); return [[...r.by.keys()].map(f => F.indexOf(f)), r.domains.length]; };
      out = [go([{ category: 'emails', at: 1, scans: [{}] }]), go([{ category: 'emails', at: 9, scans: [{}] }, { category: 'nope', at: 0, scans: [{}] }, { category: 'emails', at: 0, scans: [] }]), go(null)];
      out.push(M.period({ first_seen: '2009-03', last_seen: '2009-03' }), M.period({}), M.state('nonsense'));""")
    assert out == [[[1], 1], [[], 0], [[], 0], "2009-03", "", "gone"]


# --- the period there against the one here ------------------------------------------

@needs_node
def test_where_the_period_there_stands_against_the_one_here():
    out = module("crossscan.js", """const here = { first_seen: '2009-03', last_seen: '2009-09' }, go = (a, b, f = here) => M.relation(f, { first_seen: a, last_seen: b });
      out = [go('2010-02', '2014-06'), go('2001-01', '2004-12'), go('2005-01', '2012-01'), go('2009-05', '2009-06'),
             go('2009-09', '2012-01'), go('2001-01', '2009-03'), go('2009-03', '2009-03', { first_seen: '2009-03-02', last_seen: '2009-03-30' }), go('2009-10', '2010-01'),
             go('2009-09-30', '2010'), go(null, '2009-05'), go('2009-05', ''), go('2005-01', '2012-01', { first_seen: '2009-03' }), go('2012-01', '2005-01')];""")
    # Of two periods that do not meet, the bound here: the one there is beside it.
    assert out == [["after", "2009-09"], ["before", "2009-03"], ["both", "2009-03", "2009-09"], ["both", "2009-05", "2009-06"],
                   # Bounds that touch are one month in common, never a "before".
                   ["month", "2009-09"], ["month", "2009-03"], ["month", "2009-03"], ["after", "2009-09"],
                   # A bound missing, or that is no month: nothing is said.
                   None, None, None, None, None]


@needs_node
def test_the_detail_says_under_each_period_where_it_stands():
    there = [_there("b.example", first_seen="2010-02", last_seen="2014-06"), _there("c.example", first_seen="2001-05", last_seen="2004-03"),
             _there("d.example", first_seen="1999-01", last_seen="2003-12"), _there("e.example", first_seen=None, last_seen=None),
             _there("f.example", first_seen="2006-01", last_seen="2008-05")]
    answer = {**ANSWER, "values": [{"category": "emails", "at": 1, "domains": len(there), "scans": there}], "domains": [{"domain": s["domain"], "values": 1} for s in there]}
    said = {}
    for lang in ("en", "fr"):
        cells = re.findall(r'<td class="t-date">(.*?)</td>', _opened(OPEN % "old@gmail.com" + "out = detail();", [answer], lang=lang))
        said[lang] = [html.unescape(re.sub(r'<span class="fd-why">(.*?)</span>', r" | \1", c)).replace("\xa0", " ") for c in cells]
    # old@gmail.com is seen here from 2004-03 to 2009-01.
    assert said["en"] == ["2010-02 – 2014-06 | here until 2009-01", "2001-05 – 2004-03 | the same month: 2004-03", "1999-01 – 2003-12 | here from 2004-03",
                          "·", "2006-01 – 2008-05 | at the same time: 2006-01 to 2008-05"]
    assert said["fr"] == ["2010-02 – 2014-06 | ici jusqu'en 2009-01", "2001-05 – 2004-03 | le même mois : 2004-03", "1999-01 – 2003-12 | ici à partir de 2004-03",
                          "·", "2006-01 – 2008-05 | en même temps : 2006-01 à 2008-05"]
