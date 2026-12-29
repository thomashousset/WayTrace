"""Is a value still there: the state, its date, and the capture that proves it.

A report said "removed" of a value still online, because the captures that
showed it had been left out of the selection as identical, or had simply not
been read; and it said nothing at all of values the index could settle (their
page answers 404 since, or its very last capture shows them). The index is in
memory: services/extractor/presence.py now judges each value on it.

These tests run the real pipeline, from the index to the report: the real
selection, scraper, extraction and URL inventory. Only the index answer and
the HTTP session are stood in for, and what the scraper asks is counted.
"""
from __future__ import annotations

import hashlib
import time

import pytest

from models import ScanConfig
from routers import scan as scan_module
from services import cdx, scraper, site_files, url_inventory
from services.extractor.captures import Capture, capture_address
from services.extractor.finalize import extract_all, merge_analytics_ids
from services.extractor.presence import Judge, merge_presence
from tests.fake_archive import FakeArchive, FakeResponse, quiet_scraper, run_virtual

D = "acme-atelier.fr"
W = f"https://www.{D}"
JANE = f"jane.doe@{D}"


def cap(day: str, url: str, body: str = "", status: str = "200", mime: str = "text/html", answer=None,
        digest: str | None = None) -> dict:
    """A capture: its row in the index, and what the archive gives for it."""
    html = f"<html><body><p>{body}</p></body></html>"
    return {"timestamp": day + "120000", "url": url, "status": status, "mimetype": mime,
            "digest": digest or hashlib.sha1(html.encode()).hexdigest(), "_html": html, "_answer": answer}


def _rows(caps: list[dict]) -> list[dict]:
    return [{k: v for k, v in c.items() if k[0] != "_"} for c in caps]


@pytest.fixture
def scan(monkeypatch, tmp_path):
    """scan(captures, selected=None, index=..., **config) -> (results, job
    fields, addresses asked of the archive)."""
    monkeypatch.setattr(cdx, "_CACHE_DIR", tmp_path / "cdx")

    def run(caps, selected=None, cached=True, **config):
        by = {(c["timestamp"], c["url"]): c for c in caps}

        def plan(_number, url):
            timestamp, original = url.split("/web/", 1)[1].split("id_/", 1)
            c = by.get((timestamp, original))
            if c is None:
                return FakeResponse(404)
            return c["_answer"] or FakeResponse(200, {"Content-Type": "text/html"}, c["_html"].encode())

        # As services/cdx.py answers: the usable captures, the ones that
        # repeat an earlier one, and the inventory of every row.
        rows = _rows(caps)
        usable = [r for r in rows if r["status"] == "200" and r["mimetype"] == "text/html"]
        index = {"snapshots": usable, "total_found": len(usable), "revisits": cdx._revisits(rows), "files": site_files.rows_of(rows),
                 "urls_packed": url_inventory.build_packed(D, rows, 10_000)}

        async def fetch(_domain, **_options):
            assert selected is None, "a scan handed its captures asked for the index"
            return index
        if selected is not None and cached:
            cdx._save_cache_sync(D, index)      # the scope page has read it

        saved: dict = {}

        class Store:
            async def update_job(self, _id, **fields):
                saved.update(fields)

            async def get_job(self, _id):
                return {}

        async def nothing(*_a, **_k):
            return 0
        with monkeypatch.context() as mp:
            quiet_scraper(mp)
            archive = FakeArchive(plan).install(mp, scraper)
            mp.setattr(scan_module, "store", Store())
            mp.setattr(scan_module, "fetch_cdx_snapshots", fetch)
            mp.setattr(scan_module, "hash_favicons", nothing)
            wanted = None if selected is None else [{"timestamp": c["timestamp"], "url": c["url"]} for c in selected]

            async def main(_loop):
                await scan_module._scan_pipeline("job", D, time.time(), ScanConfig(**config) if config else None,
                                                 selected_snapshots=wanted)
            run_virtual(mp, main)
        assert saved["status"] == "completed"
        return saved["results"], saved, [url for _t, url in archive.sent]
    return run


def _jane(results: dict) -> dict:
    return next(e for e in results["emails"] if e["value"] == JANE)


