"""Per-page limits of the extractor, and how a page reports that one cut.

One archived page must not decide how long a scan runs or how much it stores:
the regexes read a bounded text, a page adds a bounded number of values to a
category, and past its time budget the remaining categories are skipped, the
leaks having run first. None of it may be silent: the page carries what was
cut in ``page["extraction"]``.

Time is never waited for here: the guard's clock is replaced by a counter.
"""
from __future__ import annotations

import json
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from services.extractor import (  # noqa: E402
    extract, finalize, guards, new_accum, process_page, summarize_extraction_limits,
)
from tests import extractor_corpus  # noqa: E402

DOMAIN = "acme-corp.fr"
JWT = ("eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0."
       "SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c")


def _page(html: str, name: str = "p", ts: str = "20230412101500") -> dict:
    return {"html": html, "url": f"https://www.{DOMAIN}/{name}", "timestamp": ts}


def _run(html: str, cat_set=None, accum=None):
    accum = new_accum() if accum is None else accum
    page = _page(html)
    assert process_page(page, DOMAIN, accum, cat_set, {}) is True
    return page, accum


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock(monkeypatch):
    fake = FakeClock()
    monkeypatch.setattr(guards, "_clock", fake)
    return fake


# ---------------------------------------------------------------------------
# An ordinary page
# ---------------------------------------------------------------------------

def test_an_ordinary_page_reports_nothing():
    for name, html in extractor_corpus.build(scale=0.02).items():
        page, _ = _run(html)
        assert "extraction" not in page, name


def test_a_stale_report_does_not_survive_a_clean_read():
    page = _page("<p>contact@acme-corp.fr</p>")
    page["extraction"] = {"truncated": True}
    process_page(page, DOMAIN, new_accum(), None, {})
    assert "extraction" not in page


# ---------------------------------------------------------------------------
# Size of the text the regexes read
# ---------------------------------------------------------------------------

def test_default_limits():
    assert guards.MAX_REGEX_TEXT_CHARS == 2_000_000
    assert guards.MAX_NEW_VALUES_PER_CATEGORY == 5_000
    assert guards.PAGE_TIME_BUDGET_SECONDS == 5.0
    assert guards.PAGE_TIME_BUDGET_SECONDS_PER_MB == 5.0


def test_regexes_stop_at_the_limit_and_the_page_says_so(monkeypatch):
    monkeypatch.setattr(guards, "MAX_REGEX_TEXT_CHARS", 3_000)
    html = (
        "<html><body><p>early.bird@acme-corp.fr AKIAIOSFODNN7ABCDEFG</p>"
        + "<p>" + "lorem ipsum " * 400 + "</p>"
        + f'<p>late.comer@acme-corp.fr {JWT}</p><a href="/late/link">x</a>'
        + "</body></html>"
    )
    assert len(html) > 3_000
    page, accum = _run(html)
    assert set(accum["emails"]) == {"early.bird@acme-corp.fr"}
    assert list(accum["api_keys"]) == ["AKIAIOSFODNN7ABCDEFG"]
    # The JWT sits past the limit too: it is read from the page as downloaded,
    # under the same limit.
    assert accum["jwt_tokens"] == {}
    # The DOM extractors are not concerned: they read the whole tree.
    assert "/late/link" in accum["endpoints"]
    assert page["extraction"] == {
        "truncated": True, "partial": False, "skipped_categories": [], "dropped_values": {},
    }


def test_a_page_at_the_limit_is_not_reported(monkeypatch):
    html = "<html><body><p>a@acme-corp.fr</p></body></html>"
    monkeypatch.setattr(guards, "MAX_REGEX_TEXT_CHARS", len(html))
    page, accum = _run(html)
    assert "a@acme-corp.fr" in accum["emails"] and "extraction" not in page


def test_an_oversized_inline_script_is_read_up_to_the_limit(monkeypatch):
    monkeypatch.setattr(guards, "MAX_REGEX_TEXT_CHARS", 2_000)
    script = 'var a="https://api.acme-corp.fr/v1/first";' + "x=1;" * 800 + 'var b="https://api.acme-corp.fr/v1/second";'
    page, accum = _run(f"<html><body><script>{script}</script></body></html>")
    urls = {u["url"] for u in accum["js_urls"].values()}
    assert "https://api.acme-corp.fr/v1/first" in urls and "https://api.acme-corp.fr/v1/second" not in urls
    assert page["extraction"]["truncated"] is True


# ---------------------------------------------------------------------------
# Values one page may add to a category
# ---------------------------------------------------------------------------

