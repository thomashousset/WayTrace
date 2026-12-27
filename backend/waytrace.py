"""WayTrace without the web interface: from a terminal, or from a script.

    cd backend && python -m waytrace scan example.com > example.jsonl
    docker compose run --rm -T waytrace python -m waytrace scan example.com > example.jsonl

This runs the server's own code in this process, not a copy of it. A scan is
the same run_scan the queue starts: same capture index query, same selection,
same downloads under the same rate governor, pauses and circuit breaker, same
extraction. It reads the same settings (.env, then the values saved on the
Settings page, which the server applies at start) and it is saved in the same
database (DATABASE_URL), where the web interface lists it.

Nothing here can make a scan go faster than those settings say: there is no
option for the rate, the concurrency or the delays; one process runs one scan
at a time; and two processes on one machine take turns (_archive_turn), since
each would otherwise run its own governor and archive.org would see the sum.

From Python, with backend/ on the import path:

    import waytrace
    report = waytrace.scan_domain_sync("example.com", depth="quick")
    for line in waytrace.jsonl_lines(report):
        ...

The report is the document GET /api/s/{url_id}/export.json serves, and
docs/SCHEMA.md describes it field by field, with the JSON Lines format.
"""
from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import os
import re
import signal
import sqlite3
import sys
import tempfile
import textwrap
import time
import traceback
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Iterator
from urllib.parse import urlparse

# What the process returns. Documented in the help below and in docs/SCHEMA.md.
EXIT_OK = 0           # the report is complete
EXIT_FAILED = 1       # the scan failed (its time limit, an unexpected error)
EXIT_USAGE = 2        # invalid input: a domain, a date, an option, a file
EXIT_PARTIAL = 3      # a report was written, it covers part of the selection
EXIT_REFUSED = 4      # archive.org does not serve this domain
EXIT_UNAVAILABLE = 5  # archive.org did not answer, or asks this machine to wait
EXIT_INTERRUPTED = 130  # Ctrl-C (143 for SIGTERM: 128 plus the signal number)

FORMATS = ("json", "jsonl", "csv", "html")
# A saved scan whole, to be kept or imported elsewhere (services/scan_archive.py).
ARCHIVE = "waytrace"


class WayTraceError(Exception):
    """A scan, a preflight or an export that could not give its result.

    `code` is the failure code the server records (meta.error), or one of
    this module's own: invalid_input, interrupted, not_saved."""
    exit_code = EXIT_FAILED

    def __init__(self, message: str, code: str = "unexpected", detail: str | None = None):
        super().__init__(message)
        self.message = message
        self.code = code
        self.detail = detail


class InvalidInput(WayTraceError, ValueError):
    exit_code = EXIT_USAGE

    def __init__(self, message: str):
        super().__init__(message, "invalid_input")


class DomainRefused(WayTraceError):
    exit_code = EXIT_REFUSED


class ArchiveUnavailable(WayTraceError):
    exit_code = EXIT_UNAVAILABLE


class ScanFailed(WayTraceError):
    exit_code = EXIT_FAILED


class ScanInterrupted(WayTraceError):
    exit_code = EXIT_INTERRUPTED


# Failure codes of the server (routers/scan.py classify_failure) by kind.
_REFUSED_CODES = {"cdx_refused"}
_UNAVAILABLE_CODES = {"archive_paused", "cdx_timeout", "cdx_error", "cdx_malformed", "tls_untrusted",
                      "network_unreachable"}

_PAGE_STEP_RE = re.compile(r"^Scraping page ([0-9]+)/([0-9]+)")


# ---------------------------------------------------------------------------
# Input
# ---------------------------------------------------------------------------

def _scan_request(domain: str, *, depth=None, cap=None, date_from=None, date_to=None,
                  categories=None, exclude_keywords=None, include_subdomains=None,
                  exclude_subdomains=None, site_files=False):
    """(domain, ScanConfig or None, host filter or None), validated by the
    models the API validates its requests with. InvalidInput otherwise."""
    from pydantic import ValidationError

    from models import JobCreate
    from services.extractor import ALL_CATEGORIES

    options = {k: v for k, v in {
        "depth": depth, "cap": cap, "date_from": date_from, "date_to": date_to,
        "categories": list(categories) if categories else None,
        "exclude_keywords": list(exclude_keywords) if exclude_keywords else None,
        "site_files": True if site_files else None,
    }.items() if v is not None}
    if options.get("categories"):
        unknown = [c for c in options["categories"] if c not in ALL_CATEGORIES]
        if unknown:
            raise InvalidInput(f"unknown categories: {', '.join(unknown)} "
                               "(the list: python -m waytrace categories)")
    try:
        job = JobCreate(domain=domain, config=options or None)
    except ValidationError as exc:
        first = exc.errors()[0]
        where = ".".join(str(p) for p in first.get("loc", ()) if p != "config")
        # A check of the options together (the date range) names no field.
        said = first.get("msg", "invalid value").replace("Value error, ", "")
        raise InvalidInput(f"{where}: {said}" if where else said) from None
    hosts = _host_filter(job.domain, include_subdomains or (), exclude_subdomains or ())
    return job.domain, job.config, hosts


def _bare_host(host: str) -> str:
    host = (host or "").strip().lower().rstrip(".")
    return host[4:] if host.startswith("www.") else host


def _host_filter(domain: str, include, exclude) -> Callable[[str], bool] | None:
    """Which capture URLs a scan keeps, from --include-subdomain and
    --exclude-subdomain. A name matches that host exactly (www. ignored, as
    the domain itself is written without it); "*.name" matches every host
    below name. None when neither option is given."""
    if not include and not exclude:
        return None

    def parse(raw: str) -> tuple[str, bool]:
        text = raw.strip().lower()
        below = text.startswith("*.")
        host = _bare_host(text[2:] if below else text)
        if not host or not (host == domain or host.endswith("." + domain)):
            raise InvalidInput(f"{raw!r} is not {domain} or one of its subdomains")
        return host, below

    inc = [parse(h) for h in include]
    exc = [parse(h) for h in exclude]

    def matches(host: str, rule: tuple[str, bool]) -> bool:
        name, below = rule
        return host.endswith("." + name) if below else host == name

    def keep(url: str) -> bool:
        try:
            host = _bare_host(urlparse(url or "").hostname or "")
        except ValueError:
            return False
        if inc and not any(matches(host, r) for r in inc):
            return False
        return not any(matches(host, r) for r in exc)

    return keep


# ---------------------------------------------------------------------------
# What surrounds a scan: one at a time, the settings, the database
# ---------------------------------------------------------------------------

_busy = {"now": False}


@contextlib.asynccontextmanager
async def _one_at_a_time():
    """One conversation with archive.org per process, scan or preflight."""
    if _busy["now"]:
        raise RuntimeError("WayTrace runs one scan or preflight at a time in a process; "
                           "wait for the one in progress to end")
    _busy["now"] = True
    try:
        yield
    finally:
        _busy["now"] = False


def _database_path() -> Path:
    from config import settings
    return Path(settings.database_url).expanduser()


@contextlib.asynccontextmanager
async def _archive_turn(emit):
    """Wait for this machine's turn to talk to archive.org.

    Each process has its own rate governor and circuit breaker, so two
    commands, or a command and a server, started side by side would each send
    at the full rate. They take turns on the file lock of
    services/archive_lock.py, which the server takes too, released when the
    process ends, however it ends. One command runs one scan, so inside this
    process the turn is never shared with another scan."""
    from services.archive_lock import archive_turn

    def _told(holder, lock):
        emit({"event": "waiting", "holder": holder, "lock": lock})

    async with archive_turn(on_wait=_told):
        yield


def _peek(path: Path) -> dict:
    """What the configured database says, read without writing anything: the
    latest archive.org incidents that should stop this machine for a while,
    and the scans recorded as queued or running.

    A process does not see another's circuit breaker. The incident log
    (services/archive_events.py) is what the server and every command share,
    so a refusal the server met ten minutes ago still holds this command
    back. The windows are the server's own: a refused connection stays
    relevant until ARCHIVE_HARD_STREAK_RESET seconds have passed without
    another, a run of refusing answers (http_block) for at least the pause it
    opened, a 429 for ARCHIVE_HARD_COOLDOWN_BASE seconds."""
    from config import settings
    from services.archive_health import _REFUSED_COOLDOWN

    out = {"trouble": None, "scans_in_flight": 0}
    if not path.is_file():
        return out
    try:
        con = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)
    except sqlite3.Error:
        return out
    now = datetime.now(timezone.utc)
    try:
        for kind, seconds in (("conn_refused", settings.archive_hard_streak_reset),
                              ("http_block", max(_REFUSED_COOLDOWN, settings.archive_hard_streak_reset)),
                              ("http_429", settings.archive_hard_cooldown_base)):
            since = (now - timedelta(seconds=seconds)).strftime("%Y-%m-%dT%H:%M:%S")
            row = con.execute("SELECT MAX(occurred_at) FROM archive_events WHERE kind = ? AND occurred_at >= ?",
                              (kind, since)).fetchone()
            if row and row[0]:
                at = datetime.strptime(row[0][:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc)
                out["trouble"] = {"kind": kind, "at": at, "until": at + timedelta(seconds=seconds)}
                break
    except (sqlite3.Error, ValueError):
        pass
    try:
        row = con.execute("SELECT COUNT(*) FROM jobs WHERE status IN ('queued', 'running') "
                          "AND job_id IS NOT NULL AND expires_at > ?",
                          (now.strftime("%Y-%m-%dT%H:%M:%SZ"),)).fetchone()
        out["scans_in_flight"] = int(row[0]) if row else 0
    except sqlite3.Error:
        pass
    finally:
        con.close()
    return out


def _check_machine(emit) -> None:
    seen = _peek(_database_path())
    trouble = seen["trouble"]
    if trouble:
        what = ("refused a connection from this machine" if trouble["kind"] == "conn_refused"
                else "refused several pages in a row to this machine" if trouble["kind"] == "http_block"
                else "asked this machine to slow down (HTTP 429)")
        raise ArchiveUnavailable(
            f"archive.org {what} at {trouble['at']:%H:%M} UTC (recorded in this instance's database). "
            f"Try again after {trouble['until']:%H:%M} UTC.", "archive_paused")
    if seen["scans_in_flight"]:
        emit({"event": "scans_in_flight", "count": seen["scans_in_flight"]})


# Where a WayTrace server of this machine answers, for _check_local_server.
# WAYTRACE_SERVER_URL changes it, "off" turns the check off (the test suite
# does). Only a loopback address is ever asked.
_LOCAL_SERVER_URL = "http://127.0.0.1:8000"
_LOOPBACK_HOSTS = ("127.0.0.1", "localhost", "::1")


def _probe_local_server(url: str) -> dict | None:
    """What a WayTrace server at `url` says of itself (/api/health), or None
    when nothing that looks like one answers there within half a second."""
    import urllib.request
    try:
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https") or parsed.hostname not in _LOOPBACK_HOSTS:
            return None
        # No proxy from the environment: the question is about this machine.
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(url.rstrip("/") + "/api/health", timeout=0.5) as resp:
            data = json.loads(resp.read(65536))
    except Exception:
        return None
    if not isinstance(data, dict) or "active_jobs" not in data or "version" not in data:
        return None
    return data


async def _check_local_server(emit) -> None:
    """Say so when a WayTrace server of this machine works in another
    database than this command. The two take turns with archive.org on the
    lock beside the database and on one in the temporary directory
    (services/archive_lock.py). A server in Docker has neither in common
    with a command run from the sources on the host: its database is in the
    /data volume, its temporary directory its own. Both would then send at
    their full rate, from the same address. Nothing is held back here: two
    processes of one user outside containers still share the second lock,
    and a server that is idle sends nothing."""
    url = os.environ.get("WAYTRACE_SERVER_URL", _LOCAL_SERVER_URL).strip()
    if not url or url.lower() == "off":
        return
    seen = await asyncio.to_thread(_probe_local_server, url)
    if seen is None:
        return
    from services import identity
    if seen.get("instance") and seen.get("instance") == identity.fingerprint(await identity.get_instance_id()):
        return
    emit({"event": "local_server", "url": url, "version": seen.get("version"),
          "active_jobs": seen.get("active_jobs")})


@contextlib.asynccontextmanager
async def _database(save: bool):
    """The configured database, or, with save=False, a scratch one deleted on
    the way out. The scratch one starts with the configured one's app_state
    (read only): the settings saved on the Settings page, and the instance id
    archive.org knows this instance by, which must not change from one run to
    the next (services/identity.py).

    The incidents met with archive.org (a refusal, a 429) still go to the
    configured database when there is one, without the domain: written to
    the scratch one, they were lost to the next command and to the server,
    which read them before sending anything."""
    import db
    from services import archive_events

    real = _database_path()
    previous = db._db_path
    if save:
        real.parent.mkdir(parents=True, exist_ok=True)
        await db.init_db(str(real))
        yield str(real)
        return
    with tempfile.TemporaryDirectory(prefix="waytrace-nosave-") as scratch:
        path = os.path.join(scratch, "waytrace.db")
        await db.init_db(path)
        if real.is_file():
            archive_events.log_to(str(real))
        try:
            for key, value in await asyncio.to_thread(_read_app_state, real):
                await db.set_app_state(key, value)
            yield path
        finally:
            archive_events.log_to(None)
            if previous:
                await db.init_db(previous)
            elif db._anchor is not None:
                # The connection init_db keeps open on the scratch file.
                with contextlib.suppress(Exception):
                    await db._anchor.close()
                db._anchor = None
                db._db_path = None


def _read_app_state(path: Path) -> list[tuple[str, str]]:
    if not path.is_file():
        return []
    try:
        con = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)
        try:
            return [(k, v) for k, v in con.execute("SELECT key, value FROM app_state") if v is not None]
        finally:
            con.close()
    except sqlite3.Error:
        return []


