"""The captures a scan read, and which of them showed each value.

A finding used to keep one capture, the first that showed it. A value read on
300 pages had a single link: nothing could be opened but its first capture,
and "seen on the same page" compared first captures only. ``process_page``
already knew every value each page showed; it is kept here.

While the scan runs, each accumulator has a log (``accum["_log"]``) that gives
every capture a number in the order it came, and each value holds the captures
that showed it as the bits of one integer (``entry["_on"]``). An integer
because a scan can hold thousands of values over thousands of pages: a value
costs one bit per capture, 625 bytes at most for 5 000 captures whether it was
seen twice or everywhere, and the values met on one page only share that
page's integer.

The index lists captures nobody downloaded whose content is that of one that
was read: same path, same digest. A scan leaves them out of its selection for
that reason, and used to forget them: a page unchanged from 2012 to 2024 was
last seen in 2012. They count as read, at their date
(``CaptureLog.count_identical``). Not for what a page's HTTP headers said: a
digest is that of the body, and the server that sent the same page in 2012 and
in 2024 may have changed in between. For those values such a capture is one
nobody read.

Once every page is in, ``settle`` numbers the captures read by date, 1 being
the oldest, and writes on each value what follows from its captures: ``pages``
(the runs of their numbers, "1-4,9,12-15"), its first capture, its dates, its
count, and whether it is still there (presence.py). ``capture_table`` is what the numbers point into: one
``[timestamp, url, address]`` per capture, the address being None when it is
``https://web.archive.org/web/{timestamp}/{url}``.

A subdomain can be known from the address of a capture nobody could read. That
capture dates and counts the subdomain, and has no number: it was not read.
"""
from __future__ import annotations

import gzip
import json
import re
from dataclasses import dataclass, replace
from operator import itemgetter

from .helpers import ts_to_month
from .presence import Judge, Known
from .url_credentials_extract import mask_url_passwords

LOG = "_log"
ON = "_on"
# The same, for a value read in the address of the capture and not in the page.
AT = "_at"
# Set by helpers.update_entity on what a page did not show: a subdomain known
# from an address. Its presence is not judged.
UNTRACKED = "_untracked"
TABLE, IDENTICAL, READINGS, TWINS = "_table", "_identical", "_readings", "_twins"
_RUN_RE = re.compile("1+")


def wayback_link(timestamp: str, url: str) -> str:
    return f"https://web.archive.org/web/{timestamp}/{url}"


@dataclass(slots=True)
class Capture:
    timestamp: str
    url: str
    address: str | None = None      # only Common Crawl's captures have one of their own
    read: bool = True               # False: only its address is known
    archive: str = "wayback"
    whole: bool = False             # read to its end, and the page itself: it proves what it lacks
    same_as: int | None = None      # number of the capture read whose content it has
    kind: str | None = None         # "script", "robots", "sitemap": not a page (services/site_files.py)


