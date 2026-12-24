"""Every capture that showed a value is kept with it, by number.

A finding had one link, the first capture that showed it: an address seen on
300 pages could be opened on one, and "seen on the same page" compared first
captures only. Each finding now has ``pages``, the numbers of all of them, and
the scan has the table those numbers point into, oldest capture first
(services/extractor/captures.py). These tests run the real extraction, the
real two-archive merge, a real database and the real routes.
"""
from __future__ import annotations

import json

import pytest

from services import sources
from services.extractor import captures, finalize, guards
from services.extractor.captures import capture_address, count_pages, last_page, runs, spans_of, union_pages

D = "acme-atelier.fr"
JANE = "jane.doe@acme-atelier.fr"
BOB = "bob.martin@acme-atelier.fr"


def page_of(ts: str, url: str, body: str = "", **more) -> dict:
    return {"timestamp": ts.ljust(14, "0"), "url": url,
            "html": f"<html><body><p>{body}</p></body></html>", **more}


def read(pages: list[dict], domain: str = D) -> tuple[dict, list]:
    """The report of these pages, read in this order, and its captures."""
    accum = finalize.new_accum()
    for page in pages:
        finalize.process_page(page, domain, accum, None)
    finalize.mine_subdomains(pages, domain, accum, None)
    results = finalize.finalize_accum(accum)
    finalize.merge_analytics_ids(results)
    return results, finalize.capture_table(accum)


def _one(results: dict, category: str, **fields) -> dict:
    return next(e for e in results[category] if all(e.get(k) == v for k, v in fields.items()))


# --- what a value keeps ------------------------------------------------------

def test_a_value_on_three_pages_of_two_subdomains_keeps_the_three():
    results, table = read([
        page_of("2016", f"https://shop.{D}/aide", JANE),
        page_of("2012", f"https://www.{D}/contact", JANE),
        page_of("2014", f"https://www.{D}/equipe", "personne"),
        page_of("2018", f"https://www.{D}/mentions", f"{JANE} {BOB}"),
    ])
    assert table == [
        ["20120000000000", f"https://www.{D}/contact", None],
        ["20140000000000", f"https://www.{D}/equipe", None],
        ["20160000000000", f"https://shop.{D}/aide", None],
        ["20180000000000", f"https://www.{D}/mentions", None],
    ]
    jane, bob = _one(results, "emails", value=JANE), _one(results, "emails", value=BOB)
    assert jane["pages"] == "1,3-4" and bob["pages"] == "4"
    # The link is that of its first capture, under the same numbering.
    assert jane["source_page_id"] == 1 and bob["source_page_id"] == 4
    assert jane["source_url"] == capture_address(table, 1)
    assert capture_address(table, last_page(jane["pages"])).endswith(f"/20180000000000/https://www.{D}/mentions")


def test_a_page_archived_again_without_the_value_is_not_one_of_its_pages():
    results, table = read([
        page_of("20150101", f"https://www.{D}/contact", JANE),
        page_of("20180101", f"https://www.{D}/contact", "rien"),
    ])
    jane = _one(results, "emails", value=JANE)
    assert jane["pages"] == "1" and len(table) == 2
    assert (jane["first_seen"], jane["last_seen"], jane["occurrences"]) == ("2015-01", "2015-01", 1)


def test_the_dates_and_the_count_say_what_the_pages_say():
    body = f'{JANE} <a href="mailto:{JANE}">x</a> <a href="/admin/a">1</a><a href="/admin/a">2</a>'
    results, table = read([page_of(f"{y}0301", f"https://www.{D}/p{y % 3}", body if y % 4 else "vide")
                            for y in (2019, 2004, 2016, 2011, 2008, 2013)])
    checked = 0
    for category, items in results.items():
        for item in items:
            numbers = [n for a, b in spans_of(item["pages"]) for n in range(a, b + 1)]
            months = [f"{table[n - 1][0][:4]}-{table[n - 1][0][4:6]}" for n in numbers]
            assert item["occurrences"] == len(numbers) == count_pages(item["pages"]), (category, item)
            assert (item["first_seen"], item["last_seen"]) == (months[0], months[-1]), (category, item)
            assert item["source_page_id"] == numbers[0]
            checked += 1
    assert checked >= 2
    # Written twice on each page, and counted once per capture.
    assert _one(results, "endpoints", path="/admin/a")["occurrences"] == 3