async def _apply_saved_settings() -> None:
    """The values saved on the Settings page, as the server applies them when
    it starts. Without this a command would run with the .env values while
    the instance's operator had lowered the rate."""
    from services import runtime_config
    await runtime_config.load_overrides()


def _check_categories(config, emit) -> None:
    """Refuse a scan that would search no category, before anything is asked
    of archive.org, and say which of those asked for are left out. The scan
    drops them without a word (services/scan_scope.py): a category that is
    switched off on this instance, or a name in DEFAULT_CATEGORIES that is
    none. The report then said "0 findings" where nothing had been looked for."""
    from routers.scan import resolve_categories
    from services.extractor import registry
    from services.scan_scope import categories_searched
    asked = resolve_categories(config)
    if asked is None:
        return
    run = categories_searched(asked)
    left = [name for name in asked if name not in run]
    if not left:
        return
    unknown = [name for name in left if name not in registry.names()]
    off = [name for name in left if name not in unknown]
    why = []
    if off:
        why.append(f"{', '.join(off)} (switched off on this instance"
                   + ("; PERSONAL_DATA_CATEGORIES=1 turns on the personal-data ones"
                      if set(off) & registry.personal() else "") + ")")
    if unknown:
        why.append(f"{', '.join(unknown)} (in DEFAULT_CATEGORIES, not a category: "
                   "python -m waytrace categories lists them)")
    if not run:
        raise InvalidInput("no category would be searched: " + ", ".join(why))
    emit({"event": "categories_left_out", "reasons": why})


def _fresh_store_lock() -> None:
    # The job store's lock is created at import. An asyncio lock that once had
    # to wait belongs to the loop it waited on, and a second asyncio.run in
    # the same process would find it bound to a closed loop. With no job in
    # the store, nothing can be holding it.
    from store import store
    if not store._jobs:
        store._lock = asyncio.Lock()


def _failure(exc: BaseException) -> WayTraceError:
    """The server's reading of an exception, as one of this module's."""
    from routers.scan import classify_failure
    code, message = classify_failure(exc)
    if code in _REFUSED_CODES:
        return DomainRefused(message, code)
    if code in _UNAVAILABLE_CODES:
        return ArchiveUnavailable(message, code)
    return ScanFailed(message, code, f"{type(exc).__name__}: {exc}"[:300])


def _failure_from_meta(meta: dict) -> WayTraceError:
    from config import settings
    from routers.scan import _FAILURE_SIGNATURES
    code = meta.get("error") or "unexpected"
    messages = {c: m for c, _, m in _FAILURE_SIGNATURES}
    messages["scan_timeout"] = (f"The scan passed {settings.scan_timeout_seconds // 60} minutes "
                                "(SCAN_TIMEOUT_SECONDS) and was stopped.")
    detail = meta.get("error_detail")
    message = messages.get(code) or (f"The scan failed ({code})." + (f" {detail}" if detail else ""))
    if code in _REFUSED_CODES:
        return DomainRefused(message, code, detail)
    if code in _UNAVAILABLE_CODES:
        return ArchiveUnavailable(message, code, detail)
    return ScanFailed(message, code, detail)


def _emitter(on_event):
    def emit(event: dict) -> None:
        if on_event is not None:
            try:
                on_event(event)
            except Exception:   # a progress display must never cost the scan
                pass
    return emit


def _report_from_row(row: dict, url_id: str | None) -> dict:
    from routers.public import _capture_table, _public_meta
    from services.export_formats import make_report
    raw = row.get("results")
    report = make_report(
        domain=row.get("domain"), url_id=url_id, completed_at=row.get("completed_at"),
        meta=_public_meta(row.get("meta")), results=json.loads(raw) if raw else None,
        pages=_capture_table(row),
    )
    return report


# ---------------------------------------------------------------------------
# Following a scan, and stopping its download
# ---------------------------------------------------------------------------

def _download_tasks() -> list[asyncio.Task]:
    """The page downloads of the scan running in this process: the fetch_one
    tasks of services/scraper.py, found by the code they run."""
    from services import scraper
    target = os.path.abspath(scraper.__file__)
    found = []
    for task in asyncio.all_tasks():
        code = getattr(task.get_coro(), "cr_code", None)
        if (code is not None and code.co_name == "fetch_one" and not task.done()
                and os.path.abspath(code.co_filename) == target):
            found.append(task)
    return found


async def _follow(job_id: str, task: asyncio.Task, emit, stop: asyncio.Event | None, state: dict) -> None:
    """Turn what the job store and the governor say into events, four times
    a second, and carry out a stop request.

    Stopping cancels the page downloads still waiting or in flight. That is
    what the scraper does itself at its deadline (scraper._collect): the scan
    then goes on with the pages it has, extracts and saves them, and records
    that it covers part of its selection (truncation_reason "incomplete").
    Before the download has started there is nothing to keep, and the scan is
    cancelled the way the interface cancels one."""
    from services import archive_health, archive_rate
    from store import store

    last_step = None
    last_findings = None
    pauses = archive_rate.counters()
    pauses = (pauses["pauses"], pauses["paused_seconds"])
    breaker_open = archive_health.is_open()
    while not task.done():
        job = await store.get_job(job_id)
        if job is not None:
            step = job.get("step") or ""
            counts = job.get("live_counts") or {}
            findings = sum(counts.values()) if isinstance(counts, dict) else 0
            page = _PAGE_STEP_RE.match(step)
            if step != last_step or findings != last_findings:
                if page:
                    emit({"event": "pages", "done": int(page.group(1)), "total": int(page.group(2)),
                          "findings": findings})
                elif step != last_step:
                    emit({"event": "step", "step": step})
                last_step, last_findings = step, findings
            state["phase"] = ("download" if step.startswith("Scraping")
                              else "after" if step.startswith(("Extracting", "Scan complete")) else "before")
        counted = archive_rate.counters()
        if counted["pauses"] > pauses[0]:
            # The time the new pause added to the hold, as the governor counts it.
            emit({"event": "pause", "seconds": round(counted["paused_seconds"] - pauses[1], 1)})
            pauses = (counted["pauses"], counted["paused_seconds"])
        if archive_health.is_open() != breaker_open:
            breaker_open = not breaker_open
            if breaker_open:
                emit({"event": "breaker", "seconds": archive_health.seconds_remaining(),
                      "blocked": archive_health.is_hard_block()})
        if stop is not None and stop.is_set():
            phase = state.get("phase", "before")
            if not state.get("stopping"):
                state["stopping"] = True
                emit({"event": "stopping", "phase": phase})
                # Whatever the phase: no favicon is asked for after a stop.
                await store.update_job(job_id, stop_requested=True)
            if phase == "before" and not state.get("cancelled"):
                state["cancelled"] = True
                await store.cancel_job(job_id)
            elif phase == "download":
                downloads = _download_tasks()
                for download in downloads:
                    download.cancel()
                state["cancelled_downloads"] = state.get("cancelled_downloads", 0) + len(downloads)
                # Nothing ever found to cancel, two seconds on, while the step
                # still says the download runs: a scraper this function does
                # not know (a test double). Said, rather than seeming to stop.
                # Once some were cancelled the step may say "Scraping" a while
                # longer, while the pages already downloaded are read.
                if not state["cancelled_downloads"]:
                    state["idle"] = state.get("idle", 0) + 1
                    if state["idle"] == 8:
                        emit({"event": "stop_unavailable"})
        await asyncio.wait({task}, timeout=0.25)


# ---------------------------------------------------------------------------
# The library
# ---------------------------------------------------------------------------

