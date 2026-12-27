"""The values the scans of this instance have in common.

At the end of a scan, the values that name somebody or something
(value_keys.py) are written in an index: which value, in which finding, over
which period, in what state. It answers two questions, and asks nothing of
anyone:

* ``elsewhere``: which findings of this report are also in the scan of another
  domain, and there, since when and until when. Two scans of one domain do not
  count, nor do a site and its own subdomain: they always have everything in
  common.
* ``search``: which scans have this value, or a value holding this text.

And it gives, with ``mine_keys``, the keys of an owner's latest scans to the
page of the watched terms, which compares its list with them in the browser.

**Whose scans.** All three take an ``owner_id``, required, as
db.list_domain_scans does: None is the anonymous owner of an instance without
accounts, never "any owner". ``_MINE`` is the only place where the scans
that may be read are chosen, and every query of this module goes through it:
a value, a domain or a count of somebody else's scan cannot come out of it.
The owner is read in ``jobs`` each time and not copied here, so there is no
second copy to go stale.

**Where it is stored** (migration 28). ``scan_index`` has one row per scan
indexed, ``scan_values`` one per key of a finding, at most MAX_VALUES a scan.
Rows are kept together by scan, so that a scan is written, read and deleted in
one place; an index on the value finds the same one in the others. No secret
is in it (value_keys.py). It goes with the scan: db.delete_job and
db.delete_expired_jobs delete both.

**Scans saved before it existed** are indexed by ``catch_up``, one at a time,
by the hourly housekeeping, which also runs when the server starts, after it
answers. A scan is indexed in one transaction and the row of ``scan_index``
is what says it is done: a server stopped half-way starts again where it was.
Raise VERSION when value_keys.py changes what a key is, and every scan is
indexed again the same way.
"""
from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone
from typing import Callable, Iterable

from loguru import logger

import db
from services import value_keys

VERSION = 3
# Keys kept of one scan. A forum has as many names as it has members: past
# this, those that say the most are kept first (_KIND_ORDER).
MAX_VALUES = 5000
# Other domains listed for one finding; the number of all of them is given.
MAX_DOMAINS = 50
# Rows a search answers, and the most it can be asked for.
SEARCH_ROWS = 200
SEARCH_ROWS_MAX = 1000
# What the page of the watched terms is given at once: the latest scans, and
# their keys.
MINE_SCANS = 200
MINE_ROWS = 50_000

# An owner no scan has: for a caller who may read none.
NO_ONE = -1

_KIND_ORDER = {kind: i for i, kind in enumerate((
    "secret", "account", "company", "bank", "wallet", "pgp", "database", "email", "phone", "icon", "domain", "host", "bucket",
    "cloud", "document", "darknet", "app", "counter", "login", "organization", "address", "avatar", "person"))}


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------------------------------------------------------------------------
# Writing
# ---------------------------------------------------------------------------

def rows_of(results: dict | None, meta: dict | None) -> tuple[list[tuple], int]:
    """The rows of a scan, and how many keys were left out past MAX_VALUES.

    (kind, norm, category, at, shown, first_seen, last_seen, presence, presence_at)"""
    # Imported here: export_formats reads the registry, and the CLI imports it
    # before this module.
    from services.export_formats import last_month_of, presence_of
    found = value_keys.entries(results)
    left_out = max(0, len(found) - MAX_VALUES)
    if left_out:
        found.sort(key=lambda e: (_KIND_ORDER.get(e.kind, 99), -int(e.item.get("occurrences") or 1), e.category, e.at))
        found = found[:MAX_VALUES]
    month = last_month_of({"meta": meta or {}, "results": results or {}})
    text = lambda v: v[:20] if isinstance(v, str) and v else None  # noqa: E731
    return [(e.kind, e.norm, e.category, e.at, e.shown, text(e.item.get("first_seen")), text(e.item.get("last_seen")),
             presence_of(e.item, month), text(e.item.get("presence_at"))) for e in found], left_out


async def write(url_id: str, rows: Iterable[tuple], left_out: int = 0) -> bool:
    """Write the index of a scan, in place of the one it had. False when the
    scan is not stored any more: deleted while its values were being read, it
    must not leave them behind."""
    conn = await db.get_db()
    try:
        await conn.execute("BEGIN IMMEDIATE")
        cur = await conn.execute("SELECT 1 FROM jobs WHERE url_id = ? AND status = 'completed'", (url_id,))
        if await cur.fetchone() is None:
            await conn.rollback()
            return False
        await db.delete_scan_values(conn, url_id)
        rows = list(rows)
        cur = await conn.execute(
            "INSERT INTO scan_index (url_id, version, kept, left_out) VALUES (?, ?, ?, ?)",
            (url_id, VERSION, len(rows), left_out))
        scan = cur.lastrowid
        await conn.executemany(
            "INSERT INTO scan_values (scan, n, kind, norm, category, at, shown, first_seen, last_seen, presence, presence_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", ((scan, n, *row) for n, row in enumerate(rows)))
        await conn.commit()
        return True
    finally:
        await conn.close()


