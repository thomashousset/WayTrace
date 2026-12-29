"""What the report says of what was read and searched: a category the scan
never looked for, pages it never read, pages it could not download and an
index read in part are not told as an absence on the site."""
import copy
import html
import re

from tests.node_page import needs_node, page
from tests.test_report_query_language import JOB

FOUND = ["emails", "api_keys", "server_paths", "subdomains", "technologies"]


def _job(**meta):
    job = copy.deepcopy(JOB)
    job["meta"] = {**job["meta"], **meta}
    return job


def _empty_text(job, cat):
    out = page(f"page.run(\"report2OpenCat('{cat}')\"); out.html = page.el('r2-main').innerHTML;", job)
    return re.search(r'<div class="r2-emptystate">(.*?)</div>', out["html"]).group(1)


@needs_node
def test_a_category_the_scan_did_not_search_is_not_said_empty():
    job = _job(categories_searched=FOUND + ["phones"])
    assert _empty_text(job, "internal_hosts") == "This scan did not search this category."
    assert _empty_text(job, "phones") == "Nothing found in this category on the pages read."
    out = page("""out.head = page.el('res-meta').innerHTML; out.rail = page.run("_r2EmptyCatsText()");
      out.n = page.run("_r2ScopeCats().length");""", job)
    assert out["n"] == 6 and out["rail"] == "1 empty category (searched)"
    assert "5 of 6 categories" in out["head"]
    details = out["head"].split('<details class="r2-scandetails">')[1]
    assert "Categories this scan did not look for:" in details and "Internal host names" in details


@needs_node
def test_a_scan_from_before_the_record_is_judged_by_the_lists_of_its_results():
    job = copy.deepcopy(JOB)
    job["results"]["phones"] = []
    assert _empty_text(job, "phones") == "Nothing found in this category."
    assert _empty_text(job, "internal_hosts") == "This scan did not search this category."
    out = page("""out.rail = page.run("_r2EmptyCatsText()");""", job)
    assert out["rail"] == "1 empty category"


@needs_node
def test_an_empty_report_counts_only_the_categories_searched():
    job = _job(categories_searched=["emails"])
    job["results"] = {"emails": [], "highlights": []}
    out = page("out.en = page.el('r2-main').innerHTML;", job)
    assert "WayTrace searched one category across 3 archived pages and found nothing to extract." in out["en"]
    out = page("out.fr = page.el('r2-main').innerHTML;", job, lang="fr")
    assert "WayTrace a cherché dans une catégorie sur 3 pages archivées" in out["fr"]
    del job["meta"]["categories_searched"]
    out = page("out.en = page.el('r2-main').innerHTML;", job)
    assert "WayTrace found nothing to extract across 3 archived pages." in out["en"] and "searched all" not in out["en"]


def _head(job, lang="en"):
    out = page("out.meta = page.el('res-meta').innerHTML; out.tag = page.el('res-status').textContent;", job, lang)
    head, details = html.unescape(out["meta"]).replace("\xa0", " ").split('<details class="r2-scandetails">')
    return out["tag"], head, details


@needs_node
def test_a_scan_stopped_by_archive_org_says_so_in_view():
    tag, head, _ = _head(_job(snapshots_analyzed=60, pages_attempted=60, pages_scraped=6, pages_blocked=54, pages_failed=54,
                              truncated=False))
    assert tag == "Partial"
    assert "54 of the 60 chosen captures were not read: archive.org was refusing requests." in head
    tag, head, _ = _head(_job(snapshots_analyzed=60, pages_attempted=60, pages_scraped=0, pages_abandoned=60, pages_failed=60,
                              truncated=False), "fr")
    assert tag == "Partiel"
    assert "60 des 60 captures choisies n'ont pas été lues : archive.org coupait la connexion." in head
    tag, head, _ = _head(_job())
    assert tag == "" and "not read" not in head


@needs_node
def test_a_page_that_could_not_be_downloaded_is_no_gap_of_the_archive():
    _, _, details = _head(_job(snapshots_analyzed=10, pages_scraped=8, pages_failed=2, pages_missing=0))
    assert "<li>2 captures not downloaded: error or timeout</li>" in details and "did not serve" not in details
    _, _, details = _head(_job(snapshots_analyzed=10, pages_scraped=7, pages_failed=3, pages_missing=1), "fr")
    assert "<li>1 capture choisie pour le scan, que l'archive n'a pas donnée</li>" in details
    assert "<li>2 captures non téléchargées : erreur ou délai</li>" in details
    # A scan from before pages_missing was recorded says what it can.
    _, _, details = _head(_job(snapshots_analyzed=10, pages_scraped=8, pages_failed=2))
    assert "<li>2 captures chosen for the scan that the archive did not serve</li>" in details


@needs_node
def test_an_index_read_in_part_is_said():
    _, head, _ = _head(_job(index_partial="limit"))
    assert "The index of this domain was read only in part: addresses and subdomains may be missing." in head
    _, head, _ = _head(_job())
    assert "read only in part" not in head


@needs_node
def test_the_note_on_icons_is_in_the_scan_details_only():
    _, head, details = _head(_job(extraction={"favicons_not_hashed": 45}))
    assert "45" not in head
    # Out of the fold, which only a phone shows.
    assert re.search(r'<p class="rm-explain">45 icons[^<]*</p>', details)
