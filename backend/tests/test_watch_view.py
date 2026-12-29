"""The watched terms on the page (frontend/watch.js): the list, what a report
shows of it, the search in the texts, the saved searches; and that no term is
sent, written in an address or put in a file given to somebody."""
import json
import re

from services.html_export import build_standalone_html
from tests.node_page import FRONTEND, PAGE, needs_node, page, run_node
from tests.test_report_query_language import JOB

LIST = {"v": 1, "groups": [{"name": "Forges", "on": True, "terms": ["jane@a.example", "WordPress", "Nobody Here"]}, {"name": "Autre", "on": True, "terms": ["staging.a.example"]},
                           {"name": "Off", "on": False, "terms": ["old@gmail.com"]}], "searches": [{"name": "Leaks", "q": "level:leak"}]}
TEXTS = [{"timestamp": "20100301000000", "url": "http://www.a.example/team", "text": "Our team. Nobody Here <b>leads</b>, write to jane@a.example."},
         {"timestamp": "20120301000000", "url": "http://a.example:80/team", "text": "HERE, NOBODY left"},
         {"timestamp": "20090101000000", "url": "http://a.example/x", "text": "nothing"}]


def _opened(body, *, stored=LIST, keys=(), texts=TEXTS, lang="en", hash_="#/s/q1", refuse=False, mine=None):
    """The report open with *stored* in the browser. ``sent`` is every request
    made, its body included; *mine* is the answer of /api/my/keys."""
    raw = stored if isinstance(stored, str) or stored is None else json.dumps(stored)
    return run_node(f"""const sent = [], texts = {json.dumps(texts)}, json = (d) => ({{ ok: true, status: 200, json: async () => d }});
      const page = require({json.dumps(str(PAGE))}).load({json.dumps(str(FRONTEND / "app.js"))}, {{ hash: {json.dumps(hash_)}, fetch: async (u, o) => {{ sent.push(String(u) + ' ' + ((o && o.body) || ''));
        if (/\\/api\\/my\\/keys$/.test(u)) return {json.dumps(mine)} ? json({json.dumps(mine)}) : {{ ok: false, status: 500 }};
        if (/\\/keys$/.test(u)) return json({{ available: true, keys: {json.dumps(list(keys))} }});
        const m = /\\/texts\\?after=(\\d+)$/.exec(u); if (m) {{ if (!texts) return {{ ok: false, status: 500 }}; const n = Number(m[1]); return json({{ available: true, total: texts.length, pages: texts.slice(n, n + 2), next: n + 2 < texts.length ? n + 2 : null, partial: false, pages_scraped: 3 }}); }}
        return {{ ok: false, status: 404, json: async () => ({{}}) }}; }} }});
      const wait = (ms) => new Promise(r => setTimeout(r, ms)), T = 'wt_terms', store = page.win.localStorage, addresses = [];
      if ({json.dumps(raw)} !== null) store.setItem(T, {json.dumps(raw)});
      if ({json.dumps(refuse)}) store.setItem = () => {{ throw new Error('full'); }};
      // An entry rewritten without an address keeps the one it has (_r2KeepY).
      page.win.history.pushState = page.win.history.replaceState = (a, b, u) => {{ if (u === undefined) return; addresses.push(u); page.win.location.hash = u; }};
      const html = (id) => page.el(id).innerHTML, kept = () => JSON.parse(store.getItem(T)), type = (id, v) => {{ page.el(id).value = v; }}, ev = page.win.__ev = {{ preventDefault() {{}} }};
      const ask = (q) => {{ page.win.__q = q; page.run('report2State.filter = __q'); return page.run('_r2List().rows.map(f => f.value).sort()'); }};
      let out = {{}};
      (async () => {{ page.run('LANG = {json.dumps(lang)}'); page.run("publicScanUrlId = 'q1'"); page.win.__job = {json.dumps(JOB)}; page.run('renderV2InLegacyView(__job)'); await wait(30);
        {body}
        page.done(out); }})();""")


