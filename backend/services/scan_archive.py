"""A scan in one file: kept past its expiry, handed to somebody, opened again
with every view of the report and without a request to an archive.

The file (docs/ARCHIVE_FORMAT.md) is JSON Lines compressed with gzip. Not a
zip: a list of records has no file names, so nothing in it can name a path,
and it is read from its first byte to its last, a line at a time, so nothing
announces a size that has to be believed.

``write`` makes one from a stored scan, ``read`` checks one, ``store`` puts
what it holds in the database, under a new id. ``read`` treats the file as
hostile: every record against scan_archive_schema.py, and a bound on
everything that grows (the file, what it expands to, a line, the number of
each thing, the time it takes). It writes nothing: a file is stored whole once
it has been read whole, or not at all.

What an import does not take from the file: the id of the scan, whose it is,
how long it is kept, and whatever is worked out from the findings (the
highlights, the totals, the outline). ``meta.imported`` marks the scan for as
long as it exists. The checksum tells that a file is the one that was written,
not that what it says is true: anybody can write a file, checksum included.

The case file of the reader (frontend/casefile.js) stays in their browser. A
page may add it to the file it saves, in a second gzip member after the scan
(frontend/scanarchive.js), and takes it off before it sends the file back.
One that reaches this module all the same is not read.
"""
from __future__ import annotations

import asyncio
import base64
import gzip
import hashlib
import json
import re
import time
import zlib
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import BinaryIO, Iterable, Iterator

from loguru import logger

import db
from config import APP_VERSION, settings
from services import scan_archive_schema as schema
from services import demo, strata, url_inventory, value_index
from services.extractor import registry
from services.extractor.captures import pack_table, table_json
from services.extractor.highlights import compute_highlights
from services.ids import generate_url_id

# The format written, and the oldest one read. 2: the note of a file, fields
# of findings and of meta that 1 does not have. 3: a finding may name the
# capture before its value appeared (appeared_after), a field 2 does not have.
FORMAT = 3
OLDEST_FORMAT = 1
RECORD = "waytrace-archive"
EXTENSION = "waytrace"
MEDIA_TYPE = "application/gzip"

# The file as it is sent, what it may expand to, and one line of it. The
# largest scan of the default settings (3000 pages, 20 000 findings, 25 000
# addresses, 600 texts) makes a file of 13 MB that expands to 37.
MAX_FILE_BYTES = 50 * 1024 * 1024
MAX_BYTES = 200 * 1024 * 1024
# Of which the findings, the one part that is held as objects.
MAX_FINDINGS_BYTES = 64 * 1024 * 1024
MAX_LINE = 4 * 1024 * 1024
MAX_LINES = 20_000
MAX_SECONDS = 60.0

# What is written on one line.
_ITEM_MAX = 1024 * 1024
_LINE_ITEMS, _LINE_BYTES = 200, 256 * 1024
_PAGES_AT_ONCE = 50

# How the gzip member begins that a page adds for the case file: an "extra
# field" (RFC 1952) that names it. The same bytes as frontend/scanarchive.js.
CASE_HEAD = (b"\x1f\x8b\x08\x04\x00\x00\x00\x00\x00\xff"
             + (17).to_bytes(2, "little") + b"WT" + (13).to_bytes(2, "little") + b"waytrace-case")


def import_enabled() -> bool:
    """Whether this instance takes archives: SCAN_IMPORT_ENABLED, and never
    where the Settings page is switched off (config_panel_enabled), which is
    how an instance open to visitors is run."""
    return bool(settings.scan_import_enabled and settings.config_panel_enabled)


class NotArchivable(Exception):
    """This scan cannot be written as an archive."""


class Refused(Exception):
    """This file is not imported. ``code`` says why, for an interface to
    translate; ``where`` names the place in the file, never a value of it."""

    MESSAGES = {
        "not_an_archive": "This is not a WayTrace archive.",
        "older_format": "This archive has a format this version no longer reads.",
        "newer_format": "This archive was written by a newer version of WayTrace: update this instance to open it.",
        "damaged": "This archive is damaged or cut short.",
        "too_large": "This archive is larger than an instance accepts.",
        "unknown_category": "This archive has a category of findings this version does not know: "
                            "it was written by another version of WayTrace.",
        "invalid": "This archive holds something no scan writes, and nothing of it was imported.",
    }

    def __init__(self, code: str, where: str | None = None):
        super().__init__(self.MESSAGES[code] + (f" ({where})" if where else ""))
        self.code = code
        self.where = where


