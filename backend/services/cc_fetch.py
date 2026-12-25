"""Download Common Crawl records: the page half of a scan that reads Common Crawl.

One byte-range request per capture on data.commoncrawl.org, for exactly the
bytes the index gave (offset, length). The answer must be a 206 whose
Content-Range is that range: a 200 means the range was ignored and the body is
the whole crawl file, about a gigabyte, and it is never read. The record is
read to its last byte (aiohttp's read(n) returns what is buffered, at most n
bytes, which is what kept only the first network segment of each record in the
fork, CC-01), then parsed off the event loop by services/warc.py, with every
decompression bounded.

A record is checked against the capture it was asked for: its WARC-Target-URI
and WARC-Date must be the index row's URL and timestamp, so a finding is never
dated or placed by a record that is not the one the index described. A record
whose end is missing is kept and marked (``truncated``), like a Wayback page
over the size cap. A revisit, a non-HTML answer or an archived error status is
not a page: it is reported under its own code, not passed to the extractor.

The pacing is services/cc_politeness.py's DATA lane: a few connections for all
scans together, a rate that halves on a 503 ("SlowDown") or a 429 and pauses
the lane for Retry-After, a breaker of its own, and the scan's request budget.
While a page handed to `on_page` has not been taken, no new request is sent:
a slow extraction slows the download instead of filling the memory, as in the
Wayback scraper. Nothing here reads or changes archive.org's state.

Based on the Common Crawl support written by Magnus1990P in his fork (MIT).
"""
from __future__ import annotations

import asyncio
import re
import time
from collections import Counter
from urllib.parse import quote, unquote, urlsplit

import aiohttp
from loguru import logger

from config import settings
from services import cc_politeness as polite
from services import commoncrawl, identity
from services.scraper import _MAX_HTML_BYTES, _spread_order, decode_html, read_body
from services.warc import NotAResponse, WarcError, parse_warc_record
from store import job_ref, store

_CONTENT_RANGE_RE = re.compile(r"bytes\s+([0-9]+)-([0-9]+)/([0-9]+|\*)\Z")
# What a page may be declared as and still be read as HTML. A record with no
# Content-Type, or a mislabelled one whose body opens like markup, is read too.
_HTML_TYPES = ("text/html", "application/xhtml+xml", "application/xml", "text/xml", "text/plain")
_MARKUP_RE = re.compile(rb"^\s*(?:\xef\xbb\xbf)?\s*<")


def _now() -> float:
    return time.monotonic()


def source_url(snap: dict) -> str:
    """The index lookup that returns exactly this capture, with the
    coordinates of its record: anyone can check a finding with it. Common
    Crawl has no page replay, so this is a JSON answer, not the page."""
    ts = snap["timestamp"]
    return (f"{commoncrawl.INDEX_ORIGIN}/{snap['crawl']}-index"
            f"?url={quote(snap['url'], safe='')}&output=json&from={ts}&to={ts}")


def data_url(snap: dict) -> str:
    return f"{commoncrawl.DATA_ORIGIN}/{snap['filename']}"


def _same_target(a: str, b: str) -> bool:
    """Two spellings of one URL: scheme and host case, a default port, a
    percent-encoding."""
    def norm(u: str) -> tuple:
        try:
            p = urlsplit(unquote((u or "").strip()))
            port = p.port
        except ValueError:
            return (u,)
        host = (p.hostname or "").lower().rstrip(".")
        if port in (None, 80, 443):
            port = None
        return (p.scheme.lower(), host, port, p.path or "/", p.query)
    return norm(a) == norm(b)


def _is_html(headers: dict, payload: bytes) -> bool:
    ctype = (headers.get("content-type") or "").split(";", 1)[0].strip().lower()
    if not ctype or ctype in _HTML_TYPES:
        return True
    return bool(_MARKUP_RE.match(payload[:512]))


