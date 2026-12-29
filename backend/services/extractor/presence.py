"""Is a value still there? What the captures of its pages prove, and when.

A value is judged on its pages, those that showed it, by what is known of
them after they last did: the captures the scan read, and the index it chose
them from, which it already holds and which lists many more. Nothing here
sends a request. For one page:

* ``removed``    it was read again later without the value, and every
                 reading since says the same. Dated by the first reading
                 without it. Captures after that reading that nobody read
                 are counted beside it: the value was missing then, whatever
                 they hold.
* ``page_gone``  it answers 404 or 410 since (url_inventory's rule). Dated by
                 the first such answer. A redirect from its own address is no
                 proof: the index does not say where to, and keeps one capture
                 a month, often the redirect of a page moved to https or to a
                 final slash, and not the page itself.
* ``unread``     it showed the value when last read, and more recent
                 captures of it exist that say nothing: not downloaded, cut
                 short, or not the page (not_the_page.py). Dated by that
                 reading.
* ``present``    the last capture known of it shows the value, and is recent
                 as the index goes (url_inventory's rule, which calls the
                 address live). Dated by it.
* ``quiet``      the same, but the page has not been captured for long, or
                 was redirected since: the value was there on that day.
* nothing        when one of its answers cannot be interpreted (a 403, a
                 503), when its last capture is Common Crawl's, or when the
                 index is not there to tell.

A value on several pages is ``present`` if one of them says so, else
``unread`` if one does, else ``page_gone``, and ``removed`` only if every page
proves it, or if a page that proves it showed the value after the last of
those that are gone. A page nothing can be said of forbids the last two. A
``quiet`` or ``present`` page decides unless another showed the value later
(unread, gone or removed from it, for a ``present`` one): the footer of a site,
on every page until it was rebuilt in 2017, is gone, though one page the
archive forgot in 2015 still shows it (``quiet_pages`` counts those). But a
name that left /contact for /team, itself never captured again, is not: it was
last seen there.
And when nothing can be said of the page that showed it last, nothing is said
of the value: "there on 27 October" beside a last sighting of 2 November would
be a riddle.

One page is one address: host, path and query, http or https, with or without
a final slash. The bare domain and ``www.`` are two sites that can differ (a
parking page on one, the site on the other): a capture of one speaks for the
other only if both have served the same content at one address, or if it comes
from before the other's first capture or after its last, one having replaced
the other.

``appeared`` is the same question asked backwards: ``proved`` when the page
that first showed the value had been read before without it. Otherwise the
first capture that shows it may only be the first one read. ``appeared_after``
is then the number of the last of those readings: the value came between it
and the first capture that shows it.
"""
from __future__ import annotations

import re
from bisect import bisect_left, bisect_right
from itertools import compress

from services import url_inventory
from services.url_inventory import COL, address_of

from .url_credentials_extract import mask_url_passwords

PRESENT, QUIET, UNREAD, PAGE_GONE, REMOVED = "present", "quiet", "unread", "page_gone", "removed"
STATES = (PRESENT, QUIET, UNREAD, PAGE_GONE, REMOVED)
PROVED = "proved"
# What presence writes on a finding.
FIELDS = ("presence", "presence_at", "proof", "unread", "quiet_pages", "appeared", "appeared_after")

_WWW_RE = re.compile(r"[a-z][a-z0-9+.-]{0,15}://(?:[^/?#@]{0,200}@)?www\.", re.I)
_BITS = bytes.maketrans(b"01", b"\x00\x01")


