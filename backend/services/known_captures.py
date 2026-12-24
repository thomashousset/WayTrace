"""The index a scan already holds, as evidence for its findings.

A scan picks some captures out of an index that lists many more, and used to
forget the rest once its pages were chosen. What the rest says is what tells
"removed" from "not looked at": more recent captures nobody read, captures
with the very content of one that was read, addresses that answer 404 since
(extractor/presence.py). It is read here from what is in memory, or in this
server's cache for a scan handed its captures. Nothing is ever asked of an
archive.
"""
from __future__ import annotations

from services import url_inventory
from services.extractor.finalize import _page_address
from services.extractor.presence import Known
from services.filters import in_scope, is_usable_capture


def of_scan(index: dict | None, packed: bytes | None, config, *, selected: list[dict] | None = None,
            cc_index: dict | None = None, cc_address=None, read=()) -> Known | None:
    """What is known of the captures of the domain, or None without an index.

    ``index`` is the answer of the capture index and ``packed`` the URL
    inventory built from it. ``selected`` is the list of captures a scan was
    handed: only their addresses, over the months they span, count as asked
    for. ``cc_index`` is Common Crawl's, ``cc_address(row)`` the link of one of
    its captures. ``read`` are the addresses of the pages read: nothing is
    kept of the others."""
    if index is None and cc_index is None:
        return None
    rows = []
    if index is not None:
        rows = [s for s in index.get("snapshots") or [] if is_usable_capture(s)]
        # Captures that repeat an earlier one: no status and no type of their
        # own, but its digest (services/cdx.py keeps them apart).
        rows += index.get("revisits") or []
    asked = in_scope(rows, config)
    if selected is not None and selected:
        addresses = {_page_address(s["url"]) for s in selected}
        months = [s["timestamp"][:6] for s in selected]
        first, last = min(months), max(months)
        asked = [r for r in asked if first <= r["timestamp"][:6] <= last and _page_address(r["url"]) in addresses]
    counted = {(r["timestamp"], r["url"]) for r in asked}
    if cc_index is not None:
        from services.sources import COMMONCRAWL, drop_overlap
        theirs = in_scope([s for s in cc_index.get("snapshots") or [] if is_usable_capture(s)], config)
        # As for the pages: not one the Wayback Machine has for that month.
        theirs, _ = drop_overlap(theirs, asked)
        rows += [{**s, "archive": COMMONCRAWL, "address": cc_address(s)} for s in theirs]
        counted |= {(s["timestamp"], s["url"]) for s in theirs}
    inventory = None
    if packed is not None and index is not None:
        inventory = url_inventory.unpack(packed)
        near = set()
        for url in read:
            address = url_inventory.address_of(url) or ""
            near |= {address, address.rstrip("/"), address + "/"}
        inventory["entries"] = [e for e in inventory["entries"] if e[0] in near]
    known = Known(rows, inventory, lambda row: (row["timestamp"], row["url"]) in counted)
    if index is None or index.get("collapse") == "urlkey":
        known.dated = False
    return known