def _said(item: dict) -> tuple:
    return item.get("presence"), item.get("presence_at")


OTHER = cap("20240610", W + "/actu", "autre page")
YEARS = [cap(f"{y}0601", W + "/contact", JANE) for y in range(2012, 2025)]


# --- captures left out for having the same content ----------------------------------

def test_a_page_unchanged_for_twelve_years_was_seen_until_the_last(scan):
    results, job, sent = scan([*YEARS, OTHER])
    jane = _jane(results)
    assert _said(jane) == ("present", "2024-06-01")
    assert (jane["first_seen"], jane["last_seen"], jane["occurrences"]) == ("2012-06", "2024-06", 13)
    # Two pages asked for, as before: the other twelve have the same digest.
    assert len(sent) == 2 and job["meta"]["pages_scraped"] == 2 and job["meta"]["pages_same_content"] == 12
    assert len(job["pages"]) == 14 and jane["pages"] == "1-13"
    assert capture_address(job["pages"], jane["proof"]) == f"https://web.archive.org/web/20240601120000/{W}/contact"
    assert job["meta"]["last_read"] == "2024-06-10"


def test_a_value_taken_off_then_put_back_is_there(scan):
    results, _, sent = scan([YEARS[0], cap("20140601", W + "/contact", "travaux"), *YEARS[4:], OTHER])
    assert _said(_jane(results)) == ("present", "2024-06-01") and len(sent) == 3


def test_the_last_sighting_is_that_of_the_last_identical_capture(scan):
    results, job, _ = scan([*YEARS[:-1], cap("20240601", W + "/contact", "nouvelle page"), OTHER])
    jane = _jane(results)
    assert jane["last_seen"] == "2023-06" and _said(jane) == ("removed", "2024-06-01")
    assert capture_address(job["pages"], jane["proof"]).endswith(f"/20240601120000/{W}/contact")


def test_a_capture_the_index_only_calls_a_repetition_counts_by_its_digest(scan):
    # Wayback stores an unchanged page once and notes the later visits: no
    # status, no type, the digest of the first.
    first = cap("20180601", W + "/contact", JANE)
    again = cap("20230601", W + "/contact", status="-", mime="warc/revisit", digest=first["digest"])
    results, _, sent = scan([first, again, OTHER])
    assert _said(_jane(results)) == ("quiet", "2023-06-01") and len(sent) == 2
    # Of a content nobody read, it is one more unread capture.
    unknown = cap("20230601", W + "/contact", status="-", mime="warc/revisit", digest="Z" * 32)
    jane = _jane(scan([first, unknown, OTHER])[0])
    assert _said(jane) == ("unread", "2018-06-01") and jane["unread"] == 1


def test_what_an_address_says_is_not_said_by_a_copy_of_the_page_elsewhere(scan):
    """A host known by the address of its captures, and a token written in one,
    are not in the content two captures share. vieux.acme-atelier.fr, gone
    since 2014, was "last seen in 2023", on a capture of the new site."""
    token = ("eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIxMjM0NTY3ODkwIiwibmFtZSI6IkpvaG4gRG9lIn0"
             ".SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c")
    old = f"http://vieux.{D}"
    caps = [cap("20120601", old + "/", JANE), cap("20140601", old + ":80/", JANE), cap("20230601", W + "/", JANE),
            cap("20130601", W + f"/reset?t={token}", "nouveau"), cap("20130901", W + f"/reset?t={token}", "nouveau"),
            cap("20220601", W + "/reset?t=1", "nouveau")]
    results, job, sent = scan(caps)
    assert len(sent) == 2 and job["meta"]["pages_same_content"] == 4
    host, = [s for s in results["subdomains"] if s["value"] == f"vieux.{D}"]
    assert (host["first_seen"], host["last_seen"], host["occurrences"], host["pages"]) == ("2012-06", "2014-06", 2, "1,4")
    found, = results["jwt_tokens"]
    assert (found["first_seen"], found["last_seen"], found["pages"]) == ("2013-06", "2013-09", "2-3")
    # What the page itself says is on all of them.
    assert _jane(results)["pages"] == "1,4,6"


