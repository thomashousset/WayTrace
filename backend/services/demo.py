"""The sample report: what a finished scan looks like, for somebody who has
not run one.

It is a real report of a site that does not exist. The company, the people, the
keys and the captures are invented (tools/demo/build.py makes the file), and it
is read through the same routes as any report, so that every view, the
comparison and the exports work on it.

What sets it apart is held in this module:

- It has a database of its own, in memory, made from backend/demo/report.json.gz
  the first time somebody opens it. db.py reads a scan there when its url_id is
  one of IDS, and nowhere else: no list of scans, no count, no search across the
  scans and no purge ever meets it.
- Nothing may change it: ReadOnly refuses any other method than a reading one
  under its address, and every connection given here is read-only.
- Its captures are in no archive. ReadOnly also gives their links an address of
  this instance (WEB, answered by routers/demo.py), in every answer, whatever
  route made it.

It belongs to nobody and shows nobody anything: whoever may load the page may
read it, with or without an account.
"""
from __future__ import annotations

import asyncio
import base64
import gzip
import itertools
import json
from collections import OrderedDict
from pathlib import Path
from urllib.parse import parse_qsl

import aiosqlite
from loguru import logger

URL_ID = "demo"
EARLIER = "demo-2022"          # the scan it is compared with
IDS = (URL_ID, EARLIER)        # a real url_id is 24 characters
DOMAIN = "acme-industries.example"

WEB = "/s/demo/web/"
_ARCHIVE_WEB = b"https://web.archive.org/web/"

_FILE = Path(__file__).resolve().parent.parent / "demo" / "report.json.gz"
_EXPIRES = "9999-12-31T00:00:00Z"

# The base, and the connection that keeps it in memory.
_base: tuple[str, aiosqlite.Connection] | None = None
_attempts = itertools.count(1)


def is_demo(url_id: object) -> bool:
    return url_id in IDS


def _rows() -> dict[str, list[tuple]]:
    """The file, as the rows of the tables a scan is kept in. Runs in a thread."""
    from services import url_inventory
    from services.extractor.captures import pack_table

    out: dict[str, list[tuple]] = {"jobs": [], "captures": [], "urls": [], "favicons": [], "pages": [], "ranges": []}
    rowid = 1
    for scan in json.loads(gzip.decompress(_FILE.read_bytes()))["scans"]:
        uid = scan["url_id"]
        out["jobs"].append((uid, scan["domain"], scan["created_at"], _EXPIRES, scan["completed_at"],
                            json.dumps(scan["meta"]), json.dumps(scan["results"], ensure_ascii=False)))
        out["captures"].append((uid, pack_table(scan["captures"])))
        out["urls"].append((uid, 1, scan["completed_at"], url_inventory.pack(scan["urls"])))
        out["favicons"] += [(uid, n, kind, base64.b64decode(data)) for n, kind, data in scan["favicons"]]
        out["pages"] += [(rowid + i, text, uid, ts, url) for i, (ts, url, text) in enumerate(scan["pages"])]
        out["ranges"].append((uid, rowid, rowid + len(scan["pages"]) - 1))
        rowid += len(scan["pages"])
    return out


async def _make() -> tuple[str, aiosqlite.Connection]:
    import db

    rows = await asyncio.to_thread(_rows)
    name = f"file:waytrace-demo-{next(_attempts)}?mode=memory&cache=shared"
    conn = await _open(name)
    try:
        await conn.executescript(db.SCHEMA_SQL)
        # The tables as this version has them. Quietly: the log says of the
        # migrations of the real base, and this one is made at every start.
        for _version, sql in db.MIGRATIONS:
            for statement in filter(str.strip, sql.split(";")):
                try:
                    await conn.execute(statement)
                except aiosqlite.OperationalError:
                    pass                # a table long gone, or a column already there
        for sql, key in (
                ("INSERT INTO jobs (url_id, domain, status, created_at, expires_at, completed_at, meta, results)"
                 " VALUES (?, ?, 'completed', ?, ?, ?, ?, ?)", "jobs"),
                ("INSERT INTO scan_captures (url_id, data) VALUES (?, ?)", "captures"),
                ("INSERT INTO scan_urls (url_id, version, created_at, data) VALUES (?, ?, ?, ?)", "urls"),
                ("INSERT INTO scan_favicons (url_id, n, content_type, data) VALUES (?, ?, ?, ?)", "favicons"),
                ("INSERT INTO scan_pages_fts (rowid, text, url_id, timestamp, url) VALUES (?, ?, ?, ?, ?)", "pages"),
                ("INSERT INTO scan_pages_range (url_id, first_rowid, last_rowid) VALUES (?, ?, ?)", "ranges")):
            await conn.executemany(sql, rows[key])
        await conn.commit()
    except BaseException:
        await conn.close()
        raise
    return name, conn


async def _open(name: str) -> aiosqlite.Connection:
    conn = aiosqlite.connect(name, uri=True)
    try:
        conn._thread.daemon = True      # see db._connect
    except AttributeError:
        pass
    conn = await conn
    conn.row_factory = aiosqlite.Row
    return conn


async def ready() -> bool:
    """Whether the sample can be read, made now if nobody opened it yet."""
    global _base
    if _base is None:
        try:
            made = await _make()
        except Exception as exc:
            # A package shipped without the file: there is no sample, and
            # everything else works.
            logger.warning("no sample report: {!r}", exc)
            return False
        if _base is None:
            _base = made
        else:                           # somebody else was quicker
            await made[1].close()
    return True


