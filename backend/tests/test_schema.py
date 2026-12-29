"""docs/SCHEMA.md, the code, and a real report must say the same thing.

The schema is written out below as plain Python: for each object, its fields,
their types, whether they are always there, and the values an enumerated one
may take. Three checks hang on it:

  * reports produced by the real pipeline on the synthetic archive (a full
    one, one that found no page, a failed one, and the JSON Lines of the
    first) are validated against it: a field the code adds, drops or changes
    the type of fails here;
  * the tables of docs/SCHEMA.md list exactly these fields, section by
    section, and the category table matches what finalize_accum produces,
    where item_value reads the value from, and the catalogue's levels;
  * the enumerations and the exit statuses of the document are the code's.

A change of the format therefore needs this file and the document changed
with it, which is the point.
"""
import json
import re
from collections import Counter
from pathlib import Path

import pytest

from services import export_formats as ef
from services.extractor.captures import capture_address, count_pages, last_page, spans_of
from services.extractor.presence import STATES
from services.extractor.finalize import ALL_CATEGORIES, finalize_accum, new_accum
from services.extractor.item_values import item_value
from tests.cli_harness import install, run

DOC = Path(__file__).resolve().parents[2] / "docs" / "SCHEMA.md"

STR, INT, BOOL, NULL, OBJ, LIST = str, int, bool, type(None), dict, list
NUM = (int, float)


def F(types, required=True, enum=None):
    """One field: its types (a type or a tuple), whether it is always
    present, and the values it may take."""
    types = types if isinstance(types, tuple) else (types,)
    flat = tuple(t for group in types for t in (group if isinstance(group, tuple) else (group,)))
    return {"types": flat, "required": required, "enum": enum}


TRUNCATION_REASONS = ("scrape_budget", "incomplete", "extract_budget")
FAILURE_CODES = ("archive_paused", "cdx_refused", "cdx_timeout", "cdx_error", "cdx_malformed",
                 "tls_untrusted", "network_unreachable", "scan_timeout", "restart_loop", "unexpected",
                 # A scan of Common Crawl alone (routers/scan._CC_FAILURES).
                 "commoncrawl_paused", "commoncrawl_blocked", "commoncrawl_unreachable",
                 "commoncrawl_disabled")

REPORT = {
    "tool": F(STR, enum={"WayTrace"}),
    "domain": F(STR),
    "url_id": F((STR, NULL)),
    "exported_at": F(STR),
    "completed_at": F((STR, NULL)),
    "meta": F((OBJ, NULL)),
    "pages": F(LIST, required=False),
    "results": F((OBJ, NULL)),
}

META = {
    "domain": F(STR),
    "total_snapshots_found": F((INT, NULL)),
    "snapshots_analyzed": F(INT),
    "pages_attempted": F(INT),
    "pages_scraped": F(INT),
    "pages_failed": F(INT),
    "pages_blocked": F(INT),
    "pages_abandoned": F(INT),
    "pages_truncated": F(INT),
    "pages_unextracted": F(INT),
    "pages_deduped": F(INT),
    "pages_same_content": F(INT),
    "last_read": F((STR, NULL)),
    "pages_indexed": F((INT, NULL)),
    "search_partial": F(BOOL),
    "text_lines": F(BOOL),
    "extractor": F(INT),
    "demo": F(BOOL, required=False),
    "requests_sent": F((INT, NULL)),
    "connections_opened": F((INT, NULL)),
    "pages_redated": F(INT),
    "extraction": F(OBJ),
    "pages_inconclusive": F(OBJ),
    "truncated": F(BOOL),
    "truncation_reason": F((STR, NULL), enum=set(TRUNCATION_REASONS) | {None}),
    "unique_paths": F((INT, NULL)),
    "narrow_sample": F(BOOL),
    "index_age_seconds": F((INT, NULL)),
    "index_stale": F(BOOL),
    "date_first_seen": F((STR, NULL)),
    "date_last_seen": F((STR, NULL)),
    "categories_searched": F(LIST),
    "scan_duration_seconds": F(NUM),
    "total_findings": F(INT),
    "strata": F((OBJ, NULL)),
    "timings": F(OBJ),
    "archive": F(OBJ),
    "urls": F(OBJ),
    # Only where pages are kept on disk (services/page_cache.py).
    "pages_from_cache": F(INT, required=False),
    # Only on a scan asked to read them (services/site_files.py).
    "site_files": F(OBJ, required=False),
    # Absent from the scans saved before they were recorded.
    "pages_missing": F(INT, required=False),
    "pages_unreachable": F(INT, required=False),
    # Only when the index was read in part.
    "index_partial": F(STR, required=False, enum={"interrupted", "limit"}),
    # Only on a scan read from a file (services/scan_archive.py).
    "imported": F(OBJ, required=False),
    # Only on a scan that read Common Crawl (services/sources.py).
    "source": F(STR, required=False, enum={"commoncrawl", "both"}),
    "sources": F(LIST, required=False),
    "sources_failed": F(OBJ, required=False),
    "commoncrawl": F(OBJ, required=False),
}

