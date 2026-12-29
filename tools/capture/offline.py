"""The sealed WayTrace instance the capture tool takes its pictures of.

It is the real application (backend/main.py), started on loopback with a
scratch database, with three things changed around it and nothing inside it:

1. The archive is a double. The three functions through which the backend
   reaches archive.org (the capture index, the page download, the favicon
   download) are replaced by ones that read tools/capture/synthetic.py. The
   rest of the pipeline is the real one: scans are submitted through the API,
   queued, extracted, summarised and saved by the code that ships.
2. Nothing can leave. NetworkGuard makes any attempt by this process to
   resolve or reach anything but loopback raise, and remembers it, so a code
   path that escapes the doubles is a loud failure and not a quiet request.
3. Pages can be prepared for a picture. A page asked for with a "capture-"
   parameter gets one script tag added (driver.js); the application files on
   disk are never modified.

Everything a run changes in the process (settings, patched functions, the
job store) is put back by stop(), so the module can also be used from the
test suite.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import ipaddress
import itertools
import json
import os
import re
import shutil
import socket
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qs

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
BACKEND = REPO / "backend"

if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import synthetic  # noqa: E402

PREFIX = "/__capture__/"
# "commoncrawl" turns the second archive on, scans the main domain from both,
# and turns it off again before "starting": the other screens show a stock
# instance, where Common Crawl is off. "held" comes last: from then on
# archive.org has asked for a pause, which every page of a scan says.
STATES = ("fresh", "empty", "seeded", "related", "files", "commoncrawl", "starting", "live", "imported", "held")

# How long the server keeps "load" back for a page that never reports ready.
HOLD_SECONDS = 30.0

_GIF = (b"GIF89a\x01\x00\x01\x00\x80\x00\x00\x00\x00\x00\xff\xff\xff!\xf9\x04\x01\x00\x00\x00\x00,"
        b"\x00\x00\x00\x00\x01\x00\x01\x00\x00\x02\x02D\x01\x00;")

# The icon a synthetic site serves as an SVG document (see hash_favicons).
_SVG_ICON = (b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32">'
             b'<rect width="32" height="32" fill="#c82828"/></svg>')

_FRAME_PAGE = b"""<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>capture frame</title>
<style>html, body { margin: 0; height: 100%; overflow: hidden; }
iframe { position: fixed; inset: 0; width: 100%; height: 100%; border: 0; }</style></head>
<body><iframe id="page"></iframe>
<script>
// The application runs in a frame the size of the window, so that scrolling
// it is a real scroll (sticky and fixed elements behave) while this outer
// document, the one the screenshot is taken of, stays at its origin.
document.getElementById('page').src =
  '/' + (location.search ? location.search + '&' : '?') + 'capture-frame=1' + location.hash;
