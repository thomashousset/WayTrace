"""The report as a workbench: its rows, their groups, and the detail of one,
drawn by the page's own code from a report with the index of captures."""
import re

from tests.node_page import needs_node, page
from tests.test_report_query_language import JOB

PAGES = [["20040307041509", "http://www.a.example/", None], ["20060101000000", "http://www.a.example/contact", None],
         ["20120922234842", "http://www.a.example/debug.php", None], ["20150101000000", "http://www.a.example/", None],
         ["20210623222224", "https://staging.a.example/", None], ["20250601000000", "http://www.a.example/", None]]


def _indexed():
    import copy
    job = copy.deepcopy(JOB)
    job["pages"] = PAGES
    runs = {"jane@a.example": "1-2,4,6", "old@gmail.com": "1-2", "AKIAFAKEFAKE0000FAKE": "3", "/home/web/a.example": "3",
            "staging.a.example": "5", "WordPress": "4"}
    for items in job["results"].values():
        for i in items:
            v = i.get("value") or i.get("technology")
            if v in runs:
                i["pages"] = runs[v]
    return job


def _rows(html):
    return re.findall(r'<span class="r2-val-text">(.*?)</span>', html)


@needs_node
def test_the_secrets_come_first_and_every_row_leads_to_its_last_capture():
    out = page("out = page.el('r2-main').innerHTML;", _indexed())
    assert _rows(out)[0] == "AKIAFAKEFAKE0000FAKE"
    assert len(_rows(out)) == 6
    row = out[out.index("jane@a.example"):]
    assert 'href="https://web.archive.org/web/20250601000000/http://www.a.example/"' in row[:row.index("</tr>")]


@needs_node
def test_a_trace_shows_the_years_without_a_capture_as_gaps():
    out = page("out = page.run(\"_r2Spans(_r2.findings.find(f => f.value === 'jane@a.example')).map(s => s.map(m => Math.floor(m / 12)))\");", _indexed())
    assert out == [[2004, 2004], [2006, 2006], [2015, 2015], [2025, 2025]]
    # A report from before the index knows both ends only.
    out = page("out = page.run(\"_r2Spans(_r2.findings.find(f => f.value === 'jane@a.example')).map(s => s.map(m => Math.floor(m / 12)))\");", JOB)
    assert out == [[2004, 2025]]


@needs_node
def test_rows_gather_by_page_and_the_rows_added_later_do_not_repeat_the_heading():
    out = page("""page.run("report2SetGroup('page')"); out.html = page.el('r2-main').innerHTML;
      out.later = page.run("_r2Rows(_r2.shownList.slice(1), 1)");""", _indexed())
    heads = re.findall(r'<span class="r2-gl">(.*?)</span>', out["html"])
    assert "a.example/" in heads and "a.example/debug.php" in heads
    assert out["html"].count('class="r2-grow"') == len(set(heads))
    assert out["later"].count('class="r2-grow"') == len(set(heads)) - 1


@needs_node
def test_an_unknown_grouping_is_ignored():
    out = page("""for (const g of ['constructor', 'f:', 'f:a b', "f:x');alert(1)//", 'f:type']) { page.win.__g = g; page.run('report2SetGroup(__g)'); out[g] = page.run('report2State.group'); }""", _indexed())
    assert set(out.values()) == {"", "f:type"} and out["f:type"] == "f:type"


def _groups(by, job=None, before=""):
    """{heading: [values]} of the table gathered by *by*, in order."""
    out = page(f"""{before} page.run("report2SetGroup('{by}')"); out = page.run('_r2.shownList.map((f, k) => [_r2.groupAt[k].label, f.value])');""", job or _indexed())
    seen = {}
    for label, value in out:
        seen.setdefault(label, []).append(value)
    return seen


@needs_node
def test_rows_gather_by_the_identifiers_they_share():
    import copy
    job = copy.deepcopy(_indexed())
    job["results"]["html_comments"] = [{"comment": "db is 10.12.4.17, ask jane", "first_seen": "2012-09", "last_seen": "2012-09", "occurrences": 1}]
    job["results"]["internal_ips"] = [{"value": "10.12.4.17", "first_seen": "2012-09", "last_seen": "2012-09", "occurrences": 1}]
    job["results"]["connection_strings"] = [{"value": "mysql://app_ro:****@10.12.4.17/x", "first_seen": "2012-09", "last_seen": "2012-09", "occurrences": 1},
                                            {"value": "mysql://app_ro:****@db2/x", "first_seen": "2012-09", "last_seen": "2012-09", "occurrences": 1}]
    job["results"]["source_code_leaks"] = [{"value": "mysql_connect('db2', 'app_ro')", "first_seen": "2012-09", "last_seen": "2012-09", "occurrences": 1}]
    groups = _groups("id", job)
    heads = list(groups)
    assert heads[0] == "10.12.4.17" and len(groups["10.12.4.17"]) == 3
    # A value that carries two stands under both; the rest is listed, not hidden.
    assert "mysql://app_ro:****@10.12.4.17/x" in groups["app_ro"] and len(groups["app_ro"]) == 3
    assert heads[-1].startswith("No identifier shared") and "jane@a.example" in groups[heads[-1]]
    html = page("""page.run("report2SetGroup('id')"); out.html = page.el('r2-main').innerHTML; page.run("report2AddQuery('id:=app_ro')"); out.n = page.run('_r2List().rows.length');
      page.run("report2SetGroup('id'); report2Filter('cat:internal_ips')"); out.part = page.el('r2-main').innerHTML;""", job)
    assert "report2OnlyGroup(&quot;id:=10.12.4.17&quot;)" in html["html"] and html["n"] == 3
    # A filter leaves part of a group: the heading says of how many.
    assert "1 value here (3 in all)" in html["part"]