OPEN = "page.run(\"openFindingDrawer(_r2.findings.find(f => f.value === '%s').id)\");"


@needs_node
def test_a_report_says_which_terms_it_holds_beside_the_value_in_its_detail_and_in_the_filters():
    out = _opened(OPEN % "jane@a.example" + "out = { main: html('r2-main'), rail: html('r2-rail'), detail: html('fd-body') };")
    marks = re.findall(r'class="r2-rev r2-watch"[^>]*>(.*?)</span>', out["main"])
    # The technology is "WordPress 4.7.2" since 3.4: the term stands in it.
    assert marks == ["watched term", "watched term", "watched: WordPress"]
    rail = out["rail"][out["rail"].index("r2-rwatch"):]
    assert re.findall(r'r2-rname">(.*?)</span><span class="r2-c">(\d+)', rail)[:6] == [("Any of them", "3"), ("Forges", "2"), ("jane@a.example", "1"), ("WordPress", "1"), ("Autre", "1"), ("staging.a.example", "1")]
    assert "3 of your 4 terms are in the findings." in rail
    detail = out["detail"][out["detail"].index("fd-watch"):]
    assert "jane@a.example" in detail and "Forges" in detail and "in the value" in detail
    out = _opened("out = html('r2-main');", stored={"v": 1, "groups": [{"name": "", "terms": ["gmail.com", "AWS"]}]}, lang="fr")
    assert sorted(re.findall(r'r2-watch"[^>]*>(.*?)</span>', out)) == ["suivi&nbsp;: AWS, dans Type", "suivi&nbsp;: gmail.com"]


@needs_node
def test_a_finding_written_another_way_is_found_by_its_key():
    out = _opened(OPEN % "/home/web/a.example" + "out = html('fd-body');", stored={"v": 1, "groups": [{"name": "", "terms": ["12345678200010"]}]}, keys=[["server_paths", 0, "company", "123456782"], ["nope", 4, "company", "123456782"]])
    assert "same identifier, written another way" in out


@needs_node
def test_the_search_and_the_groups_know_the_terms():
    out = _opened("""for (const q of ['term:*', 'terme:forges', 'term:="staging.a.example"', '-term:* cat:emails', 'term:nope', 'term:old']) out[q] = ask(q);
      out.why = page.run('_r2QueryError(_r2Q.errors[0])'); ask(''); page.run("report2SetGroup('term')"); out.groups = html('r2-main').match(/<span class="r2-gl">.*?<\\/span>/g);""")
    assert out["term:*"] == ["WordPress 4.7.2", "jane@a.example", "staging.a.example"] or len(out["term:*"]) == 3
    assert len(out["terme:forges"]) == 2 and out['term:="staging.a.example"'] == ["staging.a.example"] and out["-term:* cat:emails"] == ["old@gmail.com"]
    # A case left out of the comparison is not known.
    assert out["why"] == "no watched term or case has that name"
    assert any("No watched term" in g for g in out["groups"])


@needs_node
def test_no_term_is_sent_nor_written_in_the_address():
    out = _opened("""page.run("report2AddQuery(Query.term('term', 'jane@a.example', true), true)"); page.run("report2AddQuery('staging')"); page.run("report2AddQuery('term:*')");
      page.run("report2SetView('text')"); await page.run('Watch.readTexts()'); page.run('Watch.menu()'); await wait(400); out = { sent, addresses, texts: html('watch-texts') };""")
    everything = json.dumps([out["sent"], out["addresses"]])
    for term in ("jane", "WordPress", "Nobody", "Forges", "gmail"):
        assert term not in everything, term
    assert any("q=staging" in a for a in out["addresses"]) and "term%3A*" in everything
    assert [s for s in out["sent"] if "/texts" in s] == ["/api/s/q1/texts?after=0 ", "/api/s/q1/texts?after=2 "]


