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
from services.extractor.index_files import IndexFiles
from services.extractor.presence import Known
from services.filters import in_scope, is_usable_capture


def _wanted(config, selected: list[dict] | None):
    """Whether a capture of a file is part of what the scan was asked about:
    its keywords and its dates and, for a scan handed its captures, a host
    that has one of them."""
    hosts = {_page_address(s["url"]).split("/", 1)[0] for s in selected} if selected else None

    def wanted(capture: dict) -> bool:
        return (hosts is None or _page_address(capture["url"]).split("/", 1)[0] in hosts) \
            and bool(in_scope([capture], config))
    return wanted


def _same_bytes(rows: list[dict], files) -> list[dict]:
    """The captures of the index of a file read at another query of its
    address: app.js?ver=13 read, ?ver=14 to ?ver=24 with the same bytes. On
    the same host and path only."""
    read = {(f["timestamp"], f["url"]) for f in files}

    def place(row: dict) -> tuple:
        return _page_address(row["url"]).split("?", 1)[0], row.get("digest")
    theirs = {place(r) for r in rows if (r["timestamp"], r["url"]) in read and r.get("digest") not in (None, "", "-")}
    return [r for r in rows if place(r) in theirs and (r["timestamp"], r["url"]) not in read]


def of_scan(index: dict | None, packed: bytes | None, config, *, selected: list[dict] | None = None,
            cc_index: dict | None = None, cc_address=None, read=(), files=()) -> Known | None:
    """What is known of the captures of the domain, or None without an index.

    ``index`` is the answer of the capture index and ``packed`` the URL
    inventory built from it. ``selected`` is the list of captures a scan was
    handed: only their addresses, over the months they span, count as asked
    for. ``files`` are the scripts, robots.txt and sitemaps the scan asked for
    in place of pages (site_files.py): the other captures of each are known
    too, or the last one read would pass for the last there is. ``cc_index`` is Common Crawl's, ``cc_address(row)`` the link of one of
    its captures. ``read`` are the addresses of the pages read: nothing is
    kept of the others."""
    if index is None and cc_index is None:
        return None
    rows, kin = [], []
    if index is not None:
        rows = [s for s in index.get("snapshots") or [] if is_usable_capture(s)]
        # Captures that repeat an earlier one: no status and no type of their
        # own, but its digest (services/cdx.py keeps them apart).
        rows += index.get("revisits") or []
        if files:
            theirs = {_page_address(f["url"]) for f in files}
            kin = _same_bytes(index.get("files") or [], files)
            rows += [r for r in index.get("files") or [] if _page_address(r["url"]) in theirs]
            rows += [r for r in kin if _page_address(r["url"]) not in theirs]
    asked = in_scope(rows, config)
    if selected is not None and selected:
        addresses = {_page_address(s["url"]) for s in (*selected, *files, *kin)}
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
    inventory = files = None
    if packed is not None and index is not None:
        inventory = url_inventory.unpack(packed)
        files = IndexFiles(inventory, _wanted(config, selected), lambda capture: bool(in_scope([capture], config)),
                           in_scope([*(index.get("snapshots") or []), *(index.get("revisits") or []),
                                     *(index.get("files") or [])], config))
        near = set()
        for url in (*read, *(r["url"] for r in kin)):
            address = url_inventory.address_of(url) or ""
            near |= {address, address.rstrip("/"), address + "/"}
        inventory["entries"] = [e for e in inventory["entries"] if e[0] in near]
    known = Known(rows, inventory, lambda row: (row["timestamp"], row["url"]) in counted)
    known.files = files
    if index is None or index.get("collapse") == "urlkey":
        known.dated = False
    return known