async def scan_domain(domain: str, *, depth: str | None = None, cap: int | None = None,
                      date_from: str | None = None, date_to: str | None = None,
                      categories: list[str] | None = None, exclude_keywords: list[str] | None = None,
                      include_subdomains: list[str] | None = None,
                      exclude_subdomains: list[str] | None = None,
                      site_files: bool = False,
                      force: bool = False, save: bool = True,
                      on_event: Callable[[dict], None] | None = None,
                      stop: asyncio.Event | None = None) -> dict:
    """Scan a domain and return its report (the export.json document).

    depth: "quick" (500 pages at most), "standard" (the default) or "full"
    (the same thing: every distinct capture, up to the instance ceiling),
    "max" (identical captures too). The interface picks its pages itself, so
    its depths read fewer. cap: most pages to download. date_from, date_to: "YYYY-MM".
    categories: names from ALL_CATEGORIES, all of them by default (or the
    instance default). exclude_keywords: drop capture URLs containing one of
    these. include_subdomains, exclude_subdomains: host names ("*.name" for
    every host below name); with either, the pages are chosen from the
    capture index here, by the server's own selection, and handed to the scan.

    site_files: read the scripts, robots.txt, sitemaps, security.txt and ads.txt
    of the site too, in place of as many pages: the number of requests does not
    change.

    force: scan again even though a recent scan of the domain is saved (by
    default that one is returned, as the server does). save: False writes
    nothing to the database (a scratch one is used and deleted).

    on_event(dict) is called with progress events ("event": "step", "pages",
    "pause", "breaker", "waiting", "reused", "stopping", ...). Setting `stop`
    ends the download early and returns what was found; cancelling the
    coroutine cancels the scan and keeps nothing.

    Raises InvalidInput, DomainRefused, ArchiveUnavailable, ScanFailed, or
    ScanInterrupted (stopped before any page was downloaded)."""
    emit = _emitter(on_event)
    domain, config, hosts = _scan_request(
        domain, depth=depth, cap=cap, date_from=date_from, date_to=date_to, categories=categories,
        exclude_keywords=exclude_keywords, include_subdomains=include_subdomains,
        exclude_subdomains=exclude_subdomains, site_files=site_files)
    async with _one_at_a_time():
        async with _archive_turn(emit):
            async with _database(save):
                await _apply_saved_settings()
                _check_categories(config, emit)
                _fresh_store_lock()
                from routers.scan import _apply_hosted_ceiling
                if save and not force and hosts is None and not site_files:
                    reused = await _recent_scan(domain, _apply_hosted_ceiling(config, None)[0])
                    if reused is not None:
                        report, same = reused
                        meta = report.get("meta") or {}
                        emit({"event": "reused", "url_id": report["url_id"], "same_options": same,
                              "completed_at": report.get("completed_at"),
                              "pages": meta.get("pages_scraped"),
                              "period": [meta.get("date_first_seen"), meta.get("date_last_seen")]})
                        return report
                _check_machine(emit)
                await _check_local_server(emit)
                from services import archive_health
                if archive_health.is_open():
                    raise ArchiveUnavailable(archive_health.status()["message"], "archive_paused")
                selected = await _select_by_host(domain, config, hosts, emit) if hosts else None
                config, selected = _apply_hosted_ceiling(config, selected)
                return await _run(domain, config, selected, save, emit, stop)


async def _recent_scan(domain: str, config) -> tuple[dict, bool] | None:
    """The scan the server would hand back instead of scanning again: the
    latest completed one of this domain still kept (db.find_recent_scan_for_domain),
    and whether it was made with the options asked for now. The server hands
    it back whatever its options were; so does this, but it says so, since a
    quick or a one-subdomain scan is not what a full one would have found."""
    import db
    found = await db.find_recent_scan_for_domain(domain, None)
    if not found:
        return None
    row = await db.get_job_raw(found["url_id"])
    if row is None:
        return None
    conn = await db.get_db()
    try:
        cur = await conn.execute("SELECT config_json, selected_snapshots_json FROM jobs WHERE url_id = ?",
                                 (found["url_id"],))
        options = await cur.fetchone()
    finally:
        await conn.close()
    wanted = config.model_dump_json() if config is not None else None
    same = bool(options) and not options["selected_snapshots_json"] and options["config_json"] == wanted
    return _report_from_row(row, found["url_id"]), same


async def _select_by_host(domain: str, config, hosts, emit) -> list[dict]:
    """The pages a scan restricted to some hosts downloads: the capture index
    the scan would read (routers/scan._fetch_index, cached), the captures of
    those hosts, and the server's selection over them (filters.filter_snapshots)."""
    from routers.scan import _apply_hosted_ceiling, _fetch_index
    from services.filters import filter_snapshots

    emit({"event": "step", "step": "Reading the capture index..."})
    try:
        index = await _fetch_index(domain)
    except RuntimeError as exc:
        raise _failure(exc) from None
    rows = [r for r in index["snapshots"] if hosts(r.get("url") or "")]
    bounded, _ = _apply_hosted_ceiling(config, None)
    chosen = filter_snapshots(rows, bounded)["selected"]
    if not chosen:
        raise InvalidInput(f"no HTML capture of {domain} is on the hosts asked for "
                           "(python -m waytrace preflight lists them)")
    return [{"timestamp": s["timestamp"], "url": s["url"]} for s in chosen]


async def _run(domain, config, selected, save, emit, stop) -> dict:
    import db
    from routers.scan import run_scan
    from store import store

    creating = asyncio.ensure_future(store.create_job(domain, client_ip="127.0.0.1", config=config,
                                                      selected_snapshots=selected))
    try:
        created = await asyncio.shield(creating)
    except asyncio.CancelledError:
        # Cancelled while the job was being written: its queued row may be
        # saved already, the connection still closing. Left there, the next
        # start of a server on this database restored it and ran the whole
        # scan the person had just cancelled.
        with contextlib.suppress(BaseException):
            made = await creating
            await _forget_job(made["job_id"], made["url_id"])
        raise
    job_id, url_id = created["job_id"], created["url_id"]
    if created["position"] != 0:
        await store.cancel_job(job_id)
        raise RuntimeError("the job store of this process already runs a scan")
    emit({"event": "started", "domain": domain, "url_id": url_id if save else None})
    task = asyncio.create_task(run_scan(job_id))
    state: dict = {}
    follower = asyncio.create_task(_follow(job_id, task, emit, stop, state))
    try:
        await asyncio.shield(task)
    except asyncio.CancelledError:
        # Cancelled from above (Ctrl-C twice, a caller's timeout): the way the
        # interface stops a scan, so the download ends and nothing is kept.
        if not task.done():
            await store.cancel_job(job_id)
            with contextlib.suppress(BaseException):
                await task
        # Whichever way run_scan ended, nothing is kept: no queued row for a
        # server to restore.
        with contextlib.suppress(Exception):
            await db.delete_job(url_id)
        raise
    finally:
        follower.cancel()
        with contextlib.suppress(BaseException):
            await follower
    row = await db.get_job_raw(url_id)
    if row is None:
        if state.get("cancelled"):
            raise ScanInterrupted("Stopped before any page was downloaded: nothing was kept.", "interrupted")
        raise ScanFailed("The scan ended but could not be saved in the database (see the log with -v).",
                         "not_saved")
    if row.get("status") != "completed":
        raise _failure_from_meta(row.get("meta") or {})
    report = _report_from_row(row, url_id if save else None)
    emit({"event": "done", "meta": report.get("meta") or {}})
    return report


async def _forget_job(job_id: str, url_id: str) -> None:
    """A job this process created and will not run: out of the job store and
    out of the database."""
    import db
    from store import store
    with contextlib.suppress(Exception):
        await store.finish_job(job_id)
    with contextlib.suppress(Exception):
        await db.delete_job(url_id)


async def preflight_domain(domain: str, *, depth: str | None = None, cap: int | None = None,
                           date_from: str | None = None, date_to: str | None = None,
                           exclude_keywords: list[str] | None = None,
                           include_subdomains: list[str] | None = None,
                           exclude_subdomains: list[str] | None = None,
                           site_files: bool = False,
                           on_event: Callable[[dict], None] | None = None) -> dict:
    """What the archive holds for a domain, from its capture index only (the
    index the server's preflight reads, cached for six hours, so the scan that
    follows does not ask for it again), and how many pages a scan with these
    options would download, and for about how long."""
    from config import settings
    from routers.scan import _apply_hosted_ceiling, _assemble_preflight, _fetch_index, _index_age
    from services import page_cache
    from services.filters import filter_snapshots

    emit = _emitter(on_event)
    domain, config, hosts = _scan_request(
        domain, depth=depth, cap=cap, date_from=date_from, date_to=date_to,
        exclude_keywords=exclude_keywords, include_subdomains=include_subdomains,
        exclude_subdomains=exclude_subdomains, site_files=site_files)
    async with _one_at_a_time():
        async with _archive_turn(emit):
            async with _database(True):
                await _apply_saved_settings()
                _check_machine(emit)
                await _check_local_server(emit)
                emit({"event": "step", "step": "Reading the capture index..."})
                try:
                    index = await _fetch_index(domain)
                except RuntimeError as exc:
                    raise _failure(exc) from None
                found = await asyncio.to_thread(_assemble_preflight, index["snapshots"], domain)
                rows = [r for r in index["snapshots"] if hosts is None or hosts(r.get("url") or "")]
                # The selection run_scan would make (the ceiling applied to the
                # options first, as create_scan does), and what it would have
                # been without the ceiling.
                bounded, _ = _apply_hosted_ceiling(config, None)
                chosen = filter_snapshots(rows, bounded)["selected"]
                pages = len(chosen)
                ceiling = settings.hosted_snapshot_ceiling
                if ceiling and ceiling > 0:
                    pages = min(pages, ceiling)
                trimmed = len(filter_snapshots(rows, config, apply_ceiling=False)["selected"]) > pages
                files = None
                if site_files:
                    from services import site_files as of_the_site
                    choice = await of_the_site.choose_for(chosen, index, bounded, handed=hosts is not None)
                    files, chosen = choice.summary(), choice.pages
                    # What is left of the captures counted above.
                    pages -= len(choice.files)
                age = _index_age(index)
                return {
                    "domain": domain,
                    "index": {"source": "live" if age is None else "stale-cache" if index.get("stale") else "cache",
                              "age_seconds": age},
                    "total_snapshots": found.total_snapshots,
                    "html_snapshots": found.html_snapshots,
                    "unique_paths": found.unique_paths,
                    "unique_content": found.unique_content,
                    "date_range": {"first": found.date_range.first, "last": found.date_range.last},
                    "subdomains": [g.model_dump() for g in found.subdomain_groups],
                    "scan": {
                        "options": config.model_dump(exclude_none=True) if config else {},
                        "pages": pages,
                        # With site_files: how many files, in place of how
                        # many pages, and what was set aside.
                        **({"site_files": files} if files is not None else {}),
                        "snapshot_ceiling": ceiling,
                        "trimmed_by_ceiling": trimmed,
                        # Absent unless the page cache is on. The minutes below
                        # do not count on them.
                        **({"pages_in_cache": min(pages, await page_cache.held(chosen))}
                           if page_cache.enabled() else {}),
                        **_estimate(pages + (files["files"] if files else 0)),
                    },
                }


