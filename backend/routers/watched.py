"""What the page needs to compare a report with the terms its reader watches,
under /api/s/{url_id}/.

    GET  /keys     the normal form of each finding that names somebody or
                   something (services/value_keys.py)
    GET  /texts    the text kept of the pages of the scan, a few at a time

The terms say what somebody is investigating, so neither route takes any: the
page brings here what they are compared with, and compares in the browser
(frontend/terms.js). Same access as the report, the url_id; both give what the
report, its search and its page changes already give, in one piece. Where
accounts restrict who opens a report, `routers.changes._completed`, which both
routes start with, is the one place to say so.
"""
from __future__ import annotations

import asyncio
import json

from fastapi import APIRouter, Query

from db import get_job_raw, list_scan_pages, read_scan_pages
from routers.changes import _completed, _none
from routers.public import _search_coverage
from services import value_keys

router = APIRouter(prefix="/api", tags=["public"])

# A text is 40 000 characters at most: an answer is under two million.
TEXTS_AT_ONCE = 40

# Reports read at once for their keys: each is parsed whole, in a thread.
_turns = asyncio.Semaphore(2)


def _keys(raw: dict | None) -> list[list]:
    results = json.loads(raw["results"]) if raw and raw.get("results") else {}
    # Nobody watches a hash, and a secret stays out of what is compared.
    return [[e.category, e.at, e.kind, e.norm] for e in value_keys.entries(results)
            if e.kind not in value_keys.HASHES]


@router.get("/s/{url_id}/keys")
async def finding_keys(url_id: str):
    """[category, place in results[category], kind, normal form] of the
    findings that have one."""
    if await _completed(url_id) is None:
        return _none(url_id, keys=[])
    async with _turns:
        raw = await get_job_raw(url_id)
        keys = await asyncio.to_thread(_keys, raw)
    return {"url_id": url_id, "available": True, "keys": keys}


@router.get("/s/{url_id}/texts")
async def page_texts(url_id: str, after: int = Query(0, ge=0, le=1_000_000)):
    """The text kept of the pages, in the order they were kept: `after` is the
    number of pages already read, `next` the one to ask for, null at the end."""
    head = await _completed(url_id)
    if head is None:
        return _none(url_id, pages=[], total=0, next=None)
    stored = await list_scan_pages(url_id)
    some = stored[after:after + TEXTS_AT_ONCE]
    texts = await read_scan_pages(url_id, [where for where, _, _ in some])
    end = after + len(some)
    return {"url_id": url_id, "available": bool(stored), "reason": None if stored else "no_text",
            "total": len(stored), "next": end if some and end < len(stored) else None,
            "pages": [{"timestamp": ts, "url": url, "text": texts.get(where, "")} for where, ts, url in some],
            **_search_coverage(head.get("meta") or {})}