class Known:
    """What a scan knows of the captures of its domain besides what it read.

    ``captures`` are rows of the index: timestamp, url, digest; a row of
    Common Crawl also has its ``archive`` and its ``address``. ``inventory``
    is the URL inventory built from the same index, for what each address
    answered when it was not a page. ``counts(row)`` tells whether an unread
    capture with the content of one that was read is part of what was asked
    for (captures.CaptureLog.count_identical)."""

    def __init__(self, captures: list[dict], inventory: dict | None = None, counts=None) -> None:
        # "-": the index has no digest for this one, which is no content to share.
        self.captures = [{**r, "digest": None} if r.get("digest") == "-" else r for r in captures]
        self.answers = {e[COL["key"]]: e for e in inventory["entries"]} if inventory else {}
        self.counts = counts or (lambda row: True)
        # What the index says of the addresses the pages name, and the files
        # it lists (index_files.IndexFiles), for the domain of that name.
        self.files = None
        self.domain = (inventory or {}).get("domain", "")
        # An index of one capture per address cannot say what came after it.
        summary = (inventory or {}).get("summary", {})
        sampling = summary.get("sampling")
        # The month from which a last capture still speaks of today ("" when
        # the index does not say: every one does).
        self.recent = (summary.get("recent_since") or "").replace("-", "")
        self.dated = sampling != "one_per_address"

    @classmethod
    def of_pages(cls, pages: list[dict], domain: str) -> "Known":
        """For pages that are all there is: those it was handed, read or not."""
        rows = [{"timestamp": p["timestamp"], "url": p["url"], "status": "200", "mimetype": "text/html"}
                for p in pages if p.get("timestamp") and p.get("url")]
        return cls(rows, url_inventory.build(domain, rows, len(rows)))


def _page_key(url: str) -> tuple[bool, str]:
    """(on www., address without its final slash)."""
    address = address_of(url) or url
    if address.endswith("/") and "?" not in address:
        address = address[:-1]
    return _WWW_RE.match(url) is not None, address


def _host(key: tuple[bool, str]) -> tuple[bool, str]:
    return key[0], key[1].split("/", 1)[0].split("?", 1)[0]


class _Page:
    """What is known of one page, whatever the value."""

    __slots__ = ("sibling", "admits", "whole", "unread", "gone", "moved", "unsure", "answered")

    def __init__(self) -> None:
        self.sibling: tuple | None = None    # the same address with or without www.
        self.admits = None                   # whether its capture of that date speaks for this page
        self.whole: list[tuple[str, int]] = []   # (timestamp, number) of the readings that prove what they lack
        self.unread: list[str] = []
        self.gone: tuple[str, str] | None = None
        self.moved = ""                      # last redirect from its own address
        self.unsure = ""                     # last answer that cannot be interpreted
        self.answered = False                # the index says what the address answered


