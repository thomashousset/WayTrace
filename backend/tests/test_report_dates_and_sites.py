"""What the timeline and the list of linked sites say of a value: a date that is
the one of the event, a state that is one the links have."""
import re

from tests.node_page import needs_node, page

PAGES = [["20100105000000", "http://a.example/"], ["20120610000000", "http://a.example/"], ["20190307000000", "http://a.example/"], ["20240501000000", "http://a.example/new"]]


def _i(value, pages, first, last, presence="present", at="2024-05-01", proof=4, **more):
    return {"value": value, "first_seen": first, "last_seen": last, "occurrences": 1, "pages": pages,
            "presence": presence, "presence_at": at, "proof": proof, **more}


def _link(url, pages, first, last, presence="present", **more):
    return {"url": url, "domain": url.split("/")[2], **_i(None, pages, first, last, presence, **more)}


JOB = {"url_id": "u1", "domain": "a.example", "status": "completed", "created_at": "2026-12-22T03:00:00", "pages": PAGES,
       "meta": {"snapshots_analyzed": 4, "pages_scraped": 4},
       "results": {
           # Last seen in 2012, found missing in 2019 only.
           "emails": [_i("old@a.example", "1-2", "2010-01", "2012-06", "removed", "2019-03-07", 3), _i("new@a.example", "4", "2024-05", "2024-05")],
           "api_keys": [_i("FAKE-1", "2", "2012-06", "2012-06", "removed", "2019-03-07", 3, type="AWS", tier="secret")],
           "outgoing_links": [
               _link("https://x.example/a", "1-2", "2010-01", "2012-06", "removed", at="2019-03-07", proof=3), _link("https://x.example/b", "1-3", "2010-01", "2019-03", "quiet"),
               _link("https://fox.example/", "4", "2024-05", "2024-05"), _link("https://gone.example/", "1", "2010-01", "2010-01", "removed", at="2012-06-10", proof=2)],
           "highlights": [{"category": "api_keys", "severity": "LEAK", "title": "1 key"}]}}


def _cells(html):
    return [[re.sub(r"<[^>]+>", "", c).strip() for c in re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)] for row in re.findall(r"<tr class=\"r2-row.*?</tr>", html, re.S)]


def _events(html):
    """The lines of the log, each the texts of its cells."""
    return [[" ".join(re.sub(r"<[^>]+>", " ", c).split()) for c in re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)]
            for row in re.findall(r'<tr class="r2-ev tl-evrow[^"]*">(.*?)</tr>', html.split('id="tl-log"')[1], re.S)]


@needs_node
def test_a_removal_is_dated_by_its_proof_and_leads_to_it():
    out = page("""page.run("report2SetView('activity')"); out.html = page.el('r2-main').innerHTML;
      page.run("report2TlLog('down', 2019)"); out.year = page.el('r2-main').innerHTML;""", JOB)
    rows = _events(out["html"])
    ends = [r[0].split(" → ")[-1] for r in rows]
    assert ends == sorted(ends, reverse=True), "the log says the latest first"
    # Last seen in 2012, found missing in 2019: from the one capture to the other.
    old = next(r for r in rows if r[1] == "Removed" and "Emails" in r[4])
    assert old[0] == "2012-06-10 → 2019-03-07" and old[2] == "/"
    assert 'href="https://web.archive.org/web/20190307000000/http://a.example/"' in out["html"]
    assert {r[0].split(" → ")[-1][:7] for r in _events(out["year"])} == {"2019-03"}


@needs_node
def test_without_a_proof_a_removal_keeps_the_last_capture_that_shows_it():
    job = {**JOB, "results": {"emails": [{k: v for k, v in JOB["results"]["emails"][0].items() if k != "proof"}], "highlights": []}}
    out = page("""page.run("report2SetView('activity')"); out = page.el('r2-main').innerHTML;""", job)
    row = next(r for r in _events(out) if r[1] == "Removed")
    assert row[0] == "2012-06-10" and 'title="last capture that shows it"' in out
    # A report from before the captures were kept knows the first one only,
    # and the month of the last sight: no capture is called the last.
    old = {**JOB, "results": {"emails": [{"value": "old@a.example", "first_seen": "2010-01", "last_seen": "2012-06", "occurrences": 2, "presence": "removed",
                                          "source_url": "https://web.archive.org/web/20100105000000/http://a.example/", "source_page_id": 1}], "highlights": []}}
    del old["pages"]
    out = page("""page.run("report2SetView('activity')"); out = page.el('r2-main').innerHTML;""", old)
    row = next(r for r in _events(out) if r[1] == "Removed")
    assert row[0] == "2012-06" and 'title="last capture that shows it"' not in out