def test_two_captures_without_a_digest_are_not_the_same_page(scan):
    """"-" is how the index says that it has none: two of them were taken for
    one content, and an address seen in 2012 was "still there" in 2023, on
    the word of a capture nobody read and that no longer shows it."""
    caps = [cap("20120601", W + "/contact", JANE, digest="-"), cap("20230601", W + "/contact", "nouvelle page", digest="-"),
            cap("20230601", f"https://{D}/contact", "parking", digest="-"), OTHER]
    results, job, _ = scan(caps)
    jane = _jane(results)
    assert job["meta"]["pages_same_content"] == 0
    assert (jane["last_seen"], jane["pages"]) == ("2012-06", "1") and _said(jane) == ("unread", "2012-06-01")
    # One capture nobody read, not two: nothing says the bare domain is the same site.
    assert jane["unread"] == 1


def test_what_was_not_asked_for_does_not_count_as_read(scan):
    results, job, _ = scan([*YEARS, OTHER], date_to="2015-12")
    jane = _jane(results)
    # The later captures are known to exist, and were not to be looked at.
    assert jane["last_seen"] == "2015-06" and jane["pages"] == "1-4"
    assert _said(jane) == ("unread", "2015-06-01") and jane["unread"] == 9
    assert job["meta"]["last_read"] == "2015-06-01"


# --- captures nobody read ----------------------------------------------------------

def test_a_value_missing_when_its_page_was_last_read_is_removed_the_captures_since_beside_it(scan):
    """It was "not read again", and its sentence said it was missing when its
    page was last read: removed, with the captures nobody read since."""
    caps = [cap("20150101", W + "/contact", JANE), cap("20180101", W + "/contact", "rien"),
            cap("20210101", W + "/contact", "x"), cap("20240101", W + "/contact", "y"), OTHER]
    jane = _jane(scan(caps)[0])
    assert _said(jane) == ("removed", "2018-01-01") and "unread" not in jane
    results, job, _ = scan(caps, selected=[caps[0], caps[1], OTHER])
    jane = _jane(results)
    # Absent at the last reading, and two captures since were not read.
    assert _said(jane) == ("removed", "2018-01-01") and jane["unread"] == 2
    assert capture_address(job["pages"], jane["proof"]).endswith(f"/20180101120000/{W}/contact")
    # Read again later and missing then too: dated by the first reading without it.
    results, _, _ = scan(caps, selected=[caps[0], caps[1], caps[2], OTHER])
    jane = _jane(results)
    assert _said(jane) == ("removed", "2018-01-01") and jane["unread"] == 1


def test_the_captures_said_not_read_beside_a_removal_are_those_after_its_day(scan):
    """"Missing on 2018-01-01. 1 later capture not read.": two after that day
    were not, one of them before the last reading. Either may show it back."""
    caps = [cap("20150101", W + "/contact", JANE), cap("20180101", W + "/contact", "rien"),
            cap("20200101", W + "/contact", "x"), cap("20220101", W + "/contact", "y"),
            cap("20240101", W + "/contact", "z"), OTHER]
    jane = _jane(scan(caps, selected=[caps[0], caps[1], caps[3], OTHER])[0])
    assert _said(jane) == ("removed", "2018-01-01") and jane["unread"] == 2


def test_a_value_shown_when_its_page_was_last_read_stays_unread(scan):
    caps = [cap("20150101", W + "/contact", JANE), cap("20180101", W + "/contact", JANE + " bis"),
            cap("20210101", W + "/contact", "x"), OTHER]
    jane = _jane(scan(caps, selected=[caps[0], caps[1], OTHER])[0])
    assert _said(jane) == ("unread", "2018-01-01") and jane["unread"] == 1


def test_a_scan_handed_its_captures_uses_the_index_the_scope_page_read(scan):
    # Read until a day of maintenance in 2014; the captures of 2015 to 2024
    # have the content of the first ones.
    down = cap("20141101", W + "/contact", "maintenance")
    caps = [*YEARS, down, OTHER]
    results, _, sent = scan(caps, selected=[YEARS[0], YEARS[2], down, OTHER])
    # Of the two captures that share a content, one is asked for.
    assert _said(_jane(results)) == ("present", "2024-06-01") and len(sent) == 3


