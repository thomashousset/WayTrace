"""What changed on the pages of a scan, from one capture to the next, under
/api/s/{url_id}/changes (services/page_changes.py).

Same access as the report: the url_id. Nothing is asked of an archive: the
texts compared are those the page search already keeps.
"""
from __future__ import annotations

import re

from fastapi import APIRouter, HTTPException, Query

from db import get_job_head
from routers.public import _is_expired
from services import page_changes
from services.page_history import address_asked

router = APIRouter(prefix="/api", tags=["public"])

# As page_history.captures_by_address writes them.
_CAPTURE_ID = re.compile(r"[0-9]{4,14}(?:-[0-9]{1,3})?\Z")
# A URL of the inventory is 2048 characters at most.
_MAX_ADDRESS = 2100


async def _completed(url_id: str) -> dict | None:
    """The head of the scan, None when it has not completed. 404 and 410 as
    for every route under /api/s/."""
    head = await get_job_head(url_id)
    if head is None:
        raise HTTPException(status_code=404, detail="Scan not found")
    if _is_expired(head.get("expires_at")):
        raise HTTPException(status_code=410, detail="Scan expired")
    return head if head.get("status") == "completed" else None


def _refuse(field: str, message: str) -> HTTPException:
    return HTTPException(status_code=422, detail={"error": "invalid_filter", "field": field, "message": message})


def _asked(address: str) -> str:
    asked = address_asked(address)
    if asked is None:
        raise _refuse("address", "address is the address of a page, with or without its scheme")
    return asked


def _none(url_id: str, **more) -> dict:
    return {"url_id": url_id, "available": False, "reason": "not_completed", **more}


@router.get("/s/{url_id}/changes")
async def changed_pages(url_id: str):
    """The pages whose text changed between two captures the scan read, those
    that changed most first, each change with its two dates."""
    head = await _completed(url_id)
    return await page_changes.changed_pages(head) if head else _none(url_id, pages=[])


@router.get("/s/{url_id}/changes/page")
async def page_captures(url_id: str, address: str = Query(..., max_length=_MAX_ADDRESS)):
    """The history of one address: every capture of it the scan read, the
    oldest first, and what changed in its text since the one before."""
    asked, head = _asked(address), await _completed(url_id)
    return await page_changes.page(head, asked) if head else _none(url_id, address=asked, captures=[])


@router.get("/s/{url_id}/changes/diff")
async def page_difference(url_id: str, address: str = Query(..., max_length=_MAX_ADDRESS),
                          first: str = Query(..., alias="from"), second: str = Query(..., alias="to")):
    """Two captures of one address side by side: the lines that went, those
    that came, what is set aside and why, and the findings one shows and the
    other does not. `from` and `to` are ids given by /changes/page."""
    asked = _asked(address)
    for name, value in (("from", first), ("to", second)):
        if not _CAPTURE_ID.match(value):
            raise _refuse(name, f"{name} is the id of a capture of this page")
    head = await _completed(url_id)
    if head is None:
        return _none(url_id, address=asked)
    try:
        return await page_changes.difference(head, asked, first, second)
    except page_changes.NoSuchCapture:
        raise HTTPException(status_code=404, detail={"error": "no_capture",
                                                     "message": "This scan read no such capture of this page"}) from None