def _coordinates_ok(snap: dict) -> bool:
    """The record's place, as the index gave it, still passes the checks the
    index rows went through (the selection may come from an older cache)."""
    try:
        offset, length = int(snap.get("offset", -1)), int(snap.get("length", 0))
    except (TypeError, ValueError):
        return False
    return (bool(commoncrawl.FILENAME_RE.match(snap.get("filename") or ""))
            and bool(commoncrawl.CRAWL_ID_RE.match(snap.get("crawl") or ""))
            and offset >= 0 and 0 < length <= settings.cc_max_record_bytes)


def _failed(snap: dict, code: str) -> dict:
    return {"timestamp": snap["timestamp"], "url": snap["url"], "html": None,
            "error": code, "source": "commoncrawl"}


def page_from_record(snap: dict, gz: bytes) -> dict:
    """The page result for one downloaded record (CPU only: run in a thread)."""
    try:
        rec = parse_warc_record(gz, _MAX_HTML_BYTES)
    except NotAResponse as exc:
        return _failed(snap, exc.code)
    except WarcError:
        return _failed(snap, "warc_parse")
    if rec.target_uri and not _same_target(rec.target_uri, snap["url"]):
        return _failed(snap, "warc_mismatch")
    if rec.date and rec.date != snap["timestamp"]:
        return _failed(snap, "warc_mismatch")
    if rec.status >= 400:
        return _failed(snap, "http_404" if rec.status in (404, 410) else "http_4xx")
    if rec.status >= 300:
        return _failed(snap, "redirect")
    if not _is_html(rec.headers, rec.payload):
        return _failed(snap, "not_html")
    html, encoding = decode_html(rec.payload, rec.headers.get("content-type"))
    page = {
        "timestamp": snap["timestamp"],
        "url": snap["url"],
        "html": html,
        "response_headers": rec.headers,
        "encoding": encoding,
        "source": "commoncrawl",
        # Read by the extractor as the finding's provenance.
        "source_url": source_url(snap),
        "source_warc": {"crawl": snap["crawl"], "filename": snap["filename"],
                        "offset": snap["offset"], "length": snap["length"]},
    }
    if rec.truncated:
        page["truncated"] = rec.truncated
    return page