def test_a_running_scan_counts_a_value_once_per_capture_too():
    # The count of the accumulator, before the report is made.
    accum = finalize.new_accum()
    body = f'<img src="https://cdn.{D}/a.png"><img src="https://cdn.{D}/b.png"><a href="https://cdn.{D}/">c</a>'
    for year in ("2012", "2014"):
        finalize.process_page(page_of(year, f"https://www.{D}/", body), D, accum, None)
    assert accum["subdomains"][f"cdn.{D}"]["occurrences"] == 2


def test_the_same_capture_read_twice_is_one_capture():
    page = page_of("2015", f"https://www.{D}/contact", JANE)
    results, table = read([page, dict(page)])
    assert len(table) == 1
    assert _one(results, "emails", value=JANE)["occurrences"] == 1


def test_a_capture_that_could_not_be_read_has_no_number():
    failed = {**page_of("2010", f"https://vieux.{D}/"), "html": None}
    results, table = read([failed, page_of("2015", f"https://shop.{D}/", JANE)])
    assert [row[1] for row in table] == [f"https://shop.{D}/"]
    # Known from the address of the capture only: dated, counted, no page.
    old = _one(results, "subdomains", value=f"vieux.{D}")
    assert "pages" not in old and "source_url" not in old
    assert (old["first_seen"], old["occurrences"]) == ("2010-00", 1)
    # The address of a capture that was read is part of what it shows.
    assert _one(results, "subdomains", value=f"shop.{D}")["pages"] == "1"


def test_the_password_of_an_archived_address_is_masked_in_the_table():
    results, table = read([page_of("2015", f"https://admin:hunter2secret@www.{D}/x", JANE)])
    assert "hunter2secret" not in json.dumps([results, table])
    assert "admin:****@" in table[0][1]


# --- what merges, renames or drops entries afterwards ---------------------------

def test_a_value_dropped_by_the_ceiling_of_a_page_leaves_no_trace(monkeypatch):
    monkeypatch.setattr(guards, "MAX_NEW_VALUES_PER_CATEGORY", 2)
    many = " ".join(f"p{i}.nom@{D}" for i in range(6))
    first = page_of("2012", f"https://www.{D}/annuaire", many)
    results, _ = read([first, page_of("2014", f"https://www.{D}/contact", f"p5.nom@{D}")])
    assert first["extraction"]["dropped_values"]["emails"] == 4
    assert len(results["emails"]) == 3
    # Dropped in 2012, brought by the page of 2014: that one only.
    late = _one(results, "emails", value=f"p5.nom@{D}")
    assert late["pages"] == "2" and late["first_seen"] == "2014-00"


def test_a_profile_taken_out_of_the_outgoing_links_brings_its_captures():
    link = '<a href="https://www.pinterest.com/acmeatelier/">p</a>'
    results, _ = read([page_of("2012", f"https://www.{D}/a", link), page_of("2013", f"https://www.{D}/b", "x"),
                        page_of("2014", f"https://www.{D}/c", link)])
    profile = _one(results, "social_profiles", platform="pinterest")
    assert profile["pages"] == "1,3" and profile["source_page_id"] == 1
    assert profile["source_url"].endswith("/a")
    assert not [e for e in results["outgoing_links"] if "pinterest" in e["url"]]


def test_a_link_that_repeats_a_known_profile_gives_it_its_captures():
    accum = finalize.new_accum()
    log = captures.log_of(accum)
    seen = {"first_seen": "2012-01", "last_seen": "2012-01", "occurrences": 1}
    accum["social_profiles"]["twitter:acme"] = {
        **seen, "platform": "twitter", "handle": "acme", captures.ON: log.add("20120101000000", "https://a/1")}
    accum["outgoing_links"]["https://x.com/acme/about"] = {
        **seen, "url": "https://x.com/acme/about", "category": "social", "service": "x",
        captures.ON: log.add("20150101000000", "https://a/2")}
    results = finalize.finalize_accum(accum)
    assert results["outgoing_links"] == []
    assert results["social_profiles"][0]["pages"] == "1-2"
    assert results["social_profiles"][0]["last_seen"] == "2015-01"