async def index_scan(url_id: str, results: dict | None, meta: dict | None) -> None:
    """Index a scan that has just been saved. Best effort: the scan is saved
    whatever happens here, and catch_up takes the ones this left behind."""
    try:
        rows, left_out = await asyncio.to_thread(rows_of, results, meta)
        await write(url_id, rows, left_out)
    except Exception as exc:
        logger.warning("the values of a scan were not indexed, they will be later: {!r}", exc)


# A scan that has no index, or one of an earlier version.
_UNREAD = "(x.id IS NULL OR x.version <> :version)"


async def _next_waiting() -> str | None:
    """The newest scan to index: the newest are the ones being read."""
    conn = await db.get_db()
    try:
        cur = await conn.execute(
            "SELECT j.url_id FROM jobs j LEFT JOIN scan_index x ON x.url_id = j.url_id"
            f" WHERE +j.status = 'completed' AND +j.expires_at > :now AND {_UNREAD}"
            " ORDER BY j.created_at DESC LIMIT 1", {"now": _now(), "version": VERSION})
        row = await cur.fetchone()
        return row[0] if row else None
    finally:
        await conn.close()


async def catch_up(pause: float = 0.05, on_scan: Callable[[int], None] | None = None) -> int:
    """Index the scans that are not, one after the other, and return how many
    were. Between two of them the server is left ``pause`` seconds to
    itself. on_scan(n) is told after each one."""
    done, last = 0, None
    while (url_id := await _next_waiting()) is not None:
        if url_id == last:                       # written, and still waiting: do not turn in circles
            break
        last = url_id
        raw = await db.get_job_raw(url_id)
        if raw is None:
            continue

        def _read(raw=raw) -> tuple[list[tuple], int]:
            try:
                return rows_of(json.loads(raw["results"]) if raw.get("results") else None, raw.get("meta"))
            except (ValueError, TypeError, AttributeError) as exc:
                # Results nothing can read hold nothing to index. Written as
                # an empty index, or they would be tried again every hour.
                logger.warning("a stored scan could not be read to be indexed: {!r}", exc)
                return [], 0
        rows, left_out = await asyncio.to_thread(_read)
        if await write(url_id, rows, left_out):
            done += 1
            if on_scan is not None:
                on_scan(done)
        await asyncio.sleep(pause)
    if done:
        logger.info("Indexed the values of {} scan(s) saved earlier", done)
    return done


# ---------------------------------------------------------------------------
# Reading
# ---------------------------------------------------------------------------

# The scans an owner may read: theirs, finished, not past their date. Every
# query below starts from it. By the index of user_id: that column is stored
# after the results, and reading it in the row goes through several MB for
# each scan.
_THEIRS = "FROM jobs j INDEXED BY idx_jobs_user"
_READABLE = "j.user_id IS :owner AND j.status = 'completed' AND j.expires_at > :now"
_MINE = ("WITH mine AS MATERIALIZED (SELECT x.id AS scan, j.url_id, j.domain, j.created_at, j.completed_at, x.left_out"
         f" {_THEIRS} CROSS JOIN scan_index x ON x.url_id = j.url_id WHERE {_READABLE})")

async def _from_files(conn, args: dict) -> set[int]:
    """Those of the owner's scans that were read from a file, for the answers
    to say it: what such a file says is not proved (services/scan_archive.py).
    Asked once, and not of each value that matches: it is written in meta."""
    cur = await conn.execute(f"SELECT x.id {_THEIRS} CROSS JOIN scan_index x ON x.url_id = j.url_id"
                             f" WHERE {_READABLE} AND {db.IMPORTED.replace('meta', 'j.meta')}", args)
    return {row[0] for row in await cur.fetchall()}


# A domain and its subdomain are one site.
_OTHER_SITE = ("m.domain <> :domain AND substr(m.domain, -length(:domain) - 1) <> '.' || :domain"
               " AND substr(:domain, -length(m.domain) - 1) <> '.' || m.domain")


