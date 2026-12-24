"""The language of the report's search field (frontend/query.js), and what the
page does with it."""
import json

from tests.node_page import module, needs_node, page

SEEN = "https://web.archive.org/web/20120922234842/http://www.a.example/debug.php"
HOME = "https://web.archive.org/web/20040307041509/http://www.a.example/"
STAGING = "https://web.archive.org/web/20210623222224/https://staging.a.example/"


def _i(value, first, last, url=HOME, page_id=1, **more):
    return {"value": value, "first_seen": first, "last_seen": last, "occurrences": more.pop("n", 1),
            "source_url": url, "source_page_id": page_id, **more}


JOB = {"url_id": "q1", "domain": "a.example", "status": "completed",
       "created_at": "2026-12-22T03:00:00", "completed_at": "2026-12-22T03:02:00",
       "meta": {"snapshots_analyzed": 3, "pages_scraped": 3, "total_snapshots_found": 9},
       "results": {
           "emails": [_i("jane@a.example", "2004-03", "2025-06", n=40), _i("old@gmail.com", "2004-03", "2009-01", presence="removed")],
           "api_keys": [_i("AKIAFAKEFAKE0000FAKE", "2012-09", "2012-09", SEEN, 2, type="AWS", tier="secret")],
           "server_paths": [_i("/home/web/a.example", "2012-09", "2012-09", SEEN, 2)],
           "subdomains": [_i("staging.a.example", "2021-06", "2021-07", STAGING, 3)],
           "technologies": [{"technology": "WordPress", "version": "4.7.2", "first_seen": "2010-01", "last_seen": "2016-12",
                             "occurrences": 12, "source_url": HOME, "source_page_id": 1}],
           "highlights": [{"severity": "LEAK", "category": "api_keys", "title": "1 secret API key(s) exposed", "values": ["AKIAFAKEFAKE0000FAKE"]}]}}


def _found(*queries, lang="en"):
    body = f"""for (const q of {json.dumps(queries)}) {{ page.win.__q = q; page.run('report2State.filter = __q');
      out[q] = page.run("_r2List().rows.map(f => f.value).sort()"); }}"""
    return page(body, JOB, lang)


@needs_node
def test_a_word_is_looked_for_in_the_value_and_in_what_was_noted_beside_it():
    out = _found("jane", "aws", "4.7.2", "STAGING", '"nothing like it"')
    assert out["jane"] == ["jane@a.example"]
    assert out["aws"] == ["AKIAFAKEFAKE0000FAKE"]
    assert out["4.7.2"] == ["WordPress"]
    assert out["STAGING"] == ["staging.a.example"]
    assert out['"nothing like it"'] == []


@needs_node
def test_fields_narrow_and_a_minus_leaves_out():
    out = _found("cat:emails -gmail", "cat:email,technologies", "-cat:emails example", "level:leak",
                 "state:removed", "host:staging", "page:/debug.php", "with:AKIAFAKE", "has:version", "captures:>10")
    assert out["cat:emails -gmail"] == ["jane@a.example"]
    assert out["cat:email,technologies"] == ["WordPress", "jane@a.example", "old@gmail.com"]
    assert out["-cat:emails example"] == ["/home/web/a.example", "staging.a.example"]
    assert out["level:leak"] == ["AKIAFAKEFAKE0000FAKE"]
    assert out["state:removed"] == ["old@gmail.com"]
    assert out["host:staging"] == ["staging.a.example"]
    # What shares a capture with a value: the pivot of the report.
    assert out["page:/debug.php"] == out["with:AKIAFAKE"] == ["/home/web/a.example", "AKIAFAKEFAKE0000FAKE"]
    assert out["has:version"] == ["WordPress"]
    assert out["captures:>10"] == ["WordPress", "jane@a.example"]


@needs_node
def test_dates_are_read_as_years_or_months():
    out = _found("before:2005", "after:2016", "in:2012", "new:2012-09", "new:2010")
    assert out["before:2005"] == ["jane@a.example", "old@gmail.com"]
    assert out["after:2016"] == ["jane@a.example", "staging.a.example"]
    assert out["in:2012"] == ["/home/web/a.example", "AKIAFAKEFAKE0000FAKE", "WordPress", "jane@a.example"]
    assert out["new:2012-09"] == ["/home/web/a.example", "AKIAFAKEFAKE0000FAKE"]
    assert out["new:2010"] == ["WordPress"]


@needs_node
def test_both_languages_work_in_either_interface():
    pairs = [("state:removed", "etat:retirée"), ("level:leak", "niveau:fuite"), ("host:staging", "hote:staging"),
             ("before:2005", "avant:2005"), ("with:AKIAFAKE", "avec:AKIAFAKE"), ("cat:subdomains", "categorie:sous-domaines")]
    for lang in ("en", "fr"):
        out = _found(*[q for pair in pairs for q in pair], lang=lang)
        for en, fr in pairs:
            assert out[en] == out[fr] != [], (lang, en, fr)


@needs_node
def test_a_regular_expression_and_the_ones_refused():
    out = module("query.js", r"""
      const p = (q) => { const r = M.parse(q); return [r.terms.length, r.errors.length]; };
      out = { ok: p('/adm(in|inistration)$/'), path: M.parse('/wp-admin/x').terms[0].kind, dir: M.parse('/wp-admin/').terms[0].kind,
              nested: p('/^(a+)+$/'), alternation: p('/(a|aa)+$/'), backref: p('/(a)\\1/'), broken: p('/(unclosed/'), long: p('/' + 'a?'.repeat(150) + '/') };""")
    assert out["ok"] == [1, 0]
    # A path is a word, not an expression.
    assert out["path"] == out["dir"] == "word"
    # A query also arrives by address: what could freeze the reader's tab is
    # refused and named, never run.
    for name in ("nested", "alternation", "backref", "broken", "long"):
        assert out[name] == [0, 1], name


@needs_node
def test_what_is_not_understood_is_said_and_holds_nothing_back():
    out = page("""page.run("report2State.filter = 'jane before:march'"); page.run('report2Render()');
      out.rows = page.run("_r2List().rows.length"); out.html = page.el('r2-main').innerHTML;""", JOB)
    assert out["rows"] == 1
    assert "before:march" in out["html"] and 'role="alert"' in out["html"]


@needs_node
def test_a_term_is_added_and_taken_out_again():
    out = module("query.js", """out = [M.term('page', 'a.example/x y'), M.term('', '-dash'), M.toggle('jane', 'cat:emails'),
      M.toggle('jane cat:emails', 'cat:emails'), M.toggle('with:"a b" x', 'with:"a b"')];""")
    assert out == ['page:"a.example/x y"', '"-dash"', "jane cat:emails", "jane", "x"]


@needs_node
def test_the_words_searched_are_marked_and_escaped():
    job = json.loads(json.dumps(JOB))
    job["results"]["emails"][1] = _i('<img src=x onerror=alert(1)> jane', "2010-01", "2010-01")
    out = page("""page.run("report2State.filter = 'jane'"); page.run('report2Render()'); out = page.el('r2-main').innerHTML;""", job)
    assert "<mark>jane</mark>@a.example" in out
    assert "<img" not in out and "&lt;img src=x onerror=alert(1)&gt; <mark>jane</mark>" in out
