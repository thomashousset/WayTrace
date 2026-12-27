"""What the scans have in common (services/value_index.py).

    GET  /api/s/{url_id}/elsewhere   the findings of a report that the scans of
                                     other domains have too
    POST /api/search                 the scans that have a value
    GET  /api/my/keys                the keys of the latest scans, for the page
                                     of the watched terms to compare its list
                                     with, in the browser

All read the scans of whoever asks and no others: `_asker` says whose, in one
place, and value_index holds every query to it.
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from db import get_job_head
from routers.public import _is_expired
from services import value_index, value_keys

router = APIRouter(prefix="/api", tags=["crossscan"])


async def _asker(request: Request) -> int | None:
    """Whose scans may be read: the anonymous owner on this build, which has
    no accounts. The one place to say otherwise: an account's id for its own
    scans, value_index.NO_ONE for somebody who may read none."""
    owner_id = None
    return owner_id


@router.get("/s/{url_id}/elsewhere")
async def scan_elsewhere(url_id: str, request: Request):
    """The findings of this scan that the asker's scans of other domains have
    too, each with the latest scan of each domain that has it: over which
    period, and in what state.

    The link of a report opens that report and nothing more: a scan that is
    not the asker's answers as one that is not indexed, so that a reader it
    was sent to learns neither the other domains nor that there are any."""
    head = await get_job_head(url_id)
    if head is None:
        raise HTTPException(status_code=404, detail="Scan not found")
    if _is_expired(head.get("expires_at")):
        raise HTTPException(status_code=410, detail="Scan expired")
    found = await value_index.elsewhere(url_id, head.get("domain") or "", await _asker(request))
    return {"url_id": url_id, "domain": head.get("domain"), "available": found is not None,
            **(found or {"values": [], "domains": []})}


class SearchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    q: str = Field(max_length=500)
    limit: int = Field(default=value_index.SEARCH_ROWS, ge=1, le=value_index.SEARCH_ROWS_MAX)


@router.post("/search")
async def search_scans(body: SearchRequest, request: Request):
    """The asker's scans that have a value, or a value that holds a text.

    A POST although it changes nothing: what is looked for is often a person's
    address or a secret, and an address with it in would stay in the history
    of a browser and in the log of a proxy."""
    if len(body.q.strip()) < value_keys.QUERY_MIN:
        raise HTTPException(status_code=422, detail={
            "error": "too_short", "field": "q",
            "message": f"Type at least {value_keys.QUERY_MIN} characters."})
    return {"query": body.q, **await value_index.search(body.q, await _asker(request), body.limit)}


@router.get("/my/keys")
async def my_keys(request: Request):
    """The keys of the asker's latest scans. It takes nothing: the page of the
    watched terms compares its list with them, and no term leaves it."""
    return await value_index.mine_keys(await _asker(request))