class Judge:
    """The pages of one scan, and what they say of a value."""

    def __init__(self, captures: list, known: Known | None) -> None:
        """``captures``: those read, in the order of their numbers."""
        self._captures = captures
        self._keys = [_page_key(c.url) for c in captures]
        self._claims = known is not None and known.dated
        self._answers = known.answers if known is not None else {}
        self._recent = known.recent if known is not None else ""
        # key -> [(timestamp, number when it proves what it lacks, else 0)]
        self._of: dict[tuple, list[tuple[str, int]]] = {}
        self._first: dict[tuple, str] = {}
        self._last: dict[tuple, str] = {}
        self._pages: dict[tuple, _Page] = {}
        read = set()
        for number, (capture, key) in enumerate(zip(captures, self._keys), 1):
            if capture.archive == "wayback":
                read.add((capture.timestamp, capture.url))
                self._note(key, capture.timestamp, number if capture.whole else 0)
        served: dict[tuple, set] = {}
        for row in known.captures if known is not None else ():
            if row.get("archive", "wayback") != "wayback":
                continue
            key = _page_key(row["url"])
            if (row["timestamp"], row["url"]) not in read:
                self._note(key, row["timestamp"], 0)
            if row.get("digest"):
                served.setdefault((key[1], row["digest"]), set()).add(key[0])
        # The domains whose bare and www. hosts have served one same content.
        self._one_site = {_host((False, address))[1] for (address, _), forms in served.items() if len(forms) == 2}

    def _note(self, key: tuple, timestamp: str, number: int) -> None:
        self._of.setdefault(key, []).append((timestamp, number))
        host = _host(key)
        if timestamp > self._last.get(host, ""):
            self._last[host] = timestamp
        if timestamp < self._first.get(host, "9"):
            self._first[host] = timestamp

    def _page(self, key: tuple) -> _Page:
        page = self._pages.get(key)
        if page is None:
            page = self._pages[key] = self._describe(key)
        return page

    def _describe(self, key: tuple) -> _Page:
        page = _Page()
        host = _host(key)
        if host[1] in self._one_site:
            page.admits = lambda timestamp: True
        else:
            # A host the Wayback Machine never captured has no before or after.
            first, last = self._first.get(host, ""), self._last.get(host, "9")
            page.admits = lambda timestamp: timestamp > last or timestamp < first
        page.sibling = (not key[0], key[1])
        captures = self._of.get(key, []) + [c for c in self._of.get(page.sibling, ()) if page.admits(c[0])]
        self._read_answers(page, key, captures)
        page.whole = sorted(c for c in captures if c[1])
        page.unread = sorted(timestamp for timestamp, number in captures if not number)
        return page

    def _read_answers(self, page: _Page, key: tuple, captures: list) -> None:
        """What the inventory adds: captures the list of the index did not
        have, answers that are not pages."""
        entries = [e for address in (key[1], key[1] + "/") if (e := self._answers.get(address)) is not None]
        page.answered = bool(entries)
        if not entries:
            return

        def speaks(url: str, timestamp: str) -> bool:
            return (_WWW_RE.match(url) is not None) == key[0] or page.admits(timestamp)

        listed = {c[0] for of in (self._of.get(key, ()), self._of.get(page.sibling, ())) for c in of}
        last_there = ""      # of all the forms: a 200, or an answer the index does not give
        gone = []
        for e in entries:
            urls = e[COL["urls"]]
            ok = e[COL["last_ok"]]
            if ok is not None:
                timestamp = f"{ok[0]:014d}"
                last_there = max(last_there, timestamp)
                if timestamp not in listed and speaks(urls[ok[1]], timestamp):
                    captures.append((timestamp, 0))
            if e[COL["gone"]] is not None:
                ts, status, form = e[COL["gone"]]
                if 300 <= status < 400:
                    # Where to, the index does not say: often the same page
                    # at another form of its address, whose capture of that
                    # month the index left out. No proof it went.
                    if speaks(urls[form], f"{ts:014d}"):
                        page.moved = max(page.moved, f"{ts:014d}")
                else:
                    gone.append((f"{ts:014d}", urls[form]))
            for status, _first, last, _count in e[COL["statuses"]]:
                timestamp = f"{last:014d}"
                if status == 0:
                    # A capture the index gives no status for, most often one
                    # that repeats an earlier one: there, and not read.
                    last_there = max(last_there, timestamp)
                    if timestamp not in listed:
                        captures.append((timestamp, 0))
                elif status >= 400:
                    page.unsure = max(page.unsure, timestamp)
        page.gone = min(((timestamp, url_inventory.WAYBACK.format(ts=timestamp, url=url)) for timestamp, url in gone
                         if timestamp > last_there and speaks(url, timestamp)), default=None)

    # -- one value -----------------------------------------------------------

    def __call__(self, seen: str) -> dict:
        """What to write on a value, ``seen`` being one "1" or "0" for each
        capture read."""
        out: dict = {}
        first = seen.index("1")
        at = self._captures[first].timestamp
        whole = self._page(self._keys[first]).whole
        if whole and whole[0][0] < at:
            out["appeared"] = PROVED
            # The last whole reading before it, which did not show it.
            out["appeared_after"] = whole[bisect_left(whole, (at,)) - 1][1]
        if self._claims:
            # The last capture of each page that shows the value.
            bits = seen.encode("ascii").translate(_BITS)
            last = dict(zip(compress(self._keys, bits), compress(range(1, len(seen) + 1), bits)))
            out = {**self._presence([self._state(key, number, last) for key, number in last.items()]), **out}
        return out

    def _state(self, key: tuple, number: int, last: dict) -> tuple:
        """(state or None, timestamp, proof, unread captures, last sighting) of
        one page."""
        page = self._page(key)
        capture = self._captures[number - 1]
        other = last.get(page.sibling)
        if other is not None and other > number and page.admits(self._captures[other - 1].timestamp):
            number, capture = other, self._captures[other - 1]
        read_at, reading = seen_at, _ = capture.timestamp, number
        # Every whole reading after the last sighting is without the value.
        after = bisect_right(page.whole, (read_at, len(self._captures) + 1))
        absent = page.whole[after] if after < len(page.whole) else None
        if absent is not None:
            # Read again without it, the captures nobody read since that day
            # beside it: called "not read again", it said the opposite of its
            # sentence. Counted from the day said, not from the last reading.
            return REMOVED, absent[0], absent[1], len(page.unread) - bisect_right(page.unread, absent[0]), seen_at
        unread = len(page.unread) - bisect_right(page.unread, read_at)
        if page.gone is not None and page.gone[0] > read_at:
            before = bisect_right(page.unread, page.gone[0]) - bisect_right(page.unread, read_at)
            return PAGE_GONE, page.gone[0], mask_url_passwords(page.gone[1]), before, seen_at
        if unread:
            return UNREAD, read_at, reading, unread, seen_at
        if capture.archive != "wayback" or not page.answered or page.unsure > read_at:
            return None, "", None, 0, seen_at
        # Redirected since: still there maybe, not as of its last capture.
        live = read_at >= self._recent and page.moved <= read_at
        return (PRESENT if live else QUIET), read_at, number, 0, seen_at

    @staticmethod
    def _presence(states: list[tuple]) -> dict:
        by_state: dict = {}
        for state in states:
            by_state.setdefault(state[0], []).append(state)

        def last(name) -> str:
            return max((s[4] for s in by_state.get(name, ())), default="")
        if PAGE_GONE in by_state and last(REMOVED) > last(PAGE_GONE):
            # Read again without it on a page that showed it after the others went.
            del by_state[PAGE_GONE]
        if PRESENT in by_state and max(last(UNREAD), last(PAGE_GONE), last(REMOVED)) > last(PRESENT):
            # A page that still shows it, captured once and long ago maybe:
            # it decides only if no page that left it showed it later.
            by_state[QUIET] = by_state.get(QUIET, []) + by_state.pop(PRESENT)
        quiet = by_state.get(QUIET, ())
        silent = False      # the page that showed it last says nothing of it
        order: tuple = (PRESENT, UNREAD, None, PAGE_GONE, REMOVED)
        if quiet and PRESENT not in by_state:
            # Shown elsewhere after the last of the quiet pages was captured?
            # Then what became of it is told there. Otherwise they decide.
            latest = last(QUIET)
            if not any(s[4] > latest for name in (UNREAD, None, PAGE_GONE, REMOVED) for s in by_state.get(name, ())):
                order = (QUIET,)
            else:
                silent = any(s[4] > latest for s in by_state.get(None, ()))
        for name in order:
            found = by_state.get(name)
            if not found:
                continue
            if name is None:
                # Nothing to say of one page: the quiet ones still say theirs.
                if not quiet or silent:
                    return {}
                name, found = QUIET, quiet
            # Of several pages in that state, the latest: the last sighting,
            # the last reading, the day the last of them went.
            _, timestamp, proof, *_ = max(found, key=lambda s: (s[1], str(s[2])))
            out = {"presence": name, "presence_at": f"{timestamp[:4]}-{timestamp[4:6]}-{timestamp[6:8]}",
                   "proof": proof}
            unread = sum(s[3] for s in found)
            if unread:
                out["unread"] = unread
            if quiet and name not in (PRESENT, QUIET):
                out["quiet_pages"] = len(quiet)
            return out
        return {}