class CaptureLog:
    """The captures of one accumulator, numbered in the order they came."""

    __slots__ = ("rows", "_numbers", "by_archive")

    def __init__(self) -> None:
        self.rows: list[Capture] = []
        self._numbers: dict[tuple, int] = {}
        # Say on each value what each archive saw of it: only for a scan that
        # read Common Crawl (services/sources.py).
        self.by_archive = False

    def add(self, timestamp: str, url: str, address: str | None = None, *, read: bool = True,
            whole: bool = False, kind: str | None = None) -> int:
        """The bit that stands for this capture in ``entry["_on"]``. The same
        capture gives the same bit; it counts as read once it was, whatever
        named it before."""
        if address == wayback_link(timestamp, url):
            address = None
        key = (timestamp, url, address)
        n = self._numbers.get(key)
        if n is None:
            n = self._numbers[key] = len(self.rows)
            self.rows.append(Capture(timestamp, url, address, read, whole=whole))
        else:
            self.rows[n].read |= read
            self.rows[n].whole |= whole
        if kind is not None:
            self.rows[n].kind = kind
        return 1 << n

    def belongs_to(self, archive: str) -> None:
        """Every capture of this log comes from that archive."""
        self.by_archive = True
        for row in self.rows:
            row.archive = archive

    def absorb(self, other: "CaptureLog") -> int:
        """Take the captures of another log in; its numbers go up by the
        returned offset."""
        offset = len(self.rows)
        for i, row in enumerate(other.rows):
            self._numbers.setdefault((row.timestamp, row.url, row.address), offset + i)
            self.rows.append(row)
        return offset

    def count_identical(self, known: Known) -> int:
        """Add the captures of the index that have the content of one that was
        read, at the same path (the rule filters.filter_snapshots leaves them
        out of a selection by). Returns how many."""
        from services.filters import _normalize_path
        from services.same_content import page_of
        digests = {(r.get("archive", "wayback"), r["timestamp"], r["url"]): r["digest"]
                   for r in known.captures if r.get("digest")}
        # By address first, by path if need be: when two hosts served the same
        # page and both were read, each speaks for its own captures.
        content: dict[tuple, int] = {}
        read: dict[tuple, int] = {}
        for n, row in enumerate(self.rows):
            place = (row.archive, row.timestamp, row.url)
            read[place] = n
            if row.read and place in digests:
                for where in (page_of(row.url), _normalize_path(row.url)):
                    key = (row.archive, where, digests[place])
                    held = content.get(key)
                    if held is None or (row.whole and not self.rows[held].whole):
                        content[key] = n
        added = 0
        for r in known.captures:
            archive = r.get("archive", "wayback")
            same = content.get((archive, _normalize_path(r["url"]), r.get("digest"))) if content else None
            if same is None or not known.counts(r):
                continue
            same = content.get((archive, page_of(r["url"]), r["digest"]), same)
            n = read.get((archive, r["timestamp"], r["url"]))
            if n is None:
                read[(archive, r["timestamp"], r["url"])] = len(self.rows)
                self.rows.append(Capture(r["timestamp"], r["url"], r.get("address"), True, archive,
                                         self.rows[same].whole, same))
            elif not self.rows[n].read:
                # Asked for and not given by the archive.
                row = self.rows[n]
                row.read, row.whole, row.same_as = True, self.rows[same].whole, same
            else:
                continue
            added += 1
        return added

    def __repr__(self) -> str:
        return f"CaptureLog({self.rows!r})"

    def __deepcopy__(self, memo) -> "CaptureLog":
        # The preview of a running scan works on a copy of the accumulator and
        # has no use for the captures (forget_captures).
        return self


def log_of(accum: dict) -> CaptureLog:
    log = accum.get(LOG)
    if log is None:
        log = accum[LOG] = CaptureLog()
    return log


def mark(entry: dict, bit: int, how: str = ON) -> None:
    """This capture showed this value (``how``: ON, or AT by its address)."""
    on = entry.get(how)
    entry[how] = bit if on is None else on | bit


def merge_marks(into: dict, entry: dict) -> None:
    """The captures of ``entry`` are captures of ``into`` too: two entries
    that turn out to be one value."""
    for how in (ON, AT):
        if entry.get(how):
            mark(into, entry[how], how)
    if entry.get(UNTRACKED):
        into[UNTRACKED] = True


def forget_captures(accum: dict) -> None:
    """Drop what is known of the captures: the values keep the dates and the
    count they gathered so far. For the preview of a running scan, made every
    few seconds, which shows neither a link nor a page."""
    accum.pop(LOG, None)
    for entries in accum.values():
        for entry in entries.values() if isinstance(entries, dict) else ():
            if isinstance(entry, dict):
                entry.pop(ON, None)
                entry.pop(AT, None)


# ---------------------------------------------------------------------------
# At the end of the scan
# ---------------------------------------------------------------------------

class _Picker:
    """Reads the bits of a value in the order of the rows it was given."""

    def __init__(self, order: list[int], size: int) -> None:
        self._size = size
        # itemgetter gives a bare item for one index, and needs one.
        self._pick = itemgetter(*order) if len(order) > 1 else (lambda s: tuple(s[i] for i in order))

    def __call__(self, on: int) -> str:
        """One "1" or "0" per row."""
        return "".join(self._pick(bin(on)[:1:-1].ljust(self._size, "0")))


def runs(seen: str) -> str:
    """"1-4,9": the 1-based positions of the "1"s of ``seen``."""
    return ",".join(str(m.start() + 1) if m.end() - m.start() == 1 else f"{m.start() + 1}-{m.end()}"
                    for m in _RUN_RE.finditer(seen))


# Where each category says that a value comes from the HTTP headers.
_HEADER_RELATIONS = frozenset({"cors_origin", "csp_frame_ancestors", "csp_form_action", "cookie_domain", "declared"})


def _from_headers(category: str, entry: dict) -> bool:
    if category == "http_headers":
        return True
    said = {"hosting": "signal", "subdomains": "source", "csp_sources": "origin", "technologies": "source"}.get(category)
    if said is not None:
        return str(entry.get(said) or "").startswith("header")
    return category in ("related_domains", "darknet_addresses") and entry.get("relation") in _HEADER_RELATIONS