def test_the_captures_of_an_address_left_out_of_the_selection_stay_out(scan):
    shop = cap("20200601", f"https://shop.{D}/contact", JANE)       # same path, same content
    results, job, _ = scan([*YEARS, shop, OTHER], selected=[YEARS[0], OTHER])
    assert not any("shop." in row[1] for row in job["pages"])
    assert _jane(results)["pages"] == "1-13"


def test_without_an_index_nothing_is_said(scan):
    caps = [cap("20150101", W + "/contact", JANE), cap("20180101", W + "/contact", JANE + " bis"), OTHER]
    results, job, _ = scan(caps, selected=caps, cached=False)
    jane = _jane(results)
    assert not {"presence", "presence_at", "proof", "unread"} & set(jane)
    assert jane["pages"] == "1-2"
    # Nor how much the archive holds: "3 of 3 archived pages" counted the choice.
    assert job["meta"]["total_snapshots_found"] is None and job["meta"]["snapshots_analyzed"] == 3


@pytest.mark.parametrize("answer", [FakeResponse(404), None])
def test_a_capture_the_archive_does_not_give_is_unread(scan, answer):
    lost = cap("20200101", W + "/contact", "x", answer=FakeResponse(404))
    jane = _jane(scan([cap("20150101", W + "/contact", JANE), lost, OTHER])[0])
    assert _said(jane) == ("unread", "2015-01-01") and jane["unread"] == 1


# --- pages that are gone -------------------------------------------------------------

@pytest.mark.parametrize("status", ["404", "410"])
def test_a_page_that_answers_otherwise_since_is_gone(scan, status):
    caps = [cap("20150101", W + "/contact", JANE), cap("20180101", W + "/contact", status=status),
            cap("20200101", W + "/contact", status=status), OTHER]
    jane = _jane(scan(caps)[0])
    assert _said(jane) == ("page_gone", "2018-01-01")
    # Nobody read that capture: the proof is its address.
    assert jane["proof"] == f"https://web.archive.org/web/20180101120000/{W}/contact"
    assert "unread" not in jane


def test_a_page_moved_to_the_same_address_with_a_slash_is_not_gone(scan):
    caps = [cap("20150101", W + "/contact", JANE), cap("20180101", W + "/contact", status="301"),
            cap("20190101", W + "/contact/", JANE + " toujours"), OTHER]
    assert _said(_jane(scan(caps)[0])) == ("quiet", "2019-01-01")


def test_a_redirect_from_its_own_address_is_no_proof_it_went(scan):
    """The index keeps one capture a month: the redirect of /contact to
    /contact/, not the page it leads to, captured the same second."""
    caps = [cap("20150101", W + "/contact", JANE),
            *(cap(f"{y}0101", W + "/contact", status="301") for y in (2018, 2020, 2024)), OTHER]
    assert _said(_jane(scan(caps)[0])) == ("quiet", "2015-01-01")


def test_a_page_moved_to_https_whose_https_captures_the_index_left_out_is_not_gone(scan):
    http = f"http://www.{D}/contact"
    caps = [*(cap(f"{y}0601", http, JANE) for y in (2014, 2015, 2016)),
            *(cap(f"{y}0601", http, status="301") for y in range(2018, 2025)), OTHER]
    jane = _jane(scan(caps)[0])
    assert _said(jane) == ("quiet", "2016-06-01") and jane["last_seen"] == "2016-06"


def test_a_page_redirected_then_not_found_is_gone_from_the_not_found(scan):
    caps = [cap("20150101", W + "/contact", JANE), cap("20180101", W + "/contact", status="301"),
            cap("20200101", W + "/contact", status="404"), OTHER]
    jane = _jane(scan(caps)[0])
    assert _said(jane) == ("page_gone", "2020-01-01")
    assert jane["proof"] == f"https://web.archive.org/web/20200101120000/{W}/contact"