def _mailboxes(n: int, start: int = 0) -> str:
    return "<html><body>" + " ".join(f"agent{i:05d}@acme-corp.fr" for i in range(start, start + n)) + "</body></html>"


def test_a_page_adds_a_bounded_number_of_values_per_category(monkeypatch):
    monkeypatch.setattr(guards, "MAX_NEW_VALUES_PER_CATEGORY", 10)
    page, accum = _run(_mailboxes(50))
    # The first ones met are the ones kept.
    assert list(accum["emails"]) == [f"agent{i:05d}@acme-corp.fr" for i in range(10)]
    assert page["extraction"] == {
        "truncated": False, "partial": False, "skipped_categories": [], "dropped_values": {"emails": 40},
    }
    # What is kept is a normal entry, with its source page.
    entry = finalize.finalize_accum(accum)["emails"][0]
    assert entry["value"] == "agent00000@acme-corp.fr" and entry["pages"] == "1"
    assert entry["occurrences"] == 1 and entry["source_url"].endswith("/p")


def test_the_cap_counts_new_values_only(monkeypatch):
    monkeypatch.setattr(guards, "MAX_NEW_VALUES_PER_CATEGORY", 10)
    _, accum = _run(_mailboxes(8))
    # 8 known addresses and 12 new ones: the known ones are updated, ten of
    # the new ones are kept, two are counted as dropped.
    page = _page(_mailboxes(20), "second", "20240101000000")
    process_page(page, DOMAIN, accum, None, {})
    assert len(accum["emails"]) == 18
    assert accum["emails"]["agent00003@acme-corp.fr"]["occurrences"] == 2
    assert accum["emails"]["agent00003@acme-corp.fr"]["last_seen"] == "2024-01"
    assert page["extraction"]["dropped_values"] == {"emails": 2}


def test_categories_are_capped_independently(monkeypatch):
    monkeypatch.setattr(guards, "MAX_NEW_VALUES_PER_CATEGORY", 5)
    links = "".join(f'<a href="/section/page-{i}">p{i}</a>' for i in range(9))
    page, accum = _run("<html><body>" + links + " ".join(f"agent{i}x@acme-corp.fr" for i in range(7)) + "</body></html>")
    assert len(accum["endpoints"]) == 5 and len(accum["emails"]) == 5
    assert page["extraction"]["dropped_values"] == {"emails": 2, "endpoints": 4}


def test_a_megabyte_of_generated_addresses_no_longer_fills_the_report():
    """1.1 MB holding 40 000 distinct addresses used to store 40 000 values
    and more than 8 MB of report."""
    html = "<html><body>" + " ".join(f"agent{i}@mail{i % 977}.acme-corp.fr" for i in range(40_000)) + "</body></html>"
    assert 1_000_000 < len(html) < guards.MAX_REGEX_TEXT_CHARS
    page, accum = _run(html)
    assert len(accum["emails"]) == guards.MAX_NEW_VALUES_PER_CATEGORY
    assert page["extraction"]["dropped_values"]["emails"] == 35_000
    assert all(len(values) <= guards.MAX_NEW_VALUES_PER_CATEGORY
               for key, values in accum.items() if not key.startswith("_"))
    assert len(json.dumps(finalize.finalize_accum(accum))) < 2_500_000


# ---------------------------------------------------------------------------
# Time budget
# ---------------------------------------------------------------------------

def test_the_budget_grows_with_the_page_up_to_the_size_limit(clock):
    assert guards.PageGuard(0)._deadline == 1000.0 + 5.0
    assert guards.PageGuard(1_000_000)._deadline == 1000.0 + 5.0 + 5.0
    # Past the limit the regexes read no more, so the budget stops growing.
    assert guards.PageGuard(50_000_000)._deadline == 1000.0 + 5.0 + 10.0
    guard = guards.PageGuard(0)
    clock.now += 5.0
    assert not guard.out_of_time()
    clock.now += 0.001
    assert guard.out_of_time()


def test_leak_categories_run_first_and_nothing_is_left_out():
    # The four older leak categories, then those of the registry marked
    # run_first, then the rest in dispatch order.
    assert extract._RUN_ORDER[:4] == ("api_keys", "connection_strings", "cloud_buckets", "internal_ips")
    from services.extractor.registry import REGISTRY
    newer = tuple(n for n, s in REGISTRY.items() if s.run_first)
    assert newer and extract._LEAKS_FIRST == extract._RUN_ORDER[:4] + newer
    assert sorted(extract._RUN_ORDER) == sorted(extract.CATEGORY_EXTRACTORS)
    rest = [c for c in extract.CATEGORY_EXTRACTORS if c not in extract._LEAKS_FIRST]
    assert list(extract._RUN_ORDER[len(extract._LEAKS_FIRST):]) == rest