def test_two_readings_of_one_tracker_put_their_captures_together():
    def item(**k):
        return {"first_seen": "2014-01", "last_seen": "2015-01", **k}
    results = {
        "analytics_trackers": [item(type="GTM", id="GTM-AB12", occurrences=3, pages="4-6", source_page_id=4,
                                    source_url="https://web.archive.org/web/4/x")],
        "analytics_ids": [item(platform="gtm", id_value="GTM-AB12", occurrences=3, pages="2,5-6", source_page_id=2,
                               source_url="https://web.archive.org/web/2/x"),
                          item(platform="matomo", id_value="7", occurrences=1, pages="9", source_page_id=9,
                               source_url="https://web.archive.org/web/9/x")],
    }
    finalize.merge_analytics_ids(results)
    merged, alone = results["analytics_trackers"]
    assert (merged["pages"], merged["occurrences"], merged["source_page_id"]) == ("2,4-6", 4, 2)
    assert merged["source_url"].endswith("/2/x")
    assert alone["pages"] == "9"


CC = "https://index.commoncrawl.org/CC-MAIN-2018-05-index?url=x&output=json&from={0}&to={0}"


def _cc_page(ts: str, url: str, body: str) -> dict:
    page = page_of(ts, url, body)
    return {**page, "source": "commoncrawl", "source_url": CC.format(page["timestamp"])}


def test_two_archives_share_one_numbering():
    wb, cc = finalize.new_accum(), finalize.new_accum()
    for page in (page_of("2016", f"https://www.{D}/", JANE), page_of("2020", f"https://www.{D}/b", JANE)):
        finalize.process_page(page, D, wb, None)
    for page in (_cc_page("2018", f"https://www.{D}/", f"{JANE} {BOB}"), _cc_page("2014", f"https://www.{D}/c", JANE)):
        finalize.process_page(page, D, cc, None)
    # A Common Crawl capture that could not be read still names its host.
    finalize.mine_subdomains([{**page_of("2013", f"https://vieux.{D}/"), "html": None, "source": "commoncrawl"}],
                             D, cc, None)
    accum = sources.merge_accums(wb, cc)
    results, table = finalize.finalize_accum(accum), finalize.capture_table(accum)
    assert [row[0][:4] for row in table] == ["2014", "2016", "2018", "2020"]
    # Only what cannot be worked out has its address written down.
    assert [row[2] for row in table] == [CC.format("20140000000000"), None, CC.format("20180000000000"), None]
    jane, bob = _one(results, "emails", value=JANE), _one(results, "emails", value=BOB)
    assert jane["pages"] == "1-4" and bob["pages"] == "3"
    assert jane["source_url"] == table[0][2] and bob["source_url"] == table[2][2]
    assert jane["sources"] == {
        "wayback": {"first_seen": "2016-00", "last_seen": "2020-00", "occurrences": 2},
        "commoncrawl": {"first_seen": "2014-00", "last_seen": "2018-00", "occurrences": 2}}
    assert bob["sources"] == {"commoncrawl": {"first_seen": "2018-00", "last_seen": "2018-00", "occurrences": 1}}
    old = _one(results, "subdomains", value=f"vieux.{D}")
    assert list(old["sources"]) == ["commoncrawl"] and "pages" not in old


# --- the runs --------------------------------------------------------------------

@pytest.mark.parametrize("seen,text", [("", ""), ("0", ""), ("1", "1"), ("1111", "1-4"), ("0110100", "2-3,5"),
                                       ("111101001111", "1-4,6,9-12")])
def test_runs_are_written_and_read_back(seen, text):
    assert runs(seen) == text
    numbers = [i + 1 for i, bit in enumerate(seen) if bit == "1"]
    assert [n for a, b in spans_of(text) for n in range(a, b + 1)] == numbers
    assert count_pages(text) == len(numbers) and last_page(text) == (numbers[-1] if numbers else None)


def test_the_union_of_two_lists_of_runs():
    assert union_pages("1-3,9", "4,8-12,20") == "1-4,8-12,20"
    assert union_pages(None, "2") == union_pages("2", "") == "2"


@pytest.mark.parametrize("bad", [None, 7, "", "a-b", "-", "3-", "٣"])
def test_a_list_that_cannot_be_read_gives_nothing_or_what_it_can(bad):
    assert isinstance(count_pages(bad), int)
    assert capture_address([["20120101000000"]], 1) is None
    assert capture_address("x", 1) is None and capture_address([], 0) is None