@needs_node
def test_rows_gather_by_the_year_last_seen_the_form_the_extension_and_any_field():
    import copy
    job = copy.deepcopy(_indexed())
    job["results"]["linked_documents"] = [{"url": f"/docs/report-{y}.{e}", "extension": e, "first_seen": "2012-09", "last_seen": f"{y}-01", "occurrences": 1}
                                          for y, e in ((2012, "pdf"), (2013, "pdf"), (2014, "xls"))]
    job["results"]["directory_listings"] = [{"path": "/backup/", "entries": ["a.sql", "b.sql"], "first_seen": "2012-09", "last_seen": "2012-09", "occurrences": 1}]
    assert list(_groups("gone", job)) == ["2009", "2012", "2013", "2014", "2016", "2021", "2025"]
    assert _groups("shape", job)["/docs/report-#.pdf"] == ["/docs/report-2012.pdf", "/docs/report-2013.pdf"]
    ext = _groups("ext", job)
    assert len(ext["pdf"]) == 2 and list(ext)[-1] == "No extension"
    kind = _groups("f:type", job)
    assert kind["AWS"] == ["AKIAFAKEFAKE0000FAKE"] and list(kind)[-1] == "Without this field"
    # A list puts its finding under each of its values.
    assert _groups("f:entries", job)["b.sql"] == ["/backup/"]


@needs_node
def test_the_filter_of_a_heading_lists_its_rows():
    out = page("""for (const by of ['cat', 'page', 'host', 'new', 'gone', 'state', 'shape', 'f:type', 'f:version']) { page.win.__by = by; page.run('report2State.filter = ""; report2SetGroup(__by)');
        const all = page.run('[...new Set(_r2.groupAt)].map(g => [g.query && Query.term(...g.query), g.of || g.n])');
        for (const [q, n] of all) if (q) { page.win.__q = q; page.run('report2State.filter = __q'); const got = page.run('_r2List().rows.length'), bad = page.run('_r2Q.errors.length'); if (got !== n || bad) (out.bad = out.bad || []).push([by, q, n, got]); out.n = (out.n || 0) + 1; } }""",
               _on_two_pages())
    assert out["n"] > 20 and "bad" not in out, out


def _on_two_pages():
    """A value first seen on the contact page, which two others were seen on later."""
    import copy
    job = copy.deepcopy(_indexed())
    job["results"]["emails"].append({"value": "contact@a.example", "first_seen": "2006-01", "last_seen": "2006-01", "occurrences": 1, "pages": "2"})
    return job


@needs_node
def test_a_page_heading_says_how_many_values_were_seen_there():
    out = page("""page.run("report2SetGroup('page')"); out.html = page.el('r2-main').innerHTML;""", _on_two_pages())
    head = out["html"][out["html"].index("a.example/contact</span>"):]
    assert "1 value here (3 on this page)" in head[:head.index("</tr>")]


@needs_node
def test_a_category_opens_with_the_field_that_tells_its_rows_apart():
    import copy
    job = copy.deepcopy(_indexed())
    job["results"]["hidden_fields"] = [{"name": n, "value": "x1y2z3", "form_action": a, "first_seen": "2012-09", "last_seen": "2012-09", "occurrences": 1}
                                       for n, a in (("b", "/z.pl"), ("a", "/a.pl"))]
    out = page("""page.run("report2OpenCat('hidden_fields')"); out.html = page.el('r2-main').innerHTML; page.run("report2Sort('note')"); out.sorted = page.run('_r2.shownList.map(f => f.metadata.form_action)');
      page.run("report2SetGroup('f:form_action')"); out.grouped = page.el('r2-main').innerHTML; page.run("report2SetGroup('')"); page.run("report2OpenCat('emails')"); out.none = page.el('r2-main').innerHTML;
      page.run("report2OpenCat('__all__')"); out.all = page.el('r2-main').innerHTML;""", job)
    assert "Form destination" in out["html"] and '<td class="c-note"><code>/z.pl</code></td>' in out["html"]
    assert "c-cat" not in out["html"] and out["sorted"] == ["/a.pl", "/z.pl"]
    # The heading of a group already says it; a category without such a field has no column for it.
    assert "c-note" not in out["grouped"].split("<tbody>")[1] and "c-note" not in out["none"] and "c-note" not in out["all"]
    assert "c-cat" in out["all"]


