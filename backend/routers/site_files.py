"""Which scripts, robots.txt, sitemaps, security.txt and ads.txt a scan would
read, and how many pages it would give up for them: what the scope page shows
before the launch (services/site_files.py).

Read from the capture index this server already holds for the domain. Nothing
is asked of an archive, here or because of this answer.
"""
from __future__ import annotations

import asyncio

from fastapi import APIRouter, HTTPException

from models import JobCreate
from routers.scan import _apply_hosted_ceiling, _get_assembly_sem
from services import same_content, site_files
from services import sources as scan_sources
from services.cdx import cached_index
from services.filters import filter_snapshots

router = APIRouter(prefix="/api", tags=["scan"])


def _pages(index: dict | None, config, handed: list[dict] | None) -> list[dict]:
    """The captures the scan would ask for without the option, by the same
    functions (routers/scan.py)."""
    if handed:
        if config.depth == "max" or not config.smart_dedup:
            return handed
        return same_content.one_of_each(handed, index)[0]
    return filter_snapshots((index or {}).get("snapshots") or [], config)["selected"]


@router.post("/scan/files")
async def files_of_scan(body: JobCreate):
    """The body is the one of POST /api/scan, which this neither queues nor
    launches. ``requests`` is what the scan asks of the archive for its pages
    and files together: the same number with the option as without."""
    if body.config is None or not body.config.site_files:
        raise HTTPException(status_code=422, detail={
            "error": "invalid_filter", "field": "site_files", "message": "config.site_files is not set"})
    if not scan_sources.reads_wayback(scan_sources.scan_source(body.config)):
        return {"domain": body.domain, "requests": 0, "pages": 0, "chosen": [], "listed": 0,
                **site_files.Choice([], reason="commoncrawl").summary()}
    handed = [{"timestamp": s.timestamp, "url": s.url} for s in body.selected_snapshots or ()]
    config, handed = _apply_hosted_ceiling(body.config, handed or None)
    index = await cached_index(body.domain)
    async with _get_assembly_sem():
        pages = await asyncio.to_thread(_pages, index, config, handed)
        choice = await site_files.choose_for(pages, index, config, handed=bool(handed))
    pages = len(choice.pages)
    return {"domain": body.domain, "requests": pages + len(choice.files), "pages": pages, **choice.summary(),
            "chosen": [{k: f[k] for k in ("timestamp", "url", "kind")} for f in choice.files[:site_files.LISTED]],
            "listed": min(len(choice.files), site_files.LISTED)}
