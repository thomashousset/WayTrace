"""Incident log for archive.org, one row per abnormal response.

Why this exists. The circuit breaker (services/archive_health.py) has always
collapsed everything into one signal, `record_failure()`, and on the index path
(services/cdx.py) a 503, an expiry and a TCP refusal literally shared one
`except` clause. So the question that has to be answered before any threshold is
touched, "are they throttling us politely or refusing us", had no answer in the
data. Three causes, three opposite corrections:

  * ``http_429``      a working service asking us to slow down. Correction:
                      obey the number they give in Retry-After.
  * ``conn_refused``  the OS rejected the TCP connect (errno 111). That is a
                      damaged IP reputation. Correction: stop, be forgotten.
  * ``http_503``      their outage. Measured 2026-09-07 from a fresh residential
                      IP at under 10 % of our own ceiling: three identical
                      requests gave a 200, an expiry and a 503. Nothing we tune
                      changes it. Correction: wait.
  * ``timeout``       we gave up waiting. Ours, not theirs.
  * ``http_refused``  they answered, to refuse: a 403, or a page saying that
                      access is blocked. One can be about the address asked
                      for. Correction: slow down and watch.
  * ``http_block``    the refusal that showed it is about this server, several
                      in a row on different addresses. Correction: stop.

Only abnormal responses are written. A row per request would bury the signal and
grow the table for nothing; the success volume is already known elsewhere.

Nothing here may ever raise: ``record`` sits inside the scrape loop, and a
failed counter must cost a counter, never a scan.
"""
from __future__ import annotations

import asyncio
import contextvars
import math
import sqlite3
import time
from collections import Counter, deque
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

import aiohttp
from loguru import logger

# The taxonomy IS the product of this table. A free-form string would dissolve
# it within months, so an unknown kind is a programming error, not a row.
KINDS = frozenset({
    "http_429",       # throttled, politely
    "http_503",       # their service is unavailable
    "http_5xx",       # any other server-side error
    "timeout",        # we stopped waiting
    "conn_refused",   # TCP connect rejected: IP reputation
    "conn_reset",     # connection dropped or stalled mid-flight
    "http_refused",   # an answer that refuses: 401, 403, 451, a block page
    "http_block",     # the refusal that opened the breaker (a run of them)
    "unreadable",     # an answer this client could not parse (headers, encoding)
})

# Where the request went. Kept coarse on purpose: the useful split is index
# versus content, not one label per call site. "probe" is a request no version
# since 3.0 sends; older rows carry it.
ENDPOINTS = frozenset({"cdx", "cdx_resume", "replay", "favicon", "probe"})


# --- tallies kept in memory, since the process started -----------------------
# The table below holds the incidents and nothing else, on purpose. What it
# cannot answer is "out of how many requests": the one figure the whole
# project is steered by was counted nowhere. These are that count, and the
# same incidents again so a scan can be told what happened while it ran
# without reading the table. Lost at a restart; the per-scan summary that is
# built from them is written to the log and into the scan's meta.
_requests: Counter = Counter()        # endpoint -> requests sent
_incidents: Counter = Counter()       # "endpoint/kind" -> abnormal answers
_last_incident: dict = {}             # the most recent one: kind, endpoint, at
_recent_scans: deque = deque(maxlen=10)   # summaries of the last scans

# The same two counts for the scan this code runs for, when there is one:
# run_scan sets it (count_for), and the tasks and threads the scan starts
# inherit it, the scraper's and the favicons' included. A scan's details used
# to be the difference of two readings of the tallies above, so they counted
# the requests sent meanwhile for anybody: another account's look at the
# index of another domain, or of the same one. Those run in their caller's
# context and are not counted here. An index read made for several callers at
# once (cdx._inflight) is counted apart and then whole in each of them, as if
# each had sent it: a scan that waited for a read somebody else had started
# showed no request beside the time the index took, which said that somebody
# else was reading the same index at that moment.
_scan_tally: contextvars.ContextVar[dict | None] = contextvars.ContextVar("archive_scan_tally", default=None)