def test_running_the_leaks_first_changes_no_result(monkeypatch):
    pages = extractor_corpus.build(scale=0.02)

    def scan() -> str:
        accum = new_accum()
        for i, name in enumerate(("small", "vendors", "medium", "legacy", "vendors")):
            process_page(_page(pages[name], name, f"2023041{i}101500"), DOMAIN, accum, None, {})
        return json.dumps([accum, finalize.finalize_accum(accum)], default=str)

    leaks_first = scan()
    monkeypatch.setattr(extract, "_RUN_ORDER", tuple(extract.CATEGORY_EXTRACTORS))
    assert scan() == leaks_first


LEAKY_PAGE = (
    "<html><head><title>Config</title></head><body>"
    "<p>key AKIAIOSFODNN7ABCDEFG db postgres://app:s3cr3tpw@db.acme-corp.fr:5432/prod</p>"
    "<p>https://acme-backups.s3.eu-west-1.amazonaws.com/db.sql host 10.12.0.45</p>"
    f"<p>contact@acme-corp.fr https://api.acme-corp.fr/v1 {JWT}</p>"
    '<script type="application/ld+json">{"@type":"Organization","name":"Acme Corp"}</script>'
    "</body></html>"
)


def _slow(monkeypatch, clock, category: str, seconds: float) -> None:
    """Make one category cost ``seconds`` of the fake clock."""
    real = extract.CATEGORY_EXTRACTORS[category]

    def slow(ctx):
        real(ctx)
        clock.now += seconds

    monkeypatch.setitem(extract.CATEGORY_EXTRACTORS, category, slow)


def test_past_the_budget_the_remaining_categories_are_skipped_and_named(monkeypatch, clock):
    # The fourth and last leak category spends the whole budget.
    _slow(monkeypatch, clock, "internal_ips", 60.0)
    page, accum = _run(LEAKY_PAGE)
    # The leaks were read...
    assert accum["api_keys"] and accum["connection_strings"] and accum["cloud_buckets"] and accum["internal_ips"]
    # ...the rest was not, JSON-LD pass included...
    assert accum["emails"] == {} and accum["subdomains"] == {} and accum["html_titles"] == {}
    assert accum["organizations"] == {}
    # ...except tokens and directory listings, read whatever the time.
    assert len(accum["jwt_tokens"]) == 1
    cut = page["extraction"]
    assert cut["partial"] is True and cut["truncated"] is False and cut["dropped_values"] == {}
    # The personal-data categories are off here: not run, so not skipped.
    from services.extractor.registry import switched_off
    off = switched_off()
    assert cut["skipped_categories"] == [c for c in extract._RUN_ORDER[4:] if c not in off] + ["organizations", "addresses"]


def test_within_the_budget_nothing_is_skipped(monkeypatch, clock):
    _slow(monkeypatch, clock, "internal_ips", 4.9)
    page, accum = _run(LEAKY_PAGE)
    assert accum["emails"] and accum["organizations"] and "extraction" not in page


def test_only_requested_categories_are_reported_as_skipped(monkeypatch, clock):
    _slow(monkeypatch, clock, "api_keys", 60.0)
    page, accum = _run(LEAKY_PAGE, cat_set={"api_keys", "emails", "phones", "jwt_tokens"})
    assert accum["api_keys"] and accum["emails"] == {}
    # "phones" asks for the JSON-LD pass, but none of what it alone fills.
    assert page["extraction"]["skipped_categories"] == ["emails", "phones"]


def test_the_budget_is_per_page(monkeypatch, clock):
    _slow(monkeypatch, clock, "internal_ips", 60.0)
    accum = new_accum()
    first, _ = _run(LEAKY_PAGE, accum=accum)
    monkeypatch.undo()   # back to the real extractor and clock
    second = _page(LEAKY_PAGE, "again")
    process_page(second, DOMAIN, accum, None, {})
    assert first["extraction"]["partial"] and "extraction" not in second
    assert accum["emails"]


