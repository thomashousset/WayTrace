"""A scan in one file (services/scan_archive.py).

    GET  /api/s/{url_id}/export.waytrace   the file
    POST /api/import                       the scan of a file, under a new id

The first has the access of the other exports: the url_id. The second makes a
scan that belongs to whoever sends the file, which crossscan._asker says, in
one place, as it does for the values shared by the scans.
"""
from __future__ import annotations

import asyncio
import tempfile

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse
from loguru import logger

from db import get_job_head
from routers.crossscan import _asker
from routers.public import _export_name, _is_expired
from services import scan_archive, value_index

router = APIRouter(prefix="/api", tags=["archive"])

# What main's body limit lets through on these routes.
LARGER_BODIES = {"/api/import": scan_archive.MAX_FILE_BYTES}
# Held in memory up to this, in an unnamed temporary file past it.
_IN_MEMORY = 4 * 1024 * 1024
# A file that takes longer to arrive is not waited for: one is read at a time.
_UPLOAD_SECONDS = 300

# Each holds a whole scan in memory for a few seconds.
_writing = asyncio.Semaphore(2)
_importing = asyncio.Lock()


def _pieces(file):
    with file:
        while piece := file.read(256 * 1024):
            yield piece


@router.get("/s/{url_id}/export.waytrace")
async def export_scan_archive(url_id: str):
    """The scan as a WayTrace archive: its findings, the captures they come
    from, the addresses, the text of the pages and the icons, to be kept or
    imported elsewhere (docs/ARCHIVE_FORMAT.md). Nothing in it is masked that
    the report shows: secrets and personal data are in it as they were read."""
    head = await get_job_head(url_id)
    if head is None:
        raise HTTPException(status_code=404, detail="Scan not found")
    if _is_expired(head.get("expires_at")):
        raise HTTPException(status_code=410, detail="Scan expired")
    file = tempfile.SpooledTemporaryFile(max_size=_IN_MEMORY)
    try:
        async with _writing:
            made = await scan_archive.write(url_id, file)
        size = file.tell()
        file.seek(0)
    except scan_archive.NotArchivable as exc:
        file.close()
        raise HTTPException(status_code=409, detail={"error": "not_archivable", "message": f"No archive: {exc}."}) from None
    except BaseException:
        file.close()
        raise
    return StreamingResponse(_pieces(file), media_type=scan_archive.MEDIA_TYPE, headers={
        "Content-Disposition": f'attachment; filename="{_export_name(head, scan_archive.EXTENSION)}"',
        "Content-Length": str(size),
        "X-WayTrace-Checksum": made["sha256"],
    })


@router.post("/import")
async def import_scan_archive(request: Request):
    """Store the scan of a WayTrace archive, sent as the body of the request,
    under a new id. Nothing is asked of an archive, and nothing is stored of a
    file that is refused."""
    if not scan_archive.import_enabled():
        raise HTTPException(status_code=404)
    owner_id = await _asker(request)
    if owner_id == value_index.NO_ONE:
        raise HTTPException(status_code=403, detail={"error": "not_allowed", "message": "Sign in to import a scan."})
    if _importing.locked():
        raise HTTPException(status_code=409, detail={
            "error": "import_busy", "message": "Another file is being imported. Try again in a moment."})
    async with _importing:
        with tempfile.SpooledTemporaryFile(max_size=_IN_MEMORY) as file:
            try:
                async with asyncio.timeout(_UPLOAD_SECONDS):
                    async for piece in request.stream():
                        file.write(piece)
            except TimeoutError:
                raise HTTPException(status_code=408, detail={
                    "error": "upload_timeout", "message": "The file took too long to arrive."}) from None
            file.seek(0)
            try:
                found = await asyncio.to_thread(scan_archive.read, file)
                url_id = await scan_archive.store(found, owner_id)
            except scan_archive.Refused as exc:
                logger.info("[import] a file was refused: {} ({})", exc.code, exc.where)
                raise HTTPException(status_code=422, detail={
                    "error": exc.code, "where": exc.where, "message": str(exc)}) from None
    return {"url_id": url_id, "domain": found.domain, "case_ignored": found.has_case}