@needs_node
def test_the_texts_are_read_on_a_button_and_gathered_by_address():
    out = _opened("page.run(\"report2SetView('text')\"); out.before = [html('watch-texts'), sent.filter(s => /texts/.test(s)).length]; await page.run('Watch.readTexts()'); out.after = html('watch-texts');")
    assert "The terms are not sent." in out["before"][0] and out["before"][1] == 0
    after = out["after"]
    assert "2 terms found." in after and "The texts of 3 captures were read." in after and "2 terms are not in these texts" in after
    # Two captures of one page, one line, and the latest is the one linked.
    assert "2010-03 – 2012-03" in after and "https://web.archive.org/web/20120301000000/" in after and "<mark>HERE, NOBODY</mark>" in after
    out = _opened("page.run(\"report2SetView('text')\"); await page.run('Watch.readTexts()'); out = html('watch-texts');", texts=None)
    assert "could not all be read" in out


@needs_node
def test_a_hostile_page_or_list_writes_no_markup():
    bad = '<img src=x onerror=alert(1)> evil'
    stored = {"v": 1, "groups": [{"name": bad, "terms": [bad, "jane@a.example", "x');alert(1)//"]}], "searches": [{"name": bad, "q": bad}]}
    texts = [{"timestamp": "2010\"><b>", "url": "javascript:alert(1)//" + bad, "text": "a " + bad + " <script>x</script>"}]
    out = _opened(OPEN % "jane@a.example" + "page.run(\"report2SetView('text')\"); await page.run('Watch.readTexts()'); page.run('Watch.menu()'); page.run('Watch.page()'); out = page.sinks.map(s => s.html).join('\\n');", stored=stored, texts=texts)
    assert "<img src=x" not in out and "<script>x" not in out and "alert(1)&#39;" not in out
    assert 'href="javascript' not in out


@needs_node
def test_the_page_opens_whatever_the_browser_stored():
    for stored in ('{"v":1,"groups":[{"na', "7", '{"v":9}'):
        out = _opened("page.run('Watch.page()'); out = [html('tm-body') + html('tm-more'), html('r2-main'), store.getItem(T)];", stored=stored)
        assert "could not be read" in out[0] and "Erase everything" in out[0] and "jane@a.example" in out[1] and out[2] == stored
    out = _opened("""page.run('Watch.page()'); type('tm-in', 'paul durand'); page.run('Watch.add(__ev)'); out = [page.text('tm-said'), page.el('tm-in').value, html('tm-body')];""", stored=None, refuse=True)
    assert "refused" in out[0] and out[1] == "paul durand" and "No term yet." in out[2]


@needs_node
def test_the_list_is_added_to_sorted_by_case_and_erased():
    out = _opened("""page.run('Watch.page()'); type('tm-in', 'Paul Durand\\nab\\nPAUL DURAND\\n# Deux\\n01 99 00 12 34'); type('tm-g', 'Un'); page.run('Watch.add(__ev)');
      out.said = page.text('tm-said'); out.kept = kept(); out.field = page.el('tm-in').value;
      page.run('Watch.use(0, false)'); out.off = kept().groups[0].on; page.run('Watch.drop(0, 0)'); out.left = kept().groups.map(g => g.name);
      page.run("Watch.ask('all')"); out.asked = /tm-yes/.test(html('tm-more')) && store.getItem(T) !== null; page.run('Watch.yes()'); out.gone = [store.getItem(T), html('tm-body')];""", stored=None)
    assert out["said"] == "2 terms added. 1 was already there. 1 left out: under three letters or digits, a term is found everywhere."
    assert [(g["name"], g["terms"]) for g in out["kept"]["groups"]] == [("Un", ["Paul Durand"]), ("Deux", ["01 99 00 12 34"])] and out["field"] == ""
    assert out["off"] is False and out["left"] == ["Deux"] and out["asked"] and out["gone"][0] is None and "No term yet." in out["gone"][1]


