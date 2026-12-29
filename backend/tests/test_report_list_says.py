"""What the head of a list and an empty list say: the count of the whole
category beside the count listed, the filter that leaves nothing, and only
the rows the filters leave in the timeline."""
import copy
import re

from tests.node_page import needs_node, page
from tests.test_report_query_language import JOB, HOME


def _job():
    job = copy.deepcopy(JOB)
    job["results"]["favicons"] = [{"url": "http://www.a.example/favicon.ico", "md5": "0" * 32, "first_seen": "2004-03", "last_seen": "2025-06",
                                   "occurrences": 3, "source_url": HOME, "source_page_id": 1}]
    return job


@needs_node
def test_a_filtered_category_counts_what_it_lists():
    # "1 of 2 displayed" said again what the token of the state and the rail
    # say: the count beside a list says only that it is cut (3.4).
    out = page("""page.run("report2OpenCat('emails')"); page.run("report2SetPresence('removed')"); out.html = page.el('r2-main').innerHTML;""", _job())
    head = out["html"][:out["html"].index("</div>")]
    assert '<span class="r2-cnt">1</span>' in head and "r2-filtered" not in head


@needs_node
def test_an_empty_list_blames_the_words_not_the_state():
    out = page("""page.run("report2OpenCat('emails')"); page.run("report2SetPresence('removed')"); page.run("report2Filter('zzzz')");
      out.words = page.el('r2-main').innerHTML;""", _job())
    assert "Nothing matches the filter." in out["words"] and "No value removed." not in out["words"]


@needs_node
def test_the_favicons_of_the_timeline_follow_the_filters():
    out = page("""page.run("report2SetView('activity')"); out.all = page.el('r2-main').innerHTML;
      page.run("report2OpenCat('emails')"); page.run("report2SetView('activity')"); out.emails = page.el('r2-main').innerHTML;""", _job())
    assert "Favicon over time" in out["all"] and "Favicon over time" not in out["emails"]


@needs_node
def test_the_log_says_appeared_only_where_it_is_proved():
    job = _job()
    job["results"]["emails"][0]["appeared"] = "proved"
    out = page("""page.run("report2SetView('activity')"); out.html = page.el('r2-main').innerHTML;
      out.events = page.run(`_r2TlEvents(_r2List().rows.filter(f => _r2Month(f.first_seen) != null)).map(e => e.list.map(f => f.value))`);""", job)
    log = out["html"][out["html"].index('id="tl-log"'):]
    # A line an event, in the order worked out; its word for each of its values.
    words = re.findall(r'<tr class="r2-ev tl-evrow[^"]*"><td[^>]*>.*?</td><td class="tl-what">([^<]*)</td>', log, re.S)
    said = {v: w for values, w in zip(out["events"], words) for v in values}
    assert len(words) == len(out["events"])
    assert said["jane@a.example"] == "Appeared" and said["AKIAFAKEFAKE0000FAKE"] == "First reading"
    assert ">First seen</td>" in out["html"][:out["html"].index('id="tl-log"')] and "Appeared" not in out["html"][:out["html"].index('id="tl-log"')]


@needs_node
def test_a_scan_that_counted_occurrences_does_not_call_them_captures():
    def head(job):
        out = page("out.html = page.el('r2-main').innerHTML;", job)
        return re.findall(r'<th scope="col" class="c-occ[^"]*"[^>]*>(?:<button[^>]*>)?([A-Za-z]+)', out["html"])
    old = _job()
    assert head(old) == ["Occurrences"]
    read = _job()
    read["meta"]["last_read"] = "2025-06-27"
    assert head(read) == ["Captures"]


@needs_node
def test_a_comparison_without_a_changed_address_draws_no_empty_table():
    out = page("""out.none = page.run("_cmpUrls({ available: true, totals: { appeared: 0, disappeared: 0, changed: 0, unchanged: 379 }, appeared: [], disappeared: [], changed: [] })");
      out.one = page.run("_cmpUrls({ available: true, totals: { appeared: 1, disappeared: 0, changed: 0, unchanged: 3 }, appeared: [{ url: 'http://a.example/x', first_seen: '2020-01', last_seen: '2020-01' }], disappeared: [], changed: [] })");""", _job())
    assert "cmp-dt" not in out["none"] and "cmp-dt" in out["one"]


@needs_node
def test_the_sheet_of_the_filters_is_named_as_its_button():
    out = page("out.rail = page.el('r2-rail').innerHTML;", _job(), lang="fr")
    assert '<h2 id="r2-sheet-title">Filtres</h2>' in out["rail"]


@needs_node
def test_a_count_of_one_agrees_with_its_word():
    # The words written "(s)" are agreed with the number before them.
    job = _job()
    job["meta"]["categories_searched"] = ["emails"]
    job["results"] = {"emails": job["results"]["emails"][:1], "highlights": []}
    job["meta"]["pages_truncated"] = 1
    out = page("""page.run(`I18N.fr['rp.cats_of'] = '{c} catégorie(s) sur {t}'; I18N.fr['rp.cut.download'] = '{n} page(s) arrivée(s) incomplète(s)';
        I18N.fr['cmp.silent'] = 'Afficher {n} valeur(s)'; renderV2InLegacyView(__job)`);
      out.head = page.el('res-meta').innerHTML;
      out.cmp = page.run("_cmpRows('disappeared', [{ value: 'a', absence: 'not_reread' }], false, true)");""", job, lang="fr")
    assert "1 catégorie sur 1" in out["head"] and "1 page arrivée incomplète" in out["head"]
    assert ">Afficher 1 valeur</button>" in out["cmp"]
