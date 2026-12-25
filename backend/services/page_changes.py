"""The changes of the pages of a stored scan, read from the database.

services/page_history.py compares; this brings it what the scan kept, a few
addresses at a time, and runs it in threads. Used by the API
(routers/changes.py), which first checks that the scan may be read, and by the
command line (`python -m waytrace changes`). Nothing is asked of an archive.
"""
from __future__ import annotations

import asyncio
import json

from loguru import logger

from db import get_job_raw, get_scan_urls, list_scan_pages, read_scan_pages
from services import page_history, url_inventory
from services.extractor.captures import table_json

# Comparisons under way at once, whoever asks: each is a few megabytes of text
# and up to a few seconds of one processor. The others wait.
_turns = asyncio.Semaphore(2)

# Addresses compared between two looks at the database: the texts of the scan
# are never all in memory.
_ADDRESSES_AT_ONCE = 40

# A change is between two captures that follow one another, or have a few
# others in between that could not be compared: how many of these the count of
# the findings that came and went looks past.
_PASSED_OVER = 12


class NoSuchCapture(LookupError):
    """The scan read no such capture of this page."""


class _Scan:
    """What a comparison reads of a stored scan."""

    def __init__(self, head: dict) -> None:
        self.url_id = head["url_id"]
        self.domain = head.get("domain")
        meta = head.get("meta") or {}
        self.by_line = bool(meta.get("text_lines"))
        self.partial = bool(meta.get("search_partial"))
        self.inventory: dict | None = None
        self.table: list | None = None
        self.results: dict = {}
        self.stored: list[tuple[int, str, str]] = []

    @classmethod
    async def read(cls, head: dict) -> "_Scan":
        scan = cls(head)
        scan.stored = await list_scan_pages(scan.url_id)
        raw, blob = await get_job_raw(scan.url_id), await get_scan_urls(scan.url_id)
        await asyncio.to_thread(scan._parse, raw or {}, blob)
        return scan

    def _parse(self, raw: dict, blob: bytes | None) -> None:
        table = table_json(raw.get("captures"))
        self.table = json.loads(table) if table is not None else None
        self.results = (json.loads(raw["results"]) if raw.get("results") else None) or {}
        if blob is not None:
            try:
                self.inventory = url_inventory.unpack(blob)
            except Exception as exc:
                logger.warning("stored URL inventory unreadable: {!r}", exc)

    def captures(self, address: str | None = None) -> dict[str, list[page_history.Capture]]:
        notes = (self.inventory or {}).get("texts")
        return page_history.captures_by_address(self.table, self.stored, notes, partial=self.partial, only=address)

    async def texts(self, captures: list[page_history.Capture]) -> dict[int, str]:
        return await read_scan_pages(self.url_id, sorted({c.page for c in captures if c.page is not None}))

    def archive(self, address: str) -> dict | None:
        """What the capture index says of the address, None when it says
        nothing: how many captures there are besides those the scan read, and
        whether the address answered 404 since."""
        for entry in (self.inventory or {}).get("entries") or ():
            if entry[0] == address:
                view = url_inventory.entry_view(entry)
                return {k: view[k] for k in ("state", "removed_by", "captures", "first_seen", "last_seen", "last_ok", "gone")}
        return None


async def changed_pages(head: dict) -> dict:
    """The pages whose text changed between two captures the scan read
    (page_history.Overview)."""
    async with _turns:
        scan = await _Scan.read(head)
        groups = list((await asyncio.to_thread(scan.captures)).items())
        overview = page_history.Overview(scan.by_line)
        for i in range(0, len(groups), _ADDRESSES_AT_ONCE):
            some = groups[i:i + _ADDRESSES_AT_ONCE]
            texts = await scan.texts([c for _, captures in some for c in captures])

            def _compare(some=some, texts=texts) -> None:
                for address, captures in some:
                    overview.add(address, captures, texts)
            await asyncio.to_thread(_compare)
        out = await asyncio.to_thread(overview.result, scan.results)
    return {"url_id": scan.url_id, "domain": scan.domain, "available": bool(scan.stored),
            "reason": None if scan.stored else "no_text", "lines": scan.by_line, **out}


async def page(head: dict, address: str) -> dict:
    """Every capture of one address the scan read (page_history.history).
    ``address`` as page_history.address_asked gives it."""
    async with _turns:
        scan = await _Scan.read(head)
        captures = (await asyncio.to_thread(scan.captures, address)).get(address, [])
        texts = await scan.texts(captures)

        def _read() -> dict:
            numbers = [c.number for c in captures if c.number]
            pairs = [(a, b) for i, a in enumerate(numbers) for b in numbers[i + 1:i + 2 + _PASSED_OVER]]
            counts = page_history.values_between(scan.results, pairs)
            out = page_history.history(captures, texts, by_line=scan.by_line,
                                       values=lambda a, b: counts.get((a.number, b.number)))
            return {**out, "archive": scan.archive(address)}
        out = await asyncio.to_thread(_read)
    return {"url_id": scan.url_id, "domain": scan.domain, "address": address, "available": True,
            "lines": scan.by_line, **out}


async def difference(head: dict, address: str, first: str, second: str) -> dict:
    """Two captures of the address side by side (page_history.difference), in
    the order of their dates whichever was named first, and the findings one
    shows and the other does not. NoSuchCapture when the scan read neither or
    only one of them."""
    async with _turns:
        scan = await _Scan.read(head)
        captures = (await asyncio.to_thread(scan.captures, address)).get(address, [])
        place = {c.id: i for i, c in enumerate(captures)}
        if first not in place or second not in place:
            raise NoSuchCapture(address)
        a, b = (captures[i] for i in sorted((place[first], place[second])))
        texts = await scan.texts(captures)

        def _compare() -> dict:
            out = page_history.difference(captures, texts, a, b, by_line=scan.by_line)
            known = a.number and b.number and a is not b
            return {**out, "values": page_history.values_across(scan.results, a.number, b.number) if known else None}
        out = await asyncio.to_thread(_compare)
    return {"url_id": scan.url_id, "domain": scan.domain, "address": address, "lines": scan.by_line, **out}
