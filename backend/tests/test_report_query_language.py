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
    assert out["4.7.2"] == ["WordPress 4.7.2"]
    assert out["STAGING"] == ["staging.a.example"]
    assert out['"nothing like it"'] == []


@needs_node
def test_fields_narrow_and_a_minus_leaves_out():
    out = _found("cat:emails -gmail", "cat:email,technologies", "-cat:emails example", "level:leak",
                 "state:removed", "host:staging", "page:/debug.php", "with:AKIAFAKE", "has:version", "captures:>10")
    assert out["cat:emails -gmail"] == ["jane@a.example"]
    assert out["cat:email,technologies"] == ["WordPress 4.7.2", "jane@a.example", "old@gmail.com"]
    assert out["-cat:emails example"] == ["/home/web/a.example", "staging.a.example"]
    assert out["level:leak"] == ["AKIAFAKEFAKE0000FAKE"]
    assert out["state:removed"] == ["old@gmail.com"]
    assert out["host:staging"] == ["staging.a.example"]
    # What shares a capture with a value: the pivot of the report.
    assert out["page:/debug.php"] == out["with:AKIAFAKE"] == ["/home/web/a.example", "AKIAFAKEFAKE0000FAKE"]
    assert out["has:version"] == ["WordPress 4.7.2"]
    assert out["captures:>10"] == ["WordPress 4.7.2", "jane@a.example"]