# ---------------------------------------------------------------------------
# Writing
# ---------------------------------------------------------------------------

def _json(value) -> bytes:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")


class _Writer:
    def __init__(self, out: BinaryIO) -> None:
        # No name and no date in the header: the same scan gives the same file
        # but for the date it says it was written.
        self._gz = gzip.GzipFile(filename="", fileobj=out, mode="wb", compresslevel=6, mtime=0)
        self._sha = hashlib.sha256()
        self._out, self._size, self._findings = out, 0, 0
        self.left_out = 0

    def problem(self, where: str) -> None:
        self.left_out += 1

    def line(self, record: str, **fields) -> None:
        self._raw(_json({"record": record, **fields}))

    def _raw(self, line: bytes) -> None:
        line += b"\n"
        self._sha.update(line)
        self._gz.write(line)
        self._size += len(line)
        if self._size > MAX_BYTES - MAX_LINE or self._out.tell() > MAX_FILE_BYTES - MAX_LINE:
            # Said now, and not by the instance that is given the file.
            raise NotArchivable("this scan is larger than an archive may be")

    def many(self, record: str, name: str, items: Iterable, **fields) -> int:
        """``items`` in the list ``name`` of as many lines as it takes."""
        head = _json({"record": record, **fields})[:-1] + b',"' + name.encode() + b'":['
        batch, size, written, begun = [], 0, 0, self._size
        for item in items:
            piece = _json(item)
            if len(piece) > _ITEM_MAX:
                self.left_out += 1
                continue
            batch.append(piece)
            size += len(piece)
            written += 1
            if len(batch) >= _LINE_ITEMS or size >= _LINE_BYTES:
                self._raw(head + b",".join(batch) + b"]}")
                batch, size = [], 0
        if batch:
            self._raw(head + b",".join(batch) + b"]}")
        if record == "findings":
            self._findings += self._size - begun
            if self._findings > MAX_FINDINGS_BYTES:
                raise NotArchivable("this scan is larger than an archive may be")
        return written

    def end(self) -> str:
        checksum = self._sha.hexdigest()
        self._gz.write(_json({"record": "end", "sha256": checksum}) + b"\n")
        self._gz.close()
        return checksum


def _write_head(w: _Writer, raw: dict, blob: bytes | None, icons: dict, now: str) -> dict:
    """Everything but the texts of the pages. Returns the counts."""
    meta = dict(raw.get("meta") or {})
    imported = bool(meta.get("imported"))
    urls_meta = meta.get("urls") if isinstance(meta.get("urls"), dict) else {}
    inventory = None
    if blob is not None:
        try:
            inventory = url_inventory.unpack(blob)
        except Exception as exc:
            logger.warning("stored URL inventory left out of an archive: {!r}", exc)
            w.problem("inventory")
    if inventory is not None or urls_meta.get("available"):
        meta.pop("urls", None)
    head = {"format": FORMAT, "written_by": APP_VERSION, "exported_at": now, "domain": raw["domain"],
            "created_at": raw.get("created_at"), "completed_at": raw.get("completed_at") or raw.get("created_at"),
            "imported": imported}
    try:
        _header(_json({"record": RECORD, **head}))
    except Refused as exc:
        raise NotArchivable(f"the {exc.where} of this scan cannot be written") from None
    w.line(RECORD, **head)
    w.line("meta", meta=schema.clean_meta({k: v for k, v in meta.items() if k not in schema.DERIVED_META}, w.problem))

    text = table_json(raw.get("captures"))
    table = json.loads(text) if text is not None else None
    if table is not None:
        if (len(table) > schema.MAX_CAPTURES or not all(map(schema.capture_fits, table))
                or any(a[0] > b[0] for a, b in zip(table, table[1:]))):
            # The findings number them: one cannot be left out.
            raise NotArchivable("the captures of this scan cannot be written")
        w.many("captures", "rows", table)

    kept = {n: data for n, (kind, data) in icons.items()
            if 0 <= n < schema.MAX_ICONS and schema.icon_fits(kind, data)}
    findings = 0
    results = json.loads(raw["results"]) if raw.get("results") else {}
    for category, items in results.items():
        if category == "highlights" or not isinstance(items, list) or not items:
            continue
        if category not in schema.CATEGORIES:
            w.left_out += len(items)
            continue

        def fitting(category=category, items=items) -> Iterator[dict]:
            for item in items:
                clean = schema.clean_finding(category, item, None if table is None else len(table), w.problem)
                if clean is None:
                    continue
                n = clean.get("image")
                if n is not None and (n not in kept or not schema.icon_is_of(clean, kept[n])):
                    w.problem("favicons.image")
                    del clean["image"]
                yield clean
        findings += w.many("findings", "items", fitting(), category=category)
    if findings > schema.MAX_FINDINGS:
        raise NotArchivable("this scan has more findings than an archive may hold")

    addresses = None
    if inventory is not None:
        summary = dict(inventory.get("summary") or {})
        if urls_meta.get("index_age_seconds") is not None:
            summary["index_age_seconds"] = urls_meta["index_age_seconds"]
        reads, notes = inventory.get("pages"), inventory.get("texts")
        w.line("inventory", summary=schema.clean_summary(summary, w.problem), reads=reads is not None, notes=notes is not None)

        def checked(rows: Iterable, fits, what: str) -> Iterator[list]:
            for row in rows:
                if fits(row):
                    yield row
                else:
                    w.problem(what)
        addresses = w.many("addresses", "rows", checked(inventory.get("entries") or (), schema.address_fits, "addresses"))
        w.many("reads", "rows", checked(([a, *m] for a, m in (reads or {}).items()), schema.reading_fits, "reads"))
        w.many("notes", "rows", checked(([a, n] for a, n in (notes or {}).items() if n), schema.note_fits, "notes"))
    return {"captures": None if table is None else len(table), "findings": findings, "addresses": addresses,
            "icons": len(kept), "_icons": {n: (icons[n][0], data) for n, data in kept.items()}}