@needs_node
def test_a_search_is_kept_under_a_name_and_run_again():
    out = _opened("""ask('cat:emails -gmail'); type('tm-keep-n', 'Mails'); page.run('Watch.keep(__ev)'); out.kept = kept().searches; page.run('Watch.menu()'); out.menu = html('r2-saved-pop');
      page.run('Watch.run(0)'); out.run = [page.run('report2State.filter'), page.run('_r2List().rows.map(f => f.value)')];""")
    assert out["kept"] == [{"name": "Leaks", "q": "level:leak"}, {"name": "Mails", "q": "cat:emails -gmail"}] and "Mails" in out["menu"]
    # Under the name the page of the watched terms gives them.
    assert out["menu"].startswith("<h3>Saved searches</h3>")
    assert out["run"][0] == "level:leak" and "AKIAFAKEFAKE0000FAKE" in out["run"][1]


@needs_node
def test_a_value_is_watched_from_its_detail_but_not_a_secret():
    out = _opened(OPEN % "old@gmail.com" + "out.b = html('fd-body'); page.run('Watch.follow()'); await wait(30); out.kept = kept().groups[1].terms; out.after = html('fd-body');"
                  + OPEN % "AKIAFAKEFAKE0000FAKE" + "out.secret = html('fd-body');", stored={**LIST, "groups": LIST["groups"][:2]})
    assert "Watch.follow()" in out["b"] and out["kept"] == ["staging.a.example", "old@gmail.com"] and "fd-watch" in out["after"]
    assert "Watch.follow()" not in out["after"] and "Watch.follow()" not in out["secret"]


@needs_node
def test_a_saved_copy_holds_no_term_and_says_so():
    out = run_node(f"""const page = require({json.dumps(str(PAGE))}).load({json.dumps(str(FRONTEND / "app.js"))}, {{ preload: {json.dumps(JOB)} }}); let out = {{}};
      page.win.localStorage.setItem('wt_terms', {json.dumps(json.dumps(LIST))}); page.win.__job = {json.dumps(JOB)}; page.run('renderV2InLegacyView(__job)'); page.run('Watch.load(__job)'); page.run('Watch.drawTexts()');
      page.run("report2State.filter = 'term:*'"); page.run('_r2List()'); out.why = page.run('_r2QueryError(_r2Q.errors[0])'); page.run("report2State.filter = ''"); page.run('report2Render()'); page.run('openFindingDrawer(1)');
      out.html = page.el('r2-main').innerHTML + page.el('r2-rail').innerHTML + page.el('fd-body').innerHTML; out.asked = page.fetched; page.done(out);""")
    assert out["why"] == "a saved copy does not hold your watched terms" and "watch" not in out["html"].lower() and "Forges" not in out["html"]
    assert not [u for u in out["asked"] if "/keys" in u or "/texts" in u]
    html = build_standalone_html(JOB)
    # The Searches menu of a saved copy has its syntax, not the searches kept.
    assert "const Watch" in html and "if (!host || IS_EXPORT) return;" in html


@needs_node
def test_twenty_thousand_values_and_two_thousand_terms_leave_the_tab_free():
    """Compared by slices: between two, the page answers."""
    job = {**JOB, "results": {"emails": [{"value": f"user{i}@site{i % 700}.example", "first_seen": "2010-01", "last_seen": "2012-01", "occurrences": 1, "context": f"Contact Paul{i} Durand{i}, 01 99 00 {i % 90 + 10} 34"} for i in range(20000)]}}
    terms = [[f"user{i}@site{i}.example", f"Paul{i} Durand{i}", f"site{i}.example", f"+33 1 99 00 {i % 90 + 10} 34"][i % 4] for i in range(2000)]
    out = page("""(async () => { const T = page.win; T.localStorage.setItem('wt_terms', JSON.stringify({ v: 1, groups: [{ name: '', terms: __terms }] })); page.run('Watch.page()');
        let last = performance.now(), worst = 0, turns = 0, stop = false; page.run('report2Render = () => {}');
        const beat = () => { const n = performance.now(); worst = Math.max(worst, n - last); last = n; turns++; if (!stop) setTimeout(beat, 0); }; setTimeout(beat, 0);
        const t0 = performance.now(); await page.run('Watch.load(_r2.job)'); out.total = performance.now() - t0; stop = true; out.worst = worst; out.turns = turns; out.hits = page.run('_r2.watch.hits.size'); page.done(out); })(); if (0)""".replace("__terms", json.dumps(terms)), job)
    assert out["hits"] > 5000 and out["turns"] > 5 and out["worst"] < 400 and out["total"] < 15000, out


