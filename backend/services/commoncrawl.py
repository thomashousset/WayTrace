"""Common Crawl's capture index: which captures of a domain it holds.

The counterpart of services/cdx.py for the second archive, used only when
COMMONCRAWL_ENABLED is set. Common Crawl publishes one pywb CDX index per crawl,
listed at index.commoncrawl.org/collinfo.json. Every index row names the crawl
file, the offset and the length of its record, so a capture is later read alone
by a byte-range request on data.commoncrawl.org (services/cc_fetch.py).

What is asked of each crawl. The shapes are the ones the fork this module
comes from measured on CC-MAIN-2026-39; none was checked from here, where no
request is made:

  * ``url=*.example.com`` covers the domain and every subdomain, the way the
    Wayback query (``*.example.com/*``) does;
  * ``showNumPages=true&pageSize=1`` answers ``{"pages": N, ...}``; each page
    is one block of some 3000 rows, read with ``page=i``;
  * rows are NDJSON, offset and length strings; the index also lists the
    robots.txt fetches and the redirect/404 diagnostics of the crawl, in
    ``robotstxt/`` and ``crawldiagnostics/`` files, which hold no page;
  * a crawl with nothing for the URL answers 404 "No Captures found", an empty
    result and not an error.

Politeness (services/cc_politeness.py): one connection at a time to the index,
a low rate that halves on a 503, a pause on Retry-After, a breaker of its own,
and the scan's request budget. On top of that, what has been read is kept:
the crawl list for a day, and every page of every crawl on disk, crawl by
crawl, with no expiry for a crawl that is over (its index no longer changes)
and a day for the newest one. A preflight cut short by its deadline leaves
what it read for the scan, which reads the rest. Kept beside the Wayback
indexes (cdx._CACHE_DIR), under names that start with the domain, so the
purge, the size bound and "forget this domain" apply to them unchanged.

Nothing read from the index is trusted as it stands: the crawl list names an
address per crawl ("cdx-api"), which is ignored, the address being built from
the crawl id once that id has passed its pattern; a file name must look like a
crawl file, a URL must be on the scanned domain, a page count is bounded, and
so is the size of every answer.

Based on the Common Crawl support written by Magnus1990P in his fork (MIT).
"""
from __future__ import annotations

import asyncio
import gzip
import json
import re
import time
from pathlib import Path
from urllib.parse import urlparse

import aiohttp
from loguru import logger

from config import settings
from services import cc_politeness as polite
from services import identity
from services.filters import _evenly_spaced, is_usable_capture
from services.net_guard import guarded_connector, no_silent_retry
from services.scraper import read_body

# The two origins. Requests are only ever built from these and from values
# that passed the patterns below. Pointed at a loopback server by the tests.
INDEX_ORIGIN = "https://index.commoncrawl.org"
DATA_ORIGIN = "https://data.commoncrawl.org"

# Crawl ids with a WARC index. The three older collections (CC-MAIN-2008-2009,
# CC-MAIN-2009-2010, CC-MAIN-2012) are ARC files, which services/warc.py does
# not read: the coverage starts in 2013.
CRAWL_ID_RE = re.compile(r"^CC-MAIN-([0-9]{4})-([0-9]{2})\Z")
# A crawl file holding response records. Written from the paths the fork saw
# and from general knowledge of the older crawls (segment names are digits,
# with a dot and a digit since 2015 or so); a path outside it is not fetched.
FILENAME_RE = re.compile(
    r"^crawl-data/CC-MAIN-[0-9]{4}-[0-9]{2}/segments/[0-9][0-9.]{0,40}/warc/"
    r"[A-Za-z0-9][A-Za-z0-9._-]{0,200}\.warc\.gz\Z")
_DATE_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}")

_FIELDS = "timestamp,url,status,mime,mime-detected,digest,filename,offset,length"
_HTML_MIMES = {"text/html", "application/xhtml+xml"}
_COLLINFO_TTL = 24 * 3600
_NEWEST_CRAWL_TTL = 24 * 3600
# Bounds on what an answer may weigh, and on the page count believed.
_COLLINFO_MAX_BYTES = 1024 * 1024
_COUNT_MAX_BYTES = 64 * 1024
_PAGE_MAX_BYTES = 16 * 1024 * 1024
_MAX_PAGES = 100_000
_MAX_SNAPSHOTS = 15_000


class _NoCaptures(Exception):
    """The crawl holds nothing for this domain."""