def _estimate(pages: int) -> dict:
    """Minutes a scan of `pages` pages takes, from the rate governor's own
    numbers: each page is one request at least, sent at the starting rate
    (ARCHIVE_RATE_PER_MINUTE) when archive.org lets the scan run, at the floor
    (ARCHIVE_RATE_MIN) when it keeps asking it to slow down. A minute for the
    index and the extraction. A scan stops at SCAN_TIMEOUT_SECONDS whatever."""
    from config import settings
    timeout = settings.scan_timeout_seconds / 60.0
    likely = pages / max(1, settings.archive_rate_per_minute) + 1
    slowest = pages / max(1, settings.archive_rate_min) + 1
    return {"minutes_likely": round(min(likely, timeout), 1),
            "minutes_at_most": round(min(slowest, timeout), 1),
            "stops_after_minutes": round(timeout, 1)}


async def list_scans(limit: int = 20, domain: str | None = None) -> list[dict]:
    """The scans the configured database keeps, newest first."""
    import db
    path = _database_path()
    if not path.is_file():
        return []
    await db.init_db(str(path))
    out: list[dict] = []
    before = before_id = None
    while len(out) < limit:
        want = min(100, limit - len(out))
        page = await db.list_recent_scans(limit=want, before=before, before_id=before_id,
                                          domain=(domain or "").lower() or None)
        for row in page:
            head = await db.get_job_head(row["url_id"]) or {}
            meta = head.get("meta") or {}
            out.append({
                "url_id": row["url_id"], "domain": row["domain"], "status": row["status"],
                "created_at": row["created_at"], "completed_at": row["completed_at"],
                "findings": meta.get("total_findings"), "pages_scraped": meta.get("pages_scraped"),
                "truncated": meta.get("truncated"), "error": meta.get("error"),
                "imported": bool(meta.get("imported")),
            })
        if len(page) < want:
            break
        before, before_id = page[-1]["created_at"], page[-1]["url_id"]
    return out[:limit]


async def search_scans(text: str, limit: int = 200, on_event: Callable[[dict], None] | None = None) -> dict:
    """The saved scans that have a value: an address, a phone number, an
    account, an identifier, or a part of one. The answer of POST /api/search
    (docs/API.md). The scans saved before their values were indexed, that no
    server has indexed since, are indexed first. Nothing is sent anywhere."""
    import db
    from services import value_index, value_keys
    text = (text or "").strip()
    if len(text) < value_keys.QUERY_MIN:
        raise InvalidInput(f"type at least {value_keys.QUERY_MIN} characters")
    path = _database_path()
    if not path.is_file():
        return {"query": text, "values": [], "count": 0, "truncated": False, "searched": 0, "waiting": 0, "cut": 0}
    await db.init_db(str(path))
    emit = _emitter(on_event)
    await value_index.catch_up(0, lambda n: n % 50 == 1 and emit(
        {"event": "step", "step": "Indexing the values of the scans saved earlier..."}))
    return {"query": text, **await value_index.search(text, None, limit)}


_URL_ID_RE = re.compile(r"^[A-Za-z0-9_-]{16,64}\Z")


async def load_report(source: str) -> dict:
    """A report from a JSON file (a command's output or the API's export.json;
    "-" reads standard input) or from the configured database by its url_id."""
    from services.export_formats import read_report
    if source == "-":
        text = sys.stdin.buffer.read()
    elif Path(source).is_file():
        text = Path(source).read_bytes()
    elif _URL_ID_RE.match(source):
        return await _stored_report(source)
    else:
        raise InvalidInput(f"{source!r} is neither a file nor a scan id")
    try:
        return read_report(text)
    except ValueError as exc:
        raise InvalidInput(f"{source}: {exc}") from None


async def _stored_scan(url_id: str) -> dict:
    """The row of a scan of the configured database, once it has ended."""
    import db
    from routers.public import _is_expired
    path = _database_path()
    if not path.is_file():
        raise InvalidInput(f"no database at {path}, so no scan {url_id}")
    await db.init_db(str(path))
    row = await db.get_job_raw(url_id)
    if row is None:
        raise InvalidInput(f"no scan {url_id} in {path}")
    if _is_expired(row.get("expires_at")):
        raise InvalidInput(f"scan {url_id} has expired (SCAN_RETENTION_DAYS)")
    if row.get("status") not in ("completed", "failed"):
        raise InvalidInput(f"scan {url_id} is {row.get('status')}: nothing is saved until it ends")
    return row


async def _stored_report(url_id: str) -> dict:
    return _report_from_row(await _stored_scan(url_id), url_id)


async def page_changes(url_id: str, page: str | None = None, first: str | None = None,
                       second: str | None = None) -> dict:
    """What changed on the pages of a saved scan from one capture to the next:
    the pages that changed, the captures of one (`page`), or two of them side
    by side (`first` and `second`, their ids). The answers of
    GET /api/s/{url_id}/changes, /changes/page and /changes/diff."""
    from services import page_changes as changes
    from services.page_history import address_asked
    if not _URL_ID_RE.match(url_id):
        raise InvalidInput(f"{url_id!r} is not a scan id")
    if (first or second) and not (page and first and second):
        raise InvalidInput("two captures of one page are compared: --page, --from and --to go together")
    row = await _stored_scan(url_id)
    if row.get("status") != "completed":
        raise InvalidInput(f"scan {url_id} failed: it kept no page")
    if page is None:
        return await changes.changed_pages(row)
    address = address_asked(page)
    if address is None:
        raise InvalidInput(f"{page!r} is not the address of a page")
    if not first:
        return await changes.page(row, address)
    try:
        return await changes.difference(row, address, first, second)
    except changes.NoSuchCapture:
        raise InvalidInput(f"this scan read no such capture of {address} "
                           f"(those it read: python -m waytrace changes {url_id} --page {address})") from None


def _run_sync(coro):
    # One loop for every call of the process: the governor, the job store and
    # the identity lock hold asyncio primitives tied to the loop they first
    # waited on, and a fresh loop per call would find them bound to a dead one.
    global _runner
    if _runner is None:
        _runner = asyncio.Runner()
    return _runner.run(coro)


_runner: asyncio.Runner | None = None


def scan_domain_sync(domain: str, **options) -> dict:
    """scan_domain, for code that does not run an event loop."""
    return _run_sync(scan_domain(domain, **options))


def preflight_domain_sync(domain: str, **options) -> dict:
    """preflight_domain, for code that does not run an event loop."""
    return _run_sync(preflight_domain(domain, **options))


def report_outcome(report: dict) -> str:
    """complete, partial (the report covers part of the selection) or blocked
    (archive.org refused the pages: the report is mostly empty)."""
    meta = report.get("meta") or {}
    if meta.get("pages_blocked") and not meta.get("pages_scraped"):
        return "blocked"
    if meta.get("truncated") or meta.get("pages_blocked") or meta.get("pages_abandoned"):
        return "partial"
    return "complete"


def jsonl_lines(report: dict) -> Iterator[str]:
    """The report as JSON Lines (docs/SCHEMA.md)."""
    from services.export_formats import iter_jsonl
    return iter_jsonl(report)


# ---------------------------------------------------------------------------
# Writing a report
# ---------------------------------------------------------------------------

def render(report: dict, fmt: str) -> Iterator[bytes]:
    """The report in one of FORMATS, as UTF-8 pieces."""
    from services.export_formats import iter_json, iter_jsonl
    if fmt == "json":
        pieces = iter_json(report)
    elif fmt == "jsonl":
        pieces = iter_jsonl(report)
    elif fmt == "csv":
        # The API's own CSV, formula guard included (routers/public.py).
        from routers.public import _csv_export
        pages = report.get("pages")
        pieces = _csv_export(json.dumps(report.get("results") or {}).encode("utf-8"),
                             json.dumps(pages).encode("utf-8") if pages is not None else None)
    elif fmt == "html":
        from routers.public import _public_view
        from services.html_export import build_standalone_html
        meta = report.get("meta") or {}
        job = {"url_id": report.get("url_id"), "domain": report.get("domain"),
               "status": report.get("status") or ("failed" if meta.get("error") else "completed"),
               "completed_at": report.get("completed_at"), "meta": meta,
               "results": report.get("results")}
        view = _public_view(job)
        if report.get("pages") is not None:
            view["pages"] = report["pages"]
        pieces = iter([build_standalone_html(view)])
    else:
        raise InvalidInput(f"unknown format {fmt!r}")
    for piece in pieces:
        yield piece.encode("utf-8")


def _format_for(output: str | None, fmt: str | None, formats: tuple[str, ...] = FORMATS) -> str:
    if fmt:
        return fmt
    suffix = Path(output).suffix.lower().lstrip(".") if output and output != "-" else ""
    suffix = {"ndjson": "jsonl", "htm": "html"}.get(suffix, suffix)
    if suffix == ARCHIVE and suffix not in formats:
        raise InvalidInput("an archive is written from a saved scan: python -m waytrace export <url_id> "
                           f"-o {output}")
    return suffix if suffix in formats else "jsonl"


# /dev/stdout, /dev/fd/N, /proc/self/fd/N: a descriptor the shell opened.
_DESCRIPTOR_RE = re.compile(r"/dev/(stdout|stderr|fd/[0-9]+)|/proc/[^/]+/fd/[0-9]+")


def _written_in_place(path: Path) -> bool:
    """A named pipe, a device or a descriptor is written into, not replaced."""
    return path.exists() and (not path.is_file() or bool(_DESCRIPTOR_RE.fullmatch(str(path))))


def _check_output(output: str) -> None:
    """Refuse an output path that cannot be written before the scan starts,
    not after it has sent its requests."""
    if output == "-":
        return
    path = Path(output)
    if path.is_dir():
        raise InvalidInput(f"{output} is a directory")
    if _written_in_place(path):
        # A named pipe, a device or a descriptor is written into: nothing is made beside it.
        if not os.access(path, os.W_OK):
            raise InvalidInput(f"cannot write {output}: permission denied")
        return
    # Through a symbolic link, the file is written where the link points.
    folder = path.resolve().parent
    if not folder.is_dir():
        raise InvalidInput(f"cannot write {output}: {folder} does not exist")
    if not os.access(folder, os.W_OK) or (path.exists() and not os.access(path, os.W_OK)):
        raise InvalidInput(f"cannot write {output}: permission denied")


