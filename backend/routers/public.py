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
import json
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response, StreamingResponse
from loguru import logger
from config import settings
from db import (
    FTS_MAX_PAGES,
    delete_job,
    domain_has_jobs,
    find_public_demo_scan,
    get_job_by_url_id,   # no longer used below: kept for code grafted onto this module
    get_job_head,
    get_job_raw,
    search_scan_pages,
    list_recent_scans,
)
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


def _live_to_payload(live: dict) -> dict:
    """Serialize an in-memory live job to the same shape as a persisted one."""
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
        "position": store.get_position(live["id"]),
        "eta_seconds": store.get_eta_seconds(live["id"]),
        "total_in_queue": len(store.waiting),
        # Live per-category counts pushed during the extraction phase so findings
        # appear on the loading page as they're extracted (no refresh).
        "live_counts": live.get("live_counts"),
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
    if live is not None:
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
    untouched. Runs in a thread."""
    head = {k: job.get(k) for k in _PUBLIC_FIELDS if k != "results" and k in job}
    head["meta"] = _public_meta(head.get("meta"))
    opening = json.dumps(head, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    closing = json.dumps(extra, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    parts = [opening[:-1], b',"results":', job.get("results") or b"null"]
    parts.append(b"," + closing[1:] if extra else b"}")
    body = b"".join(parts)
    if use_gzip and len(body) >= _GZIP_MIN_BYTES:
        return gzip.compress(body, 6, mtime=0), True
    return body, False


def _owner_ok(job: dict | None, user: dict | None) -> bool:
    """Anonymous scans (user_id NULL) keep the url_id-capability model; scans
    owned by an account can only be changed by that account."""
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
        # it, so a running scan cannot resurrect itself after deletion.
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
async def search_scan(url_id: str, q: str = "", limit: int = 50):
    """Full-text search within a scan's archived page content.

    Returns matching snapshots (url + timestamp) with a highlighted excerpt,
    ranked by relevance. The url_id is the capability token, same as viewing.
    """
    # Only the head of the scan: this runs on every keystroke.
    persisted = await get_job_head(url_id)
    if persisted is None:
        raise HTTPException(status_code=404, detail="Scan not found")
    if _is_expired(persisted.get("expires_at")):
        raise HTTPException(status_code=410, detail="Scan expired")
    results = await search_scan_pages(url_id, q, limit=limit)
    return {"query": q, "count": len(results), "results": results,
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
    """url_id of the permanently-kept demo scan (settings.example_scan_domain),
    so the homepage can open a real report before the visitor runs anything."""
    domain = settings.example_scan_domain
    if not domain:
        raise HTTPException(status_code=404, detail="No example scan configured")
    # The one lookup that deliberately ignores ownership: the operator named
    # this domain in EXAMPLE_SCAN_DOMAIN precisely so its report is public.
    row = await find_public_demo_scan(domain)
    if row is None:
        raise HTTPException(status_code=404, detail="Example scan not ready yet")
    return {"url_id": row["url_id"], "domain": row["domain"]}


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

    def _build() -> str:
        # The export is a file people hand over, so it gets the same view as
        # the share link and not the whole row.
        return build_standalone_html(_public_view({**persisted, "results": _parsed(persisted)}))
    # In a thread: reading the results and laying the page out took the event
    # loop a few hundred milliseconds on a large report.
    html = await asyncio.to_thread(_build)
    safe_domain = "".join(
        c if c.isalnum() or c in "-_." else "_"
        for c in (persisted.get("domain") or "scan")
    )
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    filename = f"waytrace-{safe_domain}-{today}.html"
    return Response(
        content=html,
        media_type="text/html; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


# Excel, LibreOffice and Sheets all treat a cell opening with one of these as
# a formula. Everything WayTrace exports was written by someone else and
# archived years ago, so a page crafted with =HYPERLINK("…"&A1) in it would
# exfiltrate the rest of the sheet the moment an analyst opened the download.
# Prefixing with an apostrophe is what spreadsheets read as "this is text":
# the value stays legible and strips back to the original in one character.
# The four full-width forms are there because some East Asian spreadsheet
# setups fold them to their ASCII twin before deciding what a cell is.
_FORMULA_LEAD = ("=", "+", "-", "@", "\t", "\r", "\uff1d", "\uff0b", "\uff0d", "\uff20")


def _csv_safe(value) -> str:
    text = "" if value is None else str(value)
    return "'" + text if text[:1] in _FORMULA_LEAD else text


def _parsed(raw_job: dict):
    """The results of a scan read with db.get_job_raw, as Python objects."""
    return json.loads(raw_job["results"]) if raw_job.get("results") else None


def _export_name(persisted: dict, ext: str) -> str:
    safe = "".join(c if c.isalnum() or c in "-_." else "_"
                   for c in (persisted.get("domain") or "scan"))
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    return f"waytrace-{safe}-{today}.{ext}"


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
        _json_export(head, persisted.get("results")),
        media_type="application/json; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{_export_name(persisted, "json")}"'},
    )


def _json_export(head: dict, results_raw: bytes | None):
    """The JSON export, piece by piece: exactly the text
    json.dumps({**head, "results": results}, ensure_ascii=False, indent=2)
    gives, without ever holding all of it."""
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
    """Flat CSV of every finding: category, value, dates, occurrences, source.

    Provenance-first (matches the neutral report): each row carries the archived
    source page rather than a severity verdict."""
    persisted = await get_job_raw(url_id)
    if persisted is None:
        raise HTTPException(status_code=404, detail="Scan not found")
    if _is_expired(persisted.get("expires_at")):
        raise HTTPException(status_code=410, detail="Scan expired")
    # Streamed from a thread, like the JSON export.
    return StreamingResponse(
        _csv_export(persisted.get("results")), media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{_export_name(persisted, "csv")}"'},
    )


def _csv_export(results_raw: bytes | None):
    # Imported here to avoid a circular import at module load.
    from services.extractor.item_values import item_value as _item_value
    results = (json.loads(results_raw) if results_raw else None) or {}
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["category", "value", "first_seen", "last_seen", "occurrences", "source"])
    written = 0
    for cat in sorted(results):
        items = results[cat]
        if not isinstance(items, list):
            continue
        for item in items:
            if not isinstance(item, dict):
                continue
            value = _item_value(cat, item)
            if value is None:
                continue
            writer.writerow([_csv_safe(c) for c in (
                cat, value,
                item.get("first_seen", ""), item.get("last_seen", ""),
                item.get("occurrences", 1),
                item.get("source_url", ""),
            )])
            written += 1
            if written % _CSV_ROWS_PER_PIECE == 0:
                yield output.getvalue()
                output.seek(0)
                output.truncate(0)
    yield output.getvalue()