# Where record() writes when it is not the database the process works in: a
# command run with --no-save works in a scratch database deleted at its end,
# and an incident written there was lost to every process that came after it
# (see log_to). None: the process's own database.
_log_target: dict = {"path": None}


def log_to(path: str | None) -> None:
    """Write the incidents to the database at `path`, without the domain they
    happened on, instead of the process's own; None goes back to it. For
    waytrace --no-save: the scan is kept nowhere, but a refusal it met still
    holds back the next command and the server, which read the log."""
    _log_target["path"] = path


def new_tally() -> dict:
    """An empty count of one scan's requests and incidents (count_for)."""
    return {"requests": Counter(), "incidents": Counter()}


def count_for(tally: dict) -> contextvars.Token:
    """From here on, in this task and in what it starts, count the requests
    and the incidents into `tally` too, until stop_counting(token)."""
    return _scan_tally.set(tally)


def stop_counting(token: contextvars.Token) -> None:
    _scan_tally.reset(token)


def apart(tally: dict) -> contextvars.Context:
    """The context of a task whose requests and incidents go into `tally`
    and not into those of the caller that starts it. Each caller of that
    task then adds the whole of it to its own with count_shared."""
    context = contextvars.copy_context()
    context.run(_scan_tally.set, tally)
    return context


def count_shared(tally: dict) -> None:
    """Count what a request made for several callers cost as this caller's."""
    own = _scan_tally.get()
    if own is not None:
        for family in ("requests", "incidents"):
            own[family].update(tally[family])


def _tally(family: str, key: str, count: int = 1) -> None:
    tally = _scan_tally.get()
    if tally is not None:
        tally[family][key] += count


def note_request(endpoint: str, count: int = 1) -> None:
    """Count requests sent to archive.org on an endpoint (see ENDPOINTS)."""
    if count:
        _requests[endpoint] += count
        _tally("requests", endpoint, count)


def totals() -> dict:
    """Everything counted since the process started: requests per endpoint,
    incidents per endpoint and kind, and the rate governor's cuts and pauses."""
    from services import archive_rate
    return {"requests": dict(_requests), "incidents": dict(_incidents),
            **archive_rate.counters()}


def since(before: dict) -> dict:
    """What happened between an earlier totals() and now."""
    now = totals()
    out: dict = {}
    for family in ("requests", "incidents"):
        delta = {key: count - before.get(family, {}).get(key, 0)
                 for key, count in now[family].items()}
        out[family] = {key: count for key, count in sorted(delta.items()) if count > 0}
    for key in ("refusals", "pauses"):
        out[key] = max(0, now[key] - before.get(key, 0))
    out["paused_seconds"] = round(max(0.0, now["paused_seconds"] - before.get("paused_seconds", 0.0)), 1)
    return out


def remember_scan(summary: dict) -> None:
    """Keep the summary of a scan that just ended (the last ten are kept)."""
    _recent_scans.append(summary)


def recent_scans() -> list[dict]:
    return list(_recent_scans)


def last_incident() -> dict | None:
    return dict(_last_incident) if _last_incident else None


def reset_state_for_tests() -> None:
    _requests.clear()
    _incidents.clear()
    _last_incident.clear()
    _recent_scans.clear()


def classify_status(status: int) -> str | None:
    """Kind for an HTTP status, or None when the status is not an incident.

    404 and 410 are ordinary: archive.org simply has no capture there. Counting
    them would drown the incidents in noise.
    """
    if status == 429:
        return "http_429"
    if status == 503:
        return "http_503"
    if status >= 500:
        return "http_5xx"
    return None


def classify_exception(exc: BaseException) -> str:
    """Kind for a network-level failure.

    A refusal and a mid-flight drop are deliberately NOT merged. Only the
    refusal means "this IP is being rejected", and it is the counter that
    triggers a rollback, so inflating it with ordinary drops would make the
    rollback rule fire on noise.
    """
    err = getattr(exc, "os_error", None) or exc
    if isinstance(err, ConnectionRefusedError) or getattr(err, "errno", None) == 111:
        return "conn_refused"
    if isinstance(exc, asyncio.TimeoutError):
        return "timeout"
    if isinstance(exc, (aiohttp.ServerDisconnectedError,
                        aiohttp.ServerConnectionError,
                        aiohttp.ClientPayloadError,
                        aiohttp.ClientOSError)):
        return "conn_reset"
    return "conn_reset"


