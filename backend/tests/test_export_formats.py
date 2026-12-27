"""The JSON Lines format and the category catalogue (services/export_formats.py).

The rules a reader of a JSON Lines file relies on: one valid JSON object per
line and nothing else, the scan line first, the same keys on every finding,
the level the report page would show, the presence the server claims and no
more. And the catalogue the command line prints must say what the code does.
"""
import json

import pytest

from services import export_formats as ef
from services.extractor.finalize import ALL_CATEGORIES



def _report(results: dict, meta: dict | None = None) -> dict:
    return ef.make_report(domain="example.com", url_id="u" * 24, completed_at="2026-01-02T03:04:05Z",
                          meta=meta or {"date_first_seen": "2010-01", "date_last_seen": "2020-06",
                                        "snapshots_analyzed": 10, "pages_attempted": 10,
                                        "pages_scraped": 9, "truncated": False},
                          results=results)


def _jsonl(report) -> list[dict]:
    text = "".join(ef.iter_jsonl(report))
    lines = text.split("\n")
    assert lines[-1] == "", "the file must end with a newline"
    return [json.loads(line) for line in lines[:-1]]


def test_one_object_per_line_even_with_line_breaks_in_values():
    report = _report({"html_comments": [
        {"comment": "TODO\nremove the debug page\r\n done", "first_seen": "2012-01",
         "last_seen": "2012-03", "occurrences": 2}]})
    text = "".join(ef.iter_jsonl(report))
    assert text.count("\n") == 2
    head, finding = _jsonl(report)
    assert head["record"] == "scan" and head["findings"] == 1
    assert finding["value"] == "TODO\nremove the debug page\r\n done"[:200]


def test_every_finding_line_has_the_same_keys():
    report = _report({
        "emails": [{"value": "a@example.com", "first_seen": "2010-01", "last_seen": "2020-06",
                    "occurrences": 4, "source_url": "https://web.archive.org/web/20100105120000/http://example.com/",
                    "source_page_id": 1}],
        "endpoints": [{"path": "/admin", "first_seen": "2011-02", "last_seen": "2011-02", "occurrences": 1}],
        "phones": [{"raw": "01 99 00 12 34", "normalized": "0199001234", "value": "+33199001234",
                    "first_seen": "2015-01", "last_seen": "2019-01", "occurrences": 3}],
        "highlights": [],
    })
    _, *findings = _jsonl(report)
    keys = {tuple(f) for f in findings}
    assert len(keys) == 1
    assert next(iter(keys)) == ("record", "domain", "category", "level", "value", "first_seen", "last_seen",
                                "occurrences", "presence", "presence_at", "proof_url", "unread", "quiet_pages", "appeared",
                                "source_url", "source_captured_at",
                                "source_page_id", "pages", "last_source_url", "sources", "attrs",
                                "absent_before_at", "absent_before_url")
    email, endpoint, phone = findings
    assert email["source_captured_at"] == "2010-01-05T12:00:00Z" and email["attrs"] == {}
    assert endpoint["value"] == "/admin" and endpoint["source_url"] is None
    # The field holding the value is not repeated in attrs; the others stay.
    assert phone["value"] == "0199001234" and phone["attrs"] == {"raw": "01 99 00 12 34", "value": "+33199001234"}


def test_a_finding_without_a_value_is_left_out_as_in_the_csv():
    report = _report({"emails": [{"first_seen": "2010-01", "last_seen": "2010-01", "occurrences": 1}]})
    head, *findings = _jsonl(report)
    assert findings == [] and head["findings"] == 0


