"""What a WayTrace archive may hold: the shape of each of its records.

A file somebody hands over is hostile until proved otherwise, and what it holds
ends in the same tables, the same exports and the same pages as a scan of this
instance. So every value is checked here against a closed description: a field
that is not in it, a type, a length, a date or an address that does not fit is
a problem, and ``services/scan_archive.py`` refuses the file. Nothing is
repaired on the way in.

The same functions run when an archive is written. There, a problem leaves the
value out and is counted in the header (``left_out``): a file this module wrote
is one it can read.

Each ``clean_*`` returns what may be kept, and calls ``problem(where)`` for
each value that may not. ``where`` names a place in the file, never a value of
it: it is shown to whoever imports, and written in the log.

A record says nothing of what WayTrace works out by itself, and what it could
lie about: the highlights, the outline of the site, the totals are computed
again from the findings at import. docs/ARCHIVE_FORMAT.md describes the file
for a reader.
"""
from __future__ import annotations

import base64
import binascii
import functools
import hashlib
import math
import re
import time
from datetime import datetime, timedelta, timezone
from typing import Callable

from services import site_files, url_inventory
from services.extractor import registry
from services.extractor.captures import spans_of
from services.extractor.core_categories import LABEL_ALIASES
from services.extractor.presence import STATES as PRESENCE_STATES
from services.favicon_hash import IMAGE_TYPES, _KEEP_MAX_BYTES, _KEEP_MAX_ICONS, _KEEP_MAX_TOTAL, image_type

Problem = Callable[[str], None]

# How many of each a file may hold. Well over the largest scan an instance
# makes with its default settings (3000 pages, 25 000 addresses).
MAX_CAPTURES = 200_000
MAX_FINDINGS = 200_000
MAX_ADDRESSES = 250_000          # url_inventory.BUILD_MAX_ADDRESSES
MAX_ICONS, MAX_ICON_BYTES, MAX_ICONS_BYTES = _KEEP_MAX_ICONS, _KEEP_MAX_BYTES, _KEEP_MAX_TOTAL
# An icon of a few kilobytes can ask the browser that shows it for gigabytes.
MAX_ICON_SIDE = 2048

MAX_TEXT = 20_000                # a field of a finding; the longest an extractor keeps is 5 000
MAX_URL = 8_192
MAX_LIST = 1_000
MAX_COUNT = 1_000_000_000
# The oldest date of an archived page. The Wayback Machine starts in 1996, and
# a few captures of its index carry an earlier date.
FIRST_YEAR = 1980

CATEGORIES = frozenset(registry.names()) | frozenset(LABEL_ALIASES)
SOURCES = ("wayback", "commoncrawl", "both")


# ---------------------------------------------------------------------------
# Simple values
# ---------------------------------------------------------------------------

_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
_SLUG = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.:/ -]{0,79}\Z")
_STAMP = re.compile(r"([0-9]{4})([0-9]{2})([0-9]{2})([0-9]{2})([0-9]{2})([0-9]{2})\Z")
_MONTH = re.compile(r"([0-9]{4})-(0[1-9]|1[0-2])\Z")
_DAY = re.compile(r"([0-9]{4})-([0-9]{2})-([0-9]{2})\Z")
_ISO = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z\Z")
_WEB = re.compile(r"https?://[^/\s]", re.I)
_REPLAY = re.compile(r"https://web\.archive\.org/web/[0-9]{4,14}(?:[a-z]{2}_)?/.")
_RECORD = re.compile(r"https://index\.commoncrawl\.org/.")
_RUNS = re.compile(r"[1-9][0-9]{0,6}(?:-[1-9][0-9]{0,6})?(?:,[1-9][0-9]{0,6}(?:-[1-9][0-9]{0,6})?)*\Z")