def _now() -> float:
    return time.monotonic()


# ---------------------------------------------------------------------------
# Cache
# ---------------------------------------------------------------------------

def _cache_dir() -> Path:
    from services import cdx
    return cdx._CACHE_DIR


def _safe(domain: str) -> str:
    # The same file-name rule as cdx._cache_path, so forget_domain finds
    # these files by the domain's prefix ("~" is never part of a domain).
    return domain.replace("/", "_").replace(":", "_")


def _crawl_path(domain: str, crawl_id: str) -> Path:
    return _cache_dir() / f"{_safe(domain)}~cc-{crawl_id.lower()}.json.gz"


def _collinfo_path() -> Path:
    return _cache_dir() / "~cc-collinfo.json.gz"


def _read_json_gz(path: Path) -> dict | None:
    try:
        with gzip.open(path, "rt", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else None
    except FileNotFoundError:
        return None
    except Exception as exc:
        logger.warning("Common Crawl cache file {} unreadable, removed: {!r}", path.name, exc)
        try:
            path.unlink()
        except OSError:
            pass
        return None


def _write_json_gz(path: Path, data: dict) -> None:
    from services.cdx import _write_atomically
    try:
        path.parent.mkdir(parents=True, exist_ok=True)

        def _write(target: Path) -> None:
            with gzip.open(target, "wt", encoding="utf-8") as f:
                json.dump(data, f)
        _write_atomically(path, _write)
    except Exception as exc:
        logger.warning("Common Crawl cache write failed: {}", exc)


# ---------------------------------------------------------------------------
# Crawl list and crawl choice
# ---------------------------------------------------------------------------

def index_url(crawl_id: str) -> str:
    """The CDX endpoint of a crawl, built from its id (never from the
    "cdx-api" address collinfo.json gives)."""
    if not CRAWL_ID_RE.match(crawl_id or ""):
        raise ValueError(f"not a crawl id: {crawl_id!r}")
    return f"{INDEX_ORIGIN}/{crawl_id}-index"


def clean_collinfo(data) -> list[dict]:
    """The usable entries of collinfo.json: a crawl id that passes its
    pattern, and its dates, newest first. Everything else is dropped."""
    if not isinstance(data, list):
        return []
    out: dict[str, dict] = {}
    for entry in data[:2000]:
        if not isinstance(entry, dict):
            continue
        cid = str(entry.get("id") or "")
        m = CRAWL_ID_RE.match(cid)
        if not m:
            continue
        year = m.group(1)
        start = str(entry.get("from") or "")
        end = str(entry.get("to") or "")
        start = start[:10] if _DATE_RE.match(start) else f"{year}-01-01"
        end = end[:10] if _DATE_RE.match(end) else f"{year}-12-31"
        out[cid] = {"id": cid, "from": start, "to": end}
    return sorted(out.values(), key=lambda c: (c["from"], c["id"]), reverse=True)


def select_crawls(crawls: list[dict], *, date_from: str | None = None,
                  date_to: str | None = None, max_crawls: int | None = None) -> list[dict]:
    """Which crawls a scan reads, oldest first: the newest crawl of each year
    that overlaps date_from..date_to (YYYY-MM), spread evenly past
    max_crawls. One crawl a year samples a domain's history the way the
    Wayback selection spreads its pages over the years, at a fraction of the
    requests: a capture's date is exact, but the next one may be a year
    away."""
    if max_crawls is None:
        max_crawls = settings.cc_max_crawls
    lo, hi = date_from or "0000-00", date_to or "9999-99"
    newest: dict[str, dict] = {}
    for c in crawls:
        if c["to"][:7] < lo or c["from"][:7] > hi:
            continue
        year = c["id"][8:12]
        if year not in newest or c["from"] > newest[year]["from"]:
            newest[year] = c
    chosen = sorted(newest.values(), key=lambda c: c["from"])
    if max_crawls and max_crawls > 0 and len(chosen) > max_crawls:
        chosen = _evenly_spaced(chosen, max_crawls)
    return chosen


async def crawl_list(session, *, deadline: float, budget: polite.RequestBudget | None,
                     wait_if_paused: bool = False) -> list[dict]:
    """Common Crawl's crawls, from the cache when it is less than a day old.
    A stale copy stands in when the index cannot be asked; an empty or
    unreadable list is never kept."""
    path = _collinfo_path()
    cached = await asyncio.to_thread(_read_json_gz, path)
    if cached and isinstance(cached.get("crawls"), list) and cached["crawls"] \
            and time.time() - (cached.get("cached_at") or 0) <= _COLLINFO_TTL:
        return cached["crawls"]

    async def _read(resp) -> list[dict]:
        raw, capped, cut = await read_body(resp.content, _COLLINFO_MAX_BYTES)
        if cut is not None:
            raise cut
        if capped:
            raise polite.CcError("crawl list too large", "cc_malformed")
        try:
            return clean_collinfo(json.loads(bytes(raw)))
        except ValueError as exc:
            raise polite.CcError(f"crawl list unreadable: {exc}", "cc_malformed") from exc
    try:
        crawls = await polite.request(session, polite.INDEX, f"{INDEX_ORIGIN}/collinfo.json",
                                      read=_read, deadline=deadline, budget=budget,
                                      wait_if_paused=wait_if_paused)
        if not crawls:
            raise polite.CcError("crawl list empty", "cc_malformed")
    except polite.CcError:
        if cached and cached.get("crawls"):
            logger.warning("Common Crawl crawl list unavailable; using the copy kept on disk")
            return cached["crawls"]
        raise
    await asyncio.to_thread(_write_json_gz, path, {"cached_at": time.time(), "crawls": crawls})
    return crawls


# ---------------------------------------------------------------------------
# Rows
# ---------------------------------------------------------------------------

def _host(url: str) -> str:
    try:
        return (urlparse(url).hostname or "").lower().rstrip(".")
    except ValueError:
        return ""


def on_domain(url: str, domain: str) -> bool:
    if not isinstance(url, str) or not re.match(r"(?i)^https?://", url) or len(url) > 2048:
        return False
    host = _host(url)
    return host == domain or host.endswith("." + domain)


def normalize_row(rec: dict, crawl_id: str) -> dict | None:
    """One index row in the snapshot shape the pipeline reads (timestamp,
    url, status, mimetype, digest), with the coordinates of its record and
    its source. None for a row missing what a capture needs."""
    ts = str(rec.get("timestamp") or "")
    url = rec.get("url")
    if len(ts) != 14 or not ts.isdigit() or not isinstance(url, str) or not url:
        return None
    mime = str(rec.get("mime-detected") or rec.get("mime") or "").split(";", 1)[0].strip().lower()
    try:
        offset = int(rec.get("offset"))
        length = int(rec.get("length"))
    except (TypeError, ValueError):
        offset = length = -1
    return {
        "timestamp": ts,
        "url": url,
        "status": str(rec.get("status") or ""),
        "mimetype": "text/html" if mime in _HTML_MIMES else mime,
        "digest": rec.get("digest") if isinstance(rec.get("digest"), str) else None,
        "crawl": crawl_id,
        "filename": str(rec.get("filename") or ""),
        "offset": offset,
        "length": length,
        "source": "commoncrawl",
    }


def is_cc_usable(row: dict, domain: str) -> bool:
    """A capture that can be read as a page: HTML answered 200 (the
    selection filters.is_usable_capture makes for Wayback), on the scanned
    domain, in a crawl file that holds responses (not robotstxt/ or
    crawldiagnostics/), with coordinates a range request can use."""
    return (
        is_usable_capture(row)
        and row.get("status") == "200"
        and on_domain(row.get("url"), domain)
        and bool(FILENAME_RE.match(row.get("filename") or ""))
        and row.get("offset", -1) >= 0
        and 0 < row.get("length", 0) <= settings.cc_max_record_bytes
    )


def _parse_ndjson(body: bytes) -> list[dict]:
    out = []
    for line in body.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if isinstance(rec, dict):
            out.append(rec)
    return out


def _page_plan(pages: int, max_pages: int) -> list[int]:
    """Which index pages to read, spread evenly over 0..pages-1. Pages follow
    the index's key order (host, then path): the first ones alone would cover
    the alphabetically early hosts and paths only."""
    return _evenly_spaced(list(range(pages)), max(1, max_pages))


def _spread(n: int) -> list[int]:
    """0..n-1 in bit-reversed order: every prefix spread over the whole."""
    bits = max(1, (n - 1).bit_length())
    return sorted(range(n), key=lambda i: int(format(i, f"0{bits}b")[::-1], 2))


class _Crawl:
    """One crawl being read: what the cache already holds, and the rest."""

    def __init__(self, crawl: dict, domain: str, cached: dict | None):
        self.crawl = crawl
        self.domain = domain
        self.pages_total: int | None = None
        self.pages: dict[str, dict] = {}
        if cached and cached.get("crawl") == crawl["id"]:
            pt = cached.get("pages_total")
            self.pages_total = pt if isinstance(pt, int) and 0 <= pt <= _MAX_PAGES else None
            pages = cached.get("pages")
            self.pages = pages if isinstance(pages, dict) else {}
        self.error: str | None = None
        self.dirty = False
        self._usable: tuple[int, list[dict]] = (-1, [])   # (pages counted, their rows)

    def plan(self) -> list[int]:
        if not self.pages_total:
            return []
        return _page_plan(self.pages_total, settings.cc_max_pages_per_crawl)

    def next_page(self) -> int | None:
        for p in self.plan():
            if str(p) not in self.pages:
                return p
        return None

    def absorb(self, page: int, body: bytes) -> None:
        recs = _parse_ndjson(body)
        rows, hosts = [], {}
        for rec in recs:
            row = normalize_row(rec, self.crawl["id"])
            if row is None:
                continue
            if on_domain(row["url"], self.domain):
                # Any row, page or not, proves the host existed: kept for the
                # subdomains, one per host and month.
                hosts.setdefault((_host(row["url"]), row["timestamp"][:6]), row["timestamp"])
            if is_cc_usable(row, self.domain):
                rows.append(row)
        self.pages[str(page)] = {"rows": rows, "read": len(recs),
                                 "hosts": [[h, ts] for (h, _m), ts in hosts.items()]}
        self.dirty = True

    def usable(self) -> list[dict]:
        # Rows of a page read under other settings still count: a page of
        # the index is a page, whichever plan asked for it. Kept until another
        # page is read: asked for each crawl at each step, it was worked out
        # again from every row, up to 0.1 s of the event loop each time.
        if self._usable[0] == len(self.pages):
            return self._usable[1]
        out = []
        for key in sorted(self.pages, key=lambda k: int(k) if k.isdigit() else 0):
            for row in self.pages[key].get("rows") or []:
                if isinstance(row, dict) and is_cc_usable(row, self.domain):
                    out.append(row)
        self._usable = (len(self.pages), out)
        return out

    def complete(self) -> bool:
        return self.pages_total is not None and self.next_page() is None

    def summary(self) -> dict:
        planned = self.plan()
        return {
            "id": self.crawl["id"], "from": self.crawl["from"], "to": self.crawl["to"],
            "pages_total": self.pages_total,
            "pages_read": sum(1 for p in planned if str(p) in self.pages),
            "pages_planned": len(planned) if self.pages_total is not None else None,
            "rows": sum(int(v.get("read") or 0) for v in self.pages.values()),
            "usable": len(self.usable()),
            "complete": self.complete() and self.error is None,
            "error": self.error,
        }

    def to_cache(self) -> dict:
        return {"cached_at": time.time(), "crawl": self.crawl["id"],
                "query": f"*.{self.domain}", "pages_total": self.pages_total, "pages": self.pages}


def _trim(per_crawl: list[list[dict]], cap: int) -> list[dict]:
    """At most *cap* captures, each crawl keeping its proportional share,
    spread evenly over its own rows."""
    total = sum(len(rows) for rows in per_crawl)
    if total <= cap:
        return [row for rows in per_crawl for row in rows]
    shares = [cap * len(rows) // total for rows in per_crawl]
    leftover = cap - sum(shares)
    for i in sorted(range(len(per_crawl)), key=lambda i: len(per_crawl[i]) - shares[i],
                    reverse=True)[:leftover]:
        shares[i] += 1
    out: list[dict] = []
    for rows, share in zip(per_crawl, shares):
        out.extend(_evenly_spaced(rows, share))
    return out


def session(**kwargs) -> aiohttp.ClientSession:
    """A session for Common Crawl: the guarded resolver, few connections."""
    return no_silent_retry(aiohttp.ClientSession(
        connector=guarded_connector(limit=8, limit_per_host=4, keepalive_timeout=30), **kwargs))


async def read_index(
    domain: str, *, date_from: str | None = None, date_to: str | None = None,
    deadline_seconds: float | None = None, budget: polite.RequestBudget | None = None,
    max_snapshots: int = _MAX_SNAPSHOTS, on_progress=None, wait_if_paused: bool = False,
) -> dict:
    """The captures Common Crawl holds for *domain* and its subdomains.

    Returns ``{"snapshots", "total_found", "crawls", "host_rows", "partial",
    "stopped", "requests"}``: the usable captures in the snapshot shape (with
    ``crawl``, ``filename``, ``offset``, ``length``, ``source``), one summary
    per crawl chosen, one ``{url, timestamp}`` per host and month seen in any
    row (for the subdomains), whether part of the plan was left unread, why
    the reading stopped early if it did, and the requests it sent.

    `wait_if_paused` (a scan) waits out a pause of the index breaker, within
    the deadline; without it (a preflight, which a browser is waiting on)
    the reading stops at the pause with what the cache holds.

    Crawls are read in rounds, every crawl's page count and first page before
    any second page, and in an order spread over the years, so a deadline, a
    budget or a pause thins every period instead of losing the last ones. A
    crawl that fails is recorded and the others go on; the call raises only
    when nothing at all could be read (no crawl list).
    """
    if deadline_seconds is None:
        deadline_seconds = settings.cc_index_deadline_seconds
    deadline = _now() + deadline_seconds
    # The requests this reading sends, counted on the budget (a scan's) or
    # on one of its own that bounds nothing (a preflight's).
    if budget is None:
        budget = polite.RequestBudget(0)
    sent_before = budget.by_lane.get("index", 0)
    headers = {"User-Agent": await identity.current_user_agent()}
    query = f"*.{domain}"
    stopped: str | None = None
    async with session(headers=headers) as http:
        crawls = await crawl_list(http, deadline=deadline, budget=budget,
                                  wait_if_paused=wait_if_paused)
        chosen = select_crawls(crawls, date_from=date_from, date_to=date_to)
        newest = crawls[0]["id"] if crawls else None
        states: list[_Crawl] = []
        for c in chosen:
            cached = await asyncio.to_thread(_read_json_gz, _crawl_path(domain, c["id"]))
            if cached and c["id"] == newest and \
                    time.time() - (cached.get("cached_at") or 0) > _NEWEST_CRAWL_TTL:
                cached = None   # the newest crawl may still be growing
            states.append(_Crawl(c, domain, cached))
        order = [states[i] for i in _spread(len(states))] if states else []

        async def _ask(st: _Crawl, params: dict, cap: int) -> bytes:
            async def _read(resp) -> bytes:
                raw, capped, cut = await read_body(resp.content, cap)
                if cut is not None:
                    raise cut
                if capped:
                    raise polite.CcError("index answer too large", "cc_malformed")
                return bytes(raw)
            try:
                return await polite.request(http, polite.INDEX, index_url(st.crawl["id"]),
                                            read=_read, deadline=deadline, budget=budget,
                                            params={"url": query, "output": "json", **params},
                                            wait_if_paused=wait_if_paused)
            except polite.CcHttpError as exc:
                if exc.status == 404 and b"No Captures found" in exc.body:
                    raise _NoCaptures() from exc
                raise

        async def _step(st: _Crawl) -> bool:
            """One request for this crawl, if it needs one. True if sent."""
            if st.error is not None:
                return False
            try:
                if st.pages_total is None:
                    body = await _ask(st, {"showNumPages": "true", "pageSize": "1"}, _COUNT_MAX_BYTES)
                    try:
                        pages = int(json.loads(body).get("pages") or 0)
                    except (ValueError, AttributeError, TypeError):
                        raise polite.CcError("page count unreadable", "cc_malformed")
                    st.pages_total = max(0, min(pages, _MAX_PAGES))
                    st.dirty = True
                    return True
                page = st.next_page()
                if page is None:
                    return False
                st.absorb(page, await _ask(st, {"pageSize": "1", "page": str(page), "fl": _FIELDS},
                                           _PAGE_MAX_BYTES))
                return True
            except _NoCaptures:
                if st.pages_total is None:
                    st.pages_total = 0
                else:
                    st.pages[str(st.next_page())] = {"rows": [], "read": 0, "hosts": []}
                st.dirty = True
                return True
            except (polite.CcPaused, polite.CcBlocked, polite.CcBudgetSpent, polite.CcDeadline,
                    polite.CcDisabled):
                raise
            except polite.CcError as exc:
                st.error = exc.code
                logger.info("Common Crawl {} skipped for this scan: {}", st.crawl["id"], exc)
                return True

        try:
            # Round 0 brings each crawl to its first page; later rounds add
            # one planned page per crawl, while there is room.
            for rnd in range(1 + max(1, settings.cc_max_pages_per_crawl)):
                progressed = False
                for st in order:
                    usable = sum(len(s.usable()) for s in states)
                    if usable >= max_snapshots:
                        break
                    if rnd == 0:
                        # The page count, then the first page.
                        while st.error is None and (st.pages_total is None
                                                    or (not st.pages and st.next_page() is not None)):
                            if not await _step(st):
                                break
                            progressed = True
                    elif await _step(st):
                        progressed = True
                    if st.dirty:
                        st.dirty = False
                        await asyncio.to_thread(_write_json_gz, _crawl_path(domain, st.crawl["id"]),
                                                st.to_cache())
                    if on_progress is not None:
                        try:
                            await on_progress(sum(1 for s in states if s.complete()), len(states))
                        except Exception:
                            pass
                if not progressed:
                    break
        except polite.CcPaused as exc:
            stopped = "commoncrawl_paused"
            logger.info("Common Crawl index reading stopped: {}", exc)
        except polite.CcBlocked as exc:
            stopped = "blocked"
            logger.warning("Common Crawl index reading stopped: {}", exc)
        except polite.CcBudgetSpent:
            stopped = "cc_budget"
        except polite.CcDeadline:
            stopped = "cc_deadline"
        except polite.CcDisabled:
            stopped = "commoncrawl_disabled"
        finally:
            for st in states:
                if st.dirty:
                    await asyncio.to_thread(_write_json_gz, _crawl_path(domain, st.crawl["id"]),
                                            st.to_cache())

    per_crawl = [st.usable() for st in states]
    snapshots = _trim(per_crawl, max_snapshots)
    snapshots.sort(key=lambda s: (s["timestamp"], s["url"]))
    hosts: dict[tuple[str, str], str] = {}
    for st in states:
        for page in st.pages.values():
            for item in page.get("hosts") or []:
                if isinstance(item, list) and len(item) == 2 and isinstance(item[0], str):
                    hosts.setdefault((item[0], str(item[1])[:6]), str(item[1]))
    summaries = [st.summary() for st in states]
    partial = stopped is not None or any(not s["complete"] for s in summaries)
    logger.info("Common Crawl index: {} usable captures from {} crawls ({} sent, {})",
                len(snapshots), len(states), budget.by_lane.get("index", 0) - sent_before,
                stopped or ("partial" if partial else "complete"))
    return {
        "snapshots": snapshots,
        "total_found": len(snapshots),
        "crawls": summaries,
        "host_rows": [{"url": f"https://{h}/", "timestamp": ts} for (h, _m), ts in sorted(hosts.items())],
        "partial": partial,
        "stopped": stopped,
        "requests": budget.by_lane.get("index", 0) - sent_before,
    }


# ---------------------------------------------------------------------------
# One read at a time per index, however many preflights want it
# ---------------------------------------------------------------------------

_inflight: dict[tuple, asyncio.Task] = {}


async def read_index_shared(domain: str, **kwargs) -> dict:
    """read_index for a caller with no budget of its own (the preflight):
    two looks at the same domain at the same moment share one reading. A
    caller going away does not cancel it for the others."""
    key = (domain, kwargs.get("date_from"), kwargs.get("date_to"))
    loop = asyncio.get_running_loop()
    task = _inflight.get(key)
    if task is None or task.done() or task.get_loop() is not loop:
        task = loop.create_task(read_index(domain, **kwargs))
        _inflight[key] = task

        def _landed(t, key=key) -> None:
            if _inflight.get(key) is t:
                _inflight.pop(key, None)
            if not t.cancelled():
                t.exception()
        task.add_done_callback(_landed)
    return await asyncio.shield(task)


def reset_state_for_tests() -> None:
    _inflight.clear()


def forget_files_sync(domain: str) -> int:
    """Delete what is kept of this domain's Common Crawl index. cdx's
    forget_domain does it already through the shared name prefix; here for
    the tests and for a caller that wants Common Crawl's part only."""
    removed = 0
    prefix = f"{_safe(domain)}~cc-"
    try:
        for p in _cache_dir().iterdir():
            if p.name.startswith(prefix):
                try:
                    p.unlink()
                    removed += 1
                except OSError:
                    pass
    except OSError:
        pass
    return removed