def write(report: dict, fmt: str, output: str, stdout=None) -> None:
    """Write the report. A file is written beside its final name and moved
    into place at the end, so an interrupted write never leaves half a file."""
    if output == "-":
        stream = stdout if stdout is not None else sys.stdout.buffer
        for piece in render(report, fmt):
            stream.write(piece)
        stream.flush()
        return
    with _whole_file(output) as handle:
        for piece in render(report, fmt):
            handle.write(piece)


@contextlib.contextmanager
def _whole_file(output: str):
    """A file that takes its name once it is written to its end.

    What is not a regular file (a named pipe, /dev/stdout) is written into
    as it is: moved into place, the file replaced the pipe and its reader
    got nothing. A file behind /dev/stdout is the one of > or >>, added to:
    replaced, or opened anew to be written over, it lost what >> kept. A
    symbolic link is followed, and the file it points to is the one
    replaced, not the link."""
    path = Path(output)
    if _written_in_place(path):
        with path.open("ab" if path.is_file() else "wb") as handle:
            yield handle
        return
    # Resolved only now: /dev/stdout resolved first names a file that is not there.
    path = path.resolve()
    fd, partial = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".part", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as handle:
            yield handle
        os.replace(partial, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(partial)
        raise


# ---------------------------------------------------------------------------
# The command line
# ---------------------------------------------------------------------------

class Progress:
    """What the scan is doing, on the error stream, never on the output.

    quiet: nothing but errors. live: one counter line rewritten in place on a
    terminal (a line every 10 % and every 30 s elsewhere); without it, the
    steps and the summary only."""

    def __init__(self, stream, quiet: bool = False, live: bool = True):
        self.stream = stream
        self.quiet = quiet
        self.live = live
        self.tty = bool(getattr(stream, "isatty", lambda: False)())
        self.start = time.monotonic()
        self._open_line = False
        self._last_print = 0.0
        self._last_tenth = -1
        self._last_done = -1

    def _clock(self) -> str:
        s = int(time.monotonic() - self.start)
        return f"{s // 60}:{s % 60:02d}"

    def say(self, text: str, always: bool = False) -> None:
        if self.quiet and not always:
            return
        if self._open_line:
            self.stream.write("\n")
            self._open_line = False
        self.stream.write(f"[{self._clock()}] {text}\n")
        self.stream.flush()

    def warn(self, text: str) -> None:
        self.say("warning: " + text, always=True)

    def __call__(self, event: dict) -> None:
        kind = event.get("event")
        if kind == "step":
            self.say(event["step"])
        elif kind == "pages":
            self._pages(event["done"], event["total"], event.get("findings") or 0)
        elif kind == "pause":
            self.say(f"archive.org asked us to slow down: every request waits {event['seconds']:.0f} s")
        elif kind == "breaker":
            what = ("archive.org is refusing connections from this machine"
                    if event.get("blocked") else "archive.org keeps failing")
            self.say(f"{what}: requests paused for {event['seconds']} s (circuit breaker)")
        elif kind == "waiting":
            holder = f" (process {event['holder']})" if event.get("holder") else ""
            self.say(f"Waiting for another WayTrace scan on this machine to end{holder}...")
        elif kind == "local_server":
            self.warn(f"a WayTrace server answers at {event['url']} and does not work in this command's "
                      "database (DATABASE_URL). If it runs in Docker, the two do not take turns with "
                      "archive.org and their requests add up: run the command in its container "
                      "(docker compose run --rm -T waytrace python -m waytrace ...), or stop the server "
                      "while the command runs.")
        elif kind == "categories_left_out":
            self.warn("not searched: " + ", ".join(event["reasons"]))
        elif kind == "scans_in_flight":
            self.warn(f"the database records {event['count']} scan(s) queued or running. If a WayTrace "
                      "server is running them right now, its requests to archive.org and this "
                      "command's add up: let them end first.")
        elif kind == "reused":
            first, last = event.get("period") or (None, None)
            self.say(f"Reusing the scan of this domain completed {event.get('completed_at') or ''} "
                     f"({event['url_id']}: {event.get('pages') or 0} pages, {first or '-'} to {last or '-'}).")
            if not event.get("same_options"):
                self.warn("that scan was made with other options than these (depth, dates, cap, "
                          "categories or hosts). Pass --force to scan with yours.")
            else:
                self.say("Pass --force to scan again.")
        elif kind == "stopping":
            if event.get("phase") == "download":
                self.say("Stopping the download. Reading the pages already downloaded, then writing "
                         "the report. Ctrl-C again to abandon everything.", always=True)
            elif event.get("phase") == "before":
                self.say("Stopping: no page was downloaded yet, nothing will be kept.", always=True)
            else:
                self.say("The download is over: finishing the report. Ctrl-C again to abandon it.",
                         always=True)
        elif kind == "stop_unavailable":
            self.say("This download cannot be stopped early. Ctrl-C again to abandon the scan.", always=True)
        elif kind == "done":
            self._summary(event.get("meta") or {})

    def _pages(self, done: int, total: int, findings: int) -> None:
        if self.quiet or not self.live:
            return
        # The findings are counted as the pages are read, in batches of 25:
        # none is not "nothing found" before the first batch.
        text = f"pages {done}/{total}" + (f"  findings {findings}" if findings else "")
        if self.tty:
            self.stream.write(f"\r\033[K[{self._clock()}] {text}")
            self.stream.flush()
            self._open_line = True
            return
        tenth = (done * 10) // max(1, total)
        now = time.monotonic()
        if done != self._last_done and (tenth != self._last_tenth or now - self._last_print >= 30
                                        or done == total):
            self._last_tenth, self._last_print, self._last_done = tenth, now, done
            self.say(text)

    def _summary(self, meta: dict) -> None:
        archive = meta.get("archive") or {}
        requests = sum((archive.get("requests") or {}).values())
        parts = [f"{meta.get('pages_scraped', 0)} pages read of {meta.get('snapshots_analyzed', 0)} selected",
                 f"{meta.get('total_findings', 0)} findings",
                 f"{requests} requests to archive.org"]
        files = sum(((meta.get("site_files") or {}).get("read") or {}).values())
        if files:
            parts.insert(1, f"{files} of them files of the site")
        if meta.get("pages_from_cache"):
            parts.append(f"{meta['pages_from_cache']} pages from this machine's disk")
        if archive.get("pauses"):
            parts.append(f"{archive['pauses']} pause(s), {archive.get('paused_seconds', 0)} s")
        took = meta.get("scan_duration_seconds")
        head = f"Done in {int(took // 60)}m{int(took % 60):02d}s" if isinstance(took, (int, float)) else "Done"
        self.say(head + ": " + ", ".join(parts))


def _configure_logging(verbosity: int) -> None:
    """The server's log lines on the error stream, with -v (INFO) or -vv
    (DEBUG); none by default, the command says what went wrong in its own
    words. Nothing is written to a log file."""
    from loguru import logger
    from services.log_files import clean
    logger.remove()
    logger.configure(patcher=clean)
    level = "CRITICAL" if verbosity <= 0 else "INFO" if verbosity == 1 else "DEBUG"
    logger.add(sys.stderr, level=level, format="{level: <8} {message}", diagnose=False)


_DESCRIPTION = """\
WayTrace reads what the Wayback Machine kept of a domain and dates what it
published: e-mail addresses, subdomains, keys, trackers, people... {count}
categories, each finding with the month it first appeared, the month it was
last seen, and the archived page it came from. Nothing is sent to the domain
itself.

This runs the scan in this process, with the settings of the server (.env,
then the values saved on its Settings page) and its database (DATABASE_URL):
the same rate limits, pauses and circuit breaker towards archive.org. A scan
of a few hundred pages takes several minutes, by design.
"""

_EPILOG = """\
examples:
  python -m waytrace preflight example.com
  python -m waytrace scan example.com --depth quick -o example.jsonl
  python -m waytrace scan example.com --format jsonl \\
      | jq -c 'select(.record == "finding" and .level == "LEAK")'
  python -m waytrace list
  python -m waytrace export <url_id> --format csv -o example.csv
  python -m waytrace search jane.doe@example.com
  python -m waytrace changes <url_id>
  python -m waytrace export <url_id> -o example.waytrace
  python -m waytrace import example.waytrace

exit status:
  0    the report is complete
  1    the scan failed (time limit, unexpected error)
  2    invalid input (domain, date, option, file)
  3    the report was written and covers part of the selection
  4    archive.org does not serve this domain
  5    archive.org is unavailable, or asked this machine to wait
  130  interrupted (Ctrl-C); 143 on SIGTERM

The formats are described in docs/SCHEMA.md.
"""

_SCAN_EPILOG = """\
examples:
  python -m waytrace scan example.com                   JSON Lines on stdout
  python -m waytrace scan example.com -o example.json   format from the name
  python -m waytrace scan example.com --depth full --from 2015-01 --to 2020-12
  python -m waytrace scan example.com --include-subdomain shop.example.com \\
      --include-subdomain '*.api.example.com'
  python -m waytrace scan example.com --category emails --category subdomains \\
      --format csv -o example.csv
  python -m waytrace scan example.com --no-save --keep-partial \\
      | jq -r 'select(.record == "finding")
               | [.category, .value, .last_seen] | @tsv'

Progress goes to stderr, the report to stdout or the -o file. By default a
scan of the same domain completed within SCAN_RETENTION_DAYS is returned
instead of scanning again, as the server does, even one made with other
options (a warning says so); --force scans again.

Ctrl-C cancels the scan and keeps nothing. With --keep-partial, the first
Ctrl-C stops the download, reads the pages already downloaded and writes a
partial report (exit status 130); a second Ctrl-C abandons it.

With --no-save no scan is saved in the database. Two things are still
written: the capture-index cache (CDX_CACHE_DIR), which spares archive.org a
second index query for the same domain, and, without the domain, archive.org's
refusals and requests to slow down, which hold back the next command and the
server.
"""


def _fold(*paragraphs: str) -> str:
    """Paragraphs of help folded at 79 columns. The raw formatter keeps the
    examples as they are written, and printed a long description whole on
    one line."""
    return "\n\n".join(textwrap.fill(p, 79) for p in paragraphs)


def _parser() -> argparse.ArgumentParser:
    from config import APP_VERSION
    from services.export_formats import SCHEMA_VERSION
    from services.extractor import registry

    # Counted from the registry, which the export already loads: the help
    # said 48 when the report had 70.
    count = len(registry.names())
    formatter = argparse.RawDescriptionHelpFormatter
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("-v", "--verbose", action="count", default=0,
                        help="show the server's log lines (-vv for debug)")

    reporting = argparse.ArgumentParser(add_help=False)
    reporting.add_argument("-q", "--quiet", action="store_true",
                           help="print nothing on stderr but errors and warnings")
    reporting.add_argument("--no-progress", action="store_true",
                           help="no page counter, only the steps and the summary")

    selection = argparse.ArgumentParser(add_help=False)
    group = selection.add_argument_group("what to scan")
    group.add_argument("--depth", choices=("quick", "standard", "full", "max"),
                       help="how many pages to read. quick: 500 at most; standard (the default) and full: "
                            "every distinct capture, up to HOSTED_SNAPSHOT_CEILING; max: identical captures too. "
                            "The depths of the interface read fewer: use --cap for a size of your own")
    group.add_argument("--from", dest="date_from", metavar="YYYY-MM",
                       help="only captures from this month on")
    group.add_argument("--to", dest="date_to", metavar="YYYY-MM",
                       help="only captures up to this month")
    group.add_argument("--cap", type=int, metavar="N",
                       help="at most N pages (an instance ceiling, HOSTED_SNAPSHOT_CEILING, still applies)")
    group.add_argument("--include-subdomain", action="append", metavar="HOST", dest="include_subdomains",
                       help="only captures of this host; '*.name' for every host below name (repeatable)")
    group.add_argument("--exclude-subdomain", action="append", metavar="HOST", dest="exclude_subdomains",
                       help="no capture of this host; '*.name' for every host below name (repeatable)")
    group.add_argument("--exclude-keyword", action="append", metavar="TEXT", dest="exclude_keywords",
                       help="skip capture URLs containing TEXT, e.g. blog (repeatable)")
    group.add_argument("--site-files", action="store_true",
                       help="also read the scripts, robots.txt, sitemaps, security.txt and ads.txt of the site. "
                            "They take the place of pages, one in five at most: no request is added")

    p = argparse.ArgumentParser(
        prog="python -m waytrace", description=_DESCRIPTION.format(count=count), epilog=_EPILOG,
        formatter_class=formatter)
    p.add_argument("--version", action="version", version=f"WayTrace {APP_VERSION} (report schema {SCHEMA_VERSION})")
    sub = p.add_subparsers(dest="command", metavar="command")

    s = sub.add_parser("scan", parents=[common, reporting, selection], formatter_class=formatter,
                       help="scan a domain and write its report",
                       description="Scan a domain in the Wayback Machine and write its report.",
                       epilog=_SCAN_EPILOG)
    s.add_argument("domain", help="a domain (example.com); a full URL is reduced to its host")
    s.add_argument("--category", action="append", dest="categories", metavar="NAME",
                   help="extract only this category (repeatable; the list: python -m waytrace categories)")
    out = s.add_argument_group("output")
    out.add_argument("-o", "--output", default="-", metavar="FILE",
                     help="where to write the report; - for stdout (the default)")
    out.add_argument("-f", "--format", choices=FORMATS,
                     help="json, jsonl, csv or html (default: from the file name, else jsonl)")
    s.add_argument("--force", action="store_true",
                   help="scan again even though a recent scan of this domain is saved")
    s.add_argument("--no-save", action="store_true",
                   help="save no scan in the database (archive.org incidents are still recorded)")
    s.add_argument("--keep-partial", action="store_true",
                   help="on Ctrl-C, stop the download and write what was found")

    pf = sub.add_parser("preflight", parents=[common, reporting, selection], formatter_class=formatter,
                        help="read what the archive holds for a domain, from its index only",
                        description=_fold("Read the capture index of a domain (nothing else is downloaded) "
                                          "and say what it holds: captures, period, subdomains, and how "
                                          "many pages a scan with these options would download, for about "
                                          "how long."),
                        epilog="examples:\n  python -m waytrace preflight example.com\n"
                               "  python -m waytrace preflight example.com --depth full --format json \\\n"
                               "      | jq '.scan.pages'\n\n"
                               + _fold("The index is cached for six hours: the scan that follows reads it "
                                       "from there."))
    pf.add_argument("domain")
    pf.add_argument("--format", choices=("text", "json"), default="text")

    e = sub.add_parser("export", parents=[common], formatter_class=formatter,
                       help="convert a saved report to another format",
                       description=_fold("Convert a report to another format: a JSON report (this "
                                         "command's or the API's export.json), or a scan of the database "
                                         "by its id."),
                       epilog="examples:\n  python -m waytrace export example.json --format jsonl\n"
                              "  python -m waytrace export a1b2c3d4e5f6a7b8c9d0e1f2 -o report.html\n"
                              "  python -m waytrace export a1b2c3d4e5f6a7b8c9d0e1f2 -o example.waytrace\n"
                              "  python -m waytrace export -o report.html -- -1b2c3d4e5f6a7b8c9d0e1f2\n"
                              "  curl -s localhost:8000/api/s/<url_id>/export.json \\\n"
                              "      | python -m waytrace export - --format csv\n\n"
                              + _fold("JSON Lines can be written but not read: convert from the JSON report.",
                                      "A .waytrace file holds the whole scan, for `import`. It is written "
                                      "from a scan id, and it holds the secrets and personal data as they "
                                      "were read."))
    e.add_argument("source", help="a JSON file, - for stdin, or a scan id (url_id)")
    e.add_argument("-o", "--output", default="-", metavar="FILE", help="- for stdout (the default)")
    e.add_argument("-f", "--format", choices=(*FORMATS, ARCHIVE),
                   help="json, jsonl, csv, html or waytrace (default: from the file name, else jsonl)")

    im = sub.add_parser("import", parents=[common, reporting], formatter_class=formatter,
                        help="import a scan written to a file by another instance",
                        description=_fold("Store the scan of a WayTrace archive (.waytrace) in the database, "
                                          "under a new id, which is printed. Nothing is asked of archive.org. "
                                          "The file is checked from end to end and refused whole if anything "
                                          "in it is not what a scan writes. That does not verify its content, "
                                          "and the report is marked as imported. It is then kept as long as "
                                          "any other scan."),
                        epilog="examples:\n  python -m waytrace import example.waytrace\n"
                               "  python -m waytrace changes $(python -m waytrace import -q example.waytrace)")
    im.add_argument("source", metavar="FILE", help="a .waytrace file; - reads it from stdin")

    ls = sub.add_parser("list", parents=[common], formatter_class=formatter,
                        help="list the scans saved in the database",
                        description="The scans the database (DATABASE_URL) keeps, newest first.",
                        epilog="examples:\n  python -m waytrace list\n"
                               "  python -m waytrace list --domain example --format json | jq -r '.[].url_id'")
    ls.add_argument("--limit", type=int, default=20, help="how many (default: 20)")
    ls.add_argument("--domain", metavar="TEXT", help="only domains containing TEXT")
    ls.add_argument("--format", choices=("text", "json"), default="text")

    se = sub.add_parser("search", parents=[common, reporting], formatter_class=formatter,
                        help="find the saved scans that have a value",
                        description=_fold("List the scans of the database that have a value, and when it was "
                                          "there: an e-mail address, a phone number, an account, an analytics "
                                          "or company number, a name, or a part of one. Only the values that "
                                          "name somebody or something are searched, not the paths, the titles "
                                          "or the libraries of a site. A secret is found by its fingerprint: "
                                          "give the whole of it."),
                        epilog="examples:\n  python -m waytrace search jane.doe@example.com\n"
                               "  python -m waytrace search '01 99 00 12 34'\n"
                               "  python -m waytrace search UA-3812345-1 --format json \\\n"
                               "      | jq -r '.values[].scans[].domain' | sort -u\n"
                               "  python -m waytrace search - < key.txt    a secret, out of the shell's history\n\n"
                               + _fold("Nothing is sent anywhere: the database is all it reads."))
    se.add_argument("value", help="what to look for, 3 characters at least; - reads it from stdin")
    se.add_argument("--limit", type=int, default=200, help="lines at most (default: 200, 1000 at most)")
    se.add_argument("--format", choices=("text", "json"), default="text")
    ch = sub.add_parser("changes", parents=[common], formatter_class=formatter,
                        help="show what changed on the pages of a saved scan",
                        description=_fold("List the pages whose text changed between two captures the scan "
                                          "read, those that changed most first; with --page, the captures of "
                                          "one page; with --from and --to as well, two of them line by line. "
                                          "Read from the database: nothing is asked of archive.org."),
                        epilog="examples:\n  python -m waytrace changes a1b2c3d4e5f6a7b8c9d0e1f2\n"
                               "  python -m waytrace changes a1b2c3d4e5f6a7b8c9d0e1f2 --page example.com/team\n"
                               "  python -m waytrace changes a1b2c3d4e5f6a7b8c9d0e1f2 --page example.com/team \\\n"
                               "      --from 20120304101112 --to 20130109080706\n\n"
                               + _fold("A line that only moved, or whose date or counter alone differs, is "
                                       "not counted. In a comparison it is marked ~ instead of - or +."))
    ch.add_argument("source", metavar="url_id", help="a scan id, as `list` gives it")
    ch.add_argument("--page", metavar="ADDRESS", help="the captures of this page")
    ch.add_argument("--from", dest="first", metavar="CAPTURE", help="the id of a capture, as --page lists them")
    ch.add_argument("--to", dest="second", metavar="CAPTURE", help="the id of the capture to compare it with")
    ch.add_argument("--limit", type=int, default=50, help="how many pages to list (default: 50; the JSON has them all)")
    ch.add_argument("--format", choices=("text", "json"), default="text")

    c = sub.add_parser("categories", formatter_class=formatter,
                       help=f"list the {count} categories, with their level and description",
                       description=_fold("The extraction categories. The level is the highest one the "
                                         "report can give a finding of the category: LEAK, PIVOT, CONTEXT, "
                                         "or BACKGROUND for a category that is never highlighted."),
                       epilog="example:\n  python -m waytrace categories --format json \\\n"
                              "      | jq -r '.[] | select(.level == \"LEAK\") | .category'")
    c.add_argument("--format", choices=("text", "json"), default="text")

    v = sub.add_parser("version", help="show the version of WayTrace and of the report schema")
    v.add_argument("--format", choices=("text", "json"), default="text")
    return p


def main(argv: list[str] | None = None, stdout=None, stderr=None, *, setup_logging: bool = True) -> int:
    """The command line. Returns the exit status. stdout takes bytes, stderr
    text; setup_logging=False leaves the process's log sinks alone (tests)."""
    stderr = stderr if stderr is not None else sys.stderr
    parser = _parser()
    args = parser.parse_args(_id_after_dashes(list(sys.argv[1:] if argv is None else argv)))
    if not args.command:
        parser.print_help(stderr)
        return EXIT_USAGE
    out = stdout if stdout is not None else sys.stdout.buffer
    try:
        if args.command in ("categories", "version"):
            return _static(args, out)
        if setup_logging:
            _configure_logging(getattr(args, "verbose", 0))
        return asyncio.run(_main(args, out, stderr))
    except BrokenPipeError:
        # The reader went away (| head): nothing left to tell anyone.
        with contextlib.suppress(Exception):
            sys.stdout = open(os.devnull, "w")
        return EXIT_OK
    except KeyboardInterrupt:
        # Ctrl-C in a command other than scan, which handles its own signals:
        # a stop asked for, not a crash to show a traceback of.
        stderr.write("Interrupted.\n")
        return EXIT_INTERRUPTED


def _id_after_dashes(argv: list[str]) -> list[str]:
    """`export -AbC... -f csv` as `export -f csv -- -AbC...`: a scan id saved
    before ids stopped starting with "-" (services/ids.py) is still one, and
    argparse took it for an option. Moved last, after "--", so that the
    options around it are still read as options. Only for export and changes,
    only for an argument that is an id and nothing else the command knows."""
    if not argv or argv[0] not in ("export", "changes") or "--" in argv:
        return argv
    for i, arg in enumerate(argv[1:], start=1):
        if (arg.startswith("-") and arg != "-" and _URL_ID_RE.match(arg)
                and argv[i - 1] not in ("-o", "--output", "-f", "--format")):
            return argv[:i] + argv[i + 1:] + ["--", arg]
    return argv


def _emit_text(out, text: str) -> None:
    out.write(text.encode("utf-8"))
    out.flush()


def _static(args, out) -> int:
    from config import APP_VERSION
    from services.export_formats import SCHEMA_VERSION, categories
    if args.command == "version":
        if args.format == "json":
            _emit_text(out, json.dumps({"tool": "WayTrace", "version": APP_VERSION,
                                        "schema_version": SCHEMA_VERSION,
                                        "python": sys.version.split()[0]}) + "\n")
        else:
            _emit_text(out, f"WayTrace {APP_VERSION} (report schema {SCHEMA_VERSION})\n")
        return EXIT_OK
    rows = categories()
    if args.format == "json":
        _emit_text(out, json.dumps(rows, ensure_ascii=False, indent=2) + "\n")
        return EXIT_OK
    width = max(len(r["category"]) for r in rows)
    lines = []
    for level in ("LEAK", "PIVOT", "CONTEXT", "BACKGROUND"):
        group = [r for r in rows if r["level"] == level]
        lines.append(f"{level} ({len(group)})")
        for r in group:
            lines.append(f"  {r['category']:<{width}}  {r['label']}: {r['description']}")
        lines.append("")
    _emit_text(out, "\n".join(lines))
    return EXIT_OK


async def _main(args, out, stderr) -> int:
    quiet = getattr(args, "quiet", False)
    progress = Progress(stderr, quiet=quiet, live=not getattr(args, "no_progress", False))
    try:
        if args.command == "scan":
            return await _cmd_scan(args, out, progress)
        if args.command == "preflight":
            return await _cmd_preflight(args, out, progress)
        if args.command == "export":
            fmt = _format_for(args.output, args.format, (*FORMATS, ARCHIVE))
            _check_output(args.output)
            if fmt == ARCHIVE:
                return await _cmd_archive(args, out, progress)
            report = await load_report(args.source)
            write(report, fmt, args.output, out)
            return EXIT_OK
        if args.command == "list":
            return await _cmd_list(args, out)
        if args.command == "search":
            return await _cmd_search(args, out, progress)
        if args.command == "changes":
            return await _cmd_changes(args, out)
        if args.command == "import":
            return await _cmd_import(args, out, progress)
    except WayTraceError as exc:
        progress.say(f"error: {exc.message}", always=True)
        if exc.detail and getattr(args, "verbose", 0):
            progress.say(f"detail: {exc.detail}", always=True)
        return exc.exit_code
    except BrokenPipeError:
        raise
    except (sqlite3.Error, OSError) as exc:
        # A database that cannot be opened or written, a full disk, a folder
        # that cannot be created: said in a line, the traceback with -v. An
        # OSError names its own file; an SQLite error does not.
        where = f" (database: {_database_path()})" if isinstance(exc, sqlite3.Error) else ""
        progress.say(f"error: {exc}{where}", always=True)
        if getattr(args, "verbose", 0):
            progress.say("".join(traceback.format_exception(exc)).rstrip(), always=True)
        if isinstance(exc, OSError) and out is getattr(sys.stdout, "buffer", None):
            # What could not be written stays in the buffer, and the
            # interpreter would fail again flushing it on the way out.
            with contextlib.suppress(Exception):
                sys.stdout = open(os.devnull, "w")
        return EXIT_FAILED
    return EXIT_USAGE


async def _cmd_scan(args, out, progress: Progress) -> int:
    fmt = _format_for(args.output, args.format)
    _check_output(args.output)
    stop = asyncio.Event()
    main_task = asyncio.current_task()
    loop = asyncio.get_running_loop()
    caught: dict = {"signal": None, "count": 0, "started": False}

    def on_event(event: dict) -> None:
        if event.get("event") == "started":
            caught["started"] = True
        progress(event)

    def on_signal(signum: int) -> None:
        caught["count"] += 1
        caught["signal"] = caught["signal"] or signum
        if signum == signal.SIGINT and args.keep_partial and caught["count"] == 1 and caught["started"]:
            stop.set()
        else:
            if caught["count"] == 1:
                progress.say("Interrupted: cancelling the scan, nothing will be kept.", always=True)
            main_task.cancel()

    installed = []
    for signum in (signal.SIGINT, signal.SIGTERM):
        with contextlib.suppress(NotImplementedError, RuntimeError, ValueError):
            loop.add_signal_handler(signum, on_signal, signum)
            installed.append(signum)
    interrupted = lambda: 128 + int(caught["signal"] or signal.SIGINT)  # noqa: E731
    try:
        report = await scan_domain(
            args.domain, depth=args.depth, cap=args.cap, date_from=args.date_from, date_to=args.date_to,
            categories=args.categories, exclude_keywords=args.exclude_keywords,
            include_subdomains=args.include_subdomains, exclude_subdomains=args.exclude_subdomains,
            site_files=args.site_files, force=args.force, save=not args.no_save, on_event=on_event, stop=stop)
    except asyncio.CancelledError:
        progress.say("Cancelled: nothing was kept.", always=True)
        return interrupted()
    except ScanInterrupted as exc:
        progress.say(exc.message, always=True)
        return interrupted()
    finally:
        for signum in installed:
            with contextlib.suppress(Exception):
                loop.remove_signal_handler(signum)
    write(report, fmt, args.output, out)
    if args.output != "-":
        progress.say(f"Report written to {args.output} ({fmt}).")
    outcome = report_outcome(report)
    meta = report.get("meta") or {}
    if caught["count"]:
        progress.say("Partial report written: the download was stopped by Ctrl-C." if outcome != "complete"
                     else "Ctrl-C came after the download: the report is complete.", always=True)
        return interrupted()
    if outcome == "blocked":
        progress.say("archive.org refused the pages of this scan: the report is nearly empty.", always=True)
        return EXIT_UNAVAILABLE
    if outcome == "partial":
        # pages_attempted counts the refused and abandoned pages too, asked
        # for or not: it said 60 of 60 for six pages read.
        progress.say(f"Partial report: {meta.get('pages_scraped', 0)} of {meta.get('snapshots_analyzed', 0)} "
                     f"selected pages were read ({meta.get('truncation_reason') or 'refused or abandoned pages'}).",
                     always=True)
        return EXIT_PARTIAL
    return EXIT_OK


async def _cmd_preflight(args, out, progress: Progress) -> int:
    found = await preflight_domain(
        args.domain, depth=args.depth, cap=args.cap, date_from=args.date_from, date_to=args.date_to,
        exclude_keywords=args.exclude_keywords, include_subdomains=args.include_subdomains,
        exclude_subdomains=args.exclude_subdomains, site_files=args.site_files, on_event=progress)
    if args.format == "json":
        _emit_text(out, json.dumps(found, ensure_ascii=False, indent=2) + "\n")
        return EXIT_OK
    index = found["index"]
    age = index.get("age_seconds") or 0
    source = {"live": "read from archive.org just now",
              "cache": f"from this machine's cache, {_ago(age)} old",
              "stale-cache": f"an earlier answer, {_ago(age)} old (archive.org did not answer)"}[index["source"]]
    dr = found["date_range"]
    scan = found["scan"]
    lines = [
        found["domain"],
        f"  captures in the index  {found['total_snapshots']:,} ({found['html_snapshots']:,} HTML pages, "
        f"{found['unique_paths']:,} distinct addresses)",
        f"  period                 {dr['first'] or '-'} to {dr['last'] or '-'}",
        f"  index                  {source}",
        f"  hosts                  {len(found['subdomains'])}",
    ]
    width = max([len(g["subdomain"]) for g in found["subdomains"][:20]] + [10])
    for g in found["subdomains"][:20]:
        lines.append(f"    {g['subdomain']:<{width}}  {g['snapshot_count']:>7,}  {g['first'] or ''} to {g['last'] or ''}")
    if len(found["subdomains"]) > 20:
        lines.append(f"    ... and {len(found['subdomains']) - 20} more (--format json lists them all)")
    lines.append(f"  a scan would download {scan['pages']:,} pages"
                 + (f" (trimmed to the instance ceiling, {scan['snapshot_ceiling']:,})" if scan["trimmed_by_ceiling"] else ""))
    if scan.get("site_files"):
        lines.append(f"  files of the site      {_files_line(scan['site_files'])}")
    lines.append(f"  estimated duration     about {_minutes(scan['minutes_likely'])}, up to "
                 f"{_minutes(scan['minutes_at_most'])} if archive.org asks us to slow down"
                 + (f"; less, since {scan['pages_in_cache']:,} of these pages are on this machine's disk"
                    if scan.get("pages_in_cache") else ""))
    _emit_text(out, "\n".join(lines) + "\n")
    return EXIT_OK


_NO_FILES = {
    "none": "none: the index lists no file of the site to read",
    "few_pages": "none: under five pages, none gives its place",
    "old_index": "not known: the index kept here was read before they were listed; it is read again after six hours",
    "no_index": "not known: no index is kept here",
}


_FILE_KINDS = {"script": "scripts", "robots": "robots.txt", "sitemap": "sitemaps", "security": "security.txt",
               "ads": "ads.txt"}


def _files_line(files: dict) -> str:
    line = (f"{files['files']:,} in place of as many pages ("
            + ", ".join(f"{_FILE_KINDS.get(k, k)} {n:,}" for k, n in files["by_kind"].items())
            + f"), of {files['candidates']:,} worth reading") if files["files"] else _NO_FILES.get(files["reason"], "none")
    if files.get("unlisted"):
        line += ("; the index kept here was read before " + ", ".join(_FILE_KINDS.get(k, k) for k in files["unlisted"])
                 + " were listed with it")
    return line


def _ago(seconds: int) -> str:
    if seconds < 3600:
        return f"{max(1, seconds // 60)} min"
    return f"{seconds // 3600} h"


def _minutes(value: float) -> str:
    return f"{value:.0f} min" if value >= 1 else "1 min"


async def _cmd_list(args, out) -> int:
    rows = await list_scans(limit=max(1, args.limit), domain=args.domain)
    if args.format == "json":
        _emit_text(out, json.dumps(rows, ensure_ascii=False, indent=2) + "\n")
        return EXIT_OK
    if not rows:
        _emit_text(out, f"No scan in {_database_path()}.\n")
        return EXIT_OK
    width = max(len(r["domain"]) for r in rows)
    lines = [f"{'created':<20}  {'status':<11}  {'domain':<{width}}  {'findings':>8}  {'pages':>6}  url_id"]
    for r in rows:
        status = r["status"] + ("*" if r.get("truncated") else "") + ("+" if r.get("imported") else "")
        findings = "" if r["findings"] is None else str(r["findings"])
        pages = "" if r["pages_scraped"] is None else str(r["pages_scraped"])
        lines.append(f"{r['created_at'] or '':<20}  {status:<11}  {r['domain']:<{width}}  {findings:>8}  "
                     f"{pages:>6}  {r['url_id']}")
    if any(r.get("truncated") for r in rows):
        lines.append("* partial: the scan covers part of its selection")
    if any(r.get("imported") for r in rows):
        lines.append("+ imported from a file: its content is not verified")
    _emit_text(out, "\n".join(lines) + "\n")
    return EXIT_OK


async def _cmd_archive(args, out, progress: Progress) -> int:
    """`export <url_id> -f waytrace`."""
    from services import scan_archive
    if not _URL_ID_RE.match(args.source) or Path(args.source).is_file():
        raise InvalidInput("an archive is written from a saved scan: give its id (python -m waytrace list)")
    row = await _stored_scan(args.source)
    if row.get("status") != "completed":
        raise InvalidInput(f"scan {args.source} failed: there is nothing to keep of it")
    try:
        if args.output == "-":
            made = await scan_archive.write(args.source, out)
            out.flush()
        else:
            with _whole_file(args.output) as handle:
                made = await scan_archive.write(args.source, handle)
    except scan_archive.NotArchivable as exc:
        raise InvalidInput(f"no archive: {exc}") from None
    progress.say("The file holds what the scan found as it was read, secrets and personal data included, "
                 "and the text of the pages. It is not encrypted.")
    if made["left_out"]:
        progress.say(f"{made['left_out']} values could not be written and are not in it.")
    progress.say(f"checksum  {made['sha256']}")
    return EXIT_OK


async def import_archive(source: str) -> tuple[str, "object"]:
    """Store the scan of a WayTrace archive ("-": standard input) in the
    configured database. Returns its new id and what the file said."""
    import db
    from services import runtime_config, scan_archive
    # The values saved on the Settings page say whether, and for how long.
    await db.init_db(str(_database_path()))
    await runtime_config.load_overrides()
    if not scan_archive.import_enabled():
        raise InvalidInput("this instance does not import scans (SCAN_IMPORT_ENABLED, CONFIG_PANEL_ENABLED)")
    with tempfile.TemporaryFile() as held:
        if source == "-":
            size = 0
            while piece := sys.stdin.buffer.read(256 * 1024):
                size += len(piece)
                if size > scan_archive.MAX_FILE_BYTES:
                    raise InvalidInput(scan_archive.Refused.MESSAGES["too_large"])
                held.write(piece)
            held.seek(0)
            handle = held
        else:
            path = Path(source)
            if not path.is_file():
                raise InvalidInput(f"no file {source}")
            if path.stat().st_size > scan_archive.MAX_FILE_BYTES:
                raise InvalidInput(f"{source}: {scan_archive.Refused.MESSAGES['too_large']}")
            try:
                handle = path.open("rb")
            except OSError as exc:
                raise InvalidInput(f"cannot read {source}: {exc.strerror}") from None
        with handle:
            try:
                found = await asyncio.to_thread(scan_archive.read, handle)
                return await scan_archive.store(found, None), found
            except scan_archive.Refused as exc:
                raise InvalidInput(f"{source}: {exc}") from None


async def _cmd_import(args, out, progress: Progress) -> int:
    url_id, found = await import_archive(args.source)
    progress.say(f"Imported the scan of {found.domain} made on {found.completed_at[:10]}, from a file that says it was "
                 f"written by WayTrace {found.written_by} on {found.exported_at[:10]}.")
    progress.say("Its content is not verified: whoever wrote the file could have put anything in it.")
    progress.say(f"checksum  {found.sha256}")
    if found.left_out:
        progress.say(f"{found.left_out} values of the scan could not be written in the file.")
    if found.has_case:
        progress.say("The file also has notes on its findings. They are kept in a browser only: "
                     "import it from the interface to have them.")
    _emit_text(out, url_id + "\n")
    return EXIT_OK


_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f-\x9f]")
# What became of a value, in the words of the interface.
_PRESENCE_WORDS = {"present": "still there", "in_last_capture": "still there", "quiet": "not captured since",
                   "removed": "removed", "page_gone": "page gone", "unread": "not read again"}