def _same_address(one: Capture, other: Capture) -> bool:
    """Whatever the scheme."""
    from services.same_content import page_of
    return page_of(one.url).partition("://")[2] == page_of(other.url).partition("://")[2]


def _sorted_rows(log: CaptureLog, read: bool) -> list[int]:
    rows = log.rows
    return sorted((i for i, row in enumerate(rows) if row.read is read),
                  key=lambda i: (rows[i].timestamp, rows[i].url, rows[i].address or ""))


def _read_in(rows: list[Capture], shown: dict[str | None, int], on: int) -> list[str] | None:
    """What showed a value, "page" and the kinds of files, when a file did;
    None for what only pages showed."""
    kinds = [kind for kind, bits in shown.items() if kind is not None and on & bits]
    return (["page"] if on & shown.get(None, 0) else []) + sorted(kinds) if kinds else None


def _by_kind(rows: list[Capture]) -> dict[str | None, int]:
    """kind -> the bits of the captures read that are one; empty when the
    scan read nothing but pages."""
    if not any(row.kind for row in rows):
        return {}
    bits: dict[str | None, int] = {}
    for i, row in enumerate(rows):
        if row.read:
            bits[row.kind] = bits.get(row.kind, 0) | 1 << i
    return bits


def settle(accum: dict, categories: list[str], known: Known | None = None) -> None:
    """Number the captures read and write on every value what its captures
    say of it. Leaves the table of the captures in ``accum``."""
    log = accum.pop(LOG, None) or CaptureLog()
    if known is not None:
        accum[IDENTICAL] = log.count_identical(known)
    rows = log.rows
    read, named = _sorted_rows(log, True), _sorted_rows(log, False)
    # A capture that has the content of another shows what the other shows.
    shown = _Picker([i if rows[i].same_as is None else rows[i].same_as for i in read], len(rows))
    only_named = _Picker(named, len(rows))
    # Of what its address says, only when that is the same address.
    addressed = _Picker([i if rows[i].same_as is None or not _same_address(rows[i], rows[rows[i].same_as])
                         else rows[i].same_as for i in read], len(rows))
    judge = Judge([rows[i] for i in read], known)
    # The same two for a value of the headers, which a capture does not share
    # with the one whose content it has. Made if there is one.
    header_shown = header_judge = None
    # Values that were always seen together hold the same integer: computed
    # once, which is most of a template's links.
    said: dict[tuple, dict] = {}
    kinds = _by_kind(rows)
    for category in categories:
        for entry in (accum.get(category) or {}).values():
            if not isinstance(entry, dict):
                continue
            on, at, untracked = entry.pop(ON, 0), entry.pop(AT, 0), entry.pop(UNTRACKED, False)
            if category == "jwt_tokens" and entry.get("source") == "url":
                on, at = 0, on
            if not (on or at):
                continue
            headers = _from_headers(category, entry)
            if headers and header_shown is None:
                header_shown = _Picker(read, len(rows))
                header_judge = Judge([rows[i] if rows[i].same_as is None else replace(rows[i], whole=False)
                                      for i in read], known)
            facts = said.get((on, at, untracked, headers))
            if facts is None:
                seen = (header_shown if headers else shown)(on)
                if at:
                    seen = "".join(map(max, seen, addressed(at)))
                facts = _facts(log, read, seen, named, only_named(on | at))
                if "1" in seen and not untracked:
                    facts.update((header_judge if headers else judge)(seen))
                read_in = _read_in(rows, kinds, on) if kinds else None
                if read_in:
                    facts["read_in"] = read_in
                said[on, at, untracked, headers] = facts
            entry.update(facts)
    accum[TABLE] = [[rows[i].timestamp, mask_url_passwords(rows[i].url),
                     mask_url_passwords(rows[i].address) if rows[i].address else None] for i in read]
    accum[READINGS] = [(rows[i].url, rows[i].timestamp) for i in read
                       if rows[i].same_as is not None and rows[i].whole and rows[i].archive == "wayback"]
    accum[TWINS] = [(rows[i].url, rows[i].timestamp, rows[rows[i].same_as].url, rows[rows[i].same_as].timestamp)
                    for i in read if rows[i].same_as is not None and rows[i].archive == "wayback"]


def _sightings(first: str, last: str, count: int) -> dict:
    return {"first_seen": ts_to_month(first), "last_seen": ts_to_month(last), "occurrences": count}