def merge_presence(into: dict, entry: dict) -> None:
    """Two readings of one value, each judged: what is said of a value on
    the pages of both. ``into`` keeps the capture it was first seen on, and
    has its own dates still."""
    ranks = {PRESENT: 0, UNREAD: 1, None: 2, PAGE_GONE: 4, REMOVED: 5}

    def _rank(one: dict, other: dict) -> int:
        state, later = one.get("presence"), other.get("last_seen") or ""
        # As in Judge._presence: it decides unless the other saw the value later.
        if state == QUIET:
            return 3 if (one.get("presence_at") or "")[:7] >= later else 6
        if state == PRESENT and other.get("presence") in (UNREAD, PAGE_GONE, REMOVED):
            return 0 if (one.get("presence_at") or "")[:7] >= later else 6
        if state == PAGE_GONE and other.get("presence") == REMOVED and later > (one.get("last_seen") or ""):
            return 6
        return ranks.get(state, 2)
    rank = _rank(into, entry) - _rank(entry, into)
    if rank > 0 or (rank == 0 and (entry.get("presence_at") or "") > (into.get("presence_at") or "")):
        for name in ("presence", "presence_at", "proof", "unread", "quiet_pages"):
            if name in entry:
                into[name] = entry[name]
            else:
                into.pop(name, None)