@needs_node
def test_dates_are_read_as_years_or_months():
    out = _found("before:2005", "after:2016", "in:2012", "new:2012-09", "new:2010")
    assert out["before:2005"] == ["jane@a.example", "old@gmail.com"]
    assert out["after:2016"] == ["jane@a.example", "staging.a.example"]
    assert out["in:2012"] == ["/home/web/a.example", "AKIAFAKEFAKE0000FAKE", "WordPress 4.7.2", "jane@a.example"]
    assert out["new:2012-09"] == ["/home/web/a.example", "AKIAFAKEFAKE0000FAKE"]
    assert out["new:2010"] == ["WordPress 4.7.2"]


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
      out = { ok: p('/adm(in|inistration)$/'), ip: p('/(\\d{1,3}\\.){3}\\d+/'), path: M.parse('/wp-admin/x').terms[0].kind, dir: M.parse('/wp-admin/').terms[0].kind,
              why: ['(a)\\1', '(?=a)b', '(unclosed', 'a**', 'a?'.repeat(150), '(a{99}){99}'].map(s => M.expression(s).why) };""")
    assert out["ok"] == out["ip"] == [1, 0]
    # A path is a word, not an expression.
    assert out["path"] == out["dir"] == "word"
    # What the engine does not know is refused and named.
    assert out["why"] == ["back", "look", "bad", "bad", "long", "big"]


@needs_node
def test_an_expression_matches_what_the_browser_would():
    out = module("query.js", r"""
      const patterns = ['(\\d{1,3}\\.){3}\\d+', '^/docs/.*-\\d{4}\\.xlsx?$', '\\.(xlsx?|csv|sql|zip|bak)(\\.gz)?$', '[a-z]+(-[a-z]+)+', '\\bacme\\b',
        '[^a-z]{2,3}', 'a{0,2}b', '^$', '[\\w.-]+@[\\w-]+\\.[a-z]{2,}', '(?:ab){2}|x+?y', '\\W\\D', '[A-C-]', 'É', '(a*)*b', '.\\s.'];
      const texts = ['', '10.12.4.17', '/docs/audit-interne-2013.xlsx', '/backup/clients_2010.sql.gz', 'acme-industries', 'the ACME site', 'acmesque', 'x y\\nz',
        'jane@a.example', 'ABAB', 'xxy', 'aab', '--', 'été', '{a}', '12-34', 'b'];
      out = [];
      for (const s of patterns) { const mine = M.expression(s), theirs = new RegExp(s, 'i'); for (const x of texts) if (mine.test(x) !== theirs.test(x)) out.push([s, x]); }""")
    assert out == []


@needs_node
def test_no_expression_can_hold_the_tab():
    """A query arrives by address. Each of these holds the engine of the
    browser for seconds to centuries on one value of five hundred letters."""
    out = module("query.js", r"""
      const texts = ['a'.repeat(5000), 'a1.-'.repeat(1250), '-a'.repeat(2500) + '!'];
      out = ['(a+)+$', '((a+)b?)+$', '.*.*.*.*!', '(a|aa)+$', '\\w+a\\w+a\\w+a\\w+!', 'a?'.repeat(58) + '!', '(a|a)'.repeat(23) + '!', '((a?){5}){5}!', '(a*)*b', 'a{0,99}a{0,99}!']
        .map(s => { const re = M.expression(s); let worst = 0; for (const x of texts) { const t = performance.now(); re.test(x); worst = Math.max(worst, performance.now() - t); } return [s, worst]; });""")
    assert all(ms < 250 for _, ms in out), out


@needs_node
def test_repeating_nothing_is_refused_before_it_is_counted():
    """A group without a character adds no place, so the bound on the places
    never stopped this one, and a link that carried it froze the tab."""
    out = module("query.js", r"""
      const t = performance.now();
      out = { why: ['((((){9999}){9999}){9999})', '((|){99}){99}', '(?:(){999}){999}x'].map(s => M.expression(s).why), ms: performance.now() - t,
              ok: ['(){3}a', '\\d{300}', '(ab|cd){20}'].map(s => M.expression(s).why || 'fine') };""")
    assert out["why"] == ["big"] * 3 and out["ms"] < 500, out
    assert out["ok"] == ["fine"] * 3


@needs_node
def test_a_search_that_takes_too_long_stops_and_says_so():
    out = page("""page.run("_r2Read.first = (f) => { const t = Date.now(); while (Date.now() - t < 100); return null; }");
      page.run("report2State.filter = 'before:2012'"); page.run('report2Render()');
      out.read = page.run('_r2Q.read'); out.html = page.el('r2-main').innerHTML;""", JOB)
    assert 0 < out["read"] < 6
    assert f"it stopped after {out['read']} of the 6 findings" in out["html"]


@needs_node
def test_what_is_not_understood_is_said_and_holds_nothing_back():
    out = page("""page.run("report2State.filter = 'jane before:march'"); page.run('report2Render()');
      out.rows = page.run("_r2List().rows.length"); out.html = page.el('r2-main').innerHTML;""", JOB)
    assert out["rows"] == 1
    assert "before:march" in out["html"] and 'role="alert"' in out["html"]


def _rich():
    job = json.loads(json.dumps(JOB))
    job["results"]["hidden_fields"] = [_i("sales@a.example", "2006-01", "2009-06", CONTACT, 4, name="to", form_action="/cgi-bin/formmail.pl"),
                                       _i("c-000042", "2017-02", "2025-06", page_id=5, name="cart_id", form_action="/api/checkout")]
    job["results"]["jwt_tokens"] = [{"token": "eyJhbGciOi...", "claims": {"sub": "svc-reporting", "role": "admin"}, "first_seen": "2012-09",
                                     "last_seen": "2012-09", "occurrences": 1, "source_url": SEEN, "source_page_id": 2}]
    job["results"]["meta_info"] = [_i("WordPress 4.7", "2010-01", "2016-12", property="generator", content="WordPress 4.7"),
                                   _i("The WordPress people", "2010-01", "2016-12", property="description", content="The WordPress people")]
    job["results"]["outgoing_links"] = [_i("https://partner.example/a,b", "2010-01", "2012-01", url=HOME, category="social")]
    job["results"]["support_chat"] = [{"vendor": "intercom", "tenant_id": "acme1", "first_seen": "2019-01", "last_seen": "2020-01", "occurrences": 1}]
    return job


CONTACT = "https://web.archive.org/web/20060101000000/http://www.a.example/contact"


def _ask(*queries, lang="en"):
    body = f"""for (const q of {json.dumps(queries)}) {{ page.win.__q = q; page.run('report2State.filter = __q');
      out[q] = [page.run("_r2List().rows.map(f => f.value).sort()"), page.run("_r2Q.errors.map(e => e.why)")]; }}"""
    return page(body, _rich(), lang)


@needs_node
def test_any_field_the_extractor_noted_is_a_field_of_the_search():
    out = _ask("form_action:formmail", "property:generator wordpress", "property:=generator", "role:admin", "claims.sub:svc", "claims:admin", "svc-reporting",
               "tier:secret", "form_action:*", "-form_action:* cat:hidden_fields", r"form_action:/\.pl$/", "m.category:social", "form_action:formmail,checkout")
    assert out["form_action:formmail"][0] == ["to:sales@a.example"]
    assert out["property:generator wordpress"][0] == out["property:=generator"][0] == ["WordPress 4.7"]
    # The claims of a token are an object: they are searched, and by their name.
    assert out["role:admin"][0] == out["claims.sub:svc"][0] == out["claims:admin"][0] == out["svc-reporting"][0] == ["eyJhbGciOi..."]
    # A field the language already has keeps its other meaning when it is one.
    assert out["tier:secret"][0] == ["AKIAFAKEFAKE0000FAKE"]
    assert len(out["form_action:*"][0]) == 2 == len(out["form_action:formmail,checkout"][0])
    assert out["-form_action:* cat:hidden_fields"][0] == []
    assert out[r"form_action:/\.pl$/"][0] == ["to:sales@a.example"]
    assert out["m.category:social"][0] == ["https://partner.example/a,b"]
    assert all(errors == [] for _, errors in out.values())


@needs_node
def test_a_field_nothing_has_is_said_and_a_value_with_a_colon_is_a_word():
    out = _ask("jane proprety:generator", "intercom:acme1", "https://partner.example", "cat:nothing jane", "state:weird jane", "level:high jane", "cat:", "jane cat:")
    assert out["jane proprety:generator"] == [["jane@a.example"], ["field"]]
    assert out["intercom:acme1"] == [["intercom:acme1"], []]
    assert out["https://partner.example"] == [["https://partner.example/a,b"], []]
    assert [out[q][1] for q in ("cat:nothing jane", "state:weird jane", "level:high jane")] == [["cat"], ["state"], ["level"]]
    # Still being typed: nothing is asked yet.
    assert len(out["cat:"][0]) > 6 and out["jane cat:"] == [["jane@a.example"], []]
    html = page("""page.run("report2State.filter = 'proprety:generator'"); page.run('report2Render()'); out = page.el('r2-main').innerHTML;""", _rich())
    assert "property:" in html and 'role="alert"' in html


@needs_node
def test_a_row_says_which_field_brought_it():
    out = page("""for (const q of ['formmail', 'form_action:formmail', 'svc-reporting', 'jane', 'property:=generator']) { page.win.__q = q;
      page.run('report2State.filter = __q'); page.run('report2Render()');
      out[q] = page.el('r2-main').innerHTML.match(/<span class="r2-why">.*?<\/span>/g) || []; }""", _rich())
    assert len(out["formmail"]) == len(out["form_action:formmail"]) == 1
    assert "/cgi-bin/<mark>formmail</mark>.pl" in out["formmail"][0]
    assert "svc-reporting" in out["svc-reporting"][0]
    # The value says it, or the reader wrote it in full.
    assert out["jane"] == out["property:=generator"] == []


@needs_node
def test_last_seen_ranges_and_alternatives():
    out = _ask("gone:2016", "fin:2016", "gone:..2009", "new:2010..2012", "new:>2016", "new:>=2017-02", "gone:<2010", "in:2007..2008", "captures:2..15", "captures:..1 cat:emails",
               "jane|gmail", '"wordpress 4"|cart_id', "before:2010..2012 jane", "in:2014..2010 jane")
    assert out["gone:2016"] == out["fin:2016"] and out["gone:2016"][0] == ["The WordPress people", "WordPress 4.7", "WordPress 4.7.2"]
    assert "old@gmail.com" in out["gone:..2009"][0] and out["gone:..2009"][0] == out["gone:<2010"][0]
    assert "AKIAFAKEFAKE0000FAKE" in out["new:2010..2012"][0] and "jane@a.example" not in out["new:2010..2012"][0]
    assert out["new:>2016"][0] == out["new:>=2017-02"][0]
    assert "jane@a.example" in out["in:2007..2008"][0] and "staging.a.example" not in out["in:2007..2008"][0]
    assert out["captures:2..15"][0] == ["WordPress 4.7.2"] and out["captures:..1 cat:emails"][0] == ["old@gmail.com"]
    assert out["jane|gmail"][0] == ["jane@a.example", "old@gmail.com"]
    assert out['"wordpress 4"|cart_id'][0] == ["WordPress 4.7", "WordPress 4.7.2", "cart_id:c-000042"]
    # "before" has one meaning, first seen before: a range of it means nothing.
    assert out["before:2010..2012 jane"][1] == out["in:2014..2010 jane"][1] == ["date"]


@needs_node
def test_what_is_worked_out_from_a_value_is_searched_too():
    out = _ask("ext:pl", "site:partner.example", "folder:/home/web/", "shape:=cart_id:c-#", "id:nothing")
    assert out["site:partner.example"][0] == ["https://partner.example/a,b"]
    assert out["folder:/home/web/"][0] == ["/home/web/a.example"]
    assert out["shape:=cart_id:c-#"][0] == ["cart_id:c-000042"]
    assert out["id:nothing"] == [[], []]


@needs_node
def test_any_value_can_be_written_as_a_term_and_read_back():
    values = ["plain", "a b", 'say "hi"', "a,b", "a|b", "C:\\dir\\", "\\\\srv\\share", "=x", "/a.b/", "-x", "http://x/y", "\"", "\\\"", "é", "//cdn"]
    out = module("query.js", f"""out = {json.dumps(values)}.map(v => [v, ...['val', ''].map(f => {{ const r = M.parse(M.term(f, v, !!f)); return r.terms.length === 1 && r.terms[0].any.length === 1 ? r.terms[0].any[0] : r; }})]);""")
    for value, field, word in out:
        assert field == word == value.lower().replace("é", "e"), value


@needs_node
def test_the_syntax_lists_the_fields_of_the_report():
    out = page("""page.run('report2QueryFields()'); out.html = page.el('r2-qfields').innerHTML;
      page.run("report2StartField('form_action')"); out.a = page.run('report2State.filter'); page.run("report2State.filter = 'x'; report2StartField('category')"); out.b = page.run('report2State.filter');""", _rich())
    assert "<code>form_action</code> 2" in out["html"] and "<code>claims.role</code> 1" in out["html"]
    # A noted field under a name of the language is written so that it is the one meant.
    assert out["a"] == "form_action:" and out["b"] == "x m.category:"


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


@needs_node
def test_an_address_pasted_with_its_scheme_or_www_finds_the_same():
    out = _found("host:staging.a.example", "host:https://staging.a.example/x", "host:www.a.example", "host:a.example",
                 "page:a.example/debug.php", "page:http://www.a.example/debug.php", "page:=https://www.a.example/debug.php")
    assert out["host:https://staging.a.example/x"] == out["host:staging.a.example"] == ["staging.a.example"]
    assert out["host:www.a.example"] == out["host:a.example"] and out["host:a.example"]
    assert out["page:http://www.a.example/debug.php"] == out["page:=https://www.a.example/debug.php"] == out["page:a.example/debug.php"] == ["/home/web/a.example", "AKIAFAKEFAKE0000FAKE"]


@needs_node
def test_a_heading_by_site_lists_what_it_says_even_for_a_www_subdomain():
    import copy
    job = copy.deepcopy(JOB)
    job["results"]["subdomains"] += [_i("shop.a.example", "2010-03", "2025-06"), _i("www.shop.a.example", "2011-03", "2025-06")]
    out = page("""page.run("report2OpenCat('subdomains')"); page.run("report2SetGroup('site')");
      out.groups = page.run('[...new Set(_r2.groupAt)].map(g => [Query.term(...g.query), _r2.shownList.filter((f, i) => _r2.groupAt[i] === g).map(f => f.value).sort()])');
      for (const [q] of out.groups.concat([['site:www.shop.a.example']])) { page.win.__q = q; page.run('report2State.filter = __q'); out[q] = page.run('_r2List().rows.map(f => f.value).sort()'); }""", job)
    for q, under in out["groups"]:
        assert out[q] == under, q
    assert "www.shop.a.example" in out["site:www.shop.a.example"]


def _beside():
    import copy
    job = copy.deepcopy(JOB)
    job["results"]["endpoints"] = [{"path": "/api", "first_seen": "2004-03", "last_seen": "2004-03", "occurrences": 1, "source_url": HOME, "source_page_id": 1},
                                   {"path": "/api/v2", "first_seen": "2021-06", "last_seen": "2021-06", "occurrences": 1, "source_url": STAGING, "source_page_id": 3}]
    return job


@needs_node
def test_with_the_whole_value_is_what_was_seen_beside_that_value():
    queries = ["with:/api", "with:=/api", r"with:/v\d$/"]
    body = f"""for (const q of {json.dumps(queries)}) {{ page.win.__q = q; page.run('report2State.filter = __q');
      out[q] = [page.run("_r2List().rows.map(f => f.value).sort()"), page.run('_r2Q.errors.length')]; }}
      page.run("openFindingDrawer(_r2.findings.find(f => f.value === '/api').id)"); out.drawer = page.el('fd-body').innerHTML;"""
    out = page(body, _beside())
    assert out["with:=/api"] == [["/api", "WordPress 4.7.2", "jane@a.example", "old@gmail.com"], 0]
    assert out["with:/api"][0] == sorted(out["with:=/api"][0] + ["/api/v2", "staging.a.example"])
    # An expression is the value it matches, not nothing.
    assert out[queries[2]] == [["/api/v2", "staging.a.example"], 0]
    # The detail's filter of the values seen with it.
    assert "report2AddQuery(&quot;with:=/api&quot;, true)" in out["drawer"]


@needs_node
def test_the_review_is_classement_in_french_and_dossier_still_reads():
    """3.4 calls the sorting of a report « classement » everywhere; a search
    saved before, with « dossier: », still asks for the same thing."""
    out = module("query.js", """out = ['classement:retenue', 'dossier:retenue', 'review:kept'].map(q => M.parse(q).terms.map(x => [x.kind, x.field]))""")
    assert out == [[["field", "review"]]] * 3