@needs_node
def test_the_followed_values_stand_under_their_own_heads():
    """One category open, its table has the type where the timeline has the category."""
    out = page("""page.run("report2OpenCat('api_keys')"); page.run('report2State.selected = new Set([_r2.findings.findIndex(f => f.category === "api_keys")])');
      page.run("report2SetView('activity')"); out = page.el('r2-main').innerHTML;""", JOB)
    follow = out.split("r2-follow")[1].split("</section>")[0]
    heads = re.findall(r'<th scope="col" class="(c-[\w]+)', follow)
    cells = re.findall(r'<td class="(c-[\w]+)', follow)
    assert heads == cells, (heads, cells)


@needs_node
def test_a_linked_site_has_the_state_and_the_captures_of_its_links():
    out = page("""page.run("report2OpenCat('outgoing_links', true, true)"); out.html = page.el('r2-main').innerHTML;
      page.run("report2SetPresence('removed')"); out.removed = page.el('r2-main').innerHTML; page.run("report2SetPresence('all')");
      page.run("report2OutShow('x.example')"); out.links = page.run('_r2List().rows.map(f => f.value)');""", JOB)
    said = {r[0]: (r[1], r[5], r[6]) for r in _cells(out["html"])}
    # Two links on the same captures are not twice the captures.
    assert said == {"x.example": ("Not captured since", "3", "2 links"), "fox.example": ("Still there", "1", "1 link"), "gone.example": ("Removed", "1", "1 link")}
    assert re.search(r'Unique domains<span class="wt-tabn">2<', out["removed"]), "the tab counts the sites it lists"
    assert "r2-groupby" not in out["html"] and "r2-sortby" not in out["html"], "neither changes anything in this list"
    assert out["links"] == ["https://x.example/b", "https://x.example/a"] or sorted(out["links"]) == ["https://x.example/a", "https://x.example/b"]


@needs_node
def test_a_long_list_shown_whole_is_not_drawn_again_in_one_go():
    many = {**JOB, "results": {"emails": [_i(f"u{i}@a.example", "1", "2010-01", "2010-01") for i in range(1500)], "highlights": []}}
    out = page("""page.run('report2State.rows.__list__ = 1500; report2RenderMain()'); const html = page.el('r2-main').innerHTML;
      out = { rows: html.split('class="r2-row').length - 1, more: />([\\d,]+ of [\\d,]+ displayed)</.exec(html)[1] };""", many)
    assert out == {"rows": 600, "more": "600 of 1,500 displayed"}


@needs_node
def test_a_scan_that_read_no_page_does_not_say_it_searched():
    """It "searched all 67 categories across 0 archived pages", and over the
    pages chosen when none of them could be read."""
    def said(**meta):
        job = {**JOB, "pages": [], "results": {"emails": [], "highlights": []}, "meta": meta}
        out = page("out = { main: page.el('r2-main').textContent, rail: page.el('r2-rail').textContent };", job)
        return " ".join(out["main"].split()), " ".join(out["rail"].split())
    main, rail = said(snapshots_analyzed=40, pages_scraped=0)
    assert "read no archived page" in main and "searched" not in main + rail and "State" not in rail
    main, rail = said(snapshots_analyzed=40, pages_scraped=12, categories_searched=["emails"])
    assert "across 12 archived pages" in main and "(searched)" in rail
    # A scan that did not record what it searched does not say it.
    main, rail = said(snapshots_analyzed=40, pages_scraped=12)
    assert "across 12 archived pages" in main and "searched" not in main + rail


@needs_node
def test_a_sensitive_file_is_said_in_the_words_of_the_list_of_addresses():
    kinds = ["vcs", "env", "db_dump", "info_pages", "admin_tools", "os_artifacts"]
    job = {**JOB, "results": {"sensitive_paths": [_i(f"/x{i}", "1", "2010-01", "2010-01", kind=k) for i, k in enumerate(kinds)], "highlights": []}}
    out = page("""const chips = () => [...page.el('r2-main').innerHTML.matchAll(/class="r2-chip">([^<]+)</g)].map(m => m[1]).sort();
      out.list = chips(); page.run("report2OpenCat('sensitive_paths')"); out.column = [...page.el('r2-main').innerHTML.matchAll(/class="c-note">([^<]+)</g)].map(m => m[1]).sort();""", job, lang="fr")
    assert out["list"] == out["column"] == sorted(["gestion de versions", "fichier d&#39;environnement", "export de base", "page d&#39;informations", "outil d&#39;administration", "fichier système"])
