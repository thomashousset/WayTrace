"""Report formats meant for other programs: the JSON report and JSON Lines.

The JSON report is the document GET /api/s/{url_id}/export.json serves: a few
fields about the scan, its `meta`, and `results`, one list per category, each
finding in the shape its extractor gave it. That shape differs from one
category to the next (the value sits under `value`, `path`, `url`, `id`...),
which is what item_value() exists to paper over, and what made the JSON hard
to use from jq or from another tool.

JSON Lines puts one finding per line, every line self-contained and with the
same keys, preceded by one line about the scan. The keys and their meaning
are documented in docs/SCHEMA.md, and tests/test_schema.py fails when the
two part ways. Everything here works on a report already loaded in memory
and sends nothing anywhere, so the command line and an API route can both
serve it.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from typing import Callable, Iterator

from config import APP_VERSION
from services.extractor.captures import capture_address, last_page
from services.extractor.finalize import ALL_CATEGORIES
from services.extractor.presence import FIELDS as PRESENCE_FIELDS, STATES
from services.extractor.item_values import item_value, written_value
from services.extractor.registry import catalog

# Version of the documented layout: the JSONL records, and the fields of the
# JSON report listed as stable in docs/SCHEMA.md. Raised when a documented
# field is removed or renamed, or changes type or meaning; a new field, or a
# new value of an enumerated one, leaves it alone.
SCHEMA_VERSION = 1

LEVELS = ("LEAK", "PIVOT", "CONTEXT", "BACKGROUND")
# Scans saved before the four levels existed name them the old way; the report
# page translates them the same way (OSINT_VALUE_LEGACY in app.js).
_LEGACY_LEVELS = {"CRITICAL": "LEAK", "HIGH": "PIVOT", "MEDIUM": "CONTEXT", "LOW": "BACKGROUND"}

# The first four are the scan's (services/extractor/presence.py), the others
# what a last date says when the scan makes no claim.
PRESENCE_STATES = (*STATES, "in_last_capture", "not_seen_again", "unknown")

# What a scan can run into that leaves its report short of the whole picture,
# as named in the `limits` list of the header line.
LIMITS = (
    "scrape_budget", "incomplete", "extract_budget",
    "pages_blocked", "pages_abandoned", "pages_truncated",
    "extraction_truncated", "extraction_partial", "values_capped",
    "search_partial", "narrow_sample", "index_stale",
)

# Fields every finding of every category may carry, taken out of `attrs` and
# put on the line itself.
_ENVELOPE_FIELDS = ("first_seen", "last_seen", "occurrences", *PRESENCE_FIELDS,
                    "source_url", "source_page_id", "pages", "sources")

_CAPTURE_TS_RE = re.compile(r"/web/([0-9]{14})")
# A Common Crawl capture is linked by the index lookup that returns it, its
# instant in the from= parameter (sources.py, the source_url of a finding).
_CC_CAPTURE_TS_RE = re.compile(r"^https?://index\.commoncrawl\.org/[^?#]*\?(?:[^#]*&)?from=([0-9]{14})(?:[&#]|$)")
_MONTH_RE = re.compile(r"^[0-9]{4}-[0-9]{2}")


# Label, highest level, description, per category, as the category registry
# declares them (services/extractor/registry.py): the label and description
# are those of the report page, the level the highest one a highlight rule
# can give a finding of the category; BACKGROUND means no rule names it, so
# its findings are listed and never highlighted. tests/test_export_formats.py
# checks the levels against highlights.py.
CATEGORY_INFO: dict[str, dict[str, str]] = catalog()


def categories() -> list[dict]:
    """The categories, in the order of ALL_CATEGORIES, as plain records."""
    return [{"category": cat, **CATEGORY_INFO[cat]} for cat in ALL_CATEGORIES]


# ---------------------------------------------------------------------------
# The JSON report
# ---------------------------------------------------------------------------

def make_report(*, domain: str | None, url_id: str | None, completed_at: str | None,
                meta: dict | None, results: dict | None,
                exported_at: str | None = None, pages: list | None = None) -> dict:
    """The JSON report, with the fields of GET /api/s/{url_id}/export.json in
    the same order. `meta` must already be the public one (routers.public.
    _public_meta): the exception text of a failed scan is not part of it.
    `pages` is the table of the captures the findings number; a report made
    from a scan that kept none has no such field."""
    return {
        "tool": "WayTrace",
        "domain": domain,
        "url_id": url_id,
        "exported_at": exported_at or datetime.now(timezone.utc).isoformat(),
        "completed_at": completed_at,
        "meta": meta,
        **({"pages": pages} if pages is not None else {}),
        "results": results,
    }


def iter_json(report: dict) -> Iterator[str]:
    """The report as JSON text, piece by piece. The same text as the API's
    export.json for the same report: json.dumps(report, ensure_ascii=False,
    indent=2)."""
    yield from json.JSONEncoder(ensure_ascii=False, indent=2).iterencode(report)


def read_report(text: str | bytes) -> dict:
    """A JSON report read back, from this module or from the API (export.json,
    or the answer of GET /api/s/{url_id}). ValueError when it is not one."""
    try:
        data = json.loads(text)
    except ValueError as exc:
        stripped = (text.decode("utf-8", "replace") if isinstance(text, bytes) else text).lstrip()
        if stripped.startswith("{") and "\n{" in stripped:
            raise ValueError("this looks like JSON Lines: JSONL is an output format and cannot be "
                             "read back; convert from the JSON report or from the stored scan") from None
        raise ValueError(f"not JSON: {exc}") from None
    if not isinstance(data, dict) or not isinstance(data.get("results"), (dict, type(None))):
        raise ValueError("not a WayTrace report: expected an object with a \"results\" object")
    if "results" not in data:
        raise ValueError("not a WayTrace report: no \"results\"")
    return data


# ---------------------------------------------------------------------------
# Levels and presence
# ---------------------------------------------------------------------------

# The field that was the value of these categories, which the highlights of
# a report saved before still name (_v2ValueBefore in frontend/app.js).
_VALUE_BEFORE = {"endpoints": "path", "linked_documents": "url", "auth_providers": "pivot_url"}


def finding_levels(results: dict) -> Callable[..., str]:
    """level(category, value, before=None) for the findings of one report,
    before being the value the finding had in an earlier version.

    The level a finding is shown with on the report page, by the same rule
    (v2BuildLegacyFindings in frontend/app.js): a highlight that lists values
    gives its level to those values only; one that lists none gives it to its
    whole category, unless two such highlights disagree about the category,
    in which case none is asserted. A finding no highlight covers is
    BACKGROUND: listed, never highlighted."""
    by_value: dict[tuple[str, str], str | None] = {}
    blanket: dict[str, str | None] = {}
    for h in (results or {}).get("highlights") or []:
        if not isinstance(h, dict) or not h.get("category"):
            continue
        level = _LEGACY_LEVELS.get(h.get("severity"), h.get("severity")) or None
        cat = re.sub(r"_public$", "", str(h["category"]))
        values = h.get("values")
        if isinstance(values, list) and values:
            for v in values:
                by_value[(cat, str(v))] = level
            continue
        if h.get("value"):
            by_value[(cat, str(h["value"]))] = level
            continue
        if cat in blanket and blanket[cat] != level:
            blanket[cat] = None
        elif cat not in blanket:
            blanket[cat] = level

    def level(category: str, value: str, before: str | None = None) -> str:
        found = (by_value.get((category, value)) or (before is not None and by_value.get((category, before)))
                 or blanket.get(category))
        return found if found in LEVELS else "BACKGROUND"

    return level


def _month(value) -> str | None:
    return value[:7] if isinstance(value, str) and _MONTH_RE.match(value) else None


def latest_month(results: dict) -> str | None:
    """The latest month any finding of the report was seen in: the boundary
    the report page's "Still present" tab compares last_seen with."""
    latest = None
    for cat, items in (results or {}).items():
        if cat == "highlights" or not isinstance(items, list):
            continue
        for item in items:
            if not isinstance(item, dict):
                continue
            for key in ("first_seen", "last_seen"):
                m = _month(item.get(key))
                if m and (latest is None or m > latest):
                    latest = m
    return latest