@needs_node
def test_the_detail_ranks_what_was_seen_with_a_value_and_lists_its_captures():
    out = page("""page.run("openFindingDrawer(_r2.findings.find(f => f.value === 'old@gmail.com').id)");
      out.html = page.el('fd-body').innerHTML;
      out.near = page.run("_r2Near(_r2.findings.find(f => f.value === 'old@gmail.com')).map(x => [x.f.value, x.k])");""", _indexed())
    assert out["near"] == [["jane@a.example", 2]]
    assert "2/2" in out["html"]
    assert out["html"].count("https://web.archive.org/web/20060101000000/") >= 1
    assert "a.example/contact" in out["html"]


@needs_node
def test_the_detail_says_everything_the_extractor_noted():
    out = page("""page.run("openFindingDrawer(_r2.findings.find(f => f.value === 'WordPress 4.7.2').id)"); out = page.el('fd-body').innerHTML;""", _indexed())
    assert "Version" in out and "<code>4.7.2</code>" in out


@needs_node
def test_a_pivot_from_the_detail_starts_from_the_whole_report():
    out = page("""page.run("report2OpenCat('emails'); report2SetPresence('removed')");
      page.run("report2AddTerm('page', 'a.example/debug.php', true)");
      out = page.run("({ q: report2State.filter, cat: report2State.openCat, p: report2State.presence, rows: _r2List().rows.map(f => f.value) })");""", _indexed())
    assert out["q"] == "page:a.example/debug.php" and out["cat"] == "__all__" and out["p"] == "all"
    assert sorted(out["rows"]) == ["/home/web/a.example", "AKIAFAKEFAKE0000FAKE"]


@needs_node
def test_every_highlight_is_listed():
    import copy
    job = copy.deepcopy(JOB)
    job["results"]["highlights"] = [{"severity": "PIVOT", "category": "emails", "title": f"Fact {n}", "values": []} for n in range(40)]
    out = page("page.run(\"report2SetView('marks')\"); out = page.el('r2-main').innerHTML;", job)
    assert out.count("<tr><td") == 40


@needs_node
def test_a_level_and_a_state_are_words_in_the_readers_language():
    out = page("out = page.el('r2-rail').innerHTML + page.el('r2-main').innerHTML;", _indexed(), "fr")
    assert "Fuites" in out and "Retirée" in out and "Encore là" in out
    text = re.sub(r"<[^>]*>", " ", out)
    assert "LEAK" not in text and "PIVOT" not in text


@needs_node
def test_no_link_of_the_table_or_the_detail_tells_where_the_reader_comes_from():
    out = page("""page.run("report2SetGroup('page')"); page.run("openFindingDrawer(_r2.findings.find(f => f.value === 'jane@a.example').id)");
      out = page.el('r2-main').innerHTML + page.el('fd-body').innerHTML;""", _indexed())
    links = re.findall(r'<a [^>]*href="https?:[^>]*>', out)
    assert len(links) > 8
    assert all('rel="noopener noreferrer"' in a for a in links), links


@needs_node
def test_an_address_noted_beside_a_value_is_copied_not_opened():
    """The console of the target at a provider, or its own site: opening it
    writes the reader's visit in the target's logs."""
    import copy
    job = copy.deepcopy(_indexed())
    job["results"]["auth_providers"] = [{"platform": "okta", "tenant": "acme", "pivot_url": "https://acme-admin.okta.example/",
                                         "url": "https://www.a.example/login", "first_seen": "2012-09", "last_seen": "2012-09", "occurrences": 1}]
    out = page("""page.run("openFindingDrawer(_r2.findings.find(f => f.category === 'auth_providers').id)"); out = page.el('fd-body').innerHTML;""", job)
    assert 'data-copy="https://www.a.example/login"' in out
    assert not re.search(r'href="https://(?!web\.archive\.org/)', out)


@needs_node
def test_a_short_list_grouped_is_drawn_whole():
    import copy
    job = copy.deepcopy(_indexed())
    job["results"]["directory_listings"] = [{"path": f"/d{k}/", "entries": [f"f{k}{j}.sql" for j in range(5)], "first_seen": "2012-09",
                                             "last_seen": "2012-09", "occurrences": 1} for k in range(3)]
    out = page("""page.run("report2OpenCat('directory_listings')"); page.run("report2SetGroup('f:entries')"); out.html = page.el('r2-main').innerHTML;""", job)
    # Three values, each under its five files.
    assert len(_rows(out["html"])) == 15 and "r2-more" not in out["html"]
