"""Read-only scan namespace under /api/s/{url_id}.

The url_id is a 24-char random token (~144 bits) generated server-side
at submission time; knowing the url_id is the only capability needed to
view a scan.
"""
from __future__ import annotations

import asyncio
import csv
import gzip
import io
import itertools
import json
import re
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import Response, StreamingResponse
from loguru import logger
from config import settings
from db import (
    FTS_MAX_PAGES,
    count_scan_pages,
    delete_job,
    domain_has_jobs,
    find_public_demo_scan,
    get_job_by_url_id,   # no longer used below: kept for code grafted onto this module
    get_db,
    get_job_head,
    get_job_raw,
    get_scan_categories,
    get_scan_favicon,
    get_scan_favicons,
    get_scan_urls,
    list_domain_scans,
    search_scan_pages,
    list_recent_scans,
)
from services import demo, scan_compare, url_inventory
from services.background_tasks import held_for
from services.export_formats import absent_before, iter_jsonl, make_report, proof_url
from services.favicon_hash import IMAGE_TYPES, image_type
from services.extractor.captures import capture_address, count_pages, last_page, table_json
from services.extractor.finalize import ALL_CATEGORIES
from services.html_export import build_standalone_html
from store import store


router = APIRouter(prefix="/api", tags=["public"])



# What a scan hands to whoever holds its link. An allowlist, not a list of
# things to strip: the jobs row also carries the scanner's IP, their account
# id, a notify address and the raw scan config, and the previous code removed
# user_id by name while client_ip sat in the same dict. A column added later
# must not leak by default.
_PUBLIC_FIELDS = (
    "url_id", "domain", "status",
    "created_at", "expires_at", "completed_at",
    "is_published", "published_at",
    "meta", "results",
)


# Why a scan failed is kept in two parts. The code ("error") is what the
# reader is shown, translated. The exception text ("error_detail") is the
# operator's: it can name a file path or an internal host, and the message
# the reader gets already says the details are recorded on our side.
_PRIVATE_META_KEYS = ("error_detail",)


def _public_meta(meta):
    if isinstance(meta, dict) and any(k in meta for k in _PRIVATE_META_KEYS):
        return {k: v for k, v in meta.items() if k not in _PRIVATE_META_KEYS}
    return meta


def _public_view(job: dict) -> dict:
    view = {k: job.get(k) for k in _PUBLIC_FIELDS if k in job}
    if "meta" in view:
        view["meta"] = _public_meta(view["meta"])
    return view


def _is_expired(iso_str: str | None) -> bool:
    """True when this scan is past its retention date.

    A date that cannot be read counts as expired. Retention is a promise, and
    the old parser understood exactly one format and answered "still valid" to
    everything else, so a timestamp written any other way would have kept a
    scan readable forever.
    """
    if not iso_str:
        return False                      # never given an expiry
    try:
        dt = datetime.fromisoformat(iso_str.replace("Z", "+00:00"))
    except ValueError:
        return True
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt <= datetime.now(timezone.utc)


def _live_progress(live: dict) -> tuple[dict, dict | None]:
    """Where a running scan's time has gone so far, and the pause archive.org
    imposes right now, if any.

    The running screen could only guess both: the seconds of each finished
    step were kept by the scan's probe and written to meta at the end, and a
    pause was known to the page through a status it polls once a minute.
    `timings` holds the steps already over (queued_seconds, index_seconds,
    download_seconds...); the one in progress has no entry yet. The pause is
    the longer of the two that hold every request: the rate limiter's hold
    (a refusal or a Retry-After) and the breaker's cooldown."""
    # Imported here: routers.scan is the pipeline, loaded by main beside this
    # module, and this is the only place that reads its probes.
    from routers import scan as scan_router
    from services import archive_health, archive_rate
    probe = scan_router._probes.get(live.get("id"))
    timings = probe.timings() if probe is not None else {}
    pause = None
    try:
        held = archive_rate.hold_remaining()
        health = archive_health.status()
        breaker = float(health.get("cooldown_remaining") or 0) if health.get("state") == "paused" else 0.0
        seconds = max(held, breaker)
        if seconds >= 1:
            pause = {"seconds": int(round(seconds)), "by": "breaker" if breaker >= held else "rate"}
    except Exception:
        pause = None
    return timings, pause