</script></body></html>
"""


# ---------------------------------------------------------------------------
# Network guard
# ---------------------------------------------------------------------------

class OutboundBlocked(RuntimeError):
    """This process tried to resolve or reach a host other than loopback.

    Not an OSError on purpose: the application treats those as an ordinary
    network failure and carries on, which is how an escaped request would go
    unnoticed.
    """


def _is_loopback(host) -> bool:
    if host is None:
        return True   # getaddrinfo(None, port): the wildcard a server binds to
    if isinstance(host, (bytes, bytearray)):
        host = bytes(host).decode("ascii", "replace")
    host = str(host).lower()
    if host in ("", "localhost"):
        return True
    try:
        ip = ipaddress.ip_address(host.split("%", 1)[0])
    except ValueError:
        return False  # a name: resolving it is already the leak
    ip = getattr(ip, "ipv4_mapped", None) or ip
    return ip.is_loopback


class NetworkGuard:
    """Refuses, in Python's socket module, anything that is not loopback.

    Same design as the guard of the test suite (backend/tests/conftest.py):
    resolving a name or connecting to a non-loopback address raises, Unix
    sockets and loopback stay open. It covers what goes through Python
    sockets, which is all the backend uses once the server runs on the stock
    asyncio loop. The browser is a separate process and is sealed separately
    (see the proxy in capture.py).
    """

    _PROXY_VARS = ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY")

    def __init__(self) -> None:
        self.blocked: list[str] = []
        self._saved: dict | None = None
        self._saved_env: dict = {}

    def _refuse(self, action: str, host, port=None) -> None:
        if isinstance(host, (bytes, bytearray)):
            host = bytes(host).decode("ascii", "replace")
        target = f"{host}:{port}" if port is not None else str(host)
        self.blocked.append(f"{action} {target}")
        raise OutboundBlocked(
            f"the capture server is offline by construction: tried to {action} {target}. "
            "Only loopback is allowed; a code path reached the network without "
            "going through the doubles in tools/capture/offline.py.")

    def _check(self, sock, address, action: str) -> None:
        if sock.family in (socket.AF_INET, socket.AF_INET6) and isinstance(address, tuple) and address:
            if not _is_loopback(address[0]):
                self._refuse(action, address[0], address[1] if len(address) > 1 else None)

    def install(self) -> None:
        if self._saved is not None:
            return
        saved = {
            "connect": socket.socket.connect, "connect_ex": socket.socket.connect_ex,
            "sendto": socket.socket.sendto, "getaddrinfo": socket.getaddrinfo,
            "gethostbyname": socket.gethostbyname, "gethostbyname_ex": socket.gethostbyname_ex,
        }
        guard = self

        def connect(sock, address):
            guard._check(sock, address, "connect to")
            return saved["connect"](sock, address)

        def connect_ex(sock, address):
            guard._check(sock, address, "connect to")
            return saved["connect_ex"](sock, address)

        def sendto(sock, data, *args):
            if args:
                guard._check(sock, args[-1], "send to")
            return saved["sendto"](sock, data, *args)

        def getaddrinfo(host, port, *args, **kwargs):
            if not _is_loopback(host):
                guard._refuse("resolve", host, port)
            return saved["getaddrinfo"](host, port, *args, **kwargs)

        def gethostbyname(hostname):
            if not _is_loopback(hostname):
                guard._refuse("resolve", hostname)
            return saved["gethostbyname"](hostname)

        def gethostbyname_ex(hostname):
            if not _is_loopback(hostname):
                guard._refuse("resolve", hostname)
            return saved["gethostbyname_ex"](hostname)

        socket.socket.connect = connect
        socket.socket.connect_ex = connect_ex
        socket.socket.sendto = sendto
        socket.getaddrinfo = getaddrinfo
        socket.gethostbyname = gethostbyname
        socket.gethostbyname_ex = gethostbyname_ex
        self._saved = saved
        # A client that honours these would leave through a proxy listening on
        # loopback, which the checks above have to allow.
        for var in self._PROXY_VARS:
            for name in (var, var.lower()):
                if name in os.environ:
                    self._saved_env[name] = os.environ.pop(name)

    def remove(self) -> None:
        if self._saved is None:
            return
        socket.socket.connect = self._saved["connect"]
        socket.socket.connect_ex = self._saved["connect_ex"]
        socket.socket.sendto = self._saved["sendto"]
        socket.getaddrinfo = self._saved["getaddrinfo"]
        socket.gethostbyname = self._saved["gethostbyname"]
        socket.gethostbyname_ex = self._saved["gethostbyname_ex"]
        self._saved = None
        os.environ.update(self._saved_env)
        self._saved_env = {}


# ---------------------------------------------------------------------------
# The archive doubles
# ---------------------------------------------------------------------------

_WAYBACK_TS_RE = re.compile(r"/web/(\d+)")


def _stable_ids():
    """Scan ids that are the same on every run, in the shape of the real ones
    (24 URL-safe characters), so two runs give the same addresses and the
    same share links in the pictures."""
    counter = itertools.count(1)

    def generate_url_id() -> str:
        digest = hashlib.sha256(f"capture-{next(counter)}".encode()).digest()
        return base64.urlsafe_b64encode(digest)[:24].decode()

    return generate_url_id


def _host_of(url: str) -> str:
    return re.sub(r"^[a-z]+://", "", url).split("/", 1)[0].lower()


def _make_doubles(stall_at: int, before_the_first=lambda: False):
    """The three functions that stand in for archive.org. ``stall_at`` is the
    page the download of the running scan never gets past; while
    ``before_the_first()`` holds, it does not even get that first page."""
    from config import settings
    from services import cdx, favicon_hash, site_files, url_inventory
    from services.cdx import CdxRefused
    from services.filters import is_usable_capture
    from services.scraper import _spread_order
    from store import store

    async def fetch_cdx_snapshots(domain: str, **_options) -> dict:
        """The capture index, read from the synthetic archive and answered as
        services/cdx.py does: the pages answered 200, with the inventory of
        every row, and a copy in the cache, where a scan launched from the
        scope page looks for it. The two failures carry the words the real
        ones do, so the application files them under the same codes."""
        try:
            rows = synthetic.index(domain)
        except synthetic.IndexRefused:
            raise CdxRefused(f"archive.org refuses the capture index for {domain} (HTTP 403)")
        except synthetic.IndexTimeout:
            raise RuntimeError("CDX API unreachable after 2 attempts: TimeoutError()")
        usable = [row for row in rows if is_usable_capture(row)]
        answer = {"snapshots": usable, "total_found": len(usable), "files": site_files.rows_of(rows),
                  "urls_packed": url_inventory.build_packed(domain, rows, settings.url_inventory_max)}
        cdx._save_cache_sync(domain, answer)
        return answer

    async def scrape_snapshots(snapshots, job_id, on_page=None, stats=None, deadline=None, already=0):
        """The page download. Same contract as the real one: each page is
        handed to on_page as it arrives, progress goes to the job, counted on
        from the `already` asked in an earlier round, the full list is
        returned. One domain never gets past a given page: that is the scan
        the "running" screens show."""
        if stats is not None:
            stats.update({"budget_exhausted": False, "dropped": 0, "requested": len(snapshots)})
        total = len(snapshots)
        stalls = bool(snapshots) and _host_of(snapshots[0]["url"]).endswith(synthetic.RUNNING_DOMAIN)
        every = max(1, total // 200)
        if stalls:
            # The pipeline pushes per-category counts while pages download,
            # and store.update_job only keeps fields the job record already
            # has: create_job never declares "live_counts", so today the
            # counts are dropped and the running page shows none. Declaring
            # the field here is what lets the "findings so far" chips of that
            # page be photographed; it is a no-op once the record declares it.
            job = await store.get_job(job_id)
            if job is not None:
                job.setdefault("live_counts", None)
            if before_the_first():
                await asyncio.Event().wait()    # until the scan is cancelled
        # In the order the real download starts them, spread over the whole
        # period, and handed back in the order of the selection.
        results = [None] * total
        for done, i in enumerate(_spread_order(total) if total else [], 1):
            page = results[i] = synthetic.page(snapshots[i]["url"], snapshots[i]["timestamp"])
            if on_page is not None:
                await on_page(page)
            if done % every == 0 or done == total:
                await store.update_job(job_id, progress=15 + int(done / total * 60),
                                       step=f"Scraping page {already + done}/{already + total}")
            if stalls and done == stall_at:
                await asyncio.Event().wait()    # until the scan is cancelled
            if done % 10 == 0:
                await asyncio.sleep(0)          # let the extraction and the HTTP server run
        return results

    async def hash_favicons(favicons, domain) -> int:
        """Favicon hashing, from the bytes the synthetic archive holds.

        The icons are kept as the real hashing keeps them
        (favicon_hash.keep_icon): the report shows them from the instance,
        which never makes the page ask archive.org for an image. The icon of
        the WordPress years is answered here as an SVG document, as some
        sites serve theirs: hashed like any other and never kept, so the
        pictures also show the placeholder an icon gets when the scan kept
        no copy of it."""
        hashed = 0
        newest = sorted(favicons, key=lambda f: f.get("first_seen") or "", reverse=True)
        limit = getattr(favicon_hash, "_MAX_FAVICONS", 16)
        for item in newest[:limit]:
            stamp = _WAYBACK_TS_RE.search(item.get("source_url") or "")
            data = synthetic.icon(item.get("url") or "", stamp.group(1) if stamp else "")
            if not data:
                continue
            if "/wp-content/" in (item.get("url") or ""):
                data = _SVG_ICON
            item["md5"] = hashlib.md5(data).hexdigest()
            item["sha256"] = hashlib.sha256(data).hexdigest()
            item["shodan"] = favicon_hash.shodan_favicon_hash(data)
            favicon_hash.keep_icon(item, data)
            hashed += 1
        return hashed

    return fetch_cdx_snapshots, scrape_snapshots, hash_favicons


def _make_cc_doubles():
    """Common Crawl, read from the synthetic second archive: its index as
    commoncrawl.read_index returns it, and each record as a range request
    would return it, read by the backend's own reader (page_from_record)."""
    from services import cc_fetch

    async def read_index(domain: str, **_options) -> dict:
        return synthetic.cc_index(domain)

    async def read_index_shared(domain: str, **_options) -> dict:
        return synthetic.cc_index(domain)

    async def fetch_pages(snapshots, job_id, *, on_page=None, stats=None, deadline=None,
                          budget=None, report_progress=True):
        if stats is not None:
            stats.update({"budget_exhausted": False, "dropped": 0, "requested": len(snapshots),
                          "requests": len(snapshots), "connections": 0, "stopped": None})
        out = []
        for snap in snapshots:
            gz = synthetic.cc_record(snap.get("filename") or "", int(snap.get("offset") or 0),
                                     int(snap.get("length") or 0))
            if gz is None:
                page = {"timestamp": snap["timestamp"], "url": snap["url"], "html": None,
                        "error": "range_ignored", "source": "commoncrawl"}
            else:
                page = cc_fetch.page_from_record(snap, gz)
            out.append(page)
            if on_page is not None:
                await on_page(page)
            await asyncio.sleep(0)
        return out

    return read_index, read_index_shared, fetch_pages