def _facts(log: CaptureLog, read: list[int], seen: str, named: list[int], also: str) -> dict:
    """What a value seen on these captures carries: its dates and its count
    from all of them, its link and its pages from those that were read. Reads
    the strings with their own methods: a loop over thousands of captures for
    each of thousands of values would be the longest part of the end of a
    scan."""
    rows = log.rows
    ends = [rows[order[i]].timestamp for order, bits in ((read, seen), (named, also)) if "1" in bits
            for i in (bits.index("1"), bits.rindex("1"))]
    facts = _sightings(min(ends), max(ends), seen.count("1") + also.count("1"))
    if "1" in seen:
        first = seen.index("1")
        facts["source_url"] = _address_of(rows[read[first]])
        facts["source_page_id"] = first + 1
        facts["pages"] = runs(seen)
    if log.by_archive:
        facts.update(_by_archive([rows[i] for i, bit in zip(read, seen) if bit == "1"],
                                 [rows[i] for i, bit in zip(named, also) if bit == "1"]))
    return facts


def _by_archive(pages: list[Capture], others: list[Capture]) -> dict:
    stamps: dict[str, list[str]] = {"wayback": [], "commoncrawl": []}
    for row in pages + others:
        stamps[row.archive].append(row.timestamp)
    facts = {"sources": {name: _sightings(min(of), max(of), len(of)) for name, of in stamps.items() if of}}
    # The link a scan of the Wayback Machine alone would have given: the
    # favicon hashing asks archive.org for the icon at that date.
    ours = next((row for row in pages if row.archive == "wayback"), None)
    if ours is not None and ours is not pages[0]:
        facts["_wb_source_url"] = _address_of(ours)
    return facts


def _address_of(capture: Capture) -> str:
    return capture.address or wayback_link(capture.timestamp, capture.url)


def capture_table(accum: dict) -> list[list]:
    """The captures the ``pages`` of a finalized accumulator number."""
    return accum.get(TABLE) or []


def identical_captures(accum: dict) -> tuple[int, list[tuple[str, str]]]:
    """Of a finalized accumulator: how many captures count as read for having
    the content of one that was, and the (url, timestamp) of those that prove
    what they lack."""
    return accum.get(IDENTICAL) or 0, accum.get(READINGS) or []


def same_captures(accum: dict) -> list[tuple[str, str, str, str]]:
    """Of a finalized accumulator: each capture that counts as read for having
    the content of another, (url, timestamp, url of that one, its timestamp)."""
    return accum.get(TWINS) or []


def last_read(table: list) -> str | None:
    """The day of the last capture read, YYYY-MM-DD."""
    stamp = table[-1][0] if table else ""
    return f"{stamp[:4]}-{stamp[4:6]}-{stamp[6:8]}" if stamp else None


# ---------------------------------------------------------------------------
# Reading "pages" back
# ---------------------------------------------------------------------------

def spans_of(pages) -> list[tuple[int, int]]:
    """"1-4,9" as [(1, 4), (9, 9)]; nothing for anything else."""
    out = []
    for part in pages.split(",") if isinstance(pages, str) else ():
        first, _, last = part.partition("-")
        if first.isdecimal() and (last or first).isdecimal():
            out.append((int(first), int(last or first)))
    return out


def count_pages(pages) -> int:
    return sum(b - a + 1 for a, b in spans_of(pages))


def last_page(pages) -> int | None:
    spans = spans_of(pages)
    return spans[-1][1] if spans else None


def union_pages(one, other) -> str:
    """The runs of the captures in either."""
    merged: list[list[int]] = []
    for a, b in sorted(spans_of(one) + spans_of(other)):
        if merged and a <= merged[-1][1] + 1:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    return ",".join(str(a) if a == b else f"{a}-{b}" for a, b in merged)


def capture_address(table, number) -> str | None:
    """The address of capture ``number`` of a table."""
    if not isinstance(number, int) or not isinstance(table, list) or not 1 <= number <= len(table):
        return None
    row = table[number - 1]
    # A table can come from a file handed to the command line.
    if not isinstance(row, (list, tuple)) or len(row) != 3:
        return None
    return row[2] or wayback_link(row[0], row[1])


# ---------------------------------------------------------------------------
# Storing the table (db.scan_captures)
# ---------------------------------------------------------------------------

def pack_table(table: list) -> bytes:
    return gzip.compress(json.dumps(table, ensure_ascii=False, separators=(",", ":")).encode("utf-8", "replace"), 6, mtime=0)


def table_json(packed: bytes | None) -> bytes | None:
    """The stored table as JSON text, None when the scan has none."""
    return gzip.decompress(packed) if packed else None