def last_month_of(report: dict) -> str | None:
    """The month of the last capture the scan read. A report from before it
    was recorded has the latest month any finding was seen in, which on a
    scan of a few categories can be years short."""
    meta = report.get("meta") if isinstance(report.get("meta"), dict) else {}
    results = report.get("results")
    return _month(meta.get("last_read")) or latest_month(results if isinstance(results, dict) else {})


def presence_of(item: dict, last_month: str | None) -> str:
    """The scan's own claim when it makes one: present, removed, page_gone or
    unread (services/extractor/presence.py). Else what the last date says:
    in_last_capture, seen in the month of the last capture read;
    not_seen_again, last seen earlier, with no claim about why; unknown, no
    date."""
    if item.get("presence") in STATES:
        return item["presence"]
    seen = _month(item.get("last_seen"))
    if seen is None or last_month is None:
        return "unknown"
    return "in_last_capture" if seen >= last_month else "not_seen_again"


def proof_url(item: dict, table) -> str | None:
    """The address of the capture that proves the presence of a finding: the
    scan gives its number when it read it, its address otherwise."""
    proof = item.get("proof")
    return proof if isinstance(proof, str) else capture_address(table, proof)


def absent_before(item: dict, table) -> tuple[str | None, str | None]:
    """(instant, address) of the last capture of its page read without the
    value, when the scan proves where it appeared (appeared_after)."""
    url = capture_address(table, item.get("appeared_after"))
    return capture_time(url), url