async def write(url_id: str, out: BinaryIO) -> dict:
    """Write a stored scan in ``out``. Returns {"sha256", "counts", "left_out"}.

    Everything the report is made of, and nothing that is about whoever ran
    the scan: not its id, which opens the scan and can delete it, not the
    address it was asked from, not the account it belongs to."""
    if demo.is_demo(url_id):
        # Opened elsewhere, it would be a scan like the others: only here do
        # its views say that everything in it is invented.
        raise NotArchivable("the sample report is in every instance, and its data is invented")
    raw = await db.get_job_raw(url_id)
    if raw is None or raw.get("status") != "completed":
        raise NotArchivable("only a completed scan can be written as an archive")
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    blob, icons = await db.get_scan_urls(url_id), await db.get_scan_favicons(url_id)
    w = _Writer(out)
    counts = await asyncio.to_thread(_write_head, w, raw, blob, icons, now)
    raw = blob = None
    kept = counts.pop("_icons")

    # A few at a time: the texts of a scan are its largest part.
    listed, counts["pages"] = await db.list_scan_pages(url_id), 0
    for i in range(0, len(listed), _PAGES_AT_ONCE):
        some = listed[i:i + _PAGES_AT_ONCE]
        texts = await db.read_scan_pages(url_id, [where for where, _, _ in some])

        def _texts(some=some, texts=texts) -> None:
            for where, timestamp, url in some:
                if schema.page_fits(timestamp, url, texts.get(where)):
                    w.line("page", timestamp=timestamp, url=url, text=texts[where])
                    counts["pages"] += 1
                else:
                    w.problem("page")
        await asyncio.to_thread(_texts)

    def _close() -> str:
        for n, (kind, data) in sorted(kept.items()):
            w.line("icon", n=n, type=kind, data=base64.b64encode(data).decode("ascii"))
        w.line("totals", counts=counts, left_out=w.left_out)
        return w.end()
    return {"sha256": await asyncio.to_thread(_close), "counts": counts, "left_out": w.left_out}


# ---------------------------------------------------------------------------
# Reading
# ---------------------------------------------------------------------------

@dataclass
class Archive:
    """A file that was read whole and holds only what it may."""
    domain: str
    created_at: str
    completed_at: str
    exported_at: str
    written_by: str
    again: bool                     # the scan it was made from was itself imported
    sha256: str = ""
    left_out: int = 0
    has_case: bool = False
    meta: dict = field(default_factory=dict)
    captures: list | None = None
    results: dict[str, list] = field(default_factory=dict)
    inventory: dict | None = None
    pages: list[tuple[str, str, str]] = field(default_factory=list)
    icons: dict[int, tuple[str, bytes]] = field(default_factory=dict)