# ---------------------------------------------------------------------------
# The application, wrapped
# ---------------------------------------------------------------------------

_HEAD_RE = re.compile(rb"<head[^>]*>", re.IGNORECASE)
_DRIVER_TAG = b'<script src="' + PREFIX.encode() + b'driver.js"></script>'


class _Wrapped:
    """ASGI wrapper around the application: answers /__capture__/ itself, adds
    the driver to a page asked for with a capture- parameter, and passes
    everything else through untouched."""

    def __init__(self, app, owner: "CaptureServer") -> None:
        self.app = app
        self.owner = owner

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path = scope.get("path", "")
        if path.startswith(PREFIX):
            await self._own(scope, receive, send, path[len(PREFIX):])
            return
        query = scope.get("query_string", b"")
        if (scope.get("method") == "GET" and b"capture-" in query
                and (path == "/" or path.startswith("/s/"))):
            await self._page(scope, receive, send, framed=b"capture-frame=" in query)
            return
        await self.app(scope, receive, send)

    @staticmethod
    async def _reply(send, status: int, body: bytes, content_type: str) -> None:
        await send({"type": "http.response.start", "status": status, "headers": [
            (b"content-type", content_type.encode()), (b"content-length", str(len(body)).encode()),
            (b"cache-control", b"no-store")]})
        await send({"type": "http.response.body", "body": body})

    async def _own(self, scope, receive, send, rest: str) -> None:
        query = parse_qs(scope.get("query_string", b"").decode("latin-1"))
        if rest == "driver.js":
            await self._reply(send, 200, (HERE / "driver.js").read_bytes(), "text/javascript; charset=utf-8")
        elif rest == "frame":
            await self._reply(send, 200, _FRAME_PAGE, "text/html; charset=utf-8")
        elif rest == "blank":
            await self._reply(send, 200, b"<!DOCTYPE html><title>blank</title>", "text/html; charset=utf-8")
        elif rest == "hold":
            shot = (query.get("id") or [""])[0]
            event = self.owner._holds.setdefault(shot, asyncio.Event())
            try:
                await asyncio.wait_for(event.wait(), HOLD_SECONDS)
            except asyncio.TimeoutError:
                self.owner._reports.setdefault(shot, {
                    "id": shot, "timed_out": True,
                    "problems": [f"the page never reported ready ({int(HOLD_SECONDS)} s)"]})
            await self._reply(send, 200, _GIF, "image/gif")
        elif rest == "release":
            body = b""
            while True:
                message = await receive()
                body += message.get("body", b"")
                if not message.get("more_body"):
                    break
            try:
                report = json.loads(body or b"{}")
            except ValueError:
                report = {}
            shot = str(report.get("id") or "")
            self.owner._reports[shot] = report
            self.owner._holds.setdefault(shot, asyncio.Event()).set()
            await self._reply(send, 200, b"{}", "application/json")
        else:
            await self._reply(send, 404, b"not a capture-server path\n", "text/plain")

    async def _page(self, scope, receive, send, framed: bool) -> None:
        # Ask for the page uncompressed and unconditionally, so it can be edited.
        drop = (b"accept-encoding", b"if-none-match", b"if-modified-since")
        inner = dict(scope, headers=[(k, v) for k, v in scope.get("headers", []) if k not in drop])
        start: dict = {}
        chunks: list[bytes] = []

        async def collect(message):
            if message["type"] == "http.response.start":
                start.update(message)
            elif message["type"] == "http.response.body":
                chunks.append(message.get("body", b""))

        await self.app(inner, receive, collect)
        body = b"".join(chunks)
        headers = start.get("headers", [])
        is_html = any(k == b"content-type" and b"text/html" in v for k, v in headers)
        if start.get("status") == 200 and is_html:
            body, found = _HEAD_RE.subn(lambda m: m.group(0) + _DRIVER_TAG, body, count=1)
            if not found:
                body = _DRIVER_TAG + body
        out = []
        for key, value in headers:
            if key in (b"content-length", b"etag", b"last-modified", b"cache-control"):
                continue
            if key == b"content-security-policy" and framed:
                # The page forbids being framed. The scroll frame is this
                # server's own page, so it is let through for that one case.
                value = value.replace(b"frame-ancestors 'none'", b"frame-ancestors 'self'")
            out.append((key, value))
        out += [(b"content-length", str(len(body)).encode()), (b"cache-control", b"no-store")]
        await send({"type": "http.response.start", "status": start.get("status", 500), "headers": out})
        await send({"type": "http.response.body", "body": body})