CASES = {"v": 1, "groups": [{"name": "Forges", "on": False, "terms": ["jane@a.example", "+33 1 99 00 12 34", "Nobody Here"]},
                            {"name": "Autre", "terms": ["staging.a.example", "Jeanne Martin", "josé@société.example", "société.example"]}]}
MINE = {"truncated": False, "scans": [
    # Read from a file, of a domain also scanned here: the scan made here is the one shown.
    {"url_id": "s-copy", "domain": "b.example", "completed_at": "2026-12-22T08:00:00Z", "imported": True, "keys": [
        ["email", "jane@a.example", "emails", 9, "2010-01", "2014-05", "removed"]]},
    {"url_id": "s-new", "domain": "b.example", "completed_at": "2026-12-20T06:02:44Z", "imported": False, "keys": [
        ["email", "jane@a.example", "emails", 3, "2010-01", "2014-05", "removed"], ["phone", "33199001234", "phones", 0, "2012-02", "2012-02", "present"],
        # Near, and not them: another mailbox, a longer domain, another number, one word of the name.
        ["email", "x.jane@a.example", "emails", 4, "2010-01", "2010-01", "present"], ["email", "jane@a.example.org", "emails", 5, "2010-01", "2010-01", "present"],
        ["phone", "33199001235", "phones", 1, "2010-01", "2010-01", "present"], ["person", "nobody", "persons", 0, "2010-01", "2010-01", "present"],
        # A key has no accent.
        ["email", "jose@societe.example", "emails", 6, "2011-03", "2011-03", "present"]]},
    {"url_id": "s-file", "domain": "c.example", "completed_at": "2026-11-02T10:00:00Z", "imported": True, "keys": [
        ["email", "jane@a.example", "related_domains", 0, "2008-04", "2009-01", "quiet"], ["host", "intranet.societe.example", "internal_hosts", 0, "2012-06", "2012-06", "present"]]},
    {"url_id": "s-old", "domain": "b.example", "completed_at": "2025-01-02T10:00:00Z", "imported": False, "keys": [
        ["email", "jane@a.example", "server_paths", 7, "2005-01", "2006-01", "present"], ["person", "jeanne martin", "persons", 2, "2005-01", "2006-01", "present"]]},
    {"url_id": "s-bare", "domain": "d.example", "completed_at": "2024-01-02T10:00:00Z", "imported": False, "keys": []}]}


def _under(html, term):
    """The lines under a term in the list."""
    cell = re.search(r'<td role="cell" class="tm-v">' + re.escape(term) + r'(.*?)</td>', html, re.S).group(1)
    return [re.sub(r"<[^>]+>", " ", li).split() for li in re.findall(r"<li>(.*?)</li>", cell, re.S)] or re.sub(r"<[^>]+>", "", cell)