class _Lines:
    """The lines of the first gzip member of a file, bounded."""

    def __init__(self, source: BinaryIO) -> None:
        self._source = source
        self._sha = hashlib.sha256()
        self.number = 0
        self.rest = b""             # what follows the member: its first bytes

    @property
    def sha256(self) -> str:
        """Of every line given so far."""
        return self._sha.hexdigest()

    def __iter__(self) -> Iterator[bytes]:
        until = time.monotonic() + MAX_SECONDS
        unzip = zlib.decompressobj(31)
        held, waiting, total = bytearray(), b"", 0
        while not unzip.eof:
            packed = waiting or self._source.read(64 * 1024)
            try:
                # Never more than this at once, whatever the ratio.
                plain = unzip.decompress(packed, 1024 * 1024)
            except zlib.error:
                raise Refused("damaged") from None
            if not packed and not plain and not unzip.eof:
                raise Refused("damaged")
            waiting = unzip.unconsumed_tail
            total += len(plain)
            if total > MAX_BYTES or time.monotonic() > until:
                raise Refused("too_large")
            start, searched = 0, len(held)
            held += plain
            while (at := held.find(b"\n", max(start, searched))) >= 0:
                line = bytes(held[start:at])
                start = at + 1
                if len(line) > MAX_LINE:
                    raise Refused("too_large", f"line {self.number + 1}")
                self.number += 1
                if self.number > MAX_LINES:
                    raise Refused("too_large")
                yield line
                self._sha.update(line + b"\n")
            del held[:start]
            if len(held) > MAX_LINE:
                raise Refused("too_large", f"line {self.number + 1}")
        if held:
            raise Refused("damaged")
        self.rest = unzip.unused_data[:64]
        if len(self.rest) < 64:
            self.rest += self._source.read(64)


def _no_constant(name: str):
    raise ValueError(name)


def _parse(line: bytes) -> dict | None:
    """The object of a line, None when it is not one. The parser refuses a
    number of more than 4300 digits and a nesting deep enough to exhaust the
    stack by itself."""
    try:
        value = json.loads(line.decode("utf-8"), parse_constant=_no_constant)
    except (ValueError, RecursionError):
        return None
    return value if isinstance(value, dict) else None


_VERSION = re.compile(r"[0-9A-Za-z][0-9A-Za-z.+-]{0,29}\Z")
# The records in the order they come, and the fields each has.
_FIELDS = {
    RECORD: {"format", "written_by", "exported_at", "domain", "created_at", "completed_at", "imported"},
    "meta": {"meta"},
    "captures": {"rows"},
    "findings": {"category", "items"},
    "inventory": {"summary", "reads", "notes"},
    "addresses": {"rows"},
    "reads": {"rows"},
    "notes": {"rows"},
    "page": {"timestamp", "url", "text"},
    "icon": {"n", "type", "data"},
    "totals": {"counts", "left_out"},
    "end": {"sha256"},
}
_ORDER = {name: i for i, name in enumerate(_FIELDS)}
_ONCE = {RECORD, "meta", "inventory", "totals", "end"}


def _header(line: bytes) -> Archive:
    from models import _normalize_domain
    head = _parse(line)
    if head is None or head.get("record") != RECORD:
        raise Refused("not_an_archive")
    # Before anything else of it: another format may have other fields.
    version = head.get("format")
    if not isinstance(version, int) or isinstance(version, bool):
        raise Refused("not_an_archive")
    # Each format only adds to the one before it.
    if not OLDEST_FORMAT <= version <= FORMAT:
        raise Refused("newer_format" if version > FORMAT else "older_format", f"format {version}" if abs(version) < 10 ** 6 else None)
    if set(head) != _FIELDS[RECORD] | {"record"}:
        raise Refused("invalid", "header")
    domain = head["domain"]
    try:
        named = isinstance(domain, str) and len(domain) <= 255 and _normalize_domain(domain) == domain
    except ValueError:
        named = False
    if not named:
        raise Refused("invalid", "domain")
    for name in ("created_at", "completed_at", "exported_at"):
        if not schema.is_instant(head[name]):
            raise Refused("invalid", name)
    if not head["created_at"] <= head["completed_at"]:
        raise Refused("invalid", "completed_at")
    if not isinstance(head["written_by"], str) or not _VERSION.match(head["written_by"]):
        raise Refused("invalid", "written_by")
    if not isinstance(head["imported"], bool):
        raise Refused("invalid", "imported")
    return Archive(domain, head["created_at"], head["completed_at"], head["exported_at"], head["written_by"], head["imported"])


