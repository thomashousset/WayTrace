from __future__ import annotations

import asyncio
import gzip
import hashlib
import ipaddress
import json
import mimetypes
import re
import sys
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from email.utils import formatdate, parsedate_to_datetime
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exception_handlers import http_exception_handler, request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, PlainTextResponse, Response
from fastapi.routing import APIRoute
from loguru import logger
from starlette.exceptions import HTTPException as StarletteHTTPException

from config import settings, APP_VERSION
from db import init_db
from routers import changes, health, scan, watched
from routers import public as public_router
from routers import crossscan as crossscan_router
from routers import site_files as site_files_router
from routers import scan_archive as scan_archive_router
from services import log_files
from services.background_tasks import queue_worker_loop, cleanup_loop
from store import store


_log_file_path = log_files.path


# The level the sinks were last opened with (see the lifespan).
_sinks_level: dict[str, str] = {}


def _configure_logging() -> None:
    logger.remove()
    logger.configure(patcher=log_files.clean)
    _sinks_level["level"] = settings.log_level
    fmt = (
        "<green>{time:YYYY-MM-DD HH:mm:ss}</green> | "
        "<level>{level: <8}</level> | "
        "<cyan>{name}</cyan>:<cyan>{function}</cyan>:<cyan>{line}</cyan> | "
        "<level>{message}</level>"
    )
    # diagnose=False: loguru's default prints the value of every local variable
    # in a traceback, which is how a url_id, a client IP or a slice of results
    # would reach the log through logger.exception.
    logger.add(sys.stderr, format=fmt, level=settings.log_level, diagnose=False)

    # Persistent copy, so a deploy stops costing the diagnostic history.
    #
    # Retention deliberately tracks the scan retention window rather than being
    # generous: these lines name the domains that were scanned, and on this
    # service a domain is an investigation target. The log must not outlive the
    # scan it describes: a file a day, deleted by the hourly cleanup
    # (services/log_files.py). 0 retention days (self-host "keep forever")
    # means no deletion here either.
    #
    # It carries no url_id: uvicorn's access log is a stdlib logger writing
    # straight to stdout, it never reaches this sink, and it is switched off in
    # the image anyway.
    path = _log_file_path()
    if path is not None:
        try:
            logger.add(
                path, format=fmt, level=settings.log_level,
                rotation=log_files.DailyOrFull(),
                compression="gz", encoding="utf-8", diagnose=False,
            )
        except OSError as exc:
            logger.warning("Could not open the persistent log at {}: {}", path, exc)


_configure_logging()


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("WayTrace starting up")
    health.set_start_time()
    # As the command line and the other readers of the setting take it: "~"
    # and a folder still to be made stopped the server from starting.
    database = Path(settings.database_url).expanduser()
    database.parent.mkdir(parents=True, exist_ok=True)
    await init_db(str(database))

    # Maintenance banner state survives restarts (app_state KV).
    from services import maintenance
    await maintenance.load_from_db()

    # Self-host config panel overrides survive restarts too (app_state KV).
    from services import runtime_config
    await runtime_config.load_overrides()
    # The log sinks were opened while this module was being imported, before
    # the stored overrides existed: a level saved on the Settings page was
    # shown as needing a restart, and no restart ever applied it. Opened
    # again only when the level really differs from the one in force.
    if settings.log_level != _sinks_level.get("level"):
        _configure_logging()

    # The circuit breaker, the pauses and the rate governor live in memory: a
    # restart used to start again at full rate with the breaker closed, an
    # hour into a hard block as well. What archive.org answered before it is
    # in the incident log; the pause and the slower rate it calls for are
    # taken up before anything is asked of archive.org (the restored scans
    # below included), and create_scan refuses while they last.
    from services import archive_events
    await archive_events.resume_from_log()

    # Restart-proof queue: re-enqueue jobs that were queued/running when the
    # previous process died (same job_id/url_id, so links keep working).
    restored = await store.restore_pending_jobs()
    if restored:
        logger.info("Restored {} queued/running scan(s) from before the restart", restored)

    worker = asyncio.create_task(queue_worker_loop(store, scan.run_scan))
    cleaner = asyncio.create_task(cleanup_loop())
    try:
        yield
    finally:
        logger.info("WayTrace shutting down")
        for task in (worker, cleaner):
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass


app = FastAPI(
    title="WayTrace",
    description="OSINT tool using the Wayback Machine to reconstruct domain history",
    version=APP_VERSION,
    lifespan=lifespan,
    # No public API discoverability in prod: don't hand random visitors an
    # interactive map of the API surface. Set EXPOSE_API_DOCS=1 in dev to enable.
    docs_url="/api/docs" if settings.expose_api_docs else None,
    redoc_url="/api/redoc" if settings.expose_api_docs else None,
    openapi_url="/api/openapi.json" if settings.expose_api_docs else None,
)

# The segment after /s/ or /jobs/ is a capability: whoever reads it in a log
# reads the scan. Paths are logged without it.
_TOKEN_SEGMENT_RE = re.compile(r"(/(?:s|jobs)/)[^/]+")

# How much of a refused request one log line keeps. The path and the names of
# the fields are whatever was sent, up to 2 MB, and no limit has counted them.
_LOGGED_MAX = 300


def _loggable_path(path: str) -> str:
    return _TOKEN_SEGMENT_RE.sub(r"\1[id]", path)[:_LOGGED_MAX]


def _scope_header(scope, name: bytes) -> str:
    for key, value in scope.get("headers", []):
        if key == name:
            return value.decode("latin-1")
    return ""


async def _send_plain(send, status: int, body: bytes, content_type: bytes) -> None:
    await send({"type": "http.response.start", "status": status,
                "headers": [(b"content-type", content_type),
                            (b"content-length", str(len(body)).encode()),
                            (b"x-content-type-options", b"nosniff")]})
    await send({"type": "http.response.body", "body": body})


class _BodyTooLarge(HTTPException):
    """Raised out of receive() once a body outgrows the cap. An HTTPException on
    purpose: whoever was reading (FastAPI parsing a model, or a handler calling
    request.json()) lets it through, and it becomes the 413 instead of a 400
    "error parsing the body" or a 500."""

    def __init__(self):
        super().__init__(status_code=413, detail="Request body too large.")


class _BodySizeLimitMiddleware:
    """Reject oversized request bodies before the app buffers them, so an
    unauthenticated POST can't hold hundreds of MB and OOM the single worker.
    A reverse proxy in front may cap the body too; this covers the app directly
    (self-hosted / no proxy).

    Content-Length is only what the client claims, and a chunked body carries
    none at all: the announced size is refused up front, and the bytes that
    actually arrive are counted as they come.

    `larger` names the routes that take more, each with its own bound: a file
    is written to disk as it comes, where a JSON body is held whole."""

    def __init__(self, app, max_bytes: int, larger: dict[str, int] | None = None):
        self.app = app
        self.max_bytes = max_bytes
        self.larger = larger or {}

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        payload = b'{"detail":"Request body too large."}'
        max_bytes = self.larger.get(scope.get("path", ""), self.max_bytes)
        try:
            too_big = int(_scope_header(scope, b"content-length") or 0) > max_bytes
        except ValueError:
            too_big = False
        if too_big:
            await _send_plain(send, 413, payload, b"application/json")
            return

        received = 0
        started = False

        async def counting_receive():
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > max_bytes:
                    raise _BodyTooLarge()
            return message

        async def tracking_send(message):
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, counting_receive, tracking_send)
        except _BodyTooLarge:
            # Only reached when nothing below turned it into a response.
            if started:
                raise
            await _send_plain(send, 413, payload, b"application/json")


# --- Which requests are ours -------------------------------------------------
#
# The instance has no accounts: on a self-hosted install, reaching the API is
# all it takes to read every scan and rewrite the configuration. Two checks
# keep "reaching it" from being something a web page can do on the operator's
# behalf.
#
# 1. Host. With DNS rebinding, a page served from evil.example re-points that
#    name at 127.0.0.1 and becomes "same origin" as this server: the browser
#    lets it read everything. Such a request still carries Host: evil.example,
#    so answering only to our own names closes it.
# 2. Origin, on requests that change state. CORS stops a foreign page from
#    READING a response, not from SENDING a POST, so a form on any site could
#    restart the server or wipe the settings.
#
# localhost and literal IP addresses are always accepted as Host: rebinding
# needs a name the attacker controls, and an address in the Host header means
# the browser really connected to that address under that origin.
_LOCAL_HOSTNAMES = frozenset({"localhost"})
_PLAIN_HOSTNAME_RE = re.compile(r"[a-z0-9_.-]{1,253}")