async def _cmd_search(args, out, progress: Progress) -> int:
    value = sys.stdin.readline() if args.value == "-" else args.value
    found = await search_scans(value, limit=args.limit, on_event=progress)
    if args.format == "json":
        _emit_text(out, json.dumps(found, ensure_ascii=False, indent=2) + "\n")
        return EXIT_OK
    scans = f"{found['searched']} scan{'' if found['searched'] == 1 else 's'}"
    lines = [] if found["values"] else [f"No value like that in {scans} of {_database_path()}."]
    width = max([len(s["domain"]) for v in found["values"] for s in v["scans"]] + [0])
    for v in found["values"]:
        # Written by a page of somebody else: nothing in it drives the terminal.
        lines.append(f"{_CONTROL_RE.sub('', v['value'])}  ({v['category']})")
        for s in v["scans"]:
            seen = f"{(s['first_seen'] or '?')[:7]} to {(s['last_seen'] or '?')[:7]}"
            other = f"  as {s['category']}" if s["category"] != v["category"] else ""
            other += "  (imported from a file)" if s["imported"] else ""
            lines.append(f"  {s['domain']:<{width}}  {seen:<18}  {_PRESENCE_WORDS.get(s['presence'], 'no proof'):<18}"
                         f"  {s['url_id']}{other}")
    if found["truncated"]:
        lines.append(f"... more than {found['count']} lines: type more of the value, or raise --limit")
    if found["cut"]:
        lines.append(f"{found['cut']} of the {scans} had more values than are indexed: some may be missing")
    _emit_text(out, "\n".join(lines) + "\n")
    return EXIT_OK


