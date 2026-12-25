"""A value is "removed" only when every page that carried it was archived
again later and read without it, with nothing more recent left unread.

The report used to call every value whose last_seen came before the scan's
last month "disappeared". On the demo scan that was 34 values out of 46,
among them a security@ mailbox still on its page two months before the end:
its page had simply not been archived since. These tests pin the stricter
rule that replaced it (services/extractor/presence.py), on pages that are all
there is; test_presence_proved.py runs it on a scan and its index.
"""
from services.extractor.finalize import extract_all


def _page(path: str, ts: str, body: str) -> dict:
    url = f"https://www.acme-atelier.fr{path}"
    return {"url": url, "timestamp": ts, "html": f"<html><body>{body}</body></html>",
            "source_url": f"https://web.archive.org/web/{ts}/{url}"}


def _email(result: dict, value: str) -> dict:
    return next(e for e in result["emails"] if e["value"] == value)


def test_value_dropped_from_a_later_capture_of_its_page_is_removed():
    r = extract_all([
        _page("/contact", "20150101120000", "jane.doe@acme-atelier.fr"),
        _page("/contact", "20180101120000", "nothing here"),
    ], "acme-atelier.fr")
    assert _email(r, "jane.doe@acme-atelier.fr")["presence"] == "removed"


def test_page_never_archived_again_still_shows_the_value():
    r = extract_all([
        _page("/contact", "20150101120000", "jane.doe@acme-atelier.fr"),
        _page("/about", "20200101120000", "other text"),
    ], "acme-atelier.fr")
    jane = _email(r, "jane.doe@acme-atelier.fr")
    # On the last capture of its page: said with the date of that capture.
    assert (jane["presence"], jane["presence_at"], jane["proof"]) == ("quiet", "2015-01-01", 1)


def test_value_still_on_its_last_capture_is_present():
    r = extract_all([
        _page("/contact", "20150101120000", "jane.doe@acme-atelier.fr"),
        _page("/contact", "20180101120000", "jane.doe@acme-atelier.fr"),
    ], "acme-atelier.fr")
    jane = _email(r, "jane.doe@acme-atelier.fr")
    assert (jane["presence"], jane["presence_at"], jane["proof"]) == ("present", "2018-01-01", 2)


def test_removed_needs_every_page_that_carried_it():
    # Dropped from /contact, but /team was never archived after carrying it.
    r = extract_all([
        _page("/contact", "20150101120000", "jane.doe@acme-atelier.fr"),
        _page("/team", "20160101120000", "jane.doe@acme-atelier.fr"),
        _page("/contact", "20180101120000", "nothing here"),
    ], "acme-atelier.fr")
    # Last seen on a page nobody captured since: that is what can be said.
    assert _email(r, "jane.doe@acme-atelier.fr")["presence"] == "quiet"


def test_a_page_the_archive_forgot_does_not_keep_a_value_there():
    # On every page until the site was rebuilt; one page was never captured
    # again, two years before the others lost it.
    r = extract_all([
        _page("/old", "20150101120000", "jane.doe@acme-atelier.fr"),
        _page("/contact", "20150101120000", "jane.doe@acme-atelier.fr"),
        _page("/contact", "20161201120000", "jane.doe@acme-atelier.fr"),
        _page("/contact", "20170301120000", "a new site"),
        _page("/", "20200101120000", "a new site"),
    ], "acme-atelier.fr")
    jane = _email(r, "jane.doe@acme-atelier.fr")
    assert (jane["presence"], jane["presence_at"], jane["quiet_pages"]) == ("removed", "2017-03-01", 1)


def test_pages_arriving_out_of_order_are_judged_by_date():
    # The scraper hands pages over as they download, not by date.
    r = extract_all([
        _page("/contact", "20180101120000", "nothing here"),
        _page("/contact", "20150101120000", "jane.doe@acme-atelier.fr"),
    ], "acme-atelier.fr")
    assert _email(r, "jane.doe@acme-atelier.fr")["presence"] == "removed"


def test_a_page_that_failed_to_download_proves_nothing():
    failed = _page("/contact", "20180101120000", "")
    failed["html"] = None
    r = extract_all([
        _page("/contact", "20150101120000", "jane.doe@acme-atelier.fr"),
        failed,
    ], "acme-atelier.fr")
    jane = _email(r, "jane.doe@acme-atelier.fr")
    assert (jane["presence"], jane["presence_at"], jane["unread"]) == ("unread", "2015-01-01", 1)


def test_bookkeeping_never_reaches_the_report():
    r = extract_all([
        _page("/contact", "20150101120000", "jane.doe@acme-atelier.fr"),
        _page("/contact", "20180101120000", "nothing here"),
    ], "acme-atelier.fr")
    for cat, items in r.items():
        if not isinstance(items, list):
            continue
        for it in items:
            assert not [k for k in it if k.startswith("_")], cat