async def elsewhere(url_id: str, domain: str, owner_id: int | None) -> dict | None:
    """The findings of a scan that the owner's scans of other domains have
    too. None while the scan is not indexed, or is not the owner's.

    {"values": [{"category", "at", "domains", "scans": [...]}], "domains": [...]}
    One line per other domain: its latest scan that has the value, one made
    here before one imported from a file, which is marked ("imported")."""
    conn = await db.get_db()
    try:
        args = {"owner": owner_id, "now": _now(), "domain": (domain or "").lower()}
        cur = await conn.execute(f"{_MINE} SELECT scan FROM mine WHERE url_id = :url_id", {**args, "url_id": url_id})
        own = await cur.fetchone()
        if own is None:
            return None
        imported = await _from_files(conn, args)
        files = ",".join(map(str, sorted(imported)))
        # From the values of this scan to the same ones in the index, then to
        # their scan, each step by its key: the order the CROSS JOINs hold the
        # planner to. A column beside MAX() is that of the row it comes from.
        cur = await conn.execute(
            f"{_MINE} SELECT a.category, a.at, j.url_id, j.domain, j.completed_at, b.category, b.at, b.first_seen,"
            f" b.last_seen, b.presence, b.presence_at, b.scan, MAX((b.scan NOT IN ({files})) || j.created_at)"
            " FROM scan_values a CROSS JOIN scan_values b ON b.norm = a.norm AND b.kind = a.kind"
            " CROSS JOIN scan_index x ON x.id = b.scan CROSS JOIN jobs j ON j.url_id = x.url_id"
            f" WHERE a.scan = :scan AND b.scan IN (SELECT m.scan FROM mine m WHERE {_OTHER_SITE})"
            " GROUP BY a.category, a.at, j.domain", {**args, "scan": own[0]})
        values: dict[tuple[str, int], list[dict]] = {}
        domains: dict[str, int] = {}
        async for r in cur:
            values.setdefault((r[0], r[1]), []).append({
                "url_id": r[2], "domain": r[3], "completed_at": r[4], "category": r[5], "at": r[6],
                "first_seen": r[7], "last_seen": r[8], "presence": r[9], "presence_at": r[10],
                "imported": r[11] in imported})
            domains[r[3]] = domains.get(r[3], 0) + 1
        out = []
        for (category, at), scans in values.items():
            scans.sort(key=lambda s: (s["first_seen"] or "9999", s["domain"]))
            out.append({"category": category, "at": at, "domains": len(scans), "scans": scans[:MAX_DOMAINS]})
        return {"values": out,
                "domains": [{"domain": d, "values": n} for d, n in sorted(domains.items(), key=lambda x: (-x[1], x[0]))]}
    finally:
        await conn.close()


