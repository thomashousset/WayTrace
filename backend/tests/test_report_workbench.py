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
    out = page("""page.run("report2SetGroup('constructor')"); out = page.run('report2State.group');""", _indexed())
    assert out == ""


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
    out = page("""page.run("openFindingDrawer(_r2.findings.find(f => f.value === 'WordPress').id)"); out = page.el('fd-body').innerHTML;""", _indexed())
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