def _live_to_payload(live: dict) -> dict:
    """Serialize an in-memory live job to the same shape as a persisted one."""
    timings, pause = _live_progress(live) if live.get("status") == "running" else ({}, None)
    # A scan that has just ended has its captures with its results, as the
    # saved one will; before that there is nothing to number.
    pages = {"pages": live["pages"]} if live.get("pages") is not None else {}
    return {
        "url_id": live["url_id"],
        "domain": live["domain"],
        "status": live["status"],
        "progress": live.get("progress", 0),
        "step": live.get("step", ""),
        "created_at": live["created_at"].strftime("%Y-%m-%dT%H:%M:%SZ")
        if hasattr(live["created_at"], "strftime") else live["created_at"],
        "expires_at": None,
        "completed_at": None,
        "is_published": 0,
        "published_at": None,
        "publish_on_complete": bool(live.get("publish_on_complete")),
        "meta": _public_meta(live.get("meta")),
        "results": live.get("results"),
        **pages,
        "position": store.get_position(live["id"]),
        "eta_seconds": store.get_eta_seconds(live["id"]),
        "total_in_queue": len(store.waiting),
        # Queued and held back by a pause of archive.org: for how long at
        # least, and who asked for it (background_tasks.held_for).
        "held": held_for(live),
        # Live per-category counts pushed during the extraction phase so findings
        # appear on the loading page as they're extracted (no refresh).
        "live_counts": live.get("live_counts"),
        # The first values found, masked and filtered as the report will be
        # (scan._live_preview), so the page can show them before the end.
        "live_preview": live.get("live_preview"),
        # What the index listed, the pages chosen, and how many values were
        # seen from one month to another so far (services/strata.py): the page
        # draws the site from it while its pages are being read.
        "live_history": live.get("live_history"),
        # Of the pages the step counts, those that came from this server's
        # disk. Absent unless the page cache is on.
        **({"pages_from_cache": live["pages_from_cache"]}
           if live.get("pages_from_cache") is not None else {}),
        # Seconds of each step already over, and the pause in progress.
        "timings": timings,
        "archive_pause": pause,
        # The archive the scan reads ("wayback", "commoncrawl" or "both"), so
        # the running-scan page shows Common Crawl's state only to scans that
        # read it.
        "source": getattr(live.get("config"), "source", None) or "wayback",
    }


@router.get("/s/{url_id}")
async def get_scan_public(url_id: str, request: Request):
    """Lookup a scan by its public url_id.

    Prefers the in-memory store (so queued/running progress shows up live),
    falls back to the persisted jobs table for completed/older scans. The
    url_id is the only capability needed.
    """
    user = None
    live = await store.get_job_by_url_id(url_id)
    # One that was over when it was deleted stays in memory while its save
    # waits: it is gone. One stopped by the deletion says that it was.
    if live is not None and (live["status"] == "cancelled" or not live.get("deleted")):
        payload = _live_to_payload(live)
        payload["owned"] = live.get("user_id") is not None
        payload["can_publish"] = _owner_ok(live, user)
        return payload
    persisted = await get_job_raw(url_id)
    if persisted is None:
        raise HTTPException(status_code=404, detail="Scan not found")
    if _is_expired(persisted.get("expires_at")):
        raise HTTPException(status_code=410, detail="Scan expired")
    extra = {"owned": persisted.get("user_id") is not None,
             "can_publish": _owner_ok(persisted, user)}
    # The body is put together in a thread, around the results as they are
    # stored. They used to be parsed out of the row, walked by the framework
    # and serialised again on the event loop, 158 ms for a 6 MB report during
    # which nothing else was answered, then compressed there too.
    use_gzip = "gzip" in request.headers.get("accept-encoding", "").lower()
    body, compressed = await asyncio.to_thread(_stored_scan_body, persisted, extra, use_gzip)
    headers = {"Vary": "Accept-Encoding"}
    if compressed:
        headers["Content-Encoding"] = "gzip"
    return Response(body, media_type="application/json", headers=headers)


# Under this size a body is sent as it is, like the compression middleware does.
_GZIP_MIN_BYTES = 1024