META_COMMONCRAWL = {
    "available": F(BOOL),
    "error": F((STR, NULL)),
    "html_snapshots": F(INT),
    "unique_paths": F(INT),
    "hosts": F(INT),
    "date_range": F(OBJ),
    "crawls": F(LIST),
    "partial": F(BOOL),
    "stopped": F((STR, NULL)),
    "selected": F(INT),
    "dropped_as_duplicate": F(INT),
    "pages_scraped": F(INT),
    "pages_failed": F(INT),
    "pages_truncated": F(INT),
    "failures": F(OBJ),
    "requests": F(OBJ),
    "request_budget": F((INT, NULL)),
    "budget_exhausted": F(BOOL),
    "searchable": F(BOOL),
}

# The meta of a completed scan whose index held no usable page.
META_EMPTY_KEYS = {"domain", "total_snapshots_found", "snapshots_analyzed", "pages_scraped", "pages_failed",
                   "pages_deduped", "pages_attempted", "truncated", "truncation_reason", "date_first_seen",
                   "date_last_seen", "extractor", "categories_searched", "scan_duration_seconds", "timings", "archive", "urls"}

META_EXTRACTION = {
    "pages_truncated": F(INT),
    "pages_partial": F(INT),
    "pages_capped": F(INT),
    "skipped_categories": F(OBJ),
    "dropped_values": F(OBJ),
    "shortened": F(OBJ),
    "variants_left_out": F(OBJ),
    "favicons_not_hashed": F(INT),
}

META_TIMINGS = {
    "queued_seconds": F(NUM, required=False),
    "turn_wait_seconds": F(NUM, required=False),
    "index_seconds": F(NUM, required=False),
    "download_seconds": F(NUM, required=False),
    "extraction_seconds": F(NUM, required=False),
    "finalize_seconds": F(NUM, required=False),
    "search_index_seconds": F(NUM, required=False),
}

META_ARCHIVE = {
    "requests": F(OBJ),
    "incidents": F(OBJ),
    "refusals": F(INT),
    "pauses": F(INT),
    "paused_seconds": F(NUM),
    "rate_avg_per_minute": F((NUM, NULL)),
    "rate_end_per_minute": F(NUM),
}

META_FAILED = {
    "domain": F(STR, required=False),
    "error": F(STR, enum=set(FAILURE_CODES)),
    "failed_at": F(STR),
    "scan_duration_seconds": F(NUM, required=False),
}

FINDING = {
    "first_seen": F(STR),
    "last_seen": F(STR),
    "occurrences": F(INT),
    "presence": F(STR, required=False, enum=set(STATES)),
    "presence_at": F(STR, required=False),
    "proof": F((INT, STR), required=False),
    "unread": F(INT, required=False),
    "quiet_pages": F(INT, required=False),
    "appeared": F(STR, required=False, enum={"proved"}),
    "appeared_after": F(INT, required=False),
    "source_url": F(STR, required=False),
    "source_page_id": F(INT, required=False),
    "pages": F(STR, required=False),
    # Only when a file of the site showed it (services/site_files.py).
    "read_in": F(LIST, required=False),
    # Only on a scan that read Common Crawl: what each archive saw.
    "sources": F(OBJ, required=False),
}