def test_levels_follow_the_report_page():
    results = {
        "api_keys": [
            {"type": "Stripe", "value": "sk_live_x", "tier": "secret"},
            {"type": "Google", "value": "AIza_public", "tier": "public"},
        ],
        "internal_ips": [{"ip": "10.0.0.1"}],
        "hosting": [{"provider": "Cloudflare"}],
        "phones": [{"normalized": "0199001234"}],
        "persons": [{"name": "Jane"}],
        "highlights": [
            {"severity": "LEAK", "category": "api_keys", "values": ["sk_live_x"]},
            {"severity": "PIVOT", "category": "api_keys_public", "values": ["AIza_public"]},
            {"severity": "LEAK", "category": "internal_ips"},           # the whole category
            {"severity": "CONTEXT", "category": "hosting"},
            {"severity": "PIVOT", "category": "hosting"},               # disputed: no claim
            {"severity": "HIGH", "category": "persons"},                # an old scan's word
        ],
    }
    level = ef.finding_levels(results)
    assert level("api_keys", "sk_live_x") == "LEAK"
    assert level("api_keys", "AIza_public") == "PIVOT"
    assert level("internal_ips", "10.0.0.1") == "LEAK"
    assert level("hosting", "Cloudflare") == "BACKGROUND"
    assert level("phones", "0199001234") == "BACKGROUND"
    assert level("persons", "Jane") == "PIVOT"


def test_a_report_saved_before_keeps_the_level_of_its_documents():
    """A linked document is known by its address now; the highlights of a
    report saved before name it by its link, and still give it its level."""
    doc = {"url": "/x.pdf", "address": "http://h.example/x.pdf", "extension": "pdf", "first_seen": "2012-01", "last_seen": "2012-01", "occurrences": 1}
    other = {**doc, "url": "/y.pdf", "address": "http://h.example/y.pdf"}
    report = _report({"linked_documents": [doc, other], "highlights": [{"severity": "PIVOT", "category": "linked_documents", "values": ["/x.pdf"]}]})
    _, *findings = _jsonl(report)
    assert [(f["value"], f["level"]) for f in findings] == [("http://h.example/x.pdf", "PIVOT"), ("http://h.example/y.pdf", "BACKGROUND")]


def test_presence_claims_no_more_than_the_scan():
    last = "2020-06"
    assert ef.presence_of({"presence": "removed", "last_seen": "2015-01"}, last) == "removed"
    assert ef.presence_of({"last_seen": "2020-06"}, last) == "in_last_capture"
    assert ef.presence_of({"last_seen": "2019-12"}, last) == "not_seen_again"
    assert ef.presence_of({}, last) == "unknown"
    for state in ("present", "unread", "page_gone"):
        assert ef.presence_of({"presence": state, "last_seen": "2015-01"}, last) == state
    assert ef.latest_month({"a": [{"first_seen": "2001-01", "last_seen": "2009-09"}],
                            "highlights": [{"last_seen": "2099-01"}]}) == "2009-09"


def test_the_last_capture_read_is_the_limit_not_the_last_finding():
    """A scan of the mailboxes only read pages up to 2024 and found one, in
    2015: it was not "in the last capture"."""
    results = {"emails": [{"value": "a@x.fr", "first_seen": "2015-01", "last_seen": "2015-01", "occurrences": 1}]}
    head, line = _jsonl(_report(results, {"last_read": "2024-06-10"}))
    assert head["last_read"] == "2024-06-10" and line["presence"] == "not_seen_again"
    # A report from before the scan recorded it: the latest finding, as then.
    assert _jsonl(_report(results))[1]["presence"] == "in_last_capture"


def test_the_scan_line_names_the_limits_reached():
    meta = {"snapshots_analyzed": 200, "pages_attempted": 150, "pages_scraped": 140, "pages_failed": 10,
            "pages_blocked": 3, "pages_truncated": 1, "truncated": True, "truncation_reason": "scrape_budget",
            "extraction": {"pages_truncated": 2, "pages_partial": 0, "pages_capped": 1},
            "search_partial": True, "narrow_sample": False, "index_stale": True}
    head = ef.scan_record(_report({}, meta), 0)
    assert head["limits"] == ["scrape_budget", "pages_blocked", "pages_truncated", "extraction_truncated",
                              "values_capped", "search_partial", "index_stale"]
    assert set(head["limits"]) <= set(ef.LIMITS)
    assert head["coverage"] == 0.75 and head["snapshots_selected"] == 200
    failed = ef.scan_record(ef.make_report(domain="x.example", url_id=None, completed_at=None,
                                           meta={"error": "cdx_refused", "failed_at": "2026-01-01T00:00:00Z"},
                                           results=None), 0)
    assert failed["status"] == "failed" and failed["error"] == "cdx_refused" and failed["coverage"] is None