def _latest() -> str:
    """Tomorrow, as a timestamp: a day is left to a clock that runs ahead."""
    return _tomorrow(int(time.time() // 60))


@functools.lru_cache(maxsize=2)
def _tomorrow(minute: int) -> str:
    return (datetime.now(timezone.utc) + timedelta(days=1)).strftime("%Y%m%d%H%M%S")


def is_text(value, limit: int = MAX_TEXT) -> bool:
    """A string that JSON, UTF-8 and SQLite can all write: half of a surrogate
    pair is one that none of them can."""
    if not isinstance(value, str) or len(value) > limit:
        return False
    if value.isascii():
        return True
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def is_count(value, most: int = MAX_COUNT) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= most


def is_number(value) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    return math.isfinite(value) and abs(value) <= 1e15 if isinstance(value, float) else abs(value) <= 10 ** 15


def is_stamp(value) -> bool:
    """14 digits that are an instant, not before FIRST_YEAR nor in the future."""
    m = _STAMP.match(value) if isinstance(value, str) else None
    if m is None:
        return False
    y, mo, d, h, mi, s = map(int, m.groups())
    if y < FIRST_YEAR or value > _latest() or h > 23 or mi > 59 or s > 59:
        return False
    try:
        datetime(y, mo, d)
    except ValueError:
        return False
    return True


def is_month(value) -> bool:
    m = _MONTH.match(value) if isinstance(value, str) else None
    return m is not None and int(m.group(1)) >= FIRST_YEAR and value.replace("-", "") <= _latest()[:6]


def is_day(value) -> bool:
    return isinstance(value, str) and _DAY.match(value) is not None and is_stamp(value.replace("-", "") + "000000")


def is_instant(value) -> bool:
    """When a scan was made or written: "2026-12-24T10:00:00Z", in the past
    (a day is left to a clock that runs ahead)."""
    if not isinstance(value, str) or _ISO.match(value) is None:
        return False
    try:
        at = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return False
    return at.year >= 2015 and at <= datetime.now(timezone.utc) + timedelta(days=1)


def is_web(value) -> bool:
    """An http or https address, nothing a browser would run."""
    return is_text(value, MAX_URL) and _WEB.match(value) is not None and _CONTROL.search(value) is None


def is_evidence(value) -> bool:
    """The address of an archived capture, as the scan writes it: the report
    calls such a link the proof of a value."""
    return is_web(value) and (_REPLAY.match(value) or _RECORD.match(value)) is not None


def is_slug(value) -> bool:
    return isinstance(value, str) and _SLUG.match(value) is not None


def is_tree(value, depth: int = 6, room: list | None = None) -> bool:
    """Plain JSON of a modest size: what a token says of itself, the
    measurements of a scan."""
    room = [3000] if room is None else room
    room[0] -= 1
    if room[0] < 0:
        return False
    if value is None or isinstance(value, bool):
        return True
    if isinstance(value, str):
        return is_text(value)
    if isinstance(value, (int, float)):
        return is_number(value)
    if depth <= 0:
        return False
    if isinstance(value, dict):
        return all(is_text(k, 200) and is_tree(v, depth - 1, room) for k, v in value.items())
    return isinstance(value, list) and all(is_tree(v, depth - 1, room) for v in value)


# ---------------------------------------------------------------------------
# The findings
# ---------------------------------------------------------------------------

# What an extractor adds to the fields its category declares (registry.py).
EXTRA_FIELDS: dict[str, tuple[str, ...]] = {
    "emails": ("cited", "named"),
    "persons": ("declared",),
    "subdomains": ("index_only", "source"),
    "technologies": ("source",),
    "api_keys": ("encrypted", "fingerprint", "kind", "service_account", "tier"),
    "cloud_buckets": ("bucket",),
    "analytics_trackers": ("pivot_url", "platform"),
    "endpoints": ("host", "index_answer", "index_codes"),
    # The host of a link off the main one, a path being known by its host too.
    "assets": ("host",),
    "phones": ("value",),
    "organizations": ("logo",),
    "linked_documents": ("address", "copy_at", "copy_kind", "copy_url", "index_answer", "index_codes"),
    "html_comments": ("full_length", "has_credentials", "secret_sha8", "variants_left_out"),
    "meta_info": ("cdn_host", "full_length", "hreflang"),
    "html_titles": ("full_length",),
    "jwt_tokens": ("alg", "secret_sha8"),
    "directory_listings": ("entries", "sensitive_entries", "variants_left_out"),
    "hidden_fields": ("form_actions", "full_length", "secret_sha8", "variants_left_out"),
    "internal_ips": ("contexts", "example", "variants_left_out"),
    "connection_strings": ("sample",),
    "favicons": ("image", "md5", "sha256", "shodan"),
    "french_business_ids": ("city", "pivot_url", "siren"),
    "pgp_keys": ("armor", "cited", "key_id"),
    "support_chat": ("cited", "label"),
    "email_marketing": ("cited", "label"),
    "payment_processors": ("cited", "label"),
    "mobile_apps": ("kind",),
    "cdn_accounts": ("label",),
    "source_code_leaks": ("datasource", "included_files", "ssi_directive", "ssi_target"),
    "error_messages": ("db_host", "db_user", "file", "line", "product_version"),
    "server_paths": ("os_user",),
    "sensitive_paths": ("copy_at", "copy_kind", "copy_url", "index_answer", "index_codes"),
    "external_resources": ("insecure", "known_cdn", "sri"),
    "csp_sources": ("report_account", "report_vendor"),
    "related_domains": ("evidence_url",),
    "microsoft365_tenants": ("tenant_id", "tenant_name"),
    "baas_configs": ("cited", "region"),
    # An account a page only cites: a link, a text, an example of code.
    "bug_bounty_programs": ("cited",),
    "captcha_providers": ("cited",),
    "job_boards": ("cited",),
    "status_pages": ("cited",),
    "auth_providers": ("host",),
    "cloud_resource_ids": ("region",),
    "affiliate_ids": ("sample_url",),
    "usernames": ("date", "file", "revision"),
    "bank_details": ("bank_code",),
    "invite_links": ("has_password", "tenant_id", "workspace"),
    "shared_documents": ("doc_type", "tenant", "workspace_domain"),
    "paste_and_file_hosting": ("has_key",),
    "darknet_addresses": ("validated",),
    # What the files of the site add (file_reader.py): a value only the file
    # of a host gave, a record of an ads.txt, the files themselves.
    "adsense_ids": ("relationship",),
    "sitemaps_and_robots": ("expires", "sellers"),
}
# The older names of a category hold what the category does.
_RENAMED = {"jwt": "jwt_tokens", "bug_bounty": "bug_bounty_programs", "crypto": "crypto_addresses",
            "dirlist": "directory_listings"}

_FLAGS = frozenset({"cited", "encrypted", "example", "has_credentials", "has_key", "has_password", "index_only", "insecure",
                    "known_cdn", "leak", "sri", "validated"})
_COUNTS = frozenset({"full_length", "sellers", "variants_left_out"})
_LISTS = frozenset({"contexts", "entries", "form_actions", "included_files", "named", "sensitive_claims", "sensitive_entries"})
# Addresses WayTrace writes itself, and shows as links.
_LINKS = frozenset({"pivot_url", "raw_url"})

_EVERYWHERE = frozenset({"first_seen", "last_seen", "occurrences", "pages", "presence", "presence_at", "proof",
                         "unread", "quiet_pages", "appeared", "appeared_after", "source_url", "source_page_id", "sources",
                         "read_in"})


def fields_of(category: str) -> frozenset[str]:
    """The fields a finding of this category may have, the common ones apart."""
    name = _RENAMED.get(category, category)
    spec = registry.REGISTRY.get(name)
    declared = {f for f, _ in spec.fields} if spec is not None else {"value", "type", "name", "url"}
    return frozenset(declared | set(EXTRA_FIELDS.get(name, ())))


_FIELDS: dict[str, frozenset[str]] = {}


def _is_scalar(value) -> bool:
    return value is None or isinstance(value, bool) or is_text(value) or is_number(value)


def _is_sources(value) -> bool:
    return isinstance(value, dict) and 0 < len(value) <= 2 and all(
        name in ("wayback", "commoncrawl") and isinstance(seen, dict)
        and set(seen) == {"first_seen", "last_seen", "occurrences"}
        and is_month(seen["first_seen"]) and is_month(seen["last_seen"]) and is_count(seen["occurrences"])
        for name, seen in value.items())


# What a value was read in, when it was not in pages alone.
_READ_IN = ("page", *site_files.KINDS)
# What the structured data of a page gives of a person (declared_links.py).
_DECLARED = frozenset({"email", "phone", "url", "job", "org"})


def _is_declared(value) -> bool:
    return isinstance(value, dict) and set(value) <= _DECLARED and all(
        isinstance(said, list) and 0 < len(said) <= 100 and all(is_web(v) if kind == "url" else is_text(v) for v in said)
        for kind, said in value.items())


def _runs_fit(value, captures: int | None) -> bool:
    """"1-4,9": ascending, and no capture that is not in the file."""
    if captures is None or not isinstance(value, str) or len(value) > 500_000 or _RUNS.match(value) is None:
        return False
    before = 0
    for a, b in spans_of(value):
        if a <= before or b < a:
            return False
        before = b
    return before <= captures


def _field_fits(category: str, field: str, value, captures: int | None) -> bool:
    if field in _EVERYWHERE:
        if field in ("first_seen", "last_seen"):
            return is_month(value)
        if field in ("occurrences", "unread", "quiet_pages"):
            return is_count(value)
        if field == "pages":
            return _runs_fit(value, captures)
        if field == "presence":
            return value in PRESENCE_STATES
        if field == "presence_at":
            return is_day(value)
        if field == "appeared":
            return value == "proved"
        if field == "source_url":
            return is_evidence(value)
        if field == "source_page_id":
            # Without a table of captures the number points at nothing.
            return is_count(value, captures or MAX_CAPTURES) and value > 0
        if field == "appeared_after":
            return captures is not None and is_count(value, captures) and value > 0
        if field == "proof":
            return is_evidence(value) if isinstance(value, str) else (
                captures is not None and is_count(value, captures) and value > 0)
        if field == "read_in":
            return (isinstance(value, list) and 0 < len(value) <= len(_READ_IN) and all(k in _READ_IN for k in value)
                    and len(set(value)) == len(value) and value != ["page"])
        return _is_sources(value)
    if field in _FLAGS:
        return value is None or isinstance(value, bool)
    if field in _COUNTS:
        return is_count(value)
    if field in _LISTS:
        return isinstance(value, list) and len(value) <= MAX_LIST and all(is_text(v) for v in value)
    if field in _LINKS:
        return value is None or value == "" or is_web(value)
    if field == "copy_url":
        return is_evidence(value)
    if field == "index_codes":
        return isinstance(value, list) and len(value) <= 100 and all(is_count(v, 999) for v in value)
    if field == "declared":
        return _is_declared(value)
    if field == "claims":
        return isinstance(value, dict) and is_tree(value)
    if field == "image":
        return is_count(value, MAX_ICONS - 1)
    if field in ("md5", "sha256"):
        return isinstance(value, str) and re.fullmatch("[0-9a-f]{32}|[0-9a-f]{64}", value) is not None
    return _is_scalar(value)


def clean_finding(category: str, item, captures: int | None, problem: Problem) -> dict | None:
    """A finding with the fields that fit. ``captures`` is how many captures
    the file has, None when the scan kept none."""
    if not isinstance(item, dict):
        problem(category)
        return None
    known = _FIELDS.get(category)
    if known is None:
        known = _FIELDS[category] = fields_of(category)
    out = {}
    for field, value in item.items():
        if (field in _EVERYWHERE or field in known) and _field_fits(category, field, value, captures):
            out[field] = value
        else:
            problem(f"{category}.{field if is_slug(field) else '?'}")
    if out.get("first_seen", "") > out.get("last_seen", "9999"):
        problem(f"{category}.last_seen")
        out.pop("last_seen")
    if not any(field in known and out[field] not in (None, "") for field in out):
        problem(category)
        return None
    return out


# ---------------------------------------------------------------------------
# The captures, the pages, the icons
# ---------------------------------------------------------------------------

def capture_fits(row) -> bool:
    return (isinstance(row, list) and len(row) == 3 and is_stamp(row[0]) and is_web(row[1])
            and (row[2] is None or (is_web(row[2]) and _RECORD.match(row[2]) is not None)))


def page_fits(timestamp, url, text) -> bool:
    from db import FTS_MAX_CHARS_PER_PAGE
    return is_stamp(timestamp) and is_web(url) and is_text(text, FTS_MAX_CHARS_PER_PAGE) and bool(text)


def _png_side(data: bytes) -> int | None:
    if len(data) < 24 or data[12:16] != b"IHDR":
        return None
    return max(int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big"))


def _jpeg_side(data: bytes) -> int | None:
    i = 2
    while i + 9 <= len(data):
        if data[i] != 0xFF:
            return None
        marker = data[i + 1]
        if marker == 0xFF:                       # padding
            i += 1
            continue
        if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
            return max(int.from_bytes(data[i + 5:i + 7], "big"), int.from_bytes(data[i + 7:i + 9], "big"))
        i += 2 + int.from_bytes(data[i + 2:i + 4], "big")
    return None


def _webp_side(data: bytes) -> int | None:
    kind, body = data[12:16], data[20:30]
    if len(body) < 10:
        return None
    if kind == b"VP8X":
        return 1 + max(int.from_bytes(body[4:7], "little"), int.from_bytes(body[7:10], "little"))
    if kind == b"VP8 ":
        return max(int.from_bytes(body[6:8], "little") & 0x3FFF, int.from_bytes(body[8:10], "little") & 0x3FFF)
    if kind == b"VP8L":
        bits = int.from_bytes(body[1:5], "little")
        return 1 + max(bits & 0x3FFF, (bits >> 14) & 0x3FFF)
    return None


def _ico_side(data: bytes) -> int | None:
    """The largest of the images of an ICO. What its directory says of them is
    a byte each; what a browser decodes is what each image says of itself."""
    count, side = int.from_bytes(data[4:6], "little"), 0
    if count > 64 or len(data) < 6 + 16 * count:
        return None
    for n in range(count):
        entry = data[6 + 16 * n:22 + 16 * n]
        size, at = int.from_bytes(entry[8:12], "little"), int.from_bytes(entry[12:16], "little")
        image = data[at:at + size]
        if image.startswith(b"\x89PNG\r\n\x1a\n"):
            own = _png_side(image)
        elif len(image) >= 16:
            own = max(abs(int.from_bytes(image[4:8], "little", signed=True)),
                      abs(int.from_bytes(image[8:12], "little", signed=True)) // 2)
        else:
            own = None
        if own is None:
            return None
        side = max(side, own)
    return side


def image_side(kind: str, data: bytes) -> int | None:
    """The larger side of an icon in pixels, read in its header; None when the
    header does not say."""
    if kind == "image/png":
        return _png_side(data)
    if kind == "image/gif":
        return max(int.from_bytes(data[6:8], "little"), int.from_bytes(data[8:10], "little")) if len(data) >= 10 else None
    if kind == "image/jpeg":
        return _jpeg_side(data)
    if kind == "image/webp":
        return _webp_side(data)
    return _ico_side(data) if kind == "image/x-icon" else None


def icon_fits(kind, data: bytes) -> bool:
    if kind not in IMAGE_TYPES or not 0 < len(data) <= MAX_ICON_BYTES or image_type(data) != kind:
        return False
    side = image_side(kind, data)
    return side is not None and 0 < side <= MAX_ICON_SIDE


def icon_bytes(text) -> bytes | None:
    if not isinstance(text, str) or len(text) > MAX_ICON_BYTES * 2:
        return None
    try:
        return base64.b64decode(text, validate=True)
    except (binascii.Error, ValueError):
        return None


def icon_is_of(item: dict, data: bytes) -> bool:
    """The fingerprints a favicon is given are those of the icon shown."""
    return ((item.get("md5") or "") in ("", hashlib.md5(data).hexdigest())
            and (item.get("sha256") or "") in ("", hashlib.sha256(data).hexdigest()))


# ---------------------------------------------------------------------------
# The URL inventory
# ---------------------------------------------------------------------------

def _is_moment(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0 and is_stamp(f"{value:014d}")


def _points(value, urls: int) -> bool:
    """[timestamp, which of the urls]"""
    return isinstance(value, list) and len(value) == 2 and _is_moment(value[0]) and is_count(value[1], urls - 1)


def _is_status(value) -> bool:
    return is_count(value, 999)


def address_fits(row) -> bool:
    """An entry of url_inventory.COLUMNS. The address is that of its URLs:
    the one is read, the others are opened."""
    if not isinstance(row, list) or len(row) != len(url_inventory.COLUMNS):
        return False
    (key, urls, kind, sensitive, state, removed_by, first, last, captures, statuses, elided, codes, mimetypes,
     versions, size, last_ok, gone) = row
    return (is_text(key, MAX_URL) and isinstance(urls, list) and 0 < len(urls) <= url_inventory.MAX_FORMS + 1
            and all(is_web(u) and url_inventory.address_of(u) == key for u in urls)
            and kind in url_inventory.KINDS and (sensitive is None or is_slug(sensitive))
            and state in url_inventory.STATES
            and removed_by in (("gone", "redirect") if state == "removed" else (None,))
            and _points(first, len(urls)) and _points(last, len(urls)) and first[0] <= last[0]
            and is_count(captures)
            and isinstance(statuses, list) and len(statuses) <= url_inventory.MAX_RUNS
            and all(isinstance(r, list) and len(r) == 4 and _is_status(r[0]) and _is_moment(r[1]) and _is_moment(r[2])
                    and is_count(r[3]) for r in statuses)
            and is_count(elided)
            and isinstance(codes, list) and len(codes) <= 200 and all(_is_status(c) for c in codes)
            and isinstance(mimetypes, list) and len(mimetypes) <= url_inventory.MAX_MIMETYPES
            and all(is_text(m, 300) for m in mimetypes)
            and is_count(versions) and (size is None or is_count(size, 10 ** 13))
            and (last_ok is None or _points(last_ok, len(urls)))
            and (gone is None if state != "removed" else isinstance(gone, list) and len(gone) == 3
                 and _is_moment(gone[0]) and _is_status(gone[1]) and is_count(gone[2], len(urls) - 1)))


def reading_fits(row) -> bool:
    """[address, latest capture downloaded, latest one read or null]"""
    return (isinstance(row, list) and len(row) == 3 and is_text(row[0], MAX_URL) and _is_moment(row[1])
            and (row[2] is None or _is_moment(row[2])))


# What page_history.notes_of writes of a capture.
_NOTES = frozenset({"challenge", "outage", "shell", "truncated", "empty", "file"})


def note_fits(row) -> bool:
    """[address, [[timestamp, what], [timestamp, "same", timestamp, url or null], ...]]"""
    return (isinstance(row, list) and len(row) == 2 and is_text(row[0], MAX_URL) and isinstance(row[1], list)
            and 0 < len(row[1]) <= MAX_CAPTURES and all(
                isinstance(n, list) and len(n) >= 2 and is_stamp(n[0]) and (
                    (len(n) == 2 and n[1] in _NOTES)
                    or (len(n) == 4 and n[1] == "same" and is_stamp(n[2]) and (n[3] is None or is_web(n[3]))))
                for n in row[1]))


_SUMMARY = {
    **{k: is_count for k in ("addresses", "kept", "dropped", "sensitive", "rows_read", "rows_skipped", "downloaded",
                             "downloaded_total")},
    "sampling": is_slug,
    "index_age_seconds": lambda v: v is None or is_count(v),
    **{k: lambda v: v is None or is_month(v) for k in ("index_first", "index_last", "recent_since")},
    "by_state": lambda v: _is_tally(v, url_inventory.STATES),
    "by_kind": lambda v: _is_tally(v, url_inventory.KINDS),
    "years": lambda v: isinstance(v, list) and len(v) <= 100 and all(_is_year_row(r) for r in v),
    "most_active_years": lambda v: isinstance(v, list) and len(v) <= 3 and all(_is_year(y) for y in v),
}


def _is_tally(value, names) -> bool:
    return isinstance(value, dict) and set(value) <= set(names) and all(is_count(n) for n in value.values())


def _is_year(value) -> bool:
    return isinstance(value, str) and is_month(value + "-01")


def _is_year_row(row) -> bool:
    return (isinstance(row, dict) and set(row) <= {"year", "captures", "appeared", "removed", "went_quiet"}
            and _is_year(row.get("year")) and all(is_count(n) for k, n in row.items() if k != "year"))


def clean_summary(summary, problem: Problem) -> dict:
    return _clean(summary, _SUMMARY, "inventory", problem)


# ---------------------------------------------------------------------------
# What the scan says of itself
# ---------------------------------------------------------------------------

def _maybe(fits: Callable) -> Callable:
    return lambda v: v is None or fits(v)


def _is_flag(value) -> bool:
    return isinstance(value, bool)


def _is_measures(value) -> bool:
    return isinstance(value, dict) and is_tree(value)


def _is_counts(value) -> bool:
    return isinstance(value, dict) and len(value) <= 200 and all(is_slug(k) and is_count(n) for k, n in value.items())


def _is_extraction(value) -> bool:
    return isinstance(value, dict) and len(value) <= 40 and all(
        is_slug(k) and (is_count(v) or _is_counts(v)) for k, v in value.items())


def _is_site_files(value) -> bool:
    """What the scan read of the scripts and other files of the site, and why
    not the others (services/site_files.py, meta_of)."""
    return isinstance(value, dict) and set(value) <= {
        "files", "by_kind", "pages_left_out", "candidates", "left_out", "reason", "read", "unlisted", "captures"} and all(
        _is_tally(v, site_files.KINDS) if k in ("by_kind", "read") else _is_counts(v) if k == "left_out"
        else v is None or is_slug(v) if k == "reason" else _is_kinds(v) if k == "unlisted"
        else is_count(v) for k, v in value.items())


def _is_kinds(value) -> bool:
    return (isinstance(value, list) and all(isinstance(k, str) for k in value)
            and len(set(value)) == len(value) and set(value) <= set(site_files.KINDS))


# meta, field by field (docs/SCHEMA.md). Not in it because the import works
# them out: total_findings, strata, pages_indexed, imported. Not in it
# because they are not for a reader: error_detail.
_META: dict[str, Callable] = {
    **{k: _maybe(is_count) for k in (
        "total_snapshots_found", "snapshots_analyzed", "pages_attempted", "pages_scraped", "pages_failed",
        "pages_blocked", "pages_abandoned", "pages_truncated", "pages_unextracted", "pages_deduped",
        "pages_same_content", "requests_sent", "connections_opened", "pages_redated", "pages_from_cache",
        "unique_paths", "index_age_seconds", "pages_missing", "pages_unreachable")},
    **{k: _maybe(_is_flag) for k in ("search_partial", "text_lines", "truncated", "narrow_sample", "index_stale")},
    "truncation_reason": _maybe(is_slug),
    # Why the index was read in part: "interrupted", or "limit".
    "index_partial": _maybe(is_slug),
    "last_read": _maybe(is_day),
    "date_first_seen": _maybe(is_month),
    "date_last_seen": _maybe(is_month),
    "scan_duration_seconds": _maybe(lambda v: is_number(v) and v >= 0),
    "extraction": _is_extraction,
    "site_files": _is_site_files,
    "extractor": lambda v: is_count(v, 10_000) and v > 0,
    "pages_inconclusive": _is_counts,
    "timings": _is_measures,
    "archive": _is_measures,
    "commoncrawl": _is_measures,
    "source": lambda v: v in SOURCES,
    "sources": lambda v: isinstance(v, list) and len(v) <= 2 and set(map(str, v)) <= {"wayback", "commoncrawl"},
    "sources_failed": lambda v: isinstance(v, dict) and set(v) <= {"wayback", "commoncrawl"} and all(map(is_slug, v.values())),
    "categories_searched": lambda v: isinstance(v, list) and len(v) <= len(CATEGORIES) and all(
        isinstance(c, str) and c in CATEGORIES for c in v),
}
# Why a scan has no URL inventory: all that is written of `urls`, which else
# repeats the summary of the inventory.
_META["urls"] = lambda v: (isinstance(v, dict) and set(v) <= {"available", "reason"} and v.get("available") is False
                           and (v.get("reason") is None or is_slug(v["reason"])))
# What the import, or the export, takes elsewhere.
DERIVED_META = frozenset({"domain", "total_findings", "strata", "pages_indexed", "imported", "error_detail"})


def _clean(value, shape: dict[str, Callable], name: str, problem: Problem) -> dict:
    if not isinstance(value, dict):
        problem(name)
        return {}
    out = {}
    for key, v in value.items():
        if key in shape and shape[key](v):
            out[key] = v
        else:
            problem(f"{name}.{key if is_slug(key) else '?'}")
    return out


def clean_meta(meta, problem: Problem) -> dict:
    return _clean(meta, _META, "meta", problem)