def test_a_repeated_capture_of_the_address_with_a_slash_is_a_page_still_there(scan):
    """The index gives no status for a capture that repeats an earlier one.
    One of /contact/, two years after /contact answered 404, was left out of
    the question: the value was "gone since 2016", its page archived in 2018.
    It was missing from the page read in 2014: removed then."""
    results, _, _ = scan([cap("20120601", W + "/contact", JANE), cap("20140601", W + "/contact/", "autre"),
                          cap("20160601", W + "/contact", status="404"),
                          cap("20180601", W + "/contact/", mime="warc/revisit", status="-", digest="Z" * 32), OTHER])
    jane = _jane(results)
    assert _said(jane) == ("removed", "2014-06-01") and jane["unread"] == 1


def test_a_captcha_known_by_its_script_alone_is_seen_each_time(scan):
    """It was written down once a scan: on the next capture of its page it was
    "removed", its script still there."""
    script = "<script src='https://challenges.cloudflare.com/turnstile/v0/api.js'></script>"
    key = "<script src='https://challenges.cloudflare.com/turnstile/v0/api.js'></script><div data-sitekey='0x4AAAAAAADnPIDROrmt1Wwj'></div>"
    caps = [cap("20190101", W + "/contact", script), cap("20210101", W + "/devis", key),
            cap("20220101", W + "/contact", script + "x"), cap("20240601", W + "/contact", script + "y"), OTHER]
    found = {c["sitekey"]: c for c in scan(caps)[0]["captcha_providers"] if c["provider"] == "turnstile"}
    assert _said(found[""]) == ("present", "2024-06-01") and found[""]["pages"] == "1-4"


def test_an_error_that_may_pass_proves_nothing(scan):
    caps = [cap("20150101", W + "/contact", JANE), cap("20200101", W + "/contact", status="503"), OTHER]
    assert "presence" not in _jane(scan(caps)[0])


def test_the_password_of_an_address_is_masked_in_the_proof(scan):
    url = f"https://admin:hunter2secret@www.{D}/contact"
    results, job, _ = scan([cap("20150101", url, JANE), cap("20180101", url, status="404"), OTHER])
    jane = _jane(results)
    assert jane["presence"] == "page_gone" and "admin:****@" in jane["proof"]
    assert "hunter2secret" not in repr((results, job["pages"]))


# --- one value, several pages ----------------------------------------------------------

CONTACT, TEAM, LEGAL = W + "/contact", W + "/equipe", W + "/mentions"
GONE = [cap("20150101", CONTACT, JANE), cap("20170101", CONTACT, status="404")]
REMOVED = [cap("20140101", TEAM, JANE), cap("20190101", TEAM, "rien"), cap("20200101", TEAM, "rien du tout")]
UNREAD = [cap("20130101", LEGAL, JANE), cap("20210101", LEGAL, "x", answer=FakeResponse(404))]
THERE = [cap("20160101", W + "/", JANE)]


@pytest.mark.parametrize("caps,presence,at,unread", [
    (REMOVED, "removed", "2019-01-01", None),
    (REMOVED + GONE, "page_gone", "2017-01-01", None),
    (REMOVED + GONE + UNREAD, "unread", "2013-01-01", 1),
    (REMOVED + GONE + UNREAD + THERE, "quiet", "2016-01-01", None),
])
def test_the_page_that_keeps_the_question_open_decides(scan, caps, presence, at, unread):
    jane = _jane(scan([*caps, OTHER])[0])
    assert (*_said(jane), jane.get("unread")) == (presence, at, unread)


def test_a_page_read_without_it_after_the_others_went_dates_its_removal(scan):
    """/contact went in 2017, but /equipe showed the value until 2020 and was
    read without it in 2021: not "gone since 2017", last seen in 2020."""
    team = [cap("20200101", TEAM, JANE), cap("20210101", TEAM, "rien")]
    jane = _jane(scan([*GONE, *team, OTHER])[0])
    assert (*_said(jane), jane["last_seen"]) == ("removed", "2021-01-01", "2020-01")


def test_a_page_captured_once_does_not_keep_alive_what_the_others_dropped_later(scan):
    once = cap("20240110", W + "/?ref=blog", JANE)
    later = [p for page in ("/a", "/b") for p in (cap("20240301", W + page, JANE), cap("20240901", W + page, "rien"))]
    jane = _jane(scan([once, *later, OTHER])[0])
    assert (*_said(jane), jane["quiet_pages"]) == ("removed", "2024-09-01", 1)
    # Dropped from a page before it was last seen there, it is still there.
    earlier = [cap("20240110", W + "/", JANE), cap("20240901", W + "/", "rien")]
    assert _said(_jane(scan([cap("20240301", CONTACT, JANE), *earlier, OTHER])[0])) == ("present", "2024-03-01")