async def search(text: str, owner_id: int | None, limit: int = SEARCH_ROWS) -> dict:
    """The owner's scans that have a value, or one that holds a text. A value
    found whole comes before those that only hold what was typed.

    {"values": [{"value", "kind", "category", "scans": [...]}], "count", "truncated", "searched", "waiting", "cut"}"""
    limit = max(1, min(int(limit), SEARCH_ROWS_MAX))
    want = value_keys.wanted(text)
    conn = await db.get_db()
    try:
        args = {"owner": owner_id, "now": _now(), "version": VERSION}
        cur = await conn.execute(f"{_MINE} SELECT COUNT(*), COALESCE(SUM(left_out > 0), 0) FROM mine", args)
        searched, cut = await cur.fetchone()
        cur = await conn.execute(f"SELECT COUNT(*) {_THEIRS} LEFT JOIN scan_index x ON x.url_id = j.url_id"
                                 f" WHERE {_READABLE} AND {_UNREAD}", args)
        waiting = (await cur.fetchone())[0]
        imported = await _from_files(conn, args)
        rows: dict[tuple[int, int], tuple] = {}

        async def _take(where: str, more: dict) -> None:
            """The rows that fit, until one past the limit: it says that there are more."""
            if len(rows) > limit:
                return
            # The index of the values holds all that is compared: it alone is
            # read, and a row only once it fits. In its order, so that a
            # value cut short by the limit is the last one, and the others
            # have all their scans.
            cur = await conn.execute(
                f"{_MINE} SELECT v.scan, v.n, v.kind, v.norm, v.category, v.at, v.shown, v.first_seen, v.last_seen,"
                " v.presence, v.presence_at, m.url_id, m.domain, m.completed_at, m.created_at"
                " FROM (SELECT scan, n FROM scan_values INDEXED BY idx_scan_values_norm"
                f" WHERE {where} AND scan IN (SELECT scan FROM mine) ORDER BY norm, kind) h"
                " CROSS JOIN mine m ON m.scan = h.scan CROSS JOIN scan_values v ON v.scan = h.scan AND v.n = h.n"
                " LIMIT :room", {**args, **more, "room": limit + 1 + len(rows)})
            for r in await cur.fetchall():
                rows.setdefault((r[0], r[1]), tuple(r))

        for kind, norm in want.exact:
            await _take("norm = :norm AND kind = :kind", {"norm": norm, "kind": kind})
        whole = value_keys.fold(text)
        if len(whole) >= value_keys.QUERY_MIN:
            await _take("norm = :norm", {"norm": whole})
        exact = {(r[2], r[3]) for r in rows.values()}
        for piece in want.pieces:
            # A hash holds any three letters: only a good part of one finds it.
            hashes = "" if max(map(len, piece)) >= value_keys.HASH_PIECE_MIN else (
                " AND kind NOT IN (" + ", ".join(f"'{k}'" for k in sorted(value_keys.HASHES)) + ")")
            words = {f"w{i}": w for i, w in enumerate(piece[:8])}
            await _take(" AND ".join(f"instr(norm, :{w}) > 0" for w in words) + hashes, words)

        found: dict[tuple[str, str], list[tuple]] = {}
        for r in list(rows.values())[:limit]:
            found.setdefault((r[2], r[3]), []).append(r)
        values = []
        for (kind, norm), same in found.items():
            same.sort(key=lambda r: (r[14] or "", -r[5]), reverse=True)
            values.append(((kind, norm) not in exact, -len({r[12] for r in same}), norm, {
                "value": same[0][6] or norm, "kind": kind, "category": same[0][4], "scans": [{
                    "url_id": r[11], "domain": r[12], "completed_at": r[13], "category": r[4], "at": r[5],
                    "value": r[6] or norm, "first_seen": r[7], "last_seen": r[8], "presence": r[9],
                    "presence_at": r[10], "imported": r[0] in imported} for r in same]}))
        values.sort(key=lambda v: v[:3])
        return {"values": [v[3] for v in values], "count": min(len(rows), limit), "truncated": len(rows) > limit,
                "searched": searched, "waiting": waiting, "cut": cut}
    finally:
        await conn.close()


async def mine_keys(owner_id: int | None) -> dict:
    """The keys of the owner's latest scans, the newest first, for the page of
    the watched terms: it compares its list with them in the browser, and so
    asks for no term.

    {"scans": [{"url_id", "domain", "completed_at", "imported", "keys": [...]}], "truncated"}
    A key is [kind, norm, category, at, first_seen, last_seen, presence]. The
    MINE_SCANS latest scans, MINE_ROWS keys in all: ``truncated`` says there
    were more. Neither a fingerprint nor a hash (value_keys.HASHES), and not
    the value as a report writes it: a term is compared with the key."""
    hashes = ", ".join(f"'{k}'" for k in sorted(value_keys.HASHES))
    conn = await db.get_db()
    try:
        args = {"owner": owner_id, "now": _now(), "scans": MINE_SCANS + 1, "rows": MINE_ROWS + MINE_SCANS + 1}
        imported = await _from_files(conn, args)
        # A scan that has no key is one line, of NULLs: it was compared too.
        cur = await conn.execute(
            f"{_MINE} SELECT m.scan, m.url_id, m.domain, m.completed_at, v.kind, v.norm, v.category, v.at,"
            " v.first_seen, v.last_seen, v.presence"
            " FROM (SELECT * FROM mine ORDER BY created_at DESC, scan DESC LIMIT :scans) m"
            f" LEFT JOIN scan_values v ON v.scan = m.scan AND v.kind NOT IN ({hashes})"
            " ORDER BY m.created_at DESC, m.scan DESC, v.n LIMIT :rows", args)
        scans: dict[int, dict] = {}
        kept, truncated = 0, False
        for r in await cur.fetchall():
            s = scans.get(r[0])
            if s is None and len(scans) == MINE_SCANS or r[4] is not None and kept == MINE_ROWS:
                truncated = True
                break
            if s is None:
                s = scans[r[0]] = {"url_id": r[1], "domain": r[2], "completed_at": r[3],
                                   "imported": r[0] in imported, "keys": []}
            if r[4] is not None:
                s["keys"].append(list(r[4:]))
                kept += 1
        return {"scans": list(scans.values()), "truncated": truncated}
    finally:
        await conn.close()