def _presence_after(second_page_is_cut: bool, monkeypatch, clock) -> str | None:
    """Read a page holding an address, then a later capture of the same page
    without it; return the address's presence in the report."""
    accum = new_accum()
    first = {"html": "<p>jean.dupont@acme-corp.fr</p>", "url": f"https://www.{DOMAIN}/team", "timestamp": "20200101000000"}
    later = {"html": "<p>the team page, rewritten</p>", "url": f"https://www.{DOMAIN}/team", "timestamp": "20230101000000"}
    process_page(first, DOMAIN, accum, None, {})
    if second_page_is_cut:
        _slow(monkeypatch, clock, "api_keys", 60.0)
    process_page(later, DOMAIN, accum, None, {})
    assert ("extraction" in later) is second_page_is_cut
    known = finalize.Known.of_pages([first, later], DOMAIN)
    (entry,) = finalize.finalize_accum(accum, known=known)["emails"]
    return entry.get("presence")


def test_a_page_cut_short_does_not_prove_that_a_value_was_removed(monkeypatch, clock):
    """"Removed" means every page that carried the value was read again later
    without it. A later capture whose e-mail category was skipped did not
    read it: it counts among the captures nobody read."""
    assert _presence_after(False, monkeypatch, clock) == "removed"
    assert _presence_after(True, monkeypatch, clock) == "unread"


def test_extract_page_returns_the_same_report(monkeypatch):
    monkeypatch.setattr(guards, "MAX_REGEX_TEXT_CHARS", 100)
    html = "<html><body>" + "lorem ipsum " * 40 + "</body></html>"
    assert extract.extract_page(html, f"https://www.{DOMAIN}/", "20230412101500", DOMAIN, new_accum()) == {
        "truncated": True, "partial": False, "skipped_categories": [], "dropped_values": {},
    }
    assert extract.extract_page("<p>x</p>", f"https://www.{DOMAIN}/", "20230412101500", DOMAIN, new_accum()) is None
    assert guards._CURRENT.get() is None


def test_the_guard_is_closed_even_when_extraction_fails(monkeypatch):
    def boom(*_a, **_k):
        raise RuntimeError("parser exploded")

    monkeypatch.setattr(finalize, "extract_page", boom)
    page = _page("<p>x</p>")
    assert process_page(page, DOMAIN, new_accum(), None, {}) is False
    assert guards._CURRENT.get() is None


# ---------------------------------------------------------------------------
# A whole scan
# ---------------------------------------------------------------------------

def test_summary_of_a_scan(monkeypatch, clock):
    monkeypatch.setattr(guards, "MAX_NEW_VALUES_PER_CATEGORY", 10)
    accum = new_accum()
    pages = [_page(_mailboxes(30), "a"), _page(_mailboxes(25, start=100), "b"), _page("<p>x</p>", "c"),
             {"html": None, "url": "https://www.acme-corp.fr/failed", "timestamp": "20230412101500"}]
    for page in pages:
        process_page(page, DOMAIN, accum, None, {})
    _slow(monkeypatch, clock, "internal_ips", 60.0)
    monkeypatch.setattr(guards, "MAX_REGEX_TEXT_CHARS", 200)
    pages.append(_page(LEAKY_PAGE, "d"))
    process_page(pages[-1], DOMAIN, accum, None, {})

    summary = summarize_extraction_limits(pages)
    assert summary["pages_capped"] == 2 and summary["dropped_values"] == {"emails": 35}
    assert summary["pages_truncated"] == 1 and summary["pages_partial"] == 1
    assert summary["skipped_categories"]["emails"] == 1 and summary["skipped_categories"]["organizations"] == 1
    assert json.loads(json.dumps(summary)) == summary

    assert summarize_extraction_limits([_page("<p>x</p>"), {"html": None}]) == {
        "pages_truncated": 0, "pages_partial": 0, "pages_capped": 0,
        "skipped_categories": {}, "dropped_values": {},
    }


def test_a_hostile_page_is_read_to_the_end():
    """Long unbroken runs of hexadecimal, dotted numbers and letters: this
    page took more than ten minutes before the patterns were made linear."""
    page, accum = _run(extractor_corpus.hostile_page(scale=0.5))
    assert accum["html_titles"] and "extraction" not in page


# ---------------------------------------------------------------------------
# Per-domain pattern cache
# ---------------------------------------------------------------------------

def test_the_subdomain_pattern_cache_is_bounded():
    extract._get_subdomain_re.cache_clear()
    for i in range(200):
        extract._get_subdomain_re(f"domain-{i}.example")
    info = extract._get_subdomain_re.cache_info()
    assert info.maxsize == extract._SUBDOMAIN_RE_CACHE_SIZE == 64 and info.currsize == 64
    assert extract._get_subdomain_re("acme-corp.fr") is extract._get_subdomain_re("acme-corp.fr")