def read(source: BinaryIO) -> Archive:
    """What a file holds, or Refused. Synchronous, to be run in a thread."""
    start = source.read(2)
    if start != b"\x1f\x8b":
        raise Refused("not_an_archive")
    source.seek(0)
    lines = _Lines(source)
    found: Archive | None = None
    totals: dict | None = None
    seen: set[str] = set()
    last, ended = 0, False
    findings = findings_bytes = 0

    def bad(where: str) -> None:
        raise Refused("invalid", f"line {lines.number}: {where}")

    for line in lines:
        if found is None:
            found = _header(line)
            continue
        if ended:
            raise Refused("damaged")
        record = _parse(line)
        kind = record.pop("record", None) if record is not None else None
        if not isinstance(kind, str) or kind not in _ORDER:
            bad("record")
        if _ORDER[kind] < last or set(record) != _FIELDS[kind] or (kind in _ONCE and kind in seen) or kind == RECORD:
            bad(kind)
        last = _ORDER[kind]
        seen.add(kind)
        rows = record.get("rows")
        if "rows" in _FIELDS[kind] and not isinstance(rows, list):
            bad(kind)

        if kind == "meta":
            found.meta = schema.clean_meta(record["meta"], bad)
        elif kind == "captures":
            found.captures = found.captures if found.captures is not None else []
            if len(found.captures) + len(rows) > schema.MAX_CAPTURES:
                raise Refused("too_large", "captures")
            for row in rows:
                if not schema.capture_fits(row) or (found.captures and row[0] < found.captures[-1][0]):
                    bad("captures")
                found.captures.append(row)
        elif kind == "findings":
            category, items = record["category"], record["items"]
            if not isinstance(category, str) or not isinstance(items, list):
                bad("findings")
            if category not in schema.CATEGORIES:
                raise Refused("unknown_category", category if schema.is_slug(category) else None)
            findings += len(items)
            findings_bytes += len(line) + 1
            if findings > schema.MAX_FINDINGS or findings_bytes > MAX_FINDINGS_BYTES:
                raise Refused("too_large", "findings")
            numbered = None if found.captures is None else len(found.captures)
            found.results.setdefault(category, []).extend(
                schema.clean_finding(category, item, numbered, bad) for item in items)
        elif kind == "inventory":
            if not isinstance(record["reads"], bool) or not isinstance(record["notes"], bool):
                bad("inventory")
            found.inventory = {"summary": schema.clean_summary(record["summary"], bad), "entries": [],
                               **({"pages": {}} if record["reads"] else {}), **({"texts": {}} if record["notes"] else {})}
        elif kind in ("addresses", "reads", "notes"):
            into = (found.inventory or {}).get({"addresses": "entries", "reads": "pages", "notes": "texts"}[kind])
            if into is None:
                bad(kind)
            if len(into) + len(rows) > schema.MAX_ADDRESSES:
                raise Refused("too_large", kind)
            fits = {"addresses": schema.address_fits, "reads": schema.reading_fits, "notes": schema.note_fits}[kind]
            for row in rows:
                if not fits(row):
                    bad(kind)
                if kind == "addresses":
                    into.append(row)
                else:
                    into[row[0]] = row[1:] if kind == "reads" else row[1]
        elif kind == "page":
            if not schema.page_fits(record["timestamp"], record["url"], record["text"]):
                bad("page")
            if len(found.pages) >= db.FTS_MAX_PAGES:
                raise Refused("too_large", "pages")
            found.pages.append((record["timestamp"], record["url"], record["text"]))
        elif kind == "icon":
            data = schema.icon_bytes(record["data"])
            n = record["n"]
            if (data is None or not schema.is_count(n, schema.MAX_ICONS - 1) or n in found.icons
                    or not isinstance(record["type"], str) or not schema.icon_fits(record["type"], data)):
                bad("icon")
            found.icons[n] = (record["type"], data)
            if sum(len(d) for _, d in found.icons.values()) > schema.MAX_ICONS_BYTES:
                raise Refused("too_large", "icons")
        elif kind == "totals":
            totals = record
        else:
            # Of every line before this one.
            if record["sha256"] != lines.sha256:
                raise Refused("damaged", "checksum")
            found.sha256, ended = lines.sha256, True

    if found is None:
        raise Refused("not_an_archive")
    if not ended or totals is None or "meta" not in seen:
        raise Refused("damaged")
    found.has_case = lines.rest.startswith(CASE_HEAD)
    if lines.rest and not found.has_case:
        raise Refused("damaged", "after the end")
    entries = (found.inventory or {}).get("entries")
    if totals["counts"] != {"captures": None if found.captures is None else len(found.captures), "findings": findings,
                            "addresses": None if entries is None else len(entries), "icons": len(found.icons),
                            "pages": len(found.pages)}:
        raise Refused("damaged", "totals")
    if not schema.is_count(totals["left_out"]):
        raise Refused("invalid", "left_out")
    found.left_out = totals["left_out"]
    if entries is not None and "urls" in found.meta:
        raise Refused("invalid", "meta.urls")
    if entries is not None and len({e[0] for e in entries}) != len(entries):
        raise Refused("invalid", "addresses")
    for item in found.results.get("favicons") or ():
        if "image" in item and (item["image"] not in found.icons
                                or not schema.icon_is_of(item, found.icons[item["image"]][1])):
            raise Refused("invalid", "favicons.image")
    return found