def capture_time(source_url) -> str | None:
    """ISO 8601 instant of the capture a provenance link points at: a
    Wayback address (/web/<timestamp>/) or a Common Crawl index lookup
    (from=<timestamp>)."""
    if not isinstance(source_url, str):
        return None
    m = _CAPTURE_TS_RE.search(source_url) or _CC_CAPTURE_TS_RE.search(source_url)
    if not m:
        return None
    ts = m.group(1)
    try:
        when = datetime.strptime(ts, "%Y%m%d%H%M%S")
    except ValueError:
        return None
    return when.strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------------------------------------------------------------------------
# JSON Lines
# ---------------------------------------------------------------------------

def _limits(meta: dict) -> list[str]:
    reached: list[str] = []
    reason = meta.get("truncation_reason")
    if reason in ("scrape_budget", "incomplete", "extract_budget"):
        reached.append(reason)
    for key in ("pages_blocked", "pages_abandoned", "pages_truncated"):
        if meta.get(key):
            reached.append(key)
    extraction = meta.get("extraction") if isinstance(meta.get("extraction"), dict) else {}
    if extraction.get("pages_truncated"):
        reached.append("extraction_truncated")
    if extraction.get("pages_partial"):
        reached.append("extraction_partial")
    if extraction.get("pages_capped"):
        reached.append("values_capped")
    for key in ("search_partial", "narrow_sample", "index_stale"):
        if meta.get(key) is True and (key != "search_partial" or meta.get("pages_scraped")):
            reached.append(key)
    return reached