def test_the_json_text_is_the_apis():
    """The command line's JSON report and the API's export.json are the same
    text for the same report (routers/public._json_export)."""
    from routers.public import _json_export
    results = {"emails": [{"value": "é@example.com", "first_seen": "2010-01", "last_seen": "2010-01",
                           "occurrences": 1}], "highlights": [], "subdomains": []}
    report = _report(results)
    head = {k: v for k, v in report.items() if k != "results"}
    api = "".join(_json_export(head, json.dumps(results).encode("utf-8")))
    assert "".join(ef.iter_json(report)) == api


@pytest.mark.parametrize("text,words", [
    ("not json", "not JSON"),
    ('{"a": 1}', "no \"results\""),
    ('[1, 2]', "not a WayTrace report"),
    ('{"record":"scan"}\n{"record":"finding"}\n', "JSON Lines"),
])
def test_read_report_says_what_it_was_given(text, words):
    with pytest.raises(ValueError, match=words.replace('"', '.')):
        ef.read_report(text)


def test_the_catalogue_covers_every_category():
    assert set(ef.CATEGORY_INFO) == set(ALL_CATEGORIES)
    assert [c["category"] for c in ef.categories()] == list(ALL_CATEGORIES)
    for name, info in ef.CATEGORY_INFO.items():
        assert info["level"] in ef.LEVELS and info["label"] and info["description"], name


def _highest_levels_in_highlights() -> dict[str, str]:
    """The highest level each highlight rule gives, per category: those of
    highlights.py, read from its _add(level, category, ...) calls (loops
    over a tuple of categories included), and those a category declares in
    the registry."""
    from services.extractor.registry import LEVELS, REGISTRY
    from tests.test_category_registry import highest_levels_in_highlights
    best = {c: lv for c, lv in highest_levels_in_highlights().items() if c in ALL_CATEGORIES}
    order = {level: i for i, level in enumerate(LEVELS)}
    for name, spec in REGISTRY.items():
        if not spec.legacy_rules and spec.rules:
            best[name] = min((r.level for r in spec.rules), key=order.get)
    return best


def test_the_catalogue_levels_are_those_of_the_highlight_rules():
    rules = _highest_levels_in_highlights()
    assert rules, "no _add(level, category) call found: highlights.py changed shape"
    for name in ALL_CATEGORIES:
        assert ef.CATEGORY_INFO[name]["level"] == rules.get(name, "BACKGROUND"), name


def test_the_archives_of_a_finding_are_a_field_of_their_own():
    """On a scan that read Common Crawl, what each archive saw of a value is
    a field of the line, not one of its attrs; null on a Wayback-only scan."""
    seen = {"wayback": {"first_seen": "2012-01", "last_seen": "2014-03", "occurrences": 2},
            "commoncrawl": {"first_seen": "2013-05", "last_seen": "2013-05", "occurrences": 1}}
    cc = ("https://index.commoncrawl.org/CC-MAIN-2013-20-index?url=http%3A%2F%2Fexample.com%2F"
          "&output=json&from=20130517093000&to=20130517093000")
    report = _report({
        "emails": [{"value": "a@example.com", "first_seen": "2012-01", "last_seen": "2014-03", "occurrences": 3,
                    "sources": seen, "source_url": cc, "source_page_id": 1}],
        "endpoints": [{"path": "/admin", "first_seen": "2011-02", "last_seen": "2011-02", "occurrences": 1}],
        "highlights": [],
    })
    _, email, endpoint = _jsonl(report)
    assert email["sources"] == seen and "sources" not in email["attrs"]
    assert email["source_captured_at"] == "2013-05-17T09:30:00Z"
    assert endpoint["sources"] is None


@pytest.mark.parametrize("url,instant", [
    ("https://web.archive.org/web/20100105120000/http://example.com/", "2010-01-05T12:00:00Z"),
    ("https://index.commoncrawl.org/CC-MAIN-2019-04-index?url=x&output=json&from=20190117000102&to=20190117000102",
     "2019-01-17T00:01:02Z"),
    ("https://index.commoncrawl.org/CC-MAIN-2019-04-index?url=x&from=2019", None),
    ("https://example.com/?from=20190117000102", None),
    (None, None),
])
def test_capture_time_reads_both_archives(url, instant):
    assert ef.capture_time(url) == instant