HIGHLIGHT = {
    "severity": F(STR, enum=set(ef.LEVELS)),
    "category": F(STR),
    "title": F(STR),
    "detail": F(STR),
    "values": F(LIST, required=False),
    "key": F(STR),
    "params": F(OBJ),
}

JSONL_SCAN = {
    "record": F(STR, enum={"scan"}),
    "schema_version": F(INT, enum={ef.SCHEMA_VERSION}),
    "tool": F(STR, enum={"WayTrace"}),
    "tool_version": F(STR),
    "exported_at": F(STR),
    "domain": F(STR),
    "url_id": F((STR, NULL)),
    "status": F(STR, enum={"completed", "failed"}),
    "error": F((STR, NULL), enum=set(FAILURE_CODES) | {None}),
    "completed_at": F((STR, NULL)),
    "period_first": F((STR, NULL)),
    "period_last": F((STR, NULL)),
    "last_read": F((STR, NULL)),
    "snapshots_found": F((INT, NULL)),
    "snapshots_selected": F((INT, NULL)),
    "pages_attempted": F((INT, NULL)),
    "pages_scraped": F((INT, NULL)),
    "pages_failed": F((INT, NULL)),
    "coverage": F((NUM, NULL)),
    "truncated": F(BOOL),
    "truncation_reason": F((STR, NULL), enum=set(TRUNCATION_REASONS) | {None}),
    "limits": F(LIST),
    "duration_seconds": F((NUM, NULL)),
    "findings": F(INT),
    "demo": F((BOOL, NULL)),
    "pages": F((LIST, NULL)),
}

JSONL_FINDING = {
    "record": F(STR, enum={"finding"}),
    "domain": F(STR),
    "category": F(STR, enum=set(ALL_CATEGORIES)),
    "level": F(STR, enum=set(ef.LEVELS)),
    "value": F(STR),
    "first_seen": F((STR, NULL)),
    "last_seen": F((STR, NULL)),
    "occurrences": F(INT),
    "presence": F(STR, enum=set(ef.PRESENCE_STATES)),
    "presence_at": F((STR, NULL)),
    "proof_url": F((STR, NULL)),
    "unread": F((INT, NULL)),
    "quiet_pages": F((INT, NULL)),
    "appeared": F((STR, NULL), enum={"proved", None}),
    "source_url": F((STR, NULL)),
    "source_captured_at": F((STR, NULL)),
    "source_page_id": F((INT, NULL)),
    "pages": F((STR, NULL)),
    "last_source_url": F((STR, NULL)),
    "sources": F((OBJ, NULL)),
    "attrs": F(OBJ),
    "absent_before_at": F((STR, NULL)),
    "absent_before_url": F((STR, NULL)),
}

MONTH = re.compile(r"^[0-9]{4}-[0-9]{2}$")
INSTANT = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$")


def check(obj: dict, schema: dict, where: str) -> None:
    assert isinstance(obj, dict), f"{where}: not an object"
    unknown = set(obj) - set(schema)
    assert not unknown, f"{where}: fields not in the schema: {sorted(unknown)}"
    for name, field in schema.items():
        if name not in obj:
            assert not field["required"], f"{where}: {name} is missing"
            continue
        value = obj[name]
        # bool is an int to Python; a count must not be a flag.
        assert isinstance(value, field["types"]) and not (
            isinstance(value, bool) and not {bool, object} & set(field["types"])), \
            f"{where}.{name}: {type(value).__name__} where the schema says {field['types']}"
        if field["enum"] is not None:
            assert value in field["enum"], f"{where}.{name}: {value!r} is not one of {field['enum']}"


# --- the reports ---------------------------------------------------------------