def retry_after_seconds(value: str | None) -> float | None:
    """The wait a Retry-After value asks for from now, in seconds, or None
    when there is none or it cannot be read.

    Both forms of the header: a number of seconds, and a date. The date used
    to be ignored, so a server asking to be left alone until the next morning
    was asked again twice within the minute."""
    text = (value or "").strip()
    if not text:
        return None
    try:
        seconds = float(text)
    except ValueError:
        try:
            when = parsedate_to_datetime(text)
        except (TypeError, ValueError, OverflowError):
            return None
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
        seconds = (when - datetime.now(timezone.utc)).total_seconds()
    return max(0.0, seconds) if math.isfinite(seconds) else None


# Longest wait written down, 68 years: past 63 bits SQLite refuses the row.
_STORED_WAIT_MAX = 2**31 - 1


def parse_retry_after(value: str | None) -> int | None:
    """The same, in whole seconds, as the table stores it.

    None is meaningful and is not zero: zero would read as "retry immediately",
    which is the opposite of what the header asks. The caller stores the raw
    string alongside, so a header that cannot be read shows up as "present but
    unparsed" instead of silently counting as "they never send one".
    """
    seconds = retry_after_seconds(value)
    return None if seconds is None else math.ceil(min(seconds, _STORED_WAIT_MAX))


async def record(
    kind: str,
    *,
    endpoint: str,
    http_status: int | None = None,
    retry_after_raw: str | None = None,
    server_time_ms: int | None = None,
    elapsed_ms: int | None = None,
    rate_at_event: float | None = None,
    domain: str | None = None,
) -> None:
    """Persist one incident. Best-effort: never raises on the hot path."""
    if kind not in KINDS:
        raise ValueError(f"unknown archive event kind {kind!r}; expected one of {sorted(KINDS)}")
    _incidents[f"{endpoint}/{kind}"] += 1
    _tally("incidents", f"{endpoint}/{kind}")
    _last_incident.update(kind=kind, endpoint=endpoint, http_status=http_status,
                          at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
    target = _log_target["path"]
    if target is not None:
        domain = None
    try:
        from db import get_db
        conn = await get_db(target)
        try:
            await conn.execute(
                "INSERT INTO archive_events (occurred_at, endpoint, kind, http_status,"
                " retry_after, retry_after_raw, server_time_ms, elapsed_ms,"
                " rate_at_event, domain) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (
                    datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S"),
                    endpoint, kind, http_status,
                    parse_retry_after(retry_after_raw), retry_after_raw,
                    server_time_ms, elapsed_ms, rate_at_event, domain,
                ),
            )
            await conn.commit()
        finally:
            await conn.close()
    except Exception as exc:
        # A counter is worth less than the scan it is counting.
        logger.debug("archive event not recorded ({} on {}): {}", kind, endpoint, exc)


def server_time_ms_from(headers) -> int | None:
    """Their processing time, from the undocumented ``x-tr`` response header.

    Observed 2026-09-07 to track their side closely: 21250 on a reply that took
    27.3 s end to end, 2306 on one that took 7.8 s. Crossed with our own
    elapsed_ms it separates "archive.org is slow" from "we are queueing", which
    is the question underneath every latency measurement in this project.

    Undocumented, so it is read defensively and never required.
    """
    try:
        raw = headers.get("x-tr") or headers.get("X-TR")
    except AttributeError:
        return None
    if raw is None:
        return None
    try:
        return int(float(str(raw).strip()))
    except (TypeError, ValueError):
        return None