# What a terminal would act on rather than show: the text comes from archived
# pages, which can hold escape sequences and marks that reverse a line.
_NOT_SHOWN = re.compile("[\x00-\x08\x0b-\x1f\x7f-\x9f\u200e\u200f\u202a-\u202e\u2066-\u2069]")


async def _cmd_changes(args, out) -> int:
    found = await page_changes(args.source, args.page, args.first, args.second)
    if args.format == "json":
        _emit_text(out, json.dumps(found, ensure_ascii=False, indent=2) + "\n")
        return EXIT_OK
    lines = (_diff_lines(found) if args.first else _capture_lines(found) if args.page
             else _changed_lines(found, max(1, args.limit)))
    _emit_text(out, "\n".join(_NOT_SHOWN.sub("", line) for line in lines) + "\n")
    return EXIT_OK


def _changed_lines(found: dict, limit: int) -> list[str]:
    counts = found["counts"]
    pages = [p for p in found["pages"] if any(s["status"] == "changed" for s in p["steps"])]
    if not pages:
        return ["No page changed between the captures this scan read."]
    lines = [f"{'removed':>7}  {'added':>5}  {'changed between':<24}  {'changes':>7}  {'captures':>8}  page"]
    for page in pages[:limit]:
        step = max(page["steps"], key=lambda s: (s["removed"] + s["added"], sum(s["shared"].values())))
        lines.append(f"{step['removed']:>7}  {step['added']:>5}  {step['from_date']} to {step['to_date']}  "
                     f"{sum(s['status'] == 'changed' for s in page['steps']):>7}  {page['captures']:>8}  {page['address']}")
    if len(pages) > limit:
        lines.append(f"... and {len(pages) - limit} more (--limit)")
    lines.append(f"{counts['same']} pages always the same, {counts['set_aside']} where only dates, counters or the order "
                 f"differ, {counts['once']} read once. Lines many pages carry (a menu, a footer) are not in the figures.")
    return lines + (["Stopped at its time limit: this list is incomplete."] if found["partial"] else [])