def test_a_page_nothing_can_be_said_of_forbids_removed(scan):
    closed = [cap("20160101", W + "/prive", JANE), cap("20190101", W + "/prive", status="403")]
    assert "presence" not in _jane(scan([*REMOVED, *closed, OTHER])[0])


def test_the_page_that_showed_it_last_is_not_spoken_over_by_one_forgotten_before(scan):
    """"There on the 27th" of a page never captured again, beside a value last
    seen on the 2nd of the next month on a page that has answered 403 since."""
    closed = [cap("20160301", W + "/prive", JANE), cap("20190101", W + "/prive", status="403")]
    forgotten = cap("20160201", W + "/plan", JANE)
    assert "presence" not in _jane(scan([forgotten, *closed, OTHER])[0])
    # Captured after that sighting, the forgotten page is the last word.
    later = cap("20160401", W + "/plan", JANE)
    assert _said(_jane(scan([later, *closed, OTHER])[0])) == ("quiet", "2016-04-01")


# --- the bare domain and www. ------------------------------------------------------------

def test_a_parking_page_on_the_bare_domain_says_nothing_of_www(scan):
    caps = [cap("20240510", W + "/", JANE), cap("20240520", f"https://{D}/", "domaine à vendre"), OTHER]
    assert _said(_jane(scan(caps)[0])) == ("present", "2024-05-10")


def test_the_two_are_one_site_once_they_served_the_same_page(scan):
    same = [cap("20200101", W + "/a", "une page"), cap("20200201", f"https://{D}/a", "une page")]
    caps = [cap("20240510", W + "/", JANE), cap("20240520", f"https://{D}/", "nouvel accueil"), *same, OTHER]
    assert _said(_jane(scan(caps)[0])) == ("removed", "2024-05-20")


def test_a_site_that_moved_from_one_to_the_other_is_followed(scan):
    caps = [cap("20150101", f"http://{D}/contact", JANE), cap("20200101", W + "/contact", "rien"), OTHER]
    assert _said(_jane(scan(caps)[0])) == ("removed", "2020-01-01")


def test_a_value_seen_later_on_the_other_form_is_not_removed(scan):
    same = [cap("20120101", W + "/a", "une page"), cap("20120201", f"https://{D}/a", "une page")]
    caps = [cap("20150101", W + "/contact", JANE), cap("20180101", f"https://{D}/contact", JANE + " bis"), *same, OTHER]
    assert _said(_jane(scan(caps)[0])) == ("quiet", "2018-01-01")


# --- where it appeared -------------------------------------------------------------------

def test_appeared_is_proved_by_an_earlier_reading_of_its_page(scan):
    jane = _jane(scan([cap("20120101", W + "/contact", "rien"), cap("20160101", W + "/contact", JANE), OTHER])[0])
    assert jane["appeared"] == "proved" and jane["first_seen"] == "2016-01"


def test_the_first_reading_of_a_page_proves_no_appearance(scan):
    caps = [cap("20120101", W + "/", "accueil"), cap("20160101", W + "/contact", JANE), OTHER]
    assert "appeared" not in _jane(scan(caps)[0])


def test_a_page_cut_short_proves_no_appearance():
    pages = [{"timestamp": "20120101000000", "url": W + "/contact", "html": "<p>x", "truncated": "transfer"},
             {"timestamp": "20160101000000", "url": W + "/contact", "html": f"<p>{JANE}</p>"}]
    jane = _jane(extract_all(pages, D))
    assert "appeared" not in jane and "appeared_after" not in jane


# --- after which reading it appeared ------------------------------------------------------

def _window(results: dict, job: dict) -> tuple:
    """(appeared_after, its capture, the first capture that shows it)."""
    jane = _jane(results)
    after = jane.get("appeared_after")
    return after, after and job["pages"][after - 1][:2], job["pages"][jane["source_page_id"] - 1][:2]