async def counts(hours: int = 24) -> dict[tuple[str, str], int]:
    """Incidents per (endpoint, kind) over the last *hours*.

    This is the before/after view: without it, changing a threshold is changing
    a number blind, which is exactly how the 80/min ceiling was picked.
    """
    since = (datetime.now(timezone.utc) - timedelta(hours=hours)).strftime(
        "%Y-%m-%dT%H:%M:%S")
    try:
        from db import get_db
        conn = await get_db()
        try:
            cur = await conn.execute(
                "SELECT endpoint, kind, COUNT(*) AS n FROM archive_events"
                " WHERE occurred_at >= ? GROUP BY endpoint, kind",
                (since,),
            )
            return {(r["endpoint"], r["kind"]): r["n"] for r in await cur.fetchall()}
        finally:
            await conn.close()
    except Exception as exc:
        logger.debug("archive event counts unavailable: {}", exc)
        return {}


async def purge(older_than_days: int = 90) -> int:
    """Drop incidents older than *older_than_days*. Its own retention, longer
    than the scans': comparing September with July is the whole point.

    The domain an incident names does not get that longer life. It is a
    domain somebody was looking at, and it is blanked once the scans of that
    time are gone (scan_retention_days; never, when scans are kept for ever):
    the row and its figures stay, which is all the comparison needs."""
    from config import settings
    now = datetime.now(timezone.utc)
    cutoff = (now - timedelta(days=older_than_days)).strftime("%Y-%m-%dT%H:%M:%S")
    try:
        from db import get_db
        conn = await get_db()
        try:
            cur = await conn.execute(
                "DELETE FROM archive_events WHERE occurred_at < ?", (cutoff,))
            days = settings.scan_retention_days
            if days and days > 0:
                await conn.execute(
                    "UPDATE archive_events SET domain = NULL"
                    " WHERE domain IS NOT NULL AND occurred_at < ?",
                    ((now - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%S"),))
            await conn.commit()
            return cur.rowcount or 0
        finally:
            await conn.close()
    except Exception as exc:
        logger.debug("archive event purge failed: {}", exc)
        return 0


async def forget_domain(domain: str) -> int:
    """Blank a domain in the incidents that name it, when its last scan is
    deleted. Returns how many rows were touched. Best-effort, like record()."""
    if not domain:
        return 0
    try:
        from db import get_db
        conn = await get_db()
        try:
            cur = await conn.execute(
                "UPDATE archive_events SET domain = NULL WHERE domain = ?", (domain,))
            await conn.commit()
            return cur.rowcount or 0
        finally:
            await conn.close()
    except Exception as exc:
        logger.debug("archive events not blanked: {}", exc)
        return 0


# --- what a process takes up from the log ------------------------------------
# The circuit breaker, the pauses and the rate governor live in the memory of a
# process. A restart (a crash, a deployment, the Settings page's restart
# button) started again at full rate with the breaker closed, and so did a
# process taking the turn from another one (services/archive_lock.py): the
# server after a command-line scan that had just been refused, and the other
# way round. Escalation to the 30-minute pause never built up across them.
# What those processes met is in this log, which they all share: a process
# reads it when it starts talking to archive.org, and takes up the pause and
# the slower rate it calls for (resume_from_log).
#
# Six hours of it: the longest run of hard blocks that can still matter, five
# trips each within ARCHIVE_HARD_STREAK_RESET of the next, and the 30 minutes
# of the last one.
_RESUME_LOOKBACK_SECONDS = 6 * 3600
_RESUME_MAX_ROWS = 5000
# The incidents that slowed the process that met them down. A 503 without
# Retry-After is their outage and changed nothing; a timeout is ours. A 403
# counts only for the pause its Retry-After asked for (refusals.met).
_RESUMED_KINDS = ("conn_refused", "http_429", "http_503", "http_refused", "http_block")
# A 429's pause is never shorter than this, as on the index (services/cdx.py).
_MIN_429_PAUSE_SECONDS = 30.0


def _log_path() -> Path:
    """The database whose log is read: the configured one, the one waytrace
    reads before a scan too (waytrace._peek), whether or not this process
    works in a scratch copy of it."""
    from config import settings
    return Path(str(settings.database_url or "waytrace.db")).expanduser()


def read_recent(path: Path, seconds: float, now: datetime | None = None) -> list[tuple[float, str, int | None]]:
    """(time.time() instant, kind, retry_after) of the incidents of the last
    `seconds` that slowed a process down, oldest first, read without writing
    anything. Empty when there is no such database or table."""
    if not path.is_file():
        return []
    now = now or datetime.now(timezone.utc)
    since = (now - timedelta(seconds=seconds)).strftime("%Y-%m-%dT%H:%M:%S")
    try:
        con = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)
    except sqlite3.Error:
        return []
    try:
        rows = con.execute(
            "SELECT occurred_at, kind, retry_after FROM archive_events"
            f" WHERE occurred_at >= ? AND kind IN ({', '.join('?' * len(_RESUMED_KINDS))})"
            " ORDER BY occurred_at DESC LIMIT ?",
            (since, *_RESUMED_KINDS, _RESUME_MAX_ROWS)).fetchall()
    except sqlite3.Error:
        return []
    finally:
        con.close()
    out = []
    for at, kind, retry_after in reversed(rows):
        try:
            when = datetime.strptime(str(at)[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc)
        except ValueError:
            continue
        out.append((when.timestamp(), kind, retry_after))
    return out


def implied_state(rows: list[tuple[float, str, int | None]], now: float) -> dict:
    """What these incidents left a process held to at `now` (time.time()):
    the hard-block state (archive_health.replay_refusals), the rate
    (archive_rate.rate_after) and the seconds of pause still to run."""
    from services import archive_health, archive_rate
    from services.scraper import _BACKOFF_MIN_SECONDS, _RETRY_AFTER_CAP_SECONDS

    refusals = [t for t, kind, _ in rows if kind == "conn_refused"]
    blocks = [t for t, kind, _ in rows if kind == "http_block"]
    cuts = [t for t, kind, retry_after in rows
            if kind in ("conn_refused", "http_429", "http_block") or (kind == "http_503" and retry_after is not None)]
    pause_until = 0.0
    for t, kind, retry_after in rows:
        asked = None
        if retry_after is not None:
            asked = min(max(float(retry_after), _BACKOFF_MIN_SECONDS), _RETRY_AFTER_CAP_SECONDS)
        if kind == "http_429":
            pause_until = max(pause_until, t + max(asked or 0.0, _MIN_429_PAUSE_SECONDS))
        elif kind in ("http_503", "http_refused", "http_block") and asked is not None:
            pause_until = max(pause_until, t + asked)
    return {
        "hard": archive_health.replay_refusals(refusals, blocks),
        "rate_per_minute": archive_rate.rate_after(cuts, now),
        "pause_seconds": max(0.0, pause_until - now),
    }


async def resume_from_log(*, others_since: float = 0.0) -> dict:
    """Take up, in this process, the pause and the slower rate that the
    incidents of the log call for (see the comment above), and say what was
    taken up: {"blocked_seconds", "paused_seconds", "rate_per_minute"}, each
    present only when it changed something here.

    `others_since` is the time.time() instant this process last let go of the
    turn: the refusals before it are its own and already counted. Never
    raises: a log that cannot be read leaves the process as it was."""
    from services import archive_health, archive_rate
    try:
        rows = await asyncio.to_thread(read_recent, _log_path(), _RESUME_LOOKBACK_SECONDS)
        if not rows:
            return {}
        state = implied_state(rows, time.time())
        taken: dict = {}
        blocked = archive_health.resume(state["hard"], others_since=others_since)
        if blocked > 0:
            taken["blocked_seconds"] = int(blocked)
        held, rate = archive_rate.hold_remaining(), archive_rate.current_rate_per_minute()
        archive_rate.resume(state["rate_per_minute"], state["pause_seconds"])
        if archive_rate.hold_remaining() > held:
            taken["paused_seconds"] = int(archive_rate.hold_remaining())
        if archive_rate.current_rate_per_minute() < rate:
            taken["rate_per_minute"] = archive_rate.current_rate_per_minute()
        if taken:
            logger.warning("archive.org incidents recorded by this machine are still in force; "
                           "taken up: {}", taken)
        return taken
    except Exception as exc:
        logger.debug("archive incident log not taken up: {}", exc)
        return {}