def _stored_scan_body(job: dict, extra: dict, use_gzip: bool) -> tuple[bytes, bool]:
    """The JSON answer for a stored scan, and whether it is gzip-compressed.

    Same fields in the same order as _public_view followed by `extra`, with
    `job["results"]` (the stored JSON text, see db.get_job_raw) placed in it
    untouched, and after it `pages`, the captures its findings number, when
    the scan has them. Runs in a thread."""
    head = {k: job.get(k) for k in _PUBLIC_FIELDS if k != "results" and k in job}
    head["meta"] = _public_meta(head.get("meta"))
    opening = json.dumps(head, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    closing = json.dumps(extra, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    parts = [opening[:-1], b',"results":', job.get("results") or b"null"]
    pages = table_json(job.get("captures"))
    if pages is not None:
        parts += [b',"pages":', pages]
    parts.append(b"," + closing[1:] if extra else b"}")
    body = b"".join(parts)
    if use_gzip and len(body) >= _GZIP_MIN_BYTES:
        return gzip.compress(body, 6, mtime=0), True
    return body, False


def _owner_ok(job: dict | None, user: dict | None) -> bool:
    """Anonymous scans (user_id NULL) keep the url_id-capability model; scans
    owned by an account can only be changed by that account. The sample report
    is nobody's to change."""
    if job and demo.is_demo(job.get("url_id")):
        return False
    owner = job.get("user_id") if job else None
    if owner is None:
        return True
    return bool(user) and user.get("id") == owner


@router.delete("/s/{url_id}")
async def delete_scan(url_id: str, request: Request):
    """Permanently delete a scan: cancel it if still running, hard-delete the
    persisted row so it disappears from the scan history."""
    user = None
    live = await store.get_job_by_url_id(url_id)
    persisted = await get_job_head(url_id)
    if live is None and persisted is None:
        raise HTTPException(status_code=404, detail="Scan not found")
    if not _owner_ok(live or persisted, user):
        raise HTTPException(status_code=403, detail="This scan belongs to another account.")
    if live is not None:
        # Marks the live job cancelled; _persist_and_finish then skips re-saving
        # it, so a running scan cannot resurrect itself after deletion. One that
        # is over cannot be cancelled, and may still be waiting to be saved.
        live["deleted"] = True
        await store.cancel_job(live["id"])
    await delete_job(url_id)
    await _forget_domain_if_last((live or persisted).get("domain"))
    return {"url_id": url_id, "deleted": True}


async def _forget_domain_if_last(domain: str | None) -> None:
    """Deleting the last scan of a domain also deletes what else names that
    domain on this server: its cached capture index, which used to stay for
    good, so the folder listed every domain ever looked at, deleted scans
    included; and its name in the archive.org incident log, kept 90 days.
    Best effort: the scan is deleted whatever happens here."""
    if not domain:
        return
    try:
        if await domain_has_jobs(domain):
            return
        from services import archive_events, cdx
        await cdx.forget_domain(domain)
        await archive_events.forget_domain(domain)
    except Exception as exc:
        logger.debug("could not forget the cached index of a deleted scan: {}", exc)


@router.get("/s/{url_id}/search")
async def search_scan(url_id: str, request: Request, q: str = "", limit: int = 50, url: str | None = None):
    """Full-text search within a scan's archived page content.

    Returns matching snapshots (url + timestamp) with a highlighted excerpt,
    ranked by relevance, and how many pages match on which addresses, each
    with its first and last capture. With `url`, the captures of its address
    only, in any of its forms, by date. The url_id is the capability token,
    same as viewing.
    """
    # Only the head of the scan: this runs on every keystroke.
    persisted = await get_job_head(url_id)
    if persisted is None:
        raise HTTPException(status_code=404, detail="Scan not found")
    if _is_expired(persisted.get("expires_at")):
        raise HTTPException(status_code=410, detail="Scan expired")
    results = await search_scan_pages(url_id, q, limit=limit, url=url)
    found = {"url": url} if url is not None else await count_scan_pages(url_id, q)
    return {"query": q, "count": len(results), **found, "results": results,
            **_search_coverage(persisted.get("meta") or {})}


def _search_coverage(meta: dict) -> dict:
    """How much of the scan the content search covers, so a reader who finds
    nothing knows whether the word is absent or the page was not indexed.

    Scans from before `search_partial` was recorded indexed their first
    FTS_MAX_PAGES pages: past that count the search covered a part only.
    """
    scraped = meta.get("pages_scraped") or 0
    indexed = meta.get("pages_indexed")
    if "search_partial" in meta:
        partial = bool(meta["search_partial"]) and bool(scraped)
    else:
        partial = scraped > FTS_MAX_PAGES
    return {"pages_indexed": indexed, "pages_scraped": scraped, "partial": partial}


@router.get("/example-scan")
async def get_example_scan():
    """The report the homepage opens before the visitor runs anything: the
    latest scan of the domain the operator chose (settings.example_scan_domain),
    or the sample every instance ships, whose data is `invented`."""
    # The one lookup that deliberately ignores ownership: the operator named
    # this domain in EXAMPLE_SCAN_DOMAIN precisely so its report is public.
    row = await find_public_demo_scan(settings.example_scan_domain)
    if row is not None:
        return {"url_id": row["url_id"], "domain": row["domain"], "invented": False}
    if not await demo.ready():
        raise HTTPException(status_code=404, detail="No example scan")
    return {"url_id": demo.URL_ID, "domain": demo.DOMAIN, "invented": True}


async def _scan_facts(url_ids: list[str]) -> dict[str, dict]:
    """What a row of the listing says of each scan, from its stored meta."""
    if not url_ids:
        return {}
    conn = await get_db()
    try:
        marks = ",".join("?" * len(url_ids))
        cur = await conn.execute(f"SELECT url_id, meta FROM jobs WHERE url_id IN ({marks})", url_ids)
        rows = await cur.fetchall()
    finally:
        await conn.close()
    out = {}
    for row in rows:
        try:
            meta = json.loads(row["meta"]) if row["meta"] else {}
        except ValueError:
            meta = {}
        def _of(key, kind):
            value = meta.get(key)
            return value if isinstance(value, kind) else None
        out[row["url_id"]] = {
            "findings": _of("total_findings", int), "pages": _of("pages_scraped", int),
            "first": _of("date_first_seen", str), "last": _of("date_last_seen", str),
            # Absent from the scans made before it was kept.
            "strata": _of("strata", dict),
            # Read from a file (services/scan_archive.py), not made here.
            "imported": bool(meta.get("imported")),
        }
    return out


_NO_FACTS = {"findings": None, "pages": None, "first": None, "last": None, "strata": None, "imported": False}


@router.get("/local-scans")
async def local_scans(limit: int = 50, before: str | None = None, q: str | None = None):
    """SOLO / self-hosted 'My scans': every scan this instance has run.
    Disabled on the hosted build, which scopes scans per account, so it can
    never expose other users' private scans.

    Newest first, `limit` at a time (100 at most). `next_before` is what to
    pass as `before` for the following page, null on the last one. `q` keeps
    the scans whose domain contains that text."""
    limit = max(1, min(limit, 100))
    cursor_at, _, cursor_id = (before or "").strip().partition(",")
    scans = await list_recent_scans(
        limit=limit, before=cursor_at or None, before_id=cursor_id or None,
        domain=(q or "").strip().lower() or None)
    # What a row needs to be worth opening: how much was found and read, over
    # which period, and its outline. Read from each scan's meta in one query; a
    # scan still running has none yet.
    facts = await _scan_facts([s["url_id"] for s in scans])
    for s in scans:
        s.update(facts.get(s["url_id"], _NO_FACTS))
    more = len(scans) == limit
    return {"scans": scans,
            "next_before": f"{scans[-1]['created_at']},{scans[-1]['url_id']}" if more else None}


@router.get("/s/{url_id}/export.html")
async def export_scan_html(url_id: str):
    """Standalone HTML snapshot of a scan, downloadable for offline viewing."""
    persisted = await get_job_raw(url_id)
    if persisted is None:
        raise HTTPException(status_code=404, detail="Scan not found")
    if _is_expired(persisted.get("expires_at")):
        raise HTTPException(status_code=410, detail="Scan expired")

    # The favicons kept with the scan travel inside the file, as data: images:
    # an exported report reaches for nothing.
    icons = await get_scan_favicons(url_id)
    urls = await _export_urls(url_id)

    def _build() -> str:
        # The export is a file people hand over, so it gets the same view as
        # the share link and not the whole row.
        view = _public_view({**persisted, "results": _parsed(persisted)})
        pages = _capture_table(persisted)
        if pages is not None:
            view["pages"] = pages
        if urls is not None:
            view["urls_excerpt"] = urls
        return build_standalone_html(view, favicons=icons)
    # In a thread: reading the results and laying the page out took the event
    # loop a few hundred milliseconds on a large report.
    html = await asyncio.to_thread(_build)
    safe_domain = "".join(
        c if c.isalnum() or c in "-_." else "_"
        for c in (persisted.get("domain") or "scan")
    )
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    filename = f"waytrace-{_invented(persisted)}{safe_domain}-{today}.html"
    return Response(
        content=html,
        media_type="text/html; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


# What the HTML export keeps of the URL inventory: the addresses the archive
# shows removed, the most recent first, then those with a sensitive name, at
# most this many. The offline copy has no server to ask for the list (its
# policy forbids any request), and the tab read "The inventory could not be
# read." under filters that did nothing. The whole inventory stays on the
# instance, filters and urls.csv included.
_EXPORT_URLS = 300
# What the tab draws of an address (frontend _urlRow); the rest stays out.
_EXPORT_URL_FIELDS = ("address", "url", "kind", "sensitive", "state", "removed_by", "first_seen",
                      "last_seen", "captures", "statuses", "last_ok", "gone", "downloaded", "read_last",
                      "first_capture_url", "last_capture_url", "last_ok_capture_url")


async def _export_urls(url_id: str) -> dict | None:
    """{items, removed, sensitive} for the export, or None without an
    inventory. Best effort: an export is never lost to it."""
    try:
        _head, inventory, _missing = await _scan_inventory(url_id)
        if inventory is None:
            return None

        def _pick() -> dict:
            pages = inventory.get("pages") or {}
            removed = url_inventory.select(inventory, states={"removed"}, sort="-last_seen")
            sensitive = [e for e in url_inventory.select(inventory, sensitive=True, sort="-last_seen")
                         if e[4] != "removed"]
            chosen = (removed + sensitive)[:_EXPORT_URLS]
            views = (url_inventory.entry_view(e, pages) for e in chosen)
            return {"items": [{k: v[k] for k in _EXPORT_URL_FIELDS if k in v} for v in views],
                    "removed": len(removed), "sensitive": len(sensitive)}
        return await asyncio.to_thread(_pick)
    except Exception as exc:
        logger.warning("URL inventory left out of an HTML export: {!r}", exc)
        return None


@router.get("/s/{url_id}/favicons/{n}")
async def scan_favicon(url_id: str, n: int):
    """A favicon the scan downloaded to hash it, served by this instance so a
    report never has the reader's browser ask web.archive.org for it (their
    address, the domain and this instance's origin went with each request).
    `n` is the finding's "image". Same access as the report: the url_id; the
    headers of every /api/s/ answer (no-store, noindex, no-referrer) come from
    main.security_headers."""
    head = await get_job_head(url_id)
    if head is None:
        raise HTTPException(status_code=404, detail="Scan not found")
    if _is_expired(head.get("expires_at")):
        raise HTTPException(status_code=410, detail="Scan expired")
    icon = await get_scan_favicon(url_id, n) if 0 <= n < 10_000 else None
    # The type is told again by the bytes, not taken from the row: whatever
    # wrote it, nothing but one of these images leaves under an image type.
    if icon is None or icon[0] not in IMAGE_TYPES or image_type(icon[1]) != icon[0]:
        raise HTTPException(status_code=404, detail="Favicon not kept")
    return Response(content=icon[1], media_type=icon[0], headers={
        "X-Content-Type-Options": "nosniff",
        "Content-Disposition": f'inline; filename="favicon-{n}"',
    })


# Excel, LibreOffice and Sheets all treat a cell opening with one of these as
# a formula. Everything WayTrace exports was written by someone else and
# archived years ago, so a page crafted with =HYPERLINK("…"&A1) in it would
# exfiltrate the rest of the sheet the moment an analyst opened the download.
# Prefixing with an apostrophe is what spreadsheets read as "this is text":
# the value stays legible and strips back to the original in one character.
# The four full-width forms are there because some East Asian spreadsheet
# setups fold them to their ASCII twin before deciding what a cell is.
_FORMULA_LEAD = ("=", "+", "-", "@", "\t", "\r", "\uff1d", "\uff0b", "\uff0d", "\uff20")
# A cell that a separator splits off: ";" for a spreadsheet in French, a tab,
# a line break once the quotes of the cell are lost. What it opens with gets
# the apostrophe too. Read run by run, which no value can make slow.
_SPLIT = re.compile(r"[; \t\n\v\f\r]+")
_SIGNS = frozenset("=+-@\uff1d\uff0b\uff0d\uff20")


def _split_off(m: re.Match) -> str:
    run, after = m.group(), m.string[m.end():m.end() + 1]
    return run + "'" if after and after in _SIGNS and any(c in ";\t\n\r" for c in run) else run


def _csv_safe(value) -> str:
    text = _SPLIT.sub(_split_off, "" if value is None else str(value))
    return "'" + text if text[:1] in _FORMULA_LEAD else text


# Excel takes a CSV for the code page of Windows unless it opens with this
# mark: the files a browser downloads have it, not what the command line writes.
_BOM = "\ufeff"


def _parsed(raw_job: dict):
    """The results of a scan read with db.get_job_raw, as Python objects."""
    return json.loads(raw_job["results"]) if raw_job.get("results") else None


def _capture_table(raw_job: dict) -> list | None:
    """The captures the findings of a scan read with db.get_job_raw number,
    or None on a scan saved before they were kept."""
    text = table_json(raw_job.get("captures"))
    return json.loads(text) if text is not None else None


def _invented(persisted: dict) -> str:
    """A file taken from the sample report says so in its name: a CSV has
    nowhere else to say it."""
    return "sample-invented-data-" if demo.is_demo(persisted.get("url_id")) else ""


def _export_name(persisted: dict, ext: str) -> str:
    safe = "".join(c if c.isalnum() or c in "-_." else "_"
                   for c in (persisted.get("domain") or "scan"))
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    return f"waytrace-{_invented(persisted)}{safe}-{today}.{ext}"


@router.get("/s/{url_id}/export.json")
async def export_scan_json(url_id: str):
    """Machine-readable export: the full findings tree as JSON."""
    persisted = await get_job_raw(url_id)
    if persisted is None:
        raise HTTPException(status_code=404, detail="Scan not found")
    if _is_expired(persisted.get("expires_at")):
        raise HTTPException(status_code=410, detail="Scan expired")
    head = {
        "tool": "WayTrace",
        "domain": persisted.get("domain"),
        "url_id": url_id,
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "completed_at": persisted.get("completed_at"),
        "meta": _public_meta(persisted.get("meta")),
    }
    # Sent as it is produced, one category at a time, from a thread (a plain
    # generator is iterated in the thread pool). The whole document used to be
    # built in one piece on the event loop: 77 ms for a 6 MB report, 251 ms
    # for 18 MB, and several copies of it in memory.
    return StreamingResponse(
        _json_export(head, persisted.get("results"), persisted.get("captures")),
        media_type="application/json; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{_export_name(persisted, "json")}"'},
    )


@router.get("/s/{url_id}/export.jsonl")
async def export_scan_jsonl(url_id: str):
    """JSON Lines: the scan record, then one line per finding, the format the
    command line writes (docs/SCHEMA.md). For jq, grep and other tools."""
    persisted = await get_job_raw(url_id)
    if persisted is None:
        raise HTTPException(status_code=404, detail="Scan not found")
    if _is_expired(persisted.get("expires_at")):
        raise HTTPException(status_code=410, detail="Scan expired")

    def _lines():
        report = make_report(domain=persisted.get("domain"), url_id=url_id,
                             completed_at=persisted.get("completed_at"),
                             meta=_public_meta(persisted.get("meta")),
                             results=_parsed(persisted), pages=_capture_table(persisted))
        yield from iter_jsonl(report)
    return StreamingResponse(
        _lines(),
        media_type="application/x-ndjson; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{_export_name(persisted, "jsonl")}"'},
    )


def _json_export(head: dict, results_raw: bytes | None, captures: bytes | None = None):
    """The JSON export, piece by piece: exactly the text
    json.dumps({**head, "results": results}, ensure_ascii=False, indent=2)
    gives, without ever holding all of it. `captures`, the packed table of
    the captures read, adds "pages" before the results."""
    pages = table_json(captures)
    if pages is not None:
        head = {**head, "pages": json.loads(pages)}
    results = (json.loads(results_raw) if results_raw else None) or {}
    opening = json.dumps(head, ensure_ascii=False, indent=2)
    yield opening[:-2] + ',\n  "results": '
    if not isinstance(results, dict) or not results:
        yield json.dumps(results, ensure_ascii=False, indent=2).replace("\n", "\n  ")
    else:
        separator = "{"
        for category, items in results.items():
            block = json.dumps(items, ensure_ascii=False, indent=2).replace("\n", "\n    ")
            yield f"{separator}\n    {json.dumps(category, ensure_ascii=False)}: {block}"
            separator = ","
        yield "\n  }"
    yield "\n}"


# Rows written between two pieces of the CSV export.
_CSV_ROWS_PER_PIECE = 2000


@router.get("/s/{url_id}/export.csv")
async def export_scan_csv(url_id: str):
    """Flat CSV of every finding: category, value, dates, occurrences, source,
    then the last capture that shows it, how many do, and whether it is still
    there, since when, on what proof.

    Provenance-first (matches the neutral report): each row carries the archived
    source page rather than a severity verdict."""
    persisted = await get_job_raw(url_id)
    if persisted is None:
        raise HTTPException(status_code=404, detail="Scan not found")
    if _is_expired(persisted.get("expires_at")):
        raise HTTPException(status_code=410, detail="Scan expired")
    # Streamed from a thread, like the JSON export.
    return StreamingResponse(
        itertools.chain((_BOM,), _csv_export(persisted.get("results"), table_json(persisted.get("captures")))), media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{_export_name(persisted, "csv")}"'},
    )


def _csv_export(results_raw: bytes | None, pages_raw: bytes | None = None):
    """`pages_raw` is the table of the captures, as JSON text: without it, on
    an old scan, `last_source`, `captures` and the two `absent_before`
    columns are empty."""
    # Imported here to avoid a circular import at module load.
    from services.extractor.item_values import written_value
    results = (json.loads(results_raw) if results_raw else None) or {}
    table = json.loads(pages_raw) if pages_raw else None
    output = io.StringIO()
    writer = csv.writer(output)
    # property: the tag a meta_info or html_titles value was read in, which
    # tells apart a canonical link and an og:url of the same address.
    writer.writerow(["category", "value", "first_seen", "last_seen", "occurrences", "source",
                     "last_source", "captures", "presence", "presence_at", "proof", "property",
                     "absent_before_at", "absent_before_url"])
    written = 0
    for cat in sorted(results):
        items = results[cat]
        if not isinstance(items, list):
            continue
        for item in items:
            if not isinstance(item, dict):
                continue
            value = written_value(cat, item)
            if value is None:
                continue
            writer.writerow([_csv_safe(c) for c in (
                cat, value,
                item.get("first_seen", ""), item.get("last_seen", ""),
                item.get("occurrences", 1),
                item.get("source_url", ""),
                capture_address(table, last_page(item.get("pages"))),
                None if table is None else count_pages(item.get("pages")),
                item.get("presence"), item.get("presence_at"), proof_url(item, table), item.get("property"),
                *absent_before(item, table),
            )])
            written += 1
            if written % _CSV_ROWS_PER_PIECE == 0:
                yield output.getvalue()
                output.seek(0)
                output.truncate(0)
    yield output.getvalue()


# --- the URL inventory (services/url_inventory.py) ---------------------------

# Entries per page of the listing: 100 by default, 500 at most.
_URLS_PAGE = 100
_URLS_PAGE_MAX = 500


async def _scan_inventory(url_id: str) -> tuple[dict, dict | None, str | None]:
    """(head of the scan, its inventory, why there is none). 404 and 410 as
    for every route under /api/s/; a scan that has not completed has none
    yet ("not_completed")."""
    head = await get_job_head(url_id)
    if head is None:
        raise HTTPException(status_code=404, detail="Scan not found")
    if _is_expired(head.get("expires_at")):
        raise HTTPException(status_code=410, detail="Scan expired")
    if head.get("status") != "completed":
        return head, None, "not_completed"
    blob = await get_scan_urls(url_id)
    if blob is None:
        noted = ((head.get("meta") or {}).get("urls") or {}).get("reason")
        # A scan from before inventories existed says nothing about it.
        return head, None, noted or "not_recorded"
    try:
        return head, await asyncio.to_thread(url_inventory.unpack, blob), None
    except Exception as exc:
        logger.warning("stored URL inventory unreadable: {!r}", exc)
        return head, None, "unreadable"


def _choices(text: str | None, allowed: tuple[str, ...], name: str) -> set[str] | None:
    if not text:
        return None
    chosen = {v.strip() for v in text.split(",") if v.strip()}
    unknown = chosen - set(allowed)
    if unknown:
        raise HTTPException(status_code=422, detail={
            "error": "invalid_filter", "field": name,
            "message": f"{name} is one or more of: {', '.join(allowed)}"})
    return chosen or None


def _url_filters(state, kind, status, q, date_from, date_to, sensitive, downloaded, sort) -> dict:
    """The filters shared by the listing and the exports, checked."""
    sorts = tuple(url_inventory.SORTS) + tuple("-" + k for k in url_inventory.SORTS)
    if sort not in sorts:
        raise HTTPException(status_code=422, detail={
            "error": "invalid_filter", "field": "sort",
            "message": f"sort is one of: {', '.join(sorts)}"})
    try:
        status_range = url_inventory.parse_status(status)
        lower = url_inventory.parse_bound(date_from, upper=False)
        upper = url_inventory.parse_bound(date_to, upper=True)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail={"error": "invalid_filter", "message": str(exc)})
    return {
        "states": _choices(state, url_inventory.STATES, "state"),
        "kinds": _choices(kind, url_inventory.KINDS, "kind"),
        "status": status_range, "q": (q or "")[:200], "date_from": lower, "date_to": upper,
        "sensitive": sensitive, "downloaded": downloaded, "sort": sort,
    }


@router.get("/s/{url_id}/urls")
async def scan_urls(
    url_id: str,
    state: str | None = None, kind: str | None = None, status: str | None = None,
    q: str | None = None,
    date_from: str | None = Query(None, alias="from"), date_to: str | None = Query(None, alias="to"),
    sensitive: bool | None = None, downloaded: bool | None = None,
    sort: str = "first_seen", limit: int = _URLS_PAGE, cursor: str | None = None,
):
    """The URL inventory of a scan, one page at a time: every address the
    capture index listed, its dates, statuses and state, and the links to its
    first and last archived capture. See docs/API.md for the filters and the
    rule behind each state. Same access as the report: the url_id."""
    filters = _url_filters(state, kind, status, q, date_from, date_to, sensitive, downloaded, sort)
    if cursor is not None and not (cursor.isascii() and cursor.isdigit() and len(cursor) <= 9):
        raise HTTPException(status_code=422, detail={"error": "invalid_cursor",
                                                     "message": "cursor is what next_cursor gave"})
    head, inventory, missing = await _scan_inventory(url_id)
    if inventory is None:
        return {"url_id": url_id, "domain": head.get("domain"), "available": False,
                "reason": missing, "total": 0, "items": [], "next_cursor": None}
    limit = max(1, min(int(limit), _URLS_PAGE_MAX))
    start = int(cursor or 0)

    def _page() -> tuple[int, list[dict]]:
        chosen = url_inventory.select(inventory, **filters)
        pages = inventory.get("pages") or {}
        return len(chosen), [url_inventory.entry_view(e, pages) for e in chosen[start:start + limit]]
    total, items = await asyncio.to_thread(_page)
    following = start + len(items)
    return {
        "url_id": url_id, "domain": head.get("domain"), "available": True,
        "total": total, "items": items,
        # Opaque: pass it back as `cursor`, with the same filters.
        "next_cursor": str(following) if following < total else None,
        "summary": inventory.get("summary"),
    }


_URL_CSV_COLUMNS = ("address", "url", "kind", "sensitive", "state", "removed_by", "first_seen",
                    "last_seen", "captures", "statuses", "mimetypes", "versions", "size",
                    "downloaded", "last_ok", "gone_date", "gone_status", "first_capture_url",
                    "last_capture_url", "gone_capture_url")


def _statuses_text(view: dict) -> str:
    runs = " ".join(f"{r['status'] or '-'}:{r['from']}..{r['to']}({r['captures']})"
                    for r in view["statuses"])
    return (f"... {runs}" if view["statuses_elided"] else runs)


def _urls_csv(inventory: dict, filters: dict):
    pages = inventory.get("pages") or {}
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(_URL_CSV_COLUMNS)
    written = 0
    for entry in url_inventory.select(inventory, **filters):
        v = url_inventory.entry_view(entry, pages)
        gone = v["gone"] or {}
        writer.writerow([_csv_safe(c) for c in (
            v["address"], v["url"], v["kind"], v["sensitive"] or "", v["state"], v["removed_by"] or "",
            v["first_seen"], v["last_seen"], v["captures"], _statuses_text(v),
            " ".join(v["mimetypes"]), v["versions"], "" if v["size"] is None else v["size"],
            "yes" if v["downloaded"] else "no", v["last_ok"] or "", gone.get("date") or "",
            gone.get("status") or "", v["first_capture_url"], v["last_capture_url"],
            gone.get("capture_url") or "",
        )])
        written += 1
        if written % _CSV_ROWS_PER_PIECE == 0:
            yield output.getvalue()
            output.seek(0)
            output.truncate(0)
    yield output.getvalue()


# A line of the plain list is a URL another tool reads: anything with a space
# or a control character in it would split into two lines, or two arguments.
_PLAIN_URL = re.compile(r"https?://[^\s\x00-\x1f\x7f]+\Z")


def _urls_txt(inventory: dict, filters: dict):
    lines: list[str] = []
    for entry in url_inventory.select(inventory, **filters):
        url = entry[url_inventory.COL["urls"]][0]
        # Written as it is: it opens with "http", and a tool reads it whole.
        if _PLAIN_URL.match(url):
            lines.append(url)
        if len(lines) >= _CSV_ROWS_PER_PIECE:
            yield "\n".join(lines) + "\n"
            lines = []
    if lines:
        yield "\n".join(lines) + "\n"


async def _urls_export(url_id, ext, media_type, make, filters) -> StreamingResponse:
    head, inventory, missing = await _scan_inventory(url_id)
    if inventory is None:
        raise HTTPException(status_code=404, detail={"error": "no_inventory", "reason": missing})
    # Streamed from a thread, like the other exports.
    return StreamingResponse(
        make(inventory, filters), media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{_export_name(head, ext)}"'},
    )


@router.get("/s/{url_id}/urls.csv")
async def scan_urls_csv(
    url_id: str,
    state: str | None = None, kind: str | None = None, status: str | None = None,
    q: str | None = None,
    date_from: str | None = Query(None, alias="from"), date_to: str | None = Query(None, alias="to"),
    sensitive: bool | None = None, downloaded: bool | None = None, sort: str = "first_seen",
):
    """The inventory as CSV, every address the filters keep, with the same
    neutralisation of spreadsheet formulas as export.csv."""
    filters = _url_filters(state, kind, status, q, date_from, date_to, sensitive, downloaded, sort)
    return await _urls_export(url_id, "urls.csv", "text/csv; charset=utf-8", lambda i, f: itertools.chain((_BOM,), _urls_csv(i, f)), filters)


@router.get("/s/{url_id}/urls.txt")
async def scan_urls_txt(
    url_id: str,
    state: str | None = None, kind: str | None = None, status: str | None = None,
    q: str | None = None,
    date_from: str | None = Query(None, alias="from"), date_to: str | None = Query(None, alias="to"),
    sensitive: bool | None = None, downloaded: bool | None = None, sort: str = "first_seen",
):
    """One archived URL per line, for another tool: the address's latest form."""
    filters = _url_filters(state, kind, status, q, date_from, date_to, sensitive, downloaded, sort)
    return await _urls_export(url_id, "urls.txt", "text/plain; charset=utf-8", _urls_txt, filters)


# --- comparing two scans of a domain (services/scan_compare.py) --------------

async def _comparable_head(url_id: str, which: str) -> dict:
    head = await get_job_head(url_id)
    if head is None:
        raise HTTPException(status_code=404, detail="Scan not found" if which == "this"
                            else "The scan to compare with was not found")
    if _is_expired(head.get("expires_at")):
        raise HTTPException(status_code=410, detail="Scan expired" if which == "this"
                            else "The scan to compare with has expired")
    return head


async def _compared_side(head: dict) -> dict:
    """A completed scan as scan_compare.compare reads it."""
    raw = await get_job_raw(head["url_id"])
    blob = await get_scan_urls(head["url_id"])
    asked = None
    if "categories_searched" not in (head.get("meta") or {}):
        asked = await get_scan_categories(head["url_id"])

    def _read() -> dict:
        inventory = None
        if blob is not None:
            try:
                inventory = url_inventory.unpack(blob)
            except Exception:
                inventory = None
        return {"url_id": head["url_id"], "created_at": head.get("created_at"),
                "completed_at": head.get("completed_at"), "meta": head.get("meta") or {},
                "results": _parsed(raw or {}) or {}, "pages": _capture_table(raw or {}),
                "inventory": inventory, "categories_asked": asked}
    return await asyncio.to_thread(_read)


@router.get("/s/{url_id}/compare")
async def compare_scans(url_id: str, other: str = Query(..., alias="with"),
                        category: str | None = None, limit: int = 50):
    """What appeared, disappeared and changed between two completed scans of
    one domain, by category of findings and in the URL inventory, the older
    scan being `before`. Holding both url_ids is what it takes: each one is
    the capability to read its own scan, and the comparison shows nothing
    that reading both would not, save the categories a scan was launched with
    when it recorded nowhere else which ones it searched. See
    services/scan_compare.py for what the `absence` of each value says, and
    does not say."""
    if other == url_id:
        raise HTTPException(status_code=422, detail={
            "error": "same_scan", "message": "A scan compared with itself shows no change."})
    if category is not None and category != "urls" and category not in ALL_CATEGORIES:
        raise HTTPException(status_code=422, detail={
            "error": "invalid_filter", "field": "category",
            "message": "category is a category of findings, or urls"})
    first = await _comparable_head(url_id, "this")
    second = await _comparable_head(other, "with")
    for head in (first, second):
        if head.get("status") != "completed":
            raise HTTPException(status_code=409, detail={
                "error": "not_completed", "url_id": head["url_id"],
                "message": "Only completed scans can be compared."})
    if (first.get("domain") or "").lower() != (second.get("domain") or "").lower():
        raise HTTPException(status_code=422, detail={
            "error": "different_domains",
            "message": "Only two scans of the same domain can be compared."})
    before, after = sorted((first, second), key=lambda h: (h.get("created_at") or "", h["url_id"]))
    limit = max(1, min(int(limit), 1000))
    side_b, side_a = await _compared_side(before), await _compared_side(after)
    out = await asyncio.to_thread(scan_compare.compare, side_b, side_a, limit=limit, only=category)
    out["domain"] = first.get("domain")
    return out


@router.get("/s/{url_id}/comparable")
async def comparable_scans(url_id: str, request: Request, limit: int = 20):
    """The other completed scans of this scan's domain that whoever asks may
    compare it with, newest first.

    The same scans the "already scanned" guardrail would hand them, never
    more: scoped to the asker's own scans (find_recent_scan_for_domain's
    rule), the anonymous owner on this build, which has no accounts. A scan
    that is not the asker's lists nothing, rather than telling them which
    other scans of that domain exist."""
    head = await get_job_head(url_id)
    if head is None:
        raise HTTPException(status_code=404, detail="Scan not found")
    if _is_expired(head.get("expires_at")):
        raise HTTPException(status_code=410, detail="Scan expired")
    owner_id = None
    if head.get("user_id") != owner_id and not demo.is_demo(url_id):
        return {"url_id": url_id, "domain": head.get("domain"), "scans": []}
    limit = max(1, min(int(limit), 50))
    if demo.is_demo(url_id):
        rows = await demo.scans()
    else:
        rows = await list_domain_scans(head.get("domain"), owner_id, limit=limit + 1)
    scans = []
    for row in rows:
        if row["url_id"] == url_id:
            continue
        meta = row.get("meta") or {}
        urls = meta.get("urls") or {}
        scans.append({
            "url_id": row["url_id"], "created_at": row["created_at"], "completed_at": row["completed_at"],
            "pages_scraped": meta.get("pages_scraped"), "snapshots_analyzed": meta.get("snapshots_analyzed"),
            "date_first_seen": meta.get("date_first_seen"), "date_last_seen": meta.get("date_last_seen"),
            "total_findings": meta.get("total_findings"),
            "has_urls": row["has_urls"], "addresses": urls.get("addresses"),
            "imported": bool(meta.get("imported")),
        })
    return {"url_id": url_id, "domain": head.get("domain"), "scans": scans[:limit]}