@pytest.fixture(scope="module")
def reports(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("schema")
    with pytest.MonkeyPatch.context() as mp:
        install(mp, tmp)
        out = {}
        code, data, err = run("scan", "acme-industries.example", "--cap", "150", "-f", "json")
        assert code == 0, err
        out["full"] = json.loads(data)
        out["jsonl"] = [json.loads(line) for line in "".join(ef.iter_jsonl(out["full"])).splitlines()]
        code, data, err = run("scan", "paper-archive.example", "-f", "json")
        assert code == 0, err
        out["empty"] = json.loads(data)
        code, _, _ = run("scan", "walled-garden.example")
        assert code == 4
        code, data, _ = run("list", "--format", "json")
        failed = next(r for r in json.loads(data) if r["status"] == "failed")
        code, data, err = run("export", failed["url_id"], "-f", "json")
        assert code == 0, err
        out["failed"] = json.loads(data)
        code, data, err = run("export", failed["url_id"], "-f", "jsonl")
        out["failed_jsonl"] = [json.loads(line) for line in data.decode().splitlines()]
        from services import runtime_config
        runtime_config.reset_state_for_tests()
    return out


def _agrees_with_its_pages(category: str, item: dict, table: list) -> None:
    """The dates, the count and the link of a finding are those of its
    captures. A subdomain may also be known by the address of a capture that
    was not read, which has no number: it can only add to them. A file the
    index lists has its own captures, nobody read them: its link is the copy."""
    if "pages" not in item and item.get("source") == "index":
        assert category == "sensitive_paths" and item["source_url"] == item["copy_url"], (category, item)
        assert item["last_seen"] == item["copy_at"][:7] and "source_page_id" not in item, item
        return
    if "pages" not in item:
        assert category == "subdomains" and "source_url" not in item, (category, item)
        return
    first, last = spans_of(item["pages"])[0][0], last_page(item["pages"])
    months = tuple(f"{table[n - 1][0][:4]}-{table[n - 1][0][4:6]}" for n in (first, last))
    count = count_pages(item["pages"])
    said = (item["first_seen"], item["last_seen"], item["occurrences"])
    if category == "subdomains":
        assert said[0] <= months[0] and said[1] >= months[1] and said[2] >= count, item
    else:
        assert said == (*months, count), (category, item)
    assert (item["source_page_id"], item["source_url"]) == (first, capture_address(table, first)), item


def _says_when_and_why(item: dict, table: list, states: Counter) -> None:
    """A state comes with its day and its proof, and they fit together."""
    state = item.get("presence")
    if state is None:
        assert not {"presence_at", "proof", "unread"} & set(item), item
        return
    states[state] += 1
    day, proof = item["presence_at"], item["proof"]
    address = proof if isinstance(proof, str) else capture_address(table, proof)
    assert re.match(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$", day) and f"/web/{day.replace('-', '')}" in address, item
    if item.get("source") == "index":
        assert isinstance(proof, str) and state in ("present", "quiet", "page_gone"), item     # a capture nobody read
        return
    shown = isinstance(proof, int) and any(a <= proof <= b for a, b in spans_of(item["pages"]))
    # Unread, it was on its page when that page was last read: removed otherwise.
    assert shown if state in ("present", "quiet", "unread") else not shown, item
    assert (item.get("unread", 0) > 0) if state == "unread" else (state in ("page_gone", "removed") or "unread" not in item), item
    assert isinstance(proof, str) == (state == "page_gone"), item
    if state == "removed":
        assert day[:7] >= item["last_seen"], item


def test_a_full_report_matches_the_schema(reports):
    report = reports["full"]
    check(report, REPORT, "report")
    meta = report["meta"]
    check(meta, META, "meta")
    check(meta["extraction"], META_EXTRACTION, "meta.extraction")
    check(meta["timings"], META_TIMINGS, "meta.timings")
    check(meta["archive"], META_ARCHIVE, "meta.archive")
    assert MONTH.match(meta["date_first_seen"]) and INSTANT.match(report["completed_at"])
    results = report["results"]
    assert set(results) == set(ALL_CATEGORIES) | {"highlights"}
    found = 0
    states: Counter = Counter()
    for category in ALL_CATEGORIES:
        always = _always_present()[category]
        for item in results[category]:
            found += 1
            schema = dict(FINDING, **{k: F(object) for k in item if k not in FINDING})
            check(item, schema, category)
            missing = always - set(item)
            assert not missing, f"{category}: fields said to be always present are missing: {missing}"
            assert MONTH.match(item["first_seen"]) and MONTH.match(item["last_seen"])
            if "source_url" in item:
                assert item["source_url"].startswith("https://web.archive.org/web/"), item["source_url"]
            _agrees_with_its_pages(category, item, report["pages"])
            _says_when_and_why(item, report["pages"], states)
    assert found == meta["total_findings"] > 500
    assert {c for c in ALL_CATEGORIES if results[c]} <= set(meta["categories_searched"]) < set(ALL_CATEGORIES)
    assert set(states) == set(STATES) and states["present"] > 50 < states["removed"]
    assert len(report["pages"]) == meta["pages_scraped"] + meta["pages_same_content"] > meta["pages_scraped"] > 100
    last = report["pages"][-1][0]
    assert meta["last_read"] == f"{last[:4]}-{last[4:6]}-{last[6:8]}"
    assert report["pages"] == sorted(report["pages"], key=lambda p: p[:2])
    assert results["highlights"]
    for h in results["highlights"]:
        check(h, HIGHLIGHT, "highlight")


def test_an_empty_report_matches_the_schema(reports):
    report = reports["empty"]
    check(report, REPORT, "report")
    assert set(report["meta"]) == META_EMPTY_KEYS
    check(report["meta"], {k: v for k, v in META.items() if k in META_EMPTY_KEYS}, "meta")
    assert all(v == [] for v in report["results"].values())


def test_a_failed_report_matches_the_schema(reports):
    report = reports["failed"]
    check(report, REPORT, "report")
    check(report["meta"], META_FAILED, "meta")
    assert report["results"] is None
    head, *rest = reports["failed_jsonl"]
    check(head, JSONL_SCAN, "scan line")
    assert head["status"] == "failed" and head["error"] == "cdx_refused" and rest == []


def test_the_json_lines_match_the_schema(reports):
    head, *findings = reports["jsonl"]
    check(head, JSONL_SCAN, "scan line")
    assert INSTANT.match(head["exported_at"]) and head["findings"] == len(findings)
    assert set(head["limits"]) <= set(ef.LIMITS)
    seen = set()
    for record in findings:
        check(record, JSONL_FINDING, f"{record['category']} line")
        for key in ("first_seen", "last_seen"):
            assert record[key] is None or MONTH.match(record[key])
        assert record["source_captured_at"] is None or INSTANT.match(record["source_captured_at"])
        seen.add(record["presence"])
        assert (record["proof_url"] or "").startswith("https://") == (record["presence_at"] is not None)
    assert {"present", "removed", "page_gone", "unread", "not_seen_again"} <= seen


# --- the document ----------------------------------------------------------------

def _sections() -> dict[str, list[list[str]]]:
    """The rows of the tables of docs/SCHEMA.md, by ### heading (backticks
    dropped), each row a list of cells."""
    sections: dict[str, list[list[str]]] = {}
    current = None
    for line in DOC.read_text(encoding="utf-8").splitlines():
        if line.startswith("### "):
            current = line[4:].replace("`", "").strip()
            sections[current] = []
        elif current and line.startswith("|") and not re.match(r"^\|\s*-", line):
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            sections[current].append(cells)
    return sections


def _named(rows) -> set[str]:
    return {m.group(1) for row in rows[1:] for m in [re.match(r"^`([^`]+)`$", row[0])] if m}


@pytest.mark.parametrize("heading,schema", [
    ("Report fields", REPORT),
    ("meta", META),
    ("meta.extraction", META_EXTRACTION),
    ("meta.timings", META_TIMINGS),
    ("meta.archive", META_ARCHIVE),
    ("meta.commoncrawl", META_COMMONCRAWL),
    ("meta of a failed scan", META_FAILED),
    ("Fields of every finding", FINDING),
    ("highlights", HIGHLIGHT),
    ("The scan line", JSONL_SCAN),
    ("A finding line", JSONL_FINDING),
])
def test_the_document_lists_exactly_these_fields(heading, schema):
    rows = _sections().get(heading)
    assert rows, f"docs/SCHEMA.md has no table under '### {heading}'"
    assert _named(rows) == set(schema), (
        f"'{heading}': documented and not in the schema: {sorted(_named(rows) - set(schema))}; "
        f"in the schema and not documented: {sorted(set(schema) - _named(rows))}")


def test_the_document_lists_the_fields_of_an_empty_scan():
    text = DOC.read_text(encoding="utf-8")
    paragraph = text[text.index("A completed scan whose index held no usable page"):]
    paragraph = paragraph[:paragraph.index("\n\n")]
    assert set(re.findall(r"`([a-z_]+)`", paragraph)) == META_EMPTY_KEYS


def _always_present() -> dict[str, set[str]]:
    """What finalize_accum puts on every finding of each category, besides
    the common fields: the code's answer, not the document's."""
    accum = new_accum()
    for category in ALL_CATEGORIES:
        accum[category]["k"] = {"first_seen": "2020-01", "last_seen": "2020-01", "occurrences": 1}
    results = finalize_accum(accum)
    return {c: set(results[c][0]) - set(FINDING) for c in ALL_CATEGORIES}


def test_the_category_table_is_the_code():
    rows = _sections()["Categories"]
    header, body = rows[0], rows[1:]
    assert header == ["Category", "Value", "Always present", "Other fields", "Level"]
    by_name = {re.match(r"^`([^`]+)`$", r[0]).group(1): r for r in body}
    assert list(by_name) == list(ALL_CATEGORIES)
    always = _always_present()
    for name, (_, value, present, _other, level) in by_name.items():
        assert set(re.findall(r"`([^`]+)`", present)) == always[name], f"{name}: always present"
        assert level == ef.CATEGORY_INFO[name]["level"], f"{name}: level"
        # The first source the Value column names is the one item_value reads
        # when every field is there.
        item = {k: f"<{k}>" for k in always[name]}
        first = re.findall(r"`([^`]+)`", value)[0]
        expected = re.sub(r"[a-z_]+", lambda m: f"<{m.group(0)}>" if m.group(0) in always[name] else m.group(0),
                          first)
        assert item_value(name, item).startswith(expected[:200]), f"{name}: value from {first}"


def test_the_enumerations_are_the_codes():
    from routers.scan import _FAILURE_SIGNATURES
    text = DOC.read_text(encoding="utf-8")
    section = text[text.index("### Enumerations"):text.index("## Exit status")]
    named = set(re.findall(r"`([A-Za-z_0-9]+)`", section))
    for values in (ef.LEVELS, ef.PRESENCE_STATES, ef.LIMITS, TRUNCATION_REASONS, FAILURE_CODES):
        assert not set(values) - named, f"not documented: {set(values) - named}"
    # Every code the server can record is in FAILURE_CODES.
    assert {c for c, _, _ in _FAILURE_SIGNATURES} | {"scan_timeout", "unexpected"} <= set(FAILURE_CODES)
    store_source = (Path(__file__).resolve().parents[1] / "store.py").read_text(encoding="utf-8")
    assert '"restart_loop"' in store_source


def test_the_exit_statuses_are_the_command_lines():
    import waytrace
    text = DOC.read_text(encoding="utf-8")
    section = text[text.index("## Exit status"):text.index("## Inconsistencies")]
    documented = {int(m) for m in re.findall(r"^\| `([0-9]+)` \|", section, re.MULTILINE)}
    codes = {getattr(waytrace, n) for n in dir(waytrace) if n.startswith("EXIT_")}
    assert documented == codes


def test_the_schema_version_is_documented():
    text = DOC.read_text(encoding="utf-8")
    assert f"The schema version is **{ef.SCHEMA_VERSION}**" in text