def test_the_reading_before_it_is_the_one_it_appeared_after(scan):
    results, job, _ = scan([cap("20110302", W + "/contact", "rien"), cap("20120823", W + "/contact", JANE), OTHER])
    assert _jane(results)["appeared"] == "proved"
    assert _window(results, job) == (1, ["20110302120000", W + "/contact"], ["20120823120000", W + "/contact"])


def test_of_several_readings_without_it_the_latest_and_of_its_own_page(scan):
    caps = [cap("20100101", W + "/contact", "a"), cap("20110101", W + "/contact", "b"), cap("20110601", W + "/actu", "c"),
            cap("20120101", W + "/contact", "d"), cap("20111201", W + "/equipe", "e"), cap("20140101", W + "/contact", JANE), OTHER]
    results, job, _ = scan(caps)
    assert _window(results, job) == (5, ["20120101120000", W + "/contact"], ["20140101120000", W + "/contact"])


def test_a_value_on_the_first_reading_of_its_page_has_no_window(scan):
    jane = _jane(scan([cap("20120101", W + "/contact", JANE), cap("20140101", W + "/contact", JANE + " bis"), OTHER])[0])
    assert "appeared" not in jane and "appeared_after" not in jane


def test_the_bare_domain_read_before_the_site_moved_to_www_counts(scan):
    caps = [cap("20150101", f"http://{D}/contact", "rien"), cap("20200101", W + "/contact", JANE), OTHER]
    results, job, _ = scan(caps)
    assert _window(results, job) == (1, ["20150101120000", f"http://{D}/contact"], ["20200101120000", W + "/contact"])


def test_a_parking_page_on_the_bare_domain_is_no_reading_of_www(scan):
    caps = [cap("20120101", W + "/a", "une page"), cap("20140101", f"https://{D}/", "domaine à vendre"),
            cap("20160101", W + "/", JANE), OTHER]
    jane = _jane(scan(caps)[0])
    assert "appeared" not in jane and "appeared_after" not in jane


def test_only_a_reading_of_the_wayback_machine_is_the_one_before():
    """On a scan of both archives, as for presence: what Common Crawl read
    proves nothing of what a page lacked, what the Wayback Machine read does,
    a value first seen by Common Crawl included."""
    def judge(*archives):
        rows = [Capture(f"201{i}0101000000", W + "/contact", archive=name, whole=True,
                        address=None if name == "wayback" else f"https://index.commoncrawl.org/x?from=201{i}0101000000")
                for i, name in enumerate(archives)]
        return Judge(rows, None)("01")
    assert judge("wayback", "commoncrawl") == {"appeared": "proved", "appeared_after": 1}
    assert judge("commoncrawl", "wayback") == {}


def test_a_screen_of_an_anti_robot_service_is_not_the_reading_before(scan):
    caps = [cap("20100101", W + "/contact", "rien"), cap("20120101", W + "/contact", "Just a moment..."),
            cap("20140101", W + "/contact", JANE), OTHER]
    results, job, _ = scan(caps)
    assert job["meta"]["pages_inconclusive"]
    assert _window(results, job)[:2] == (1, ["20100101120000", W + "/contact"])


# --- two entries that are one value ----------------------------------------------------------

def test_a_profile_taken_out_of_the_links_is_judged_too(scan):
    link = '<a href="https://www.pinterest.com/acmeatelier/">p</a>'
    results, _, _ = scan([cap("20120101", W + "/a", link), cap("20150101", W + "/a", "rien"), OTHER])
    profile, = [p for p in results["social_profiles"] if p["platform"] == "pinterest"]
    assert _said(profile) == ("removed", "2015-01-01") and profile["pages"] == "1"


def _state(name, at, proof=1, **more):
    return {"presence": name, "presence_at": at, "proof": proof, **more}