def _capture_lines(found: dict) -> list[str]:
    if not found["captures"]:
        return [f"This scan read no capture of {found['address']}."]
    lines = [found["address"]]
    for c in found["captures"]:
        change = c["change"] or {}
        if change.get("status") == "changed":
            said = f"-{change['removed']} +{change['added']} since {change['from']}"
        elif change.get("status") == "set_aside":
            said = "only " + ", ".join(k.replace("_", " ") for k in change["set_aside"])
        else:
            said = {"first": "first capture read", "same": "same text"}.get(change.get("status")) if c["text"] else None
            said = said or "nothing to compare: " + (c["why"] or "not_recorded").replace("_", " ")
        lines.append(f"  {c['id']:<17}  {said}")
        lines += [f"    {sign} {line}" for sign, some in (("-", change.get("gone")), ("+", change.get("new"))) for line in some or ()]
    return lines


def _diff_lines(found: dict) -> list[str]:
    a, b = found["from"], found["to"]
    lines = [f"--- {a['capture_url']}", f"+++ {b['capture_url']}"]
    if not found["available"]:
        return lines + [f"Nothing to compare: {c['date']}, {(c['why'] or 'not_recorded').replace('_', ' ')}." for c in (a, b) if not c["text"]]
    last = len(found["blocks"]) - 1
    for i, block in enumerate(found["blocks"]):
        if block["op"] == "change":
            lines += [("~" if "set_aside" in row else "-" if row["op"] == "removed" else "+") + " " + row["text"] for row in block["rows"]]
            continue
        head, tail = (0 if i == 0 else 3), (0 if i == last else 3)
        same = block["lines"]
        if len(same) > head + tail + 1:
            same = [*same[:head], None, *same[len(same) - tail:]]
        lines += ["  " + line if line is not None else f"@@ {len(block['lines']) - head - tail} unchanged lines @@" for line in same]
    for name, sign in (("gone", "-"), ("new", "+")):
        for v in (found["values"] or {}).get(name, ()):
            lines.append(f"finding {sign} {v['category']}: {v['value']}")
    return lines


if __name__ == "__main__":
    sys.exit(main())