async def connect() -> aiosqlite.Connection | None:
    """A read-only connection to the base of the sample, for db.py; None when
    there is no sample. The caller closes it."""
    if not await ready():
        return None
    conn = await _open(_base[0])
    await conn.execute("PRAGMA query_only=ON")
    return conn


async def scans() -> list[dict]:
    """The scans of the sample, the newest first, as db.list_domain_scans gives
    those of a domain."""
    conn = await connect()
    if conn is None:
        return []
    try:
        cur = await conn.execute("SELECT url_id, domain, created_at, completed_at, meta FROM jobs ORDER BY created_at DESC")
        return [{**{k: r[k] for k in ("url_id", "domain", "created_at", "completed_at")},
                 "meta": json.loads(r["meta"]), "has_urls": True} for r in await cur.fetchall()]
    finally:
        await conn.close()


async def page_text(timestamp: str, url: str) -> str | None:
    """The text kept of a capture of the sample."""
    conn = await connect()
    if conn is None:
        return None
    try:
        cur = await conn.execute(
            "SELECT text FROM scan_pages_fts WHERE rowid BETWEEN (SELECT MIN(first_rowid) FROM scan_pages_range)"
            " AND (SELECT MAX(last_rowid) FROM scan_pages_range) AND timestamp = ? AND url = ? LIMIT 1", (timestamp, url))
        row = await cur.fetchone()
        return row[0] if row else None
    finally:
        await conn.close()


# ---------------------------------------------------------------------------
# The door of its routes
# ---------------------------------------------------------------------------

_REFUSED = json.dumps({"detail": {"error": "sample_report",
                                  "message": "The sample report cannot be changed or deleted."}}).encode()

# What is the same for everybody, every time, and costs a comparison or a few
# megabytes to put together: kept once made. A handful of readings of one
# report, bounded in number and in size.
_KEPT_ROUTES = ("", "/compare", "/changes", "/changes/page", "/changes/diff")
_KEPT_MAX = 48
_KEPT_BYTES = 3_000_000


def _local(body: bytes, path: str) -> bytes:
    """The links to the archive, turned to this instance. In an exported page
    only the data is touched: the scripts around it are the application's."""
    if not path.endswith("/export.html"):
        return body.replace(_ARCHIVE_WEB, WEB.encode())
    head, mark, rest = body.partition(b"<script>window.__WAYTRACE_PRELOAD__ = {")
    data, end, tail = rest.partition(b"</script>")
    return head + mark + data.replace(_ARCHIVE_WEB, WEB.encode()) + end + tail


class ReadOnly:
    """ASGI wrapper around the routes, for the paths of the sample only."""

    def __init__(self, app) -> None:
        self.app = app
        self._kept: OrderedDict[tuple, tuple[int, list, bytes, bytes]] = OrderedDict()

    async def __call__(self, scope, receive, send) -> None:
        path = scope.get("path", "") if scope["type"] == "http" else ""
        rest = next((path[len(p):] for p in (f"/api/s/{i}" for i in IDS)
                     if path == p or path.startswith(p + "/")), None)
        if rest is None:
            await self.app(scope, receive, send)
            return
        if scope["method"] not in ("GET", "HEAD", "OPTIONS"):
            await self._send(send, 403, [(b"content-type", b"application/json")], _REFUSED)
            return
        key = None
        if scope["method"] == "GET" and rest in _KEPT_ROUTES:
            asked = parse_qsl(scope.get("query_string", b"").decode("latin-1"), keep_blank_values=True)
            # A comparison with a scan that is somebody's is never kept.
            if rest != "/compare" or dict(asked).get("with") in IDS:
                key = (path, tuple(sorted(asked)))
        kept = self._kept.get(key) if key else None
        if kept is None:
            kept = await self._ask(scope, receive, path, squeeze=key is not None)
            if key and kept[0] == 200 and len(kept[2]) <= _KEPT_BYTES:
                self._kept[key] = kept
                while len(self._kept) > _KEPT_MAX:
                    self._kept.popitem(last=False)
        else:
            self._kept.move_to_end(key)
        status, headers, body, small = kept
        if small and any(k == b"accept-encoding" and b"gzip" in v.lower() for k, v in scope["headers"]):
            headers, body = headers + [(b"content-encoding", b"gzip")], small
        await self._send(send, status, headers, body)

    async def _ask(self, scope, receive, path: str, squeeze: bool) -> tuple[int, list, bytes, bytes]:
        """The answer of the route, uncompressed so that it can be read."""
        plain = dict(scope, headers=[(k, v) for k, v in scope["headers"] if k != b"accept-encoding"])
        start: dict = {}
        parts: list[bytes] = []

        async def collect(message) -> None:
            if message["type"] == "http.response.start":
                start.update(message)
            elif message["type"] == "http.response.body":
                parts.append(message.get("body", b""))
        await self.app(plain, receive, collect)

        def finish() -> tuple[bytes, bytes]:
            body = b"".join(parts)
            if not any(k == b"content-type" and v.startswith(b"image/") for k, v in start["headers"]):
                body = _local(body, path)
            return body, gzip.compress(body, 6, mtime=0) if squeeze and len(body) > 1024 else b""
        body, small = await asyncio.to_thread(finish)
        headers = [(k, v) for k, v in start["headers"] if k not in (b"content-length", b"vary")]
        if squeeze:
            headers.append((b"vary", b"Accept-Encoding"))
        return start["status"], headers, body, small

    @staticmethod
    async def _send(send, status: int, headers: list, body: bytes) -> None:
        await send({"type": "http.response.start", "status": status,
                    "headers": headers + [(b"content-length", str(len(body)).encode())]})
        await send({"type": "http.response.body", "body": body})