@pytest.mark.parametrize("mine,theirs,said", [
    (_state("removed", "2015-01-01"), _state("removed", "2018-01-01", 7), _state("removed", "2018-01-01", 7)),
    (_state("removed", "2018-01-01"), _state("present", "2016-01-01", 5), _state("present", "2016-01-01", 5)),
    (_state("page_gone", "2018-01-01"), _state("unread", "2016-01-01", 5, unread=3),
     _state("unread", "2016-01-01", 5, unread=3)),
    (_state("unread", "2016-01-01", 5, unread=3), _state("present", "2015-01-01", 2), _state("present", "2015-01-01", 2)),
    (_state("removed", "2018-01-01"), {}, {}),
    ({}, _state("page_gone", "2018-01-01"), {}),
    ({"presence": "removed"}, {"presence": "removed"}, {"presence": "removed"}),
    # Unless the other saw it later.
    (_state("present", "2016-01-01", 5, last_seen="2016-01"), _state("removed", "2019-01-01", 7, last_seen="2018-11"),
     _state("removed", "2019-01-01", 7, last_seen="2016-01")),
    (_state("page_gone", "2013-03-16", last_seen="2012-09"), _state("removed", "2019-01-15", 7, last_seen="2018-11"),
     _state("removed", "2019-01-15", 7, last_seen="2012-09")),
    (_state("page_gone", "2013-03-16", last_seen="2018-11"), _state("removed", "2019-01-15", 7, last_seen="2012-09"),
     _state("page_gone", "2013-03-16", last_seen="2018-11")),
])
def test_two_judgements_of_one_value_make_one(mine, theirs, said):
    merge_presence(mine, theirs)
    assert mine == said


def test_a_tracker_last_seen_on_a_page_nobody_archived_since_is_not_removed(scan):
    """One extractor reads the id in the settings of the tag, the other in its
    address too. The second page was seen by the second only: "removed" said
    the first, and it won over the page that still showed the tag two years
    later, when nobody came back."""
    tag = "<script>h._hjSettings={hjid:1234567,hjsv:6}</script>"
    script = "<script src='https://static.hotjar.com/c/hotjar-1234567.js?sv=6'></script>"
    results, _, _ = scan([cap("20120601", W + "/", tag), cap("20140601", W + "/", "sans"),
                          cap("20160601", W + "/devis", script), OTHER])
    one, = [t for t in results["analytics_trackers"] if t["id"] == "1234567"]
    assert _said(one) == ("quiet", "2016-06-01") and one["pages"] == "1,3"
    # The other way round, the page that showed it last decides.
    results, _, _ = scan([cap("20120601", W + "/devis", script), cap("20160601", W + "/", tag),
                          cap("20180601", W + "/", "sans"), OTHER])
    one, = [t for t in results["analytics_trackers"] if t["id"] == "1234567"]
    assert _said(one) == ("removed", "2018-06-01")


def test_a_tracker_two_extractors_read_keeps_the_state_of_both():
    def item(**k):
        return {"first_seen": "2014-01", "last_seen": "2015-01", "occurrences": 2, **k}
    results = {"analytics_trackers": [item(type="GTM", id="GTM-AB12", pages="4-5", source_page_id=4,
                                           appeared="proved", appeared_after=2, **_state("removed", "2016-01-01", 8))],
               "analytics_ids": [item(platform="gtm", id_value="GTM-AB12", pages="3,9", source_page_id=3,
                                      **_state("present", "2017-01-01", 9))]}
    merge_analytics_ids(results)
    one, = results["analytics_trackers"]
    assert _said(one) == ("present", "2017-01-01") and one["proof"] == 9 and one["pages"] == "3-5,9"
    # First seen on a capture where its appearance is not proved.
    assert "appeared" not in one and "appeared_after" not in one


@pytest.mark.parametrize("ours_first", [True, False])
def test_a_tracker_two_extractors_read_keeps_the_window_of_its_first_capture(ours_first):
    def item(page, **k):
        return {"first_seen": "2014-01", "last_seen": "2015-01", "occurrences": 1, "pages": str(page), "source_page_id": page,
                "appeared": "proved", "appeared_after": page - 1, **k}
    results = {"analytics_trackers": [item(4 if ours_first else 6, type="GTM", id="GTM-AB12")],
               "analytics_ids": [item(6 if ours_first else 4, platform="gtm", id_value="GTM-AB12")]}
    merge_analytics_ids(results)
    one, = results["analytics_trackers"]
    assert (one["source_page_id"], one["appeared"], one["appeared_after"]) == (4, "proved", 3)