@needs_node
def test_the_terms_of_a_case_are_looked_for_in_my_scans_and_none_is_sent():
    out = _opened("""page.win.__moved = []; page.run('_r2Refocus = (k, f) => __moved.push([k, f || null])');
      page.run('Watch.page()'); out.before = [html('tm-body'), sent.filter(s => /my\\/keys/.test(s)).length];
      await page.run('Watch.lookMine(0)'); out.after = html('tm-body'); out.focus = [page.win.__moved.at(-1)];
      await page.run('Watch.lookMine(1)'); out.both = html('tm-body'); out.focus.push(page.win.__moved.at(-1));
      type('tm-in', 'x.jane@a.example'); type('tm-g', 'Forges'); page.run('Watch.add(__ev)'); out.added = html('tm-body');
      out.sent = sent; out.addresses = addresses;""", stored=CASES, mine=MINE)
    before, after = out["before"][0], out["after"]
    assert out["before"][1] == 0 and before.count("Look in my scans") == 2 and "in your scans" not in before
    head = after[after.index("<h3>Forges</h3>"):after.index("</div>", after.index("<h3>Forges</h3>"))]
    assert "3 terms" in head and "2 in your scans" in head and "Look in my scans" not in head
    assert "Compared with the e-mails, phone numbers, people, companies, accounts and identifiers of your 5 scans." in after
    assert after.count("Look in my scans") == 1
    # One line a domain, its latest scan made here before one read from a file, the earliest seen first.
    assert _under(after, "jane@a.example") == [["c.example", "(imported)", "Related", "domains", "2008-04", "–", "2009-01", "Not", "captured", "since"],
                                               ["b.example", "Emails", "2010-01", "–", "2014-05", "Removed"]]
    assert 'href="#/s/s-new?at=emails.3"' in after and 'href="#/s/s-file?at=related_domains.0"' in after
    assert "s-old" not in after and "s-copy" not in after
    # Found by its key, however it is written.
    assert _under(after, "+33 1 99 00 12 34") == [["b.example", "Phone", "numbers", "2012-02", "Still", "there"]]
    # Only what the keys hold was compared: a term that is not in them is not said to be in no scan.
    assert _under(after, "Nobody Here") == "Not among the values compared"
    assert "emails.4" not in after and "emails.5" not in after and "phones.1" not in after and "persons.0" not in after
    # The other case, asked next, with what was brought the first time.
    assert "Look in my scans" not in out["both"] and _under(out["both"], "staging.a.example") == "Not among the values compared"
    # A name in any order, as a report finds it.
    assert _under(out["both"], "Jeanne Martin") == [["b.example", "Named", "persons", "2005-01", "–", "2006-01", "Still", "there"]]
    # Written with its accents, a term is found in a key, which has none; a domain in the address of a machine under it.
    assert _under(out["both"], "josé@société.example") == [["b.example", "Emails", "2011-03", "Still", "there"]]
    assert _under(out["both"], "société.example") == [["b.example", "Emails", "2011-03", "Still", "there"],
                                                         ["c.example", "(imported)", "Internal", "host", "names", "2012-06", "Still", "there"]]
    # The keyboard is on what was compared, under the case whose button it pressed.
    assert out["focus"] == [["tm-mine:0", "#tm-body section.tm-group:nth-of-type(1) .find-note"],
                            ["tm-mine:1", "#tm-body section.tm-group:nth-of-type(2) .find-note"]]
    # A term added to the case is looked for at once.
    assert _under(out["added"], "x.jane@a.example") == [["b.example", "Emails", "2010-01", "Still", "there"]]
    asked = [x for x in out["sent"] if "/my/" in x]
    assert asked == ["/api/my/keys "]
    everything = json.dumps([out["sent"], out["addresses"]])
    for term in ("jane", "99 00", "33199001234", "Nobody", "staging", "Jeanne", "jos", "soci", "Forges", "Autre"):
        assert term not in everything, term


@needs_node
def test_ten_domains_under_a_term_then_how_many_more():
    many = {"truncated": False, "scans": [{"url_id": f"s{n}", "domain": f"d{n:02}.example", "completed_at": "2026-12-01T00:00:00Z", "imported": False,
                                           "keys": [["email", "jane@a.example", "emails", 0, f"20{n + 10}-01", f"20{n + 10}-01", "present"]]} for n in range(12)]}
    out = _opened("page.run('Watch.page()'); await page.run('Watch.lookMine(0)'); out = html('tm-body');", stored=CASES, mine=many)
    assert [line[0] for line in _under(out, "jane@a.example")] == [f"d{n:02}.example" for n in range(10)]
    assert "And 2 more domains." in out