# ---------------------------------------------------------------------------
# Storing
# ---------------------------------------------------------------------------

def _rows_to_store(found: Archive, now: str) -> tuple[dict, dict, tuple[int, bytes] | None, bytes | None]:
    """(meta, results, the packed inventory, the packed captures): what the
    file says, and what is worked out from it as a scan does at its end."""
    # The categories that collect personal data are off on this instance
    # unless it says otherwise: a file does not turn them on.
    off = registry.switched_off()
    not_kept = {c: len(found.results[c]) for c in sorted(off) if found.results.get(c)}
    results: dict[str, list] = {name: [] for name in registry.result_order()}
    results.update({c: items for c, items in found.results.items() if c not in off})
    try:
        results["highlights"] = compute_highlights(results, found.domain)
    except Exception as exc:
        # The types are checked, not what a rule may make of them.
        logger.warning("the highlights of an archive could not be computed: {!r}", exc)
        raise Refused("invalid", "findings") from None

    meta = {"domain": found.domain, **found.meta}
    if off and isinstance(meta.get("categories_searched"), list):
        meta["categories_searched"] = [c for c in meta["categories_searched"] if c not in off]
    meta["pages_indexed"] = len(found.pages)
    meta["total_findings"] = sum(len(items) for name, items in results.items() if name != "highlights")
    meta["strata"] = strata.stored(results)
    urls = None
    if found.inventory is not None:
        summary = found.inventory["summary"]
        age = summary.pop("index_age_seconds", None)
        summary["kept"] = len(found.inventory["entries"])
        inventory = {"v": url_inventory.FORMAT_VERSION, "domain": found.domain, "columns": list(url_inventory.COLUMNS),
                     **found.inventory}
        urls = (url_inventory.FORMAT_VERSION, url_inventory.pack(inventory))
        meta["urls"] = {"available": True, "index_age_seconds": age, **summary}
    elif "urls" not in meta:
        meta["urls"] = {"available": False, "reason": "not_recorded"}
    meta["imported"] = {
        "at": now, "exported_at": found.exported_at, "written_by": found.written_by, "sha256": found.sha256,
        "again": found.again, "left_out": found.left_out, "not_kept": not_kept}
    return meta, results, urls, pack_table(found.captures) if found.captures is not None else None


async def store(found: Archive, owner_id: int | None) -> str:
    """Store what a file holds as a scan of ``owner_id`` (None: the anonymous
    owner of an instance without accounts), and return its new id. It is then
    a scan like the others: kept as long as they are from today, deleted the
    same way, never published."""
    from store import retention_timedelta
    now = datetime.now(timezone.utc)
    meta, results, urls, captures = await asyncio.to_thread(_rows_to_store, found, now.strftime("%Y-%m-%dT%H:%M:%SZ"))
    source = found.meta.get("source")
    url_id = generate_url_id()
    meta_text, results_text = await asyncio.to_thread(lambda: (json.dumps(meta), json.dumps(results)))
    await db.insert_imported_scan(
        url_id=url_id, domain=found.domain, created_at=found.created_at, completed_at=found.completed_at,
        expires_at=now + retention_timedelta(), meta=meta_text, results=results_text, user_id=owner_id,
        source=source if source != "wayback" else None, captures=captures, urls=urls,
        favicons=[(n, kind, data) for n, (kind, data) in sorted(found.icons.items())], pages=found.pages)
    # What it has in common with the other scans. Best effort, as after a scan.
    await value_index.index_scan(url_id, results, meta)
    return url_id