# Frozen at import, like the CORS middleware that receives the same list: what
# the Settings panel later writes into settings.cors_origins must not widen
# either check on a running server.
_CORS_ORIGINS = settings.cors_origin_list


def _hostname(netloc: str) -> str:
    """Bare lowercase host of a Host header or URL authority: no port, no IPv6
    brackets, no trailing dot. Empty when there is nothing usable."""
    host = (netloc or "").strip().lower()
    if not host or "@" in host or "/" in host:
        return ""
    if host.startswith("["):
        host = host[1:].partition("]")[0]
    elif host.count(":") == 1:
        host = host.partition(":")[0]
    return host.rstrip(".")


def _is_ip_literal(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return False
    return True


@lru_cache(maxsize=16)
def _parse_host_rules(allowed_hosts: str, cors_origins: tuple[str, ...]):
    """(allow_any, declared names, declared "*." suffixes, hosts of the CORS
    origins), parsed once per distinct configuration."""
    allow_any = False
    names: set[str] = set()
    suffixes: list[str] = []
    for entry in allowed_hosts.split(","):
        entry = entry.strip().lower()
        if entry == "*":
            allow_any = True
            continue
        # Forgive a pasted URL or a port: only the host name is compared.
        if "://" in entry:
            entry = urlsplit(entry).netloc
        if entry.startswith("*."):
            suffix = _hostname(entry[2:])
            if suffix:
                suffixes.append("." + suffix)
        elif _hostname(entry):
            names.add(_hostname(entry))
    cors_hosts = {_hostname(urlsplit(o).netloc) for o in cors_origins if "://" in o}
    cors_hosts.discard("")
    return allow_any, frozenset(names), tuple(suffixes), frozenset(cors_hosts)


def _host_rules():
    # public_base_url is a server-only setting (see serve_security_txt). Where
    # it exists, the name in it is this instance's own by definition, so it is
    # read as one more ALLOWED_HOSTS entry.
    base_url = getattr(settings, "public_base_url", "") or ""
    return _parse_host_rules(f"{settings.allowed_hosts},{base_url}", tuple(_CORS_ORIGINS))


def _declared_host(host: str) -> bool:
    """True for a name the operator listed in ALLOWED_HOSTS."""
    _, names, suffixes, _ = _host_rules()
    return host in names or any(host.endswith(s) for s in suffixes)


def _host_allowed(host_header: str) -> bool:
    allow_any, _, _, cors_hosts = _host_rules()
    if allow_any:
        return True
    host = _hostname(host_header)
    if not host:
        return False
    return (host in _LOCAL_HOSTNAMES or _is_ip_literal(host)
            or host in cors_hosts or _declared_host(host))


# One line per refused name, not one per request: a misconfigured proxy would
# otherwise fill the log, and so would anyone who felt like it.
_refused_hosts_logged: set[str] = set()


class _HostGuardMiddleware:
    """Answer only to the names this instance is known by (see above)."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        raw = _scope_header(scope, b"host")
        if _host_allowed(raw):
            await self.app(scope, receive, send)
            return
        host = _hostname(raw)
        if len(_refused_hosts_logged) < 32 and host not in _refused_hosts_logged:
            _refused_hosts_logged.add(host)
            logger.warning("Refused a request for Host {!r}: not a name this instance "
                           "answers to. Set ALLOWED_HOSTS if it should be.", host[:253])
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1008})
            return
        # The name is echoed only when it is a plain host name, so the hint can
        # be copied as is; anything stranger gets a placeholder.
        shown = host if _PLAIN_HOSTNAME_RE.fullmatch(host) else "your.domain"
        named = f'"{shown}"' if shown == host else "the Host header it was sent"
        body = (
            f"Invalid Host header: this WayTrace instance does not answer to {named}. "
            f"If that is the address you reach it at (reverse proxy, custom domain), "
            f"set ALLOWED_HOSTS={shown} in .env and restart.\n"
        ).encode("utf-8")
        await _send_plain(send, 400, body, b"text/plain; charset=utf-8")


_STATE_CHANGING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


def _origin_is_ours(origin: str, host_header: str) -> bool:
    """Does this Origin header name the instance itself?"""
    try:
        parts = urlsplit(origin)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            return False
        default = 443 if parts.scheme == "https" else 80
        origin_host, origin_port = parts.hostname.rstrip("."), parts.port or default
        target = urlsplit("//" + (host_header or "").strip())
        target_host, target_port = (target.hostname or "").rstrip("."), target.port
    except ValueError:
        return False
    if origin_host == target_host:
        # Same name as the Host the request was sent to, so the port decides:
        # localhost:3000 is somebody else's page, not this server's. A Host
        # without a port may be either scheme (TLS ends at a proxy we cannot
        # see), hence the origin's own default.
        return origin_port == (target_port or default)
    # A proxy that rewrites Host (nginx does by default) hides the public name
    # from us. A name the operator declared as theirs is theirs, on the
    # standard port; anything else has to be listed in CORS_ORIGINS.
    return origin_port == default and _declared_host(origin_host)


def _cross_origin_refusal(scope) -> str | None:
    """None when the request may change state, else the origin to blame.

    Sec-Fetch-Site is the browser's own verdict and cannot be set by a page, so
    it wins when present. Older browsers only send Origin. A request carrying
    neither does not come from a web page (curl, a script: the documented way
    to drive the API) and has no victim's browser to abuse."""
    site = _scope_header(scope, b"sec-fetch-site").strip().lower()
    origin = _scope_header(scope, b"origin").strip()
    if site in ("same-origin", "none") or (not site and not origin):
        return None
    if origin and ("*" in _CORS_ORIGINS or origin in _CORS_ORIGINS):
        return None            # a cross-origin caller the operator allowed
    if not site and _origin_is_ours(origin, _scope_header(scope, b"host")):
        return None
    return origin or site


class _CrossOriginGuardMiddleware:
    """Refuse state-changing requests sent by another site's page (CSRF).

    Applied by method rather than by route so an endpoint added later cannot
    be forgotten. GET stays out of it: nothing here changes state on a GET."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope.get("method") in _STATE_CHANGING_METHODS:
            blamed = _cross_origin_refusal(scope)
            if blamed is not None:
                logger.warning("Refused a cross-origin {} {} from {!r}",
                               scope.get("method"), _loggable_path(scope.get("path", "")),
                               blamed[:200])
                body = json.dumps({"detail": {
                    "error": "cross_origin",
                    "message": "Cross-origin request refused. If the page you are on is "
                               "this instance's own address, add its host name to "
                               "ALLOWED_HOSTS. For any other address that may call the "
                               "API (another site, a non-standard port), add its origin "
                               "to CORS_ORIGINS.",
                }}).encode("utf-8")
                await _send_plain(send, 403, body, b"application/json")
                return
        await self.app(scope, receive, send)



@app.exception_handler(RequestValidationError)
async def _log_refused_request(request: Request, exc: RequestValidationError):
    # A refused request used to leave no trace: someone could fail to start a
    # scan four times and the log showed nothing. The path and the refused
    # fields are logged, never the submitted values.
    fields = sorted({".".join(str(p) for p in e.get("loc", ())[1:]) or "body" for e in exc.errors()})
    logger.info(f"[api] 422 on {request.method} {_loggable_path(request.url.path)}: {', '.join(fields)[:_LOGGED_MAX]}")
    # The exception of one of our own validators, which the answer shows as an
    # empty object: writing it out leaves a loop of references that holds the
    # request, up to 2 MB, until the garbage collector gets there.
    for e in exc.errors():
        (e.get("ctx") or {}).pop("error", None)
    try:
        return await request_validation_exception_handler(request, exc)
    except UnicodeEncodeError:
        # The answer repeats what was sent, here half a surrogate pair, which
        # UTF-8 cannot write: escaped, as it came.
        return Response(json.dumps(jsonable_encoder({"detail": exc.errors()})), status_code=422,
                        media_type="application/json")


app.add_middleware(_BodySizeLimitMiddleware, max_bytes=settings.max_request_body_bytes,
                   larger=scan_archive_router.LARGER_BODIES)
app.add_middleware(_CrossOriginGuardMiddleware)

app.add_middleware(
    CORSMiddleware,
    allow_origins=_CORS_ORIGINS,
    # No cookies, no session, no auth. leaving credentials disabled avoids
    # turning on a whole class of CORS attacks the moment someone later
    # adds a session.
    allow_credentials=False,
    allow_methods=["GET", "POST", "DELETE"],
    allow_headers=["Content-Type", "Accept"],
)


class _GZipExceptStreamMiddleware(GZipMiddleware):
    """GZipMiddleware that never sees the SSE progress stream.

    A compressor keeps bytes until it has enough of them, and an event stream
    that waits in a buffer is a progress bar that does not move. Recent
    Starlette versions skip text/event-stream on their own; the older ones this
    project still installs with do not, so the route is taken out by path."""

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope.get("path", "").endswith("/stream"):
            await self.app(scope, receive, send)
            return
        await super().__call__(scope, receive, send)


# Compress what is text: a finished report is one JSON document of several MB
# and shrinks about tenfold. Images and fonts are on Starlette's exclusion
# list, and a response that already carries a Content-Encoding, like the entry
# files below, is left alone.
#
# Inside it, the door of the sample report: it reads what the routes answer.
from services import demo as _demo
app.add_middleware(_demo.ReadOnly)
app.add_middleware(_GZipExceptStreamMiddleware, minimum_size=1024, compresslevel=6)

_STATIC_CACHE = "public, max-age=2592000"  # 30 days for icons/manifest
# The font files only ever change with a release, under a new name if the
# design does: a year, and no revalidation on reload.
_FONT_CACHE = "public, max-age=31536000, immutable"


@app.middleware("http")
async def static_asset_cache(request, call_next):
    response = await call_next(request)
    path = request.url.path
    if path.startswith("/icons/") or path in ("/favicon.ico", "/manifest.webmanifest"):
        response.headers.setdefault("Cache-Control", _STATIC_CACHE)
    elif path.startswith("/fonts/"):
        response.headers.setdefault("Cache-Control", _FONT_CACHE)
    return response


# Content-Security-Policy (HSTS / nosniff / frame-options come from the
# reverse proxy of a deployment).
# 'unsafe-inline' is required: the single-file frontend uses inline <script>,
# inline styles and inline event handlers. Even with it, the CSP blocks
# external script origins, restricts XHR to same-origin, and kills framing.
# Images come from this instance only: the favicons of a report are the
# copies its scan kept (/api/s/{url_id}/favicons/{n}), where they used to be
# loaded from web.archive.org by every reader's browser, unasked.
# Fonts are served from /fonts/, so neither style-src nor font-src names a
# third-party host any more.
_TS = ""
_CSP = (
    "default-src 'self'; "
    f"script-src 'self' 'unsafe-inline' {_TS}; "
    "style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data:; "
    "font-src 'self' data:; "
    "connect-src 'self'; "
    f"frame-src 'self' {_TS}; "
    "object-src 'none'; "
    "base-uri 'self'; "
    "form-action 'self'; "
    "frame-ancestors 'none'"
).replace("  ", " ")


# Responses that carry a url_id or a job_id, in the URL or in the body. A copy
# kept by a browser or by a cache in between outlives the scan it describes,
# and would still be served after the scan was deleted.
_TOKEN_PREFIXES = ("/s/", "/api/s/", "/api/jobs/")
_TOKEN_PATHS = ("/api/scan", "/api/local-scans", "/api/search", "/api/import", "/api/my/keys")


@app.middleware("http")
async def security_headers(request, call_next):
    response = await call_next(request)
    response.headers.setdefault("Content-Security-Policy", _CSP)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    # Anything addressed by a url_id is reached by holding the link, and the
    # link is the credential. Set here rather than per route so an endpoint
    # added later under /s/ cannot be forgotten.
    path = request.url.path
    if path.startswith("/s/") or path.startswith("/api/s/"):
        response.headers.setdefault("X-Robots-Tag", "noindex, nofollow, noarchive")
        # A page reached through a scan link tells the sites it links to
        # nothing at all, not even which instance the reader came from.
        response.headers.setdefault("Referrer-Policy", "no-referrer")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    if path.startswith(_TOKEN_PREFIXES) or path in _TOKEN_PATHS:
        # setdefault: the SSE stream sets its own no-cache and keeps it.
        response.headers.setdefault("Cache-Control", "no-store")
    return response


# Outermost on purpose: added last, so it runs before everything above and a
# request for a name that is not ours never reaches CORS, a route or a file.
app.add_middleware(_HostGuardMiddleware)


app.include_router(scan.router)
app.include_router(health.router)
app.include_router(public_router.router)
app.include_router(crossscan_router.router)
app.include_router(changes.router)
app.include_router(watched.router)
app.include_router(site_files_router.router)
app.include_router(scan_archive_router.router)
from routers import demo as demo_router
app.include_router(demo_router.router)
from routers import selfhost_config as selfhost_config_router
app.include_router(selfhost_config_router.router)

FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"

# Static assets (favicons, web app manifest, OG images)
from fastapi.staticfiles import StaticFiles as _StaticFiles
if (FRONTEND_DIR / "icons").is_dir():
    app.mount("/icons", _StaticFiles(directory=str(FRONTEND_DIR / "icons")), name="icons")
# Inter and Geist Mono, shipped with the app so no page load reaches a
# font CDN (see _FONT_CACHE for how long a browser keeps them). Python 3.12
# has no MIME type for woff2: unregistered, the files go out as
# application/octet-stream and the gzip middleware recompresses them for nothing.
mimetypes.add_type("font/woff2", ".woff2")
if (FRONTEND_DIR / "fonts").is_dir():
    app.mount("/fonts", _StaticFiles(directory=str(FRONTEND_DIR / "fonts")), name="fonts")


@app.get("/favicon.ico", include_in_schema=False)
async def serve_favicon():
    return FileResponse(FRONTEND_DIR / "icons" / "favicon.ico", media_type="image/x-icon")


@app.get("/manifest.webmanifest", include_in_schema=False)
async def serve_manifest():
    return FileResponse(
        FRONTEND_DIR / "manifest.webmanifest",
        media_type="application/manifest+json",
    )


@app.get("/robots.txt", include_in_schema=False)
async def serve_robots():
    robots = FRONTEND_DIR / "robots.txt"
    body = robots.read_text(encoding="utf-8") if robots.exists() \
        else "User-agent: *\nAllow: /\n"
    return PlainTextResponse(body, media_type="text/plain")


# RFC 9116. Built here rather than shipped as a file for two reasons. The
# address belongs to whoever runs the instance, and a file in the tree would
# hand this one's mailbox to every self-hosted copy, which is the mistake the
# legal page already made once. And Expires is mandatory and must stay under a
# year out, so a literal date is a quiet time bomb: computing it per request
# means the file cannot go stale on a service nobody is watching.
#
# No contact configured, no file. An instance with nowhere to route a report
# should say so with a 404 rather than publish an empty promise.
_SECURITY_TXT_TTL_DAYS = 180


@app.get("/.well-known/security.txt", include_in_schema=False)
@app.get("/security.txt", include_in_schema=False)
async def serve_security_txt():
    # Control characters dropped: the contact is editable from the Settings
    # panel, and a line break in it would add a field of its own to the file.
    contact = re.sub(r"[\x00-\x1f\x7f]", "", settings.operator_contact or "").strip()
    if not contact:
        raise HTTPException(status_code=404)
    # A bare address is the common case; anything with a scheme is already a URI.
    uri = contact if "://" in contact or contact.startswith("mailto:") \
        else f"mailto:{contact}"
    expires = (datetime.now(timezone.utc)
               + timedelta(days=_SECURITY_TXT_TTL_DAYS)).strftime("%Y-%m-%dT%H:%M:%SZ")
    # public_base_url is a server-only setting and does not exist in the
    # generated tree, so reading it as an attribute would 500 on exactly the
    # self-hosted install that bothered to configure a contact.
    base = (getattr(settings, "public_base_url", "") or "").rstrip("/")
    lines = [
        # Whoever runs this instance is not the author of WayTrace: nothing is
        # said here in their name.
        "# This is an instance of WayTrace, run by the contact below.",
        "#",
        "# Before testing it actively, write first to agree a scope: the scans",
        "# on this server belong to the people who ran them.",
        "# A flaw in WayTrace itself goes to the project (see Policy).",
        f"Contact: {uri}",
        f"Expires: {expires}",
        "Preferred-Languages: en, fr",
        "Policy: https://github.com/thomashousset/WayTrace/blob/main/SECURITY.md",
    ]
    if base:
        lines.append(f"Canonical: {base}/.well-known/security.txt")
    return PlainTextResponse("\n".join(lines) + "\n",
                             media_type="text/plain; charset=utf-8")


# Entry assets must revalidate on every load. Without this, browsers apply
# heuristic freshness and keep serving a stale styles.css/app.js for days
# after a deploy. "no-cache" means "ask first", and the answer has to be a
# real 304: FileResponse sends an ETag but never compares it, so every load
# used to transfer all three files again, uncompressed (540 KB).
_REVALIDATE = "no-cache"

# path -> ((mtime_ns, size), raw bytes, gzipped bytes, content hash, mtime).
# Keyed on the file's stat, so an edit is picked up on the next request (the
# dev compose file mounts frontend/ live) and nothing is hashed or compressed
# twice in between.
_entry_files: dict[Path, tuple] = {}


def _entry_file(path: Path) -> tuple[bytes, bytes, str, float]:
    st = path.stat()
    signature = (st.st_mtime_ns, st.st_size)
    cached = _entry_files.get(path)
    if cached is None or cached[0] != signature:
        raw = path.read_bytes()
        cached = (signature, raw, gzip.compress(raw, 6, mtime=0),
                  hashlib.sha256(raw).hexdigest()[:32], st.st_mtime)
        _entry_files[path] = cached
    return cached[1:]


def _not_modified(request: Request, etag: str, mtime: float | None) -> bool:
    """RFC 9110 13.1: If-None-Match decides alone when it is present; the date
    is only consulted for a client that sent no validator."""
    if_none_match = request.headers.get("if-none-match")
    if if_none_match is not None:
        tags = [t.strip().removeprefix("W/") for t in if_none_match.split(",")]
        return "*" in tags or etag in tags
    since = request.headers.get("if-modified-since")
    if since and mtime is not None:
        try:
            return int(mtime) <= parsedate_to_datetime(since).timestamp()
        except (TypeError, ValueError):
            return False
    return False


def _entry_response(request: Request, raw: bytes, gzipped: bytes, digest: str,
                    mtime: float | None, media_type: str,
                    cache_control: str = _REVALIDATE) -> Response:
    """One of the three entry files, or a 304 when the browser already has it.

    The ETag is a hash of the bytes sent, so it is a strong one, and the
    compressed variant carries its own (same resource, different bytes)."""
    use_gzip = "gzip" in request.headers.get("accept-encoding", "")
    etag = f'"{digest}-gzip"' if use_gzip else f'"{digest}"'
    headers = {"Cache-Control": cache_control, "ETag": etag, "Vary": "Accept-Encoding"}
    if mtime is not None:
        headers["Last-Modified"] = formatdate(mtime, usegmt=True)
    if _not_modified(request, etag, mtime):
        return Response(status_code=304, headers=headers)
    if use_gzip:
        headers["Content-Encoding"] = "gzip"
    return Response(gzipped if use_gzip else raw, media_type=media_type, headers=headers)


@app.get("/styles.css", include_in_schema=False)
async def serve_styles(request: Request):
    return _entry_response(request, *_entry_file(FRONTEND_DIR / "styles.css"), "text/css")


@app.get("/app.js", include_in_schema=False)
async def serve_app_js(request: Request):
    return _entry_response(request, *_entry_file(FRONTEND_DIR / "app.js"), "text/javascript")


# What app.js is built on, loaded before it, revalidated and compressed like it:
# the reader's display (first, so that a report is drawn with it), what is
# different in the sample report, the hints of a report,
# the drawing of the strata, the bars per year, the language of the search
# field, the drawings outside a report, the pivots, the case file the reader
# keeps in the browser, the eras of a site, what the scans have in common, the
# exports made from the case file, the history of its pages, the cards and their
# view, the terms the reader watches and where they are found, the files of a
# site, the scan kept in a file.
def _serve_module(name: str):
    async def serve(request: Request):
        return _entry_response(request, *_entry_file(FRONTEND_DIR / name), "text/javascript")
    return serve


for _name in ("display.js", "demo.js", "hints.js", "strata.js", "years.js", "query.js", "scenes.js",
              "pivots.js", "casefile.js", "eras.js", "crossscan.js", "caseexport.js", "pagehistory.js",
              "cards.js", "cardview.js", "terms.js", "watch.js", "sitefiles.js", "scanarchive.js"):
    app.get(f"/{_name}", include_in_schema=False)(_serve_module(_name))


# index.html is read once at import; each request re-injects the instance
# defaults so the boot script can apply the default theme/name BEFORE paint
# (no FOUC). Kept as raw text so the injection is a single cheap str.replace.
_INDEX_HTML = (FRONTEND_DIR / "index.html").read_text(encoding="utf-8")
_INDEX_PLACEHOLDER = "<!--WT_DEFAULTS-->"


@lru_cache(maxsize=4)
def _index_with(blob: str) -> tuple[bytes, bytes, str, None]:
    """index.html with the defaults blob in place, in the shape _entry_file
    returns. No modification date: this page changes with a setting, not with
    a file, so only its ETag can say whether a browser's copy is current."""
    raw = _INDEX_HTML.replace(_INDEX_PLACEHOLDER, blob).encode("utf-8")
    return raw, gzip.compress(raw, 6, mtime=0), hashlib.sha256(raw).hexdigest()[:32], None


def _serve_index(request: Request, cache_control: str = _REVALIDATE):
    """Serve index.html. When there are no instance defaults to inject (hosted,
    or a self-host install that set none) the file is served as it is on disk,
    byte-identical. A self-host instance WITH a default theme or name gets the
    injected copy; both answer a conditional GET with a 304."""
    html_type = "text/html; charset=utf-8"
    if not (settings.config_panel_enabled and (settings.default_theme or settings.instance_name)):
        return _entry_response(request, *_entry_file(FRONTEND_DIR / "index.html"),
                               html_type, cache_control)
    payload = json.dumps({"theme": settings.default_theme, "name": settings.instance_name})
    # json.dumps escapes quotes/backslashes but NOT "</script>" or the JS line
    # separators U+2028/U+2029, so an instance_name containing those could break
    # out of the inline <script>. Neutralise them (standard safe-JSON-in-HTML
    # escaping) so a self-set name can never inject.
    payload = (payload.replace("<", "\\u003c").replace(">", "\\u003e")
                      .replace(chr(0x2028), "\\u2028").replace(chr(0x2029), "\\u2029"))
    blob = f"<script>window.__WT_DEFAULTS__={payload}</script>"
    return _entry_response(request, *_index_with(blob), html_type, cache_control)


@app.get("/", include_in_schema=False)
async def serve_frontend(request: Request):
    return _serve_index(request)


# Direct share URLs like https://waytrace.org/s/abc123 (no hash fragment)
# need to serve index.html so the JS router can promote the pathname into
# its #/s/{url_id} hash route on boot. Without this, pasted/email-stripped
# links return 404 and the scan is unreachable.
#
# no-store, unlike "/": the URL itself is the credential here, and a cached
# entry is a copy of it that outlives the tab.
@app.get("/s/{url_id}", include_in_schema=False)
async def serve_scan_view(url_id: str, request: Request):
    return _serve_index(request, cache_control="no-store")


# An address that is not ours, opened in a browser: the page, which shows its
# "Page not found", with a 404. It used to be {"detail":"Not Found"}. The API
# keeps its JSON, and an image or a font that is missing gets no page.
_NO_PAGE_PREFIXES = ("/api/", "/icons/", "/fonts/")


@app.exception_handler(StarletteHTTPException)
async def _not_found_page(request: Request, exc: StarletteHTTPException):
    path = request.url.path
    if (exc.status_code == 404 and request.method in ("GET", "HEAD") and path != "/api"
            and not path.startswith(_NO_PAGE_PREFIXES)
            and "text/html" in request.headers.get("accept", "")):
        page = _serve_index(request, cache_control="no-store")
        page.status_code = 404
        return page
    return await http_exception_handler(request, exc)


# HEAD where GET is served, outside the API. FastAPI adds it to no route, and
# a link checker or a crawler that only asks HEAD was answered 405 on the
# home page, robots.txt or a report link. The headers of the GET are sent,
# without the body. The routes of an included router stay in it, behind its
# prefix (FastAPI 0.142): the captures of the sample report are among them.
for _route in app.routes:
    _included = getattr(_route, "original_router", None)
    _prefix = _route.include_context.prefix if _included is not None else ""
    for _page in _included.routes if _included is not None else [_route]:
        if (isinstance(_page, APIRoute) and "GET" in _page.methods
                and not (_prefix + _page.path).startswith("/api/")):
            _page.methods.add("HEAD")