async def fetch_pages(snapshots: list[dict], job_id: str, *, on_page=None,
                      stats: dict | None = None, deadline: float | None = None,
                      budget: polite.RequestBudget | None = None,
                      report_progress: bool = True) -> list[dict]:
    """Download and read the selected Common Crawl captures.

    Same contract as scraper.scrape_snapshots: each finished page (or failed
    one) goes to `on_page`, `stats` says how the download ended and what it
    sent, the pages come back in snapshot order. Pages still waiting at the
    deadline, or when the budget is spent or Common Crawl blocks this server,
    are not asked for: dropped, and counted."""
    if stats is not None:
        stats.update({"budget_exhausted": False, "dropped": 0, "requested": len(snapshots),
                      "requests": 0, "connections": 0, "stopped": None})
    if deadline is None:
        deadline = _now() + 3600.0
    if budget is None:
        budget = polite.RequestBudget()
    total = len(snapshots)
    results: list[dict | None] = [None] * total
    queue: asyncio.Queue = asyncio.Queue()
    for i in _spread_order(total) if total else []:
        queue.put_nowait(i)
    outcomes: Counter = Counter()
    stop = {"reason": None}
    done = {"n": 0}
    update_every = max(1, total // 100)
    idle = asyncio.Event()
    idle.set()
    handing = {"n": 0}
    used_before = budget.by_lane.get("data", 0)

    trace = aiohttp.TraceConfig()

    async def _count_connection(_s, _c, _p) -> None:
        if stats is not None:
            stats["connections"] += 1
    trace.on_connection_create_end.append(_count_connection)

    async def _one(http, snap: dict) -> dict:
        start, length = int(snap["offset"]), int(snap["length"])
        end = start + length - 1

        async def _read(resp) -> bytes:
            if resp.status != 206:
                # The range was ignored: the body is the whole crawl file.
                raise polite.CcError(f"range ignored (HTTP {resp.status})", "range_ignored")
            m = _CONTENT_RANGE_RE.match((resp.headers.get("Content-Range") or "").strip())
            if not m or int(m.group(1)) != start or int(m.group(2)) != end:
                raise polite.CcError("not the range asked for", "range_ignored")
            raw, capped, cut = await read_body(resp.content, length)
            if cut is not None:
                raise cut          # retried: the record is wanted whole
            if capped:
                raise polite.CcError("more bytes than the range", "range_ignored")
            return bytes(raw)

        try:
            gz = await polite.request(http, polite.DATA, data_url(snap), read=_read,
                                      deadline=deadline, budget=budget,
                                      headers={"Range": f"bytes={start}-{end}",
                                               "Accept-Encoding": "identity"},
                                      wait_if_paused=True)
        except polite.CcBudgetSpent:
            stop["reason"] = "cc_budget"
            return None
        except polite.CcDisabled:
            stop["reason"] = "commoncrawl_disabled"
            return None
        except polite.CcBlocked:
            stop["reason"] = "blocked"
            return _failed(snap, "blocked")
        except polite.CcDeadline:
            stop["reason"] = stop["reason"] or "cc_deadline"
            return None
        except polite.CcError as exc:
            return _failed(snap, exc.code)
        return await asyncio.to_thread(page_from_record, snap, gz)

    async def _worker(http) -> None:
        while True:
            if stop["reason"] is not None or _now() >= deadline:
                return
            try:
                i = queue.get_nowait()
            except asyncio.QueueEmpty:
                return
            # No new request while a page handed over has not been taken.
            while not idle.is_set():
                await idle.wait()
            snap = snapshots[i]
            if not _coordinates_ok(snap):
                result = _failed(snap, "bad_url")
            else:
                result = await _one(http, snap)
            if result is None:
                continue        # not asked for: dropped
            results[i] = result
            outcomes["ok" if result.get("html") is not None else result.get("error", "failed")] += 1
            done["n"] += 1
            completed = done["n"]
            if report_progress and (completed % update_every == 0 or completed == total):
                # The scraper's own words: the interface re-writes this shape.
                await store.update_job(job_id, progress=15 + int(completed / total * 60),
                                       step=f"Scraping page {completed}/{total}")
            if on_page is not None:
                handing["n"] += 1
                idle.clear()
                try:
                    await on_page(result)
                except Exception as exc:
                    logger.debug("on_page callback raised (ignored): {}", exc)
                finally:
                    handing["n"] -= 1
                    if not handing["n"]:
                        idle.set()

    headers = {"User-Agent": await identity.current_user_agent()}
    workers = max(1, int(settings.cc_data_concurrency))
    # The record is a gzip member read as bytes: never decoded on the way in
    # (warc.py decompresses it, bounded).
    async with commoncrawl.session(headers=headers, trace_configs=[trace],
                                   auto_decompress=False) as http:
        await asyncio.gather(*(_worker(http) for _ in range(min(workers, max(total, 1)))))

    kept = [r for r in results if r is not None]
    dropped = total - len(kept)
    if stats is not None:
        stats["requests"] = budget.by_lane.get("data", 0) - used_before
        stats["dropped"] = dropped
        stats["budget_exhausted"] = stop["reason"] == "cc_budget" or (
            dropped > 0 and stop["reason"] in (None, "cc_deadline"))
        stats["stopped"] = stop["reason"] or ("cc_deadline" if dropped else None)
        stats["failures"] = {k: v for k, v in outcomes.items() if k != "ok"}
        stats["truncated"] = sum(1 for r in kept if r.get("truncated"))
    logger.info("Common Crawl records for job {}: {}/{} read [{}]{}", job_ref(job_id),
                outcomes.get("ok", 0), total,
                " ".join(f"{k}={v}" for k, v in outcomes.most_common()),
                f", {dropped} not asked for ({stop['reason'] or 'deadline'})" if dropped else "")
    return kept