# ---------------------------------------------------------------------------
# The server
# ---------------------------------------------------------------------------

# Settings the capture instance pins, whatever a developer's .env or shell says.
_PINNED = {
    "max_active_total": 1,          # one scan runs, the others queue: the queue screens need that
    "max_active_per_ip": 50,        # every seeded scan comes from 127.0.0.1
    "cleanup_interval_seconds": 10 ** 9,   # the expired scan must stay in the table
    "config_panel_enabled": True,
}
# Left as the process has them: where files go, and what main.py froze at import.
_UNTOUCHED = {"database_url", "log_dir", "cdx_cache_dir", "log_level", "cors_origins", "allowed_hosts",
              "max_request_body_bytes", "expose_api_docs", "waytrace_commit", "waytrace_built_at"}


class CaptureServer:
    """The sealed instance. Use as a context manager, or start()/stop().

    ``advance(state)`` moves it through the states the catalogue asks for:

      fresh   just installed: the first-run wizard is pending, no scan
      empty   wizard completed, still no scan
      seeded  finished scans in the history: a rich report, a sparse one, one
              with no page, two failures, one expired
      commoncrawl  plus a report made from both archives
      starting     a scan that has chosen its pages and read none of them yet
      live    that one stopped; a scan in progress and two waiting in the queue
      imported  plus a scan opened from a file
      held    archive.org asked for half an hour without a request: the two
              scans waiting say until when, and who asked

    ``ids`` maps a name (report, sparse, nopage, failed, refused, expired,
    missing, starting, running, queued) to the id of that scan once it exists.
    """

    def __init__(self, scratch: str | os.PathLike | None = None, *, port: int = 0,
                 rich_cap: int | None = None, spaced: bool = False,
                 stall_at: int = synthetic.RUNNING_STALLS_AT, quiet_seconds: float = 2.5) -> None:
        self._own_scratch = scratch is None
        self.scratch = Path(scratch) if scratch else Path(tempfile.mkdtemp(prefix="waytrace-capture-"))
        self.port = port
        self.rich_cap = rich_cap      # pages read for the rich report; None reads them all
        self.spaced = spaced          # one second between scans, so the history has a stable order
        self.stall_at = stall_at      # the page the running scan stops at
        self.no_page_yet = False      # it stops before the first one instead
        self.quiet_seconds = quiet_seconds   # how long its counts must hold still before pictures
        self.notes: list[str] = []    # things worth telling whoever runs the tool
        self.guard = NetworkGuard()
        self.ids: dict[str, str] = {}
        self.state: str | None = None
        self.base_url = ""
        self._holds: dict[str, asyncio.Event] = {}
        self._reports: dict[str, dict] = {}
        self._undo: list = []
        self._thread: threading.Thread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._server = None
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    # -- lifecycle ----------------------------------------------------------

    def __enter__(self) -> "CaptureServer":
        self.start()
        return self

    def __exit__(self, *_exc) -> None:
        self.stop()

    # The instance borrows the process-wide settings and job store, so there
    # can be one at a time.
    _running: "CaptureServer | None" = None

    def start(self) -> None:
        if self._thread is not None:
            return
        if CaptureServer._running is not None:
            raise RuntimeError("a capture server is already running in this process")
        CaptureServer._running = self
        self.scratch.mkdir(parents=True, exist_ok=True)
        # Before `config` is first imported, as in the test suite: the
        # settings read the environment once, main.py opens its log file while
        # it is imported and the index cache picks its directory at import.
        if "config" not in sys.modules:
            os.environ["DATABASE_URL"] = str(self.scratch / "waytrace.db")
            os.environ["LOG_DIR"] = str(self.scratch / "logs")
            os.environ["CDX_CACHE_DIR"] = str(self.scratch / "cdx-cache")
            os.environ.setdefault("LOG_LEVEL", "CRITICAL")   # two seeded scans fail on purpose
        if str(BACKEND) not in sys.path:
            sys.path.insert(0, str(BACKEND))
        self.guard.install()
        try:
            self._prepare()
            self._serve()
            self.state = "fresh"
        except BaseException:
            self.stop()
            raise

    def _set(self, obj, name: str, value) -> None:
        """setattr that stop() undoes."""
        missing = object()
        old = getattr(obj, name, missing)
        self._undo.append((obj, name, old, missing))
        setattr(obj, name, value)

    def _prepare(self) -> None:
        import uvicorn  # noqa: F401  (fail here, with a clear message, if the venv lacks it)
        from config import Settings, settings
        import db
        import main
        import store as store_module
        from routers import health, scan
        from services import cdx, favicon_hash, identity, maintenance, runtime_config, scraper

        # A stock instance: every setting at the default written in config.py,
        # so a developer's .env (an instance name, a default theme, a hosted
        # ceiling) does not end up in the pictures.
        for name, field in Settings.model_fields.items():
            if name in _UNTOUCHED or name in _PINNED:
                continue
            default = field.default_factory() if field.default_factory is not None else field.default
            self._set(settings, name, default)
        for name, value in _PINNED.items():
            self._set(settings, name, value)
        self._set(settings, "database_url", str(self.scratch / "waytrace.db"))
        self._set(db, "_db_path", None)

        index, download, favicons = _make_doubles(self.stall_at, lambda: self.no_page_yet)
        self._set(cdx, "_CACHE_DIR", self.scratch / "cdx-cache")
        self._set(cdx, "fetch_cdx_snapshots", index)
        self._set(scan, "fetch_cdx_snapshots", index)
        self._set(scraper, "scrape_snapshots", download)
        self._set(scan, "scrape_snapshots", download)
        # Batches of twenty-five pages whatever the speed of this machine: the
        # figures of the running scan must be the same on every run.
        self._set(scan, "_BATCH_MAX_WAIT_SECONDS", float("inf"))
        self._set(favicon_hash, "hash_favicons", favicons)
        self._set(scan, "hash_favicons", favicons)
        self._set(store_module, "generate_url_id", _stable_ids())
        # Common Crawl stays off until the "commoncrawl" state; its doubles are
        # in place from the start, so nothing could ever reach the real one.
        from services import cc_fetch, commoncrawl
        cc_index, cc_index_shared, cc_download = _make_cc_doubles()
        self._set(commoncrawl, "read_index", cc_index)
        self._set(commoncrawl, "read_index_shared", cc_index_shared)
        self._set(cc_fetch, "fetch_pages", cc_download)

        # The job store and a few caches are process-wide. Start from a clean
        # one, with a lock no other event loop has ever waited on.
        store = store_module.store
        for name in ("_jobs", "_url_id_to_job", "per_ip_count", "_tasks"):
            self._set(store, name, {})
        self._set(store, "active", [])
        self._set(store, "waiting", type(store.waiting)())
        self._set(store, "_lock", asyncio.Lock())
        self._set(store, "total_scans_run", 0)
        self._set(store, "avg_scan_seconds", 180.0)
        self._set(health, "_last_scan_cache", {"value": None, "ts": 0.0})
        self._set(maintenance, "_state", {"enabled": False, "message": ""})
        self._set(maintenance, "_notice", {"message": ""})
        identity.reset_state_for_tests()
        runtime_config.reset_state_for_tests()
        self._modules = {"main": main, "store": store, "health": health, "db": db,
                         "identity": identity, "runtime_config": runtime_config}

    def _serve(self) -> None:
        import uvicorn

        app = _Wrapped(self._modules["main"].app, self)
        # loop="asyncio": the guard lives in Python's socket module, which a
        # C event loop would not go through.
        config = uvicorn.Config(app, host="127.0.0.1", port=self.port, log_level="warning",
                                access_log=False, lifespan="on", loop="asyncio")
        self._server = uvicorn.Server(config)
        failure: list[BaseException] = []

        def run() -> None:
            loop = asyncio.new_event_loop()
            self._loop = loop
            asyncio.set_event_loop(loop)
            try:
                loop.run_until_complete(self._server.serve())
            except BaseException as exc:  # noqa: BLE001  (reported to the starting thread)
                failure.append(exc)
            finally:
                try:
                    loop.run_until_complete(loop.shutdown_asyncgens())
                finally:
                    loop.close()

        self._thread = threading.Thread(target=run, name="capture-server", daemon=True)
        self._thread.start()
        deadline = time.monotonic() + 30
        while not getattr(self._server, "started", False):
            if failure or not self._thread.is_alive():
                raise RuntimeError(f"the capture server did not start: {failure[0] if failure else 'thread exited'}")
            if time.monotonic() > deadline:
                raise RuntimeError("the capture server did not start within 30 s")
            time.sleep(0.02)
        sockets = [s for server in self._server.servers for s in server.sockets]
        self.port = sockets[0].getsockname()[1]
        self.base_url = f"http://127.0.0.1:{self.port}"

    def stop(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            try:
                self._call(self._cancel_live(), timeout=10)
            except Exception:  # noqa: BLE001  (shutting down regardless)
                pass
            self._server.should_exit = True
            self._thread.join(timeout=15)
        self._thread = None
        while self._undo:
            obj, name, old, missing = self._undo.pop()
            if old is missing:
                try:
                    delattr(obj, name)
                except AttributeError:
                    pass
            else:
                setattr(obj, name, old)
        modules = getattr(self, "_modules", None)
        if modules:
            modules["identity"].reset_state_for_tests()
            modules["runtime_config"].reset_state_for_tests()
        self.guard.remove()
        self.state = None
        if CaptureServer._running is self:
            CaptureServer._running = None
        if self._own_scratch:
            shutil.rmtree(self.scratch, ignore_errors=True)

    async def _cancel_live(self) -> None:
        """Stop the scans still in flight, the way a person would: through the
        store, so the stalled download is cancelled and its task ends."""
        store = self._modules["store"]
        for job in list(store._jobs.values()):
            await store.cancel_job(job["id"])
        for _ in range(100):
            if not store._tasks:
                break
            await asyncio.sleep(0.05)

    # -- talking to the instance --------------------------------------------

    def _call(self, coro, timeout: float = 60):
        """Run a coroutine on the server's event loop, from another thread."""
        return asyncio.run_coroutine_threadsafe(coro, self._loop).result(timeout)

    def request(self, method: str, path: str, body: dict | None = None, timeout: float = 30) -> tuple[int, object]:
        """One HTTP request to the instance: (status, parsed JSON or text)."""
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base_url + path, data=data, method=method,
                                     headers={"Content-Type": "application/json"} if data else {})
        try:
            with self._opener.open(req, timeout=timeout) as resp:
                status, raw = resp.status, resp.read()
        except urllib.error.HTTPError as exc:
            status, raw = exc.code, exc.read()
        text = raw.decode("utf-8", "replace")
        try:
            return status, json.loads(text)
        except ValueError:
            return status, text

    def take_report(self, shot: str) -> dict | None:
        """What the page said when it reported ready, once."""
        self._holds.pop(shot, None)
        return self._reports.pop(shot, None)

    # -- states -------------------------------------------------------------

    def advance(self, state: str) -> None:
        if state not in STATES:
            raise ValueError(f"unknown state {state!r}; expected one of {STATES}")
        if self.state is None:
            raise RuntimeError("the capture server is not running")
        while STATES.index(self.state) < STATES.index(state):
            following = STATES[STATES.index(self.state) + 1]
            getattr(self, "_enter_" + following)()
            self.state = following
            # The home page caches "when was the last scan" for a minute.
            self._modules["health"]._last_scan_cache["ts"] = 0.0

    def _enter_empty(self) -> None:
        status, _ = self.request("POST", "/api/config/complete-setup")
        if status != 200:
            raise RuntimeError(f"could not complete the first-run setup (HTTP {status})")

    def _scan(self, domain: str, *, cap: int | None = None, ends: str | None = "completed",
              timeout: float = 180, force: bool = False, source: str | None = None,
              site_files: bool = False) -> str:
        """Submit a scan through the API and wait for it to end as ``ends``
        says (completed, failed), or return at once when ``ends`` is None."""
        if self.spaced:
            # Scans are dated to the second and the history sorts on that.
            time.sleep(1.05)
        # Every capture of the synthetic site, as the default depth read them
        # before it read 50 a year: the same reports, pictures and sample.
        body: dict = {"domain": domain, "config": {"depth": "full"}}
        if cap:
            body["config"]["cap"] = cap
        if source:
            body.setdefault("config", {})["source"] = source
        if site_files:
            body.setdefault("config", {})["site_files"] = True
        if force:
            # A second scan of a domain already scanned: without it the
            # server hands back the first one (the "already scanned" rule).
            body["force"] = True
        status, answer = self.request("POST", "/api/scan", body)
        if status != 200 or not isinstance(answer, dict):
            raise RuntimeError(f"could not submit the scan of {domain}: HTTP {status} {answer}")
        url_id = answer["url_id"]
        deadline = time.monotonic() + timeout
        while ends:
            status, job = self.request("GET", f"/api/s/{url_id}")
            if status == 200 and job.get("status") in ("completed", "failed"):
                if job["status"] != ends:
                    raise RuntimeError(f"the scan of {domain} ended {job['status']} instead of {ends}: "
                                       f"{json.dumps(job.get('meta'))[:300]} (run with --verbose for the log)")
                break
            if time.monotonic() > deadline:
                raise RuntimeError(f"the scan of {domain} did not finish within {timeout:.0f} s")
            time.sleep(0.1)
        return url_id

    async def _save_expired(self, url_id: str) -> None:
        from db import save_job
        then = datetime.now(timezone.utc) - timedelta(days=15)
        await save_job(
            url_id=url_id, domain="old-mill.example", client_ip="127.0.0.1",
            created_at=then, expires_at=then + timedelta(days=14), completed_at=then,
            status="completed", meta={"domain": "old-mill.example", "snapshots_analyzed": 12,
                                      "pages_scraped": 12, "total_findings": 0},
            results={},
        )

    async def _save_without_inventory(self, url_id: str) -> None:
        """A finished scan that has no URL inventory, as one handed its
        captures by a server that held no index of the domain: what the
        inventory tab says then is photographed from it."""
        from db import save_job
        now = datetime.now(timezone.utc)
        await save_job(
            url_id=url_id, domain="quiet-lane.example", client_ip="127.0.0.1",
            created_at=now - timedelta(minutes=30), expires_at=now + timedelta(days=14),
            completed_at=now - timedelta(minutes=29), status="completed",
            meta={"domain": "quiet-lane.example", "snapshots_analyzed": 12, "pages_scraped": 12,
                  "total_findings": 2, "date_first_seen": "2016-02", "date_last_seen": "2021-09",
                  "urls": {"available": False, "reason": "no_index"}},
            results={"emails": [{"value": "hello@quiet-lane.example", "first_seen": "2016-02",
                                 "last_seen": "2021-09", "occurrences": 9}],
                     "subdomains": [{"value": "www.quiet-lane.example", "first_seen": "2016-02",
                                     "last_seen": "2021-09", "occurrences": 12}],
                     "highlights": []},
        )

    def _enter_seeded(self) -> None:
        self.ids["report"] = self._scan(synthetic.DOMAIN, cap=self.rich_cap)
        if not self.rich_cap:
            self._check_rich_report()
        # A second, lighter scan of the same domain, later: what the report's
        # "Compare with…" lists and what the comparison screen sets side by side.
        self.ids["report2"] = self._scan(synthetic.DOMAIN, cap=120, force=True)
        self.ids["sparse"] = self._scan(synthetic.SPARSE_DOMAIN)
        self.ids["nopage"] = self._scan(synthetic.NO_PAGE_DOMAIN)
        self.ids["failed"] = self._scan(synthetic.TIMEOUT_DOMAIN, ends="failed")
        self.ids["refused"] = self._scan(synthetic.REFUSED_DOMAIN, ends="failed")
        import store as store_module
        self.ids["expired"] = store_module.generate_url_id()
        self._call(self._save_expired(self.ids["expired"]))
        self.ids["missing"] = "this-scan-does-not-exist"
        self.ids["nourls"] = store_module.generate_url_id()
        self._call(self._save_without_inventory(self.ids["nourls"]))

    def _enter_related(self) -> None:
        """Two sites that share values with the main one: what its report, and
        the search of the history, say of the other scans."""
        self.ids["supplier"] = self._scan(synthetic.SUPPLIER_DOMAIN)
        self.ids["sister"] = self._scan(synthetic.SISTER_DOMAIN)
        # The scans written straight to the database, which the hourly pass
        # would index.
        from services import value_index
        self._call(value_index.catch_up(0))

    def _check_rich_report(self) -> None:
        """The rich report is only useful while the extractors still find
        something in most of the synthetic site. They change; say so when the
        report has thinned, instead of quietly photographing a poorer one."""
        _, job = self.request("GET", f"/api/s/{self.ids['report']}")
        results = job.get("results") or {}
        sizes = {name: len(items) for name, items in results.items()
                 if name != "highlights" and isinstance(items, list) and items}
        if len(sizes) < 25:
            self.notes.append(f"the rich report has {len(sizes)} categories with findings (25 expected): "
                              "tools/capture/synthetic.py no longer matches what the extractors look for")
        if max(sizes.values(), default=0) <= 450:
            self.notes.append("no category of the rich report has more than 450 rows: the show-more "
                              "screens have nothing to show")
        if not results.get("highlights"):
            self.notes.append("the rich report has no highlight")

    def _enter_files(self) -> None:
        """A report that read the scripts, robots.txt and sitemap of the site
        in place of some of its pages."""
        self.ids["files"] = self._scan(synthetic.DOMAIN, cap=120, force=True, site_files=True)

    def _enter_commoncrawl(self) -> None:
        """An instance that offers Common Crawl: the scope page with its
        choice of archive, and a report made from both."""
        from config import settings
        self._set(settings, "commoncrawl_enabled", True)
        self.ids["merged"] = self._scan(synthetic.DOMAIN, cap=60, force=True, source="both")

    def _enter_starting(self) -> None:
        from config import settings
        # Back to a stock instance for the screens that follow.
        self._set(settings, "commoncrawl_enabled", False)
        self.no_page_yet = True
        self.ids["starting"] = self._scan(synthetic.RUNNING_DOMAIN, ends=None)
        deadline = time.monotonic() + 60
        while not str((self.request("GET", f"/api/s/{self.ids['starting']}")[1] or {}).get("step")).startswith("Scraping"):
            if time.monotonic() > deadline:
                raise RuntimeError("the starting scan never chose its pages")
            time.sleep(0.1)

    def _enter_imported(self) -> None:
        """A scan opened from a file, the rich report itself: the last state,
        since the lists have one more scan from then on."""
        import io
        from services import scan_archive

        async def _round_trip() -> str:
            file = io.BytesIO()
            await scan_archive.write(self.ids["report"], file)
            file.seek(0)
            return await scan_archive.store(scan_archive.read(file), None)
        self.ids["imported"] = self._call(_round_trip())

    def _enter_live(self) -> None:
        self.request("DELETE", f"/api/s/{self.ids['starting']}")
        self.no_page_yet = False
        self.ids["running"] = self._scan(synthetic.RUNNING_DOMAIN, ends=None)
        # Stalled, and done extracting what it had: the counts on the running
        # page must be the same on every run, so wait until they stop moving.
        wanted = f"{self.stall_at}/"
        deadline = time.monotonic() + 120
        counts, since = None, time.monotonic()
        while True:
            _, job = self.request("GET", f"/api/s/{self.ids['running']}")
            job = job if isinstance(job, dict) else {}
            if job.get("live_counts") != counts:
                counts, since = job.get("live_counts"), time.monotonic()
            if wanted in (job.get("step") or "") and counts and time.monotonic() - since > self.quiet_seconds:
                break
            if time.monotonic() > deadline:
                raise RuntimeError("the running scan never reached the page it stalls at")
            time.sleep(0.1)
        # Asked for again: a journey played before on the same instance may
        # have scanned one of these domains (home-to-report, lumen-press), and
        # the server would hand back that report instead of a scan in queue.
        waiting = [self._scan(domain, ends=None, force=True) for domain in synthetic.QUEUED_DOMAINS]
        self.ids["queued"] = waiting[-1]

    def _enter_held(self) -> None:
        from services import archive_rate
        # Put back by stop(), as the settings are.
        for name in ("_hold_until", "_hold_reason"):
            self._set(archive_rate, name, getattr(archive_rate, name))
        archive_rate.hold(1800, "asked")