def iter_findings(report: dict) -> Iterator[dict]:
    """One record per finding, in the order of the report: categories as
    stored, findings as stored within each (most frequent first). A finding
    with no value is skipped, as in the CSV export."""
    results = report.get("results") or {}
    if not isinstance(results, dict):
        return
    domain = report.get("domain") or (report.get("meta") or {}).get("domain")
    level = finding_levels(results)
    last_month = last_month_of(report)
    table = report.get("pages")
    for cat, items in results.items():
        if cat == "highlights" or not isinstance(items, list):
            continue
        for item in items:
            if isinstance(item, str):
                item = {"value": item}
            if not isinstance(item, dict):
                continue
            value = item_value(cat, item)
            if value is None or value == "":
                continue
            value = str(value)
            before = item.get(_VALUE_BEFORE[cat]) if cat in _VALUE_BEFORE else None
            attrs = {k: v for k, v in item.items()
                     if k not in _ENVELOPE_FIELDS and v != value}
            source_url = item.get("source_url") or None
            occurrences = item.get("occurrences")
            before_at, before_url = absent_before(item, table)
            yield {
                "record": "finding",
                "domain": domain,
                "category": cat,
                "level": level(cat, value, str(before) if before else None),
                "value": str(written_value(cat, item)),
                "first_seen": _month(item.get("first_seen")),
                "last_seen": _month(item.get("last_seen")),
                "occurrences": occurrences if isinstance(occurrences, int) else 1,
                "presence": presence_of(item, last_month),
                # The day of the capture that settles it, and its address.
                "presence_at": item.get("presence_at"),
                "proof_url": proof_url(item, table),
                "unread": item.get("unread"),
                "quiet_pages": item.get("quiet_pages"),
                "appeared": item.get("appeared"),
                "source_url": source_url,
                "source_captured_at": capture_time(source_url),
                "source_page_id": item.get("source_page_id"),
                # Every capture that shows the value, by number (the `pages`
                # of the scan line), and the address of the last one.
                "pages": item.get("pages") or None,
                "last_source_url": capture_address(table, last_page(item.get("pages"))),
                # What each archive saw of the value, on a scan that read
                # Common Crawl too; null on a Wayback-only scan.
                "sources": item.get("sources") if isinstance(item.get("sources"), dict) else None,
                "attrs": attrs,
                # The capture of its page just before it appeared, without it.
                "absent_before_at": before_at,
                "absent_before_url": before_url,
            }


def _ratio(done, wanted) -> float | None:
    if not isinstance(done, int) or not isinstance(wanted, int) or wanted <= 0:
        return None
    return round(min(done, wanted) / wanted, 3)


def scan_record(report: dict, findings: int) -> dict:
    """The first line: what the scan was, how much of the archive it read and
    what stopped it short."""
    meta = report.get("meta") if isinstance(report.get("meta"), dict) else {}
    status = report.get("status") or ("failed" if meta.get("error") else "completed")
    return {
        "record": "scan",
        "schema_version": SCHEMA_VERSION,
        "tool": "WayTrace",
        "tool_version": APP_VERSION,
        "exported_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "domain": report.get("domain") or meta.get("domain"),
        "url_id": report.get("url_id"),
        "status": status,
        "error": meta.get("error"),
        "completed_at": report.get("completed_at"),
        "period_first": _month(meta.get("date_first_seen")),
        "period_last": _month(meta.get("date_last_seen")),
        "last_read": meta.get("last_read"),
        "snapshots_found": meta.get("total_snapshots_found"),
        "snapshots_selected": meta.get("snapshots_analyzed"),
        "pages_attempted": meta.get("pages_attempted"),
        "pages_scraped": meta.get("pages_scraped"),
        "pages_failed": meta.get("pages_failed"),
        "coverage": _ratio(meta.get("pages_attempted"), meta.get("snapshots_analyzed")),
        "truncated": bool(meta.get("truncated")),
        "truncation_reason": meta.get("truncation_reason"),
        "limits": _limits(meta),
        "duration_seconds": meta.get("scan_duration_seconds"),
        "findings": findings,
        # True on the sample report, whose data is invented; null on a scan.
        "demo": meta.get("demo") is True or None,
        # Last, being long: the captures the `pages` of the findings number.
        "pages": report.get("pages"),
    }


def iter_jsonl(report: dict) -> Iterator[str]:
    """The report as JSON Lines: the scan record, then one line per finding.
    Each line ends with a newline and holds no other."""
    count = sum(1 for _ in iter_findings(report))
    yield _line(scan_record(report, count))
    for record in iter_findings(report):
        yield _line(record)


def _line(record: dict) -> str:
    # ensure_ascii=False keeps the archived text readable in grep; json.dumps
    # escapes the line breaks inside values, so a record is always one line.
    return json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n"