@needs_node
def test_my_scans_cut_short_failed_and_in_french():
    out = _opened("page.run('Watch.page()'); await page.run('Watch.lookMine(0)'); out.cut = html('tm-body');", stored=CASES, mine={**MINE, "truncated": True})
    assert "Compared with the e-mails, phone numbers, people, companies, accounts and identifiers of your 5 latest scans, not of the older ones." in out["cut"]
    out = _opened("page.run('Watch.page()'); await page.run('Watch.lookMine(0)'); out.none = html('tm-body');", stored=CASES, mine={"scans": [], "truncated": False})
    assert "You have no scan to compare with." in out["none"] and "Not among the values compared" not in out["none"] and "in your scans" not in out["none"]
    out = _opened("page.run('Watch.page()'); await page.run('Watch.lookMine(0)'); out.failed = html('tm-body');", stored=CASES, mine=None)
    assert "could not be read" in out["failed"] and 'role="alert"' in out["failed"] and out["failed"].count("Look in my scans") == 2
    out = _opened("page.run('Watch.page()'); out.before = html('tm-body'); await page.run('Watch.lookMine(0)'); out.after = html('tm-body');", stored=CASES, mine=MINE, lang="fr")
    assert "Chercher dans mes scans" in out["before"] and "2 dans vos scans" in out["after"]
    assert "Comparé aux e-mails, téléphones, personnes, sociétés, comptes et identifiants de vos 5 scans." in out["after"]
    assert _under(out["after"], "Nobody Here") == "Absent des valeurs comparées" and "Retirée" in out["after"] and "(importé)" in out["after"]


@needs_node
def test_what_my_scans_answer_writes_no_markup():
    bad = '<img src=x onerror=alert(1)>'
    mine = {"truncated": False, "scans": [{"url_id": 'x"><b>', "domain": bad, "completed_at": bad, "imported": False,
                                           "keys": [["email", "jane@a.example", bad, '1"><b>', bad, bad, bad]]}]}
    out = _opened("page.run('Watch.page()'); await page.run('Watch.lookMine(0)'); out = html('tm-body');", stored=CASES, mine=mine)
    assert "jane@a.example" in out and "<img src=x" not in out and '"><b>' not in out


def test_the_page_shows_the_list_before_the_form_of_two_lines_that_grows():
    # The list started some 590 px down, under a field of six lines: the page
    # one comes back to was a form.
    js = (FRONTEND / "watch.js").read_text(encoding="utf-8")
    draw = js[js.index("  function draw(whole) {"):js.index("  const done = (s) =>")]
    lead = draw[draw.index("host.innerHTML = "):draw.index("const say = ")]
    assert lead.index('<div id="tm-body"></div>') < lead.index('<form class="tm-form"') < lead.index('<div id="tm-more"></div>')
    assert 'rows="2"' in lead and 'oninput="Watch.grow(this)"' in lead
    # The searches and the file come after the form; the terms before it.
    assert "body.innerHTML" in draw and "more.innerHTML = `<h2 class=\"sec-h\">${esc(t('tm.s'))}</h2>`" in draw


@needs_node
def test_the_field_grows_with_what_is_typed_and_shrinks_once_added():
    out = _opened("""page.run('Watch.page()'); const el = page.el('tm-in'); el.scrollHeight = 120; type('tm-in', 'Paul Durand\\nJeanne Martin\\nNadia Benali');
      page.run("Watch.grow(document.getElementById('tm-in'))"); out.grown = el.style.height;
      page.run('Watch.add(__ev)'); out.after = el.style.height;""", stored=None)
    assert out == {"grown": "122px", "after": ""}


def test_the_readme_names_the_page_as_its_title_does():
    # "Watched terms" / "Termes suivis": the page is called otherwise now.
    en, fr = re.findall(r"""'tm\.page': "([^"]+)",""", (FRONTEND / "app.js").read_text(encoding="utf-8"))
    for name, readme in ((en, "README.md"), (fr, "README.fr.md")):
        text = (FRONTEND.parent / readme).read_text(encoding="utf-8")
        assert re.search(r"(The|La) page " + name + ", ", text), readme
        assert "Watched terms" not in text and "Termes suivis" not in text, readme
