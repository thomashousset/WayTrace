from __future__ import annotations

import asyncio
import gzip
import json
import math
import os
import re
import threading
import time
from pathlib import Path

import aiohttp
from loguru import logger

from config import settings
from services import archive_events, archive_health, archive_rate, identity, refusals, site_files, url_inventory
from services.net_guard import no_silent_retry
from services.filters import is_usable_capture  # the HTML/200 selection CDX used to do
from services.scraper import _get_global_sem  # shared archive.org concurrency cap
# Retry-After is read and bounded here exactly as it is for a page.
from services.scraper import _BACKOFF_MIN_SECONDS, _RETRY_AFTER_CAP_SECONDS, _parse_retry_after, not_reached

CDX_URL = "https://web.archive.org/cdx/search/cdx"

# Default wall-clock deadline for the /api/scan flow's CDX phase: bounds how
# long the paginated CDX index fetch may run before the scan proceeds with
# whatever pages were indexed so far.
_LEGACY_CDX_DEADLINE_SECONDS = 240

# Statuses that are archive.org's answer about the domain rather than a failure
# of the request. The Wayback Machine answers 403 for the domains it does not
# serve (x.com, reddit.com and twitter.com, for instance).
_REFUSAL_STATUSES = frozenset({403, 451})


class CdxRefused(RuntimeError):
    """archive.org refused the capture index for this domain. Asking again
    gets the same answer, so callers neither retry nor fall back."""


class CdxBlocked(RuntimeError):
    """archive.org refused the connection itself (TCP), the signature of this
    server's address being blocked. As for a page, nothing is asked again:
    no retry, and no fallback query from the caller."""


class CdxUntrusted(CdxBlocked):
    """The certificate presented for archive.org is not one this machine
    trusts: its own certificates are missing, or something on the network
    answers in archive.org's place. Nothing was asked of archive.org, so
    nothing counts against it, and asking again changes nothing."""


class CdxUnreachable(CdxBlocked):
    """archive.org was not reached from this machine: its name did not
    resolve, or there is no network here (scraper.not_reached). Nothing was
    asked of archive.org, so nothing counts against it."""


_UNTRUSTED_REASON = "certificate not trusted: the connection to archive.org was not opened"
_UNREACHABLE_REASON = "archive.org not reached from this machine: name not resolved or no network"
_BLOCKED_REASON = "archive.org refused the connection: this server's address looks blocked"
_WALL_REASON = "archive.org refused the connection to its index: a web page came back instead"


def _asked_pause(headers) -> float | None:
    """The pause a Retry-After header asks for, in seconds, within the bounds
    the scraper keeps for a page. None when the header is absent or cannot be
    read."""
    retry_after = _parse_retry_after(headers.get("Retry-After"))
    if retry_after is None:
        return None
    return min(max(retry_after, _BACKOFF_MIN_SECONDS), _RETRY_AFTER_CAP_SECONDS)


def _slow_everything_down(seconds: float) -> None:
    """archive.org asked this server to slow down, in its answer to an index
    request: a 429, or a 503 that carries Retry-After.

    The same answer to a page lowers the governor's rate and pauses every
    archive.org request of the process. On the index it did neither: the index
    request slept on its own while the pages of a scan in progress kept
    leaving, at a rate still free to climb. The limit is on this server's
    address, not on the endpoint that happened to say so."""
    archive_rate.report_refusal()
    archive_rate.hold(seconds, "asked")


def _default_cache_dir() -> Path:
    """Where the CDX cache lives.

    It used to sit next to the code, inside the container's ephemeral layer, so
    every image rebuild threw it away and the next scans re-queried archive.org
    for indexes we already had. The cache is the main lever we have for keeping
    load off archive.org, and a deploy must not cost it.

    Default: beside the database, which is the one directory every deployment
    already treats as persistent state (the /data volume under Docker, the repo
    root on bare metal). CDX_CACHE_DIR overrides it.
    """
    configured = getattr(settings, "cdx_cache_dir", "")
    if configured:
        return Path(configured)
    return Path(settings.database_url).expanduser().resolve().parent / "cdx-cache"


_CACHE_DIR = _default_cache_dir()
# How long a cached CDX result is served before we re-query archive.org. Repeat
# lookups of the same domain (preflight then scan, or two users) reuse it, which
# is the main lever for cutting archive.org load / throttling. 6h keeps it fresh.
_CACHE_TTL_SECONDS = 6 * 3600
# "Nothing archived" is kept for less time: it is the answer most likely to
# change, and the one that costs archive.org least to give again. It used not
# to be kept at all, so every look at such a domain was a request.
_EMPTY_CACHE_TTL_SECONDS = 3600
# Past this age a file is deleted (purge_cache_sync) and is never served, not
# even to stand in for an index that does not answer. Each file is named after
# a domain somebody looked at: nothing used to delete them.
_CACHE_MAX_AGE_SECONDS = 14 * 86400

# The query shape the preflight and the scan ask for first. Its file keeps the
# historical name, <domain>.json.gz; any other shape gets a suffix.
_PRIMARY_COLLAPSE = "timestamp:6"


def _cache_path(domain: str, collapse: str | None = _PRIMARY_COLLAPSE) -> Path:
    """One file per domain and per query shape.

    The key used to be the domain alone: the scan's fallback query
    (collapse=urlkey, one capture per URL) was written to the same file as
    the normal one, and for six hours the scope page was handed an index with
    no evolution in time, presented as the usual one. "~" cannot be part of a
    domain name, so a suffixed file never collides with another domain's."""
    safe = domain.replace("/", "_").replace(":", "_")
    if collapse != _PRIMARY_COLLAPSE:
        safe += "~" + (re.sub(r"[^a-z0-9]+", "-", (collapse or "none").lower()).strip("-") or "none")
    return _CACHE_DIR / f"{safe}.json.gz"


def _load_cache_sync(domain: str, ttl: int | None = None,
                     collapse: str | None = _PRIMARY_COLLAPSE) -> dict | None:
    p = _cache_path(domain, collapse)
    if not p.exists():
        return None
    try:
        with gzip.open(p, "rt", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict) or not isinstance(data.get("snapshots"), list):
            raise ValueError("not a cached index")
    except Exception as exc:
        # Every exception, and the file goes: a file damaged past its header
        # raises zlib.error, which the narrower clause here let through. The
        # read comes before any request, so that domain then failed on every
        # look until somebody deleted the file by hand.
        logger.warning("CDX cache file for {} unreadable, removed: {!r}", domain, exc)
        try:
            p.unlink()
        except OSError:
            pass
        return None
    age = time.time() - (data.get("cached_at") or 0)
    if ttl is not None:
        limit = ttl if data["snapshots"] else min(ttl, _EMPTY_CACHE_TTL_SECONDS)
        if age > limit:
            logger.info("CDX cache stale for {} (age {}s > {}s)", domain, int(age), limit)
            return None
    logger.info("CDX cache hit for {} ({} snapshots)", domain, data.get("total_found", 0))
    return data


def _inventory_path(domain: str, collapse: str | None = _PRIMARY_COLLAPSE) -> Path:
    """The URL inventory built from that index (services/url_inventory.py),
    beside it in a file of its own: the preflight reads the index on every
    look at the scope page and has no use for the inventory, which a scan
    reads once. Named after the index file, so forgetting a domain and the
    purge find it the same way."""
    main = _cache_path(domain, collapse)
    return main.with_name(main.name[:-len(".json.gz")] + "~inventory.json.gz")


def _write_atomically(path: Path, write) -> None:
    tmp = path.with_name(f"{path.name}.{os.getpid()}-{threading.get_ident()}.tmp")
    try:
        write(tmp)
        os.replace(tmp, path)
    except Exception:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise


def _save_cache_sync(domain: str, result: dict,
                     collapse: str | None = _PRIMARY_COLLAPSE) -> None:
    path = _cache_path(domain, collapse)
    # Written beside its final name and moved into place: two lookups of one
    # domain used to write the same file at the same time, and a reader could
    # open it half written.
    tmp = path.with_name(f"{path.name}.{os.getpid()}-{threading.get_ident()}.tmp")
    packed = result.get("urls_packed")
    index = {k: v for k, v in result.items() if k != "urls_packed"}
    try:
        _CACHE_DIR.mkdir(parents=True, exist_ok=True)
        side = _inventory_path(domain, collapse)
        try:
            if packed:
                # Already compressed JSON: written as it is. First, so that
                # an index file never stands next to the inventory of an
                # older one.
                def _write_side(target: Path) -> None:
                    target.write_bytes(packed)
                _write_atomically(side, _write_side)
            else:
                side.unlink(missing_ok=True)
        except Exception as exc:
            # The index is what saves requests: it is written whatever
            # happens to its inventory.
            logger.warning("URL inventory cache write failed: {}", exc)
            try:
                side.unlink(missing_ok=True)
            except OSError:
                pass
        with gzip.open(tmp, "wt", encoding="utf-8") as f:
            json.dump({**index, "cached_at": time.time(), "collapse": collapse}, f)
        os.replace(tmp, path)
        logger.info("CDX cached for {} ({} snapshots)", domain, result.get("total_found", 0))
    except Exception as exc:
        logger.warning("CDX cache write failed: {}", exc)
        try:
            tmp.unlink()
        except OSError:
            pass


async def _load_cache(domain: str, ttl: int | None = None,
                      collapse: str | None = _PRIMARY_COLLAPSE) -> dict | None:
    return await asyncio.to_thread(_load_cache_sync, domain, ttl, collapse)


async def _save_cache(domain: str, result: dict,
                      collapse: str | None = _PRIMARY_COLLAPSE) -> None:
    await asyncio.to_thread(_save_cache_sync, domain, result, collapse)


def cache_max_age_seconds() -> int:
    """How long a cached index may stay on disk: as long as scans are kept,
    and never more than _CACHE_MAX_AGE_SECONDS (also the bound when scans are
    kept for ever)."""
    days = settings.scan_retention_days
    if days and days > 0:
        return min(_CACHE_MAX_AGE_SECONDS, int(days * 86400))
    return _CACHE_MAX_AGE_SECONDS


def _cache_files() -> list[Path]:
    """The files this module wrote in its cache folder, and only those: the
    folder is configurable and may hold something else."""
    try:
        return [p for p in _CACHE_DIR.iterdir()
                if p.is_file() and (p.name.endswith(".json.gz") or p.name.endswith(".tmp"))]
    except OSError:
        return []


def purge_cache_sync(max_age_seconds: int | None = None, max_bytes: int | None = None) -> dict:
    """Delete the cached indexes past their age, then the oldest ones until
    the folder is back under its size bound. Returns what was done.

    Nothing deleted anything here: the folder grew for ever and was a dated
    list of every domain looked at since the instance was installed, long
    after the scans themselves had been deleted."""
    if max_age_seconds is None:
        max_age_seconds = cache_max_age_seconds()
    if max_bytes is None:
        max_bytes = max(0, int(settings.cdx_cache_max_mb)) * 1024 * 1024
    now = time.time()
    kept: list[tuple[float, int, Path]] = []
    removed = 0
    for p in _cache_files():
        try:
            st = p.stat()
        except OSError:
            continue
        # A leftover temporary file is a write that never finished.
        too_old = now - st.st_mtime > (3600 if p.name.endswith(".tmp") else max_age_seconds)
        if too_old:
            try:
                p.unlink()
                removed += 1
            except OSError:
                pass
        else:
            kept.append((st.st_mtime, st.st_size, p))
    total = sum(size for _m, size, _p in kept)
    if max_bytes > 0 and total > max_bytes:
        for _mtime, size, p in sorted(kept):          # oldest first
            if total <= max_bytes:
                break
            try:
                p.unlink()
                removed += 1
                total -= size
            except OSError:
                pass
    return {"removed": removed, "bytes": total}


async def purge_cache() -> dict:
    return await asyncio.to_thread(purge_cache_sync)


def _cache_stats_sync() -> dict:
    files = [p for p in _cache_files() if p.name.endswith(".json.gz")]
    size = 0
    for p in files:
        try:
            size += p.stat().st_size
        except OSError:
            pass
    return {"files": len(files), "bytes": size}


async def cache_stats() -> dict:
    """Counts only, for /api/diagnostics: files and bytes on disk, queries
    not asked again for now, and index requests in flight."""
    now = time.monotonic()
    return {**await asyncio.to_thread(_cache_stats_sync),
            "max_bytes": max(0, int(settings.cdx_cache_max_mb)) * 1024 * 1024,
            "max_age_seconds": cache_max_age_seconds(),
            "not_asked_again": sum(1 for until, _k, _r in _unanswered.values() if until > now),
            "in_flight": len(_inflight)}


def _forget_domain_sync(domain: str) -> int:
    safe = domain.replace("/", "_").replace(":", "_")
    removed = 0
    for p in _cache_files():
        if p.name == f"{safe}.json.gz" or p.name.startswith(f"{safe}~") or p.name.startswith(f"{safe}.json.gz."):
            try:
                p.unlink()
                removed += 1
            except OSError:
                pass
    return removed


async def forget_domain(domain: str) -> int:
    """Delete everything kept about a domain's index: the cached files, in
    every query shape, and the failures remembered in memory. Called when the
    last scan of that domain is deleted, so that deleting a scan also deletes
    the trace that the domain was looked at."""
    for key in [k for k in _unanswered if k[0] == domain]:
        _unanswered.pop(key, None)
    return await asyncio.to_thread(_forget_domain_sync, domain)


def _stale_cache_sync(domain: str) -> dict | None:
    for collapse in (_PRIMARY_COLLAPSE, "urlkey"):
        data = _load_cache_sync(domain, None, collapse)
        if data is None:
            continue
        age = time.time() - (data.get("cached_at") or 0)
        if age <= cache_max_age_seconds():
            return {**data, "stale": age > _CACHE_TTL_SECONDS}
    return None


def _cached_inventory_sync(domain: str, collapse: str | None = None) -> tuple[bytes, float] | None:
    shapes = (collapse,) if collapse is not None else (_PRIMARY_COLLAPSE, "urlkey")
    for shape in shapes:
        side = _inventory_path(domain, shape)
        try:
            age = time.time() - side.stat().st_mtime
            if age > cache_max_age_seconds():
                continue
            return side.read_bytes(), age
        except OSError:
            continue
    return None


async def cached_inventory(domain: str, collapse: str | None = None) -> tuple[bytes, float] | None:
    """The URL inventory kept beside the cached index of a domain, compressed
    as url_inventory.pack writes it, and its age in seconds; None when there
    is none. With `collapse`, only the one built from that query shape;
    without, the usual shape first. Sends nothing: it is how a scan that was
    handed its captures, and so never reads the index, still gets the
    inventory of the index the scope page read."""
    return await asyncio.to_thread(_cached_inventory_sync, domain, collapse)


async def cached_index(domain: str) -> dict | None:
    """The index held on disk for a domain, whatever its age within what is
    kept, or None. For when archive.org cannot be asked or has not answered:
    the archived past does not change, so an index a few days old is still
    exact and only lacks the most recent captures. Sends nothing. The result
    carries `cached_at` and `stale` (older than the usual six hours)."""
    return await asyncio.to_thread(_stale_cache_sync, domain)


# --- what is remembered between two calls, in memory ------------------------
# An index that did not answer, answered with an error, or was refused, is not
# asked again at once: "Try reading the index again" used to send the same
# heavy requests a second time, a few seconds after they had failed. Kept in
# memory and not on disk, since it names domains.
_UNANSWERED_SECONDS = {"timeout": 120.0, "error": 60.0, "refused": 3600.0, "blocked": 120.0}
_UNANSWERED_MAX = 512
# (domain, collapse) -> (time.monotonic() until which it is not asked, kind, reason)
_unanswered: dict[tuple[str, str | None], tuple[float, str, str]] = {}
# (domain, collapse, limit, max) -> [task, callers waiting on it, its requests
# and incidents (archive_events.apart)]: one request in flight per index,
# however many callers want it at the same moment.
_inflight: dict[tuple, list] = {}
# Answers 429 on the index since the last good one. Each doubles the pause of
# our own, 30 s to 8 min: it started again at 30 s with every call, so a person
# trying again was answered 429 once a minute for as long as they tried.
_throttled = {"in_a_row": 0}


def _remember_unanswered(domain: str, collapse: str | None, kind: str, reason: str) -> None:
    now = time.monotonic()
    if len(_unanswered) >= _UNANSWERED_MAX:
        for key in [k for k, v in _unanswered.items() if v[0] <= now]:
            _unanswered.pop(key, None)
        if len(_unanswered) >= _UNANSWERED_MAX:
            _unanswered.clear()
    _unanswered[(domain, collapse)] = (now + _UNANSWERED_SECONDS[kind], kind, reason)


def seconds_before_asking_again(domain: str, collapse: str | None = "timestamp:6") -> int | None:
    """How long a failed index is not asked again, None when it may be now.
    The whole pause and not what is left of it: on a service with accounts the
    remainder would say when somebody else looked at this domain."""
    entry = _unanswered.get((domain, collapse))
    if entry is None or entry[0] <= time.monotonic():
        return None
    return int(_UNANSWERED_SECONDS[entry[1]])


def _raise_if_unanswered(domain: str, collapse: str | None) -> None:
    """Fail at once, with no request, when this same query failed a moment
    ago. The text is the one the failure itself produced, so the person is
    told the same thing (see routers.scan.classify_failure)."""
    entry = _unanswered.get((domain, collapse))
    if entry is None:
        return
    until, kind, reason = entry
    left = until - time.monotonic()
    if left <= 0:
        _unanswered.pop((domain, collapse), None)
        return
    if kind == "refused":
        raise CdxRefused(reason)
    if kind == "blocked":
        raise CdxBlocked(f"{reason} (not asked again for another {int(left) + 1}s)")
    raise RuntimeError(f"{reason} (not asked again for another {int(left) + 1}s)")


def reset_state_for_tests() -> None:
    _unanswered.clear()
    _inflight.clear()
    _throttled["in_a_row"] = 0


def _attempt_timeout(deadline: float, request_timeout: int, now: float | None = None) -> float:
    """How long a single CDX request may take without overrunning the call.

    The deadline used to be checked only before starting an attempt, so an
    attempt that started just under it still got its full request_timeout on top.
    Observed: a 55 s deadline produced a 98 s call, because the second attempt
    started at t+50 and then ran its own 45 s.
    Clamping the per-request timeout to whatever is left makes the announced
    deadline the real one.
    """
    remaining = deadline - (time.monotonic() if now is None else now)
    return max(0.0, min(float(request_timeout), remaining))


async def _record_index_failure(
    exc: BaseException, domain: str, started: float, *, endpoint: str,
) -> None:
    """Log one index-phase failure under its real name.

    A ClientResponseError carries the status archive.org actually returned, so a
    503 is recorded as their outage rather than as our expiry. Anything else is
    a network-level failure, where only a TCP refusal means "this IP is being
    rejected".
    """
    if isinstance(exc, aiohttp.ClientResponseError):
        kind = archive_events.classify_status(exc.status) or (
            "http_refused" if exc.status in refusals.REFUSAL_STATUSES else "http_5xx")
        status = exc.status
    else:
        kind = archive_events.classify_exception(exc)
        status = None
    await archive_events.record(
        kind, endpoint=endpoint, http_status=status,
        elapsed_ms=int((time.monotonic() - started) * 1000),
        rate_at_event=archive_rate.current_rate_per_minute(),
        domain=domain,
    )


async def _met_a_wall(raw: bytes, resp, domain: str, endpoint: str, started: float) -> bool:
    """True when a web page came back in place of the index: a block page
    answered with a 200, or an error. Reported as a refusal
    (services/refusals.py): it used to reach no breaker, and the fallback
    query left at once."""
    if raw.lstrip()[:1] != b"<":
        return False
    await refusals.met(
        domain, endpoint=endpoint, status=resp.status, headers=resp.headers,
        elapsed_ms=int((time.monotonic() - started) * 1000))
    return True


def build_cdx_params(
    domain: str,
    *,
    resume_key: str | None = None,
    limit: int | None = None,
    collapse: str | None = "timestamp:6",
) -> dict:
    """Return the shared CDX query params. Used by both preflight and collector.

    *collapse* defaults to ``timestamp:6``. archive.org keeps a single
    snapshot per (URL, YYYY-MM) bucket, which trades a bit of temporal
    granularity for **path diversity**. Without it, archive.org returns
    snapshots sorted by urlkey, so for a popular site like stripe.com
    a 20 000-row budget gets eaten entirely by ~20 k captures of the
    same homepage URL. every other path (``/docs``, ``/pricing``,
    ``/jobs``, ``/.well-known/security.txt``) never makes it into the
    sample. ``timestamp:6`` keeps month-level evolution while exposing
    the full URL surface to the post-CDX path-scoring filter.

    **No server-side ``filter=``.** The query used to carry
    ``filter=statuscode:200`` and ``filter=mimetype:text/html``. A filter
    prevents archive.org from ever stopping early on ``limit``: it has to walk
    the whole domain index looking for matches, and the sparser the matches the
    longer that takes. Measured on an index of only 98 pages: 8.7 s without the
    filters, over 50 s with them, past the deadline the scan allows itself.
    Index size did not predict it: an index of 958 pages took 108 s and one of
    159 pages 32.7 s on the same query shape.
    Dropping them is also cheaper for archive.org, a bounded range read instead
    of a full scan, at the cost of transferring rows we discard. The same
    selection is now made in ``filters.is_usable_capture``.

    ``collapse`` stays on the server. Measured on the same day, it costs
    nothing (one domain answered in 19.4 s with it and 26.2 s without) and
    removing it destroys path diversity: without it, two of the domains
    measured both returned 15 000 rows covering exactly **one** distinct path, the whole
    budget spent on one URL's capture history.
    """
    params: dict = {
        "url": f"*.{domain}/*",
        "output": "json",
        "fl": "timestamp,original,statuscode,mimetype,digest",
        "showResumeKey": "true",
    }
    if collapse:
        params["collapse"] = collapse
    if resume_key:
        params["resumeKey"] = resume_key
    if limit is not None:
        params["limit"] = limit
    return params


# Measured on four domains, the usable share of the returned rows is
# **45 to 70 %**, not the
# 10 to 30 % this comment claimed before anyone measured it. That share sets how
# far the request limit must be raised now that the filtering happens on our
# side, so being wrong by a factor of three here would have picked a badly wrong
# multiplier. See CDX_DILUTION_FACTOR.

# Multiplier applied to the request limit to compensate for the rows we now
# fetch and discard. Set from the worst usable share measured, 44.9 %,
# so a request still yields about as many usable captures as the
# server-filtered query returned.
CDX_DILUTION_FACTOR = 2.5


def detect_and_strip_resume_key(data: list) -> tuple[str | None, list]:
    """If the last row is a lone resumeKey string, return (key, data without it)."""
    if data and isinstance(data[-1], list) and len(data[-1]) == 1:
        possible = data[-1][0]
        if isinstance(possible, str) and len(possible) > 20:
            return possible, data[:-1]
    return None, data


_CDX_HEADER_FIRST_COL = {"timestamp", "original", "urlkey"}


def parse_cdx_rows(data: list) -> list[dict]:
    """Parse CDX JSON rows into snapshot dicts.

    Handles both header-present and header-absent shapes. Rows with fewer
    than 5 fields are skipped silently (defensive against CDX quirks).
    """
    if not data:
        return []
    first = data[0] if data else None
    if first and isinstance(first, list) and first and first[0] in _CDX_HEADER_FIRST_COL:
        data = data[1:]
    rows: list[dict] = []
    for entry in data:
        if not isinstance(entry, list) or len(entry) < 5:
            continue
        row = {
            "timestamp": entry[0],
            "url": entry[1],
            "status": entry[2],
            "mimetype": entry[3],
            "digest": entry[4],
        }
        if len(entry) > 5:
            # The capture's size, should the query ever ask for it (it does
            # not: see build_cdx_params). Read by the URL inventory only.
            row["length"] = entry[5]
        rows.append(row)
    return rows


def _salvage_partial_cdx_json(raw: bytes, exc: json.JSONDecodeError, domain: str) -> list | None:
    """Best-effort recovery when CDX streams a malformed row in a huge payload.

    The response shape is a JSON array of arrays. On malformed input we
    truncate at the last complete row boundary (``],``) before the failure
    position, close the array, and reparse. Returns None if no safe
    truncation point is found. callers should treat that as terminal.
    """
    # bytes.decode(errors="replace") cannot raise, and bytes slicing clamps
    # out-of-range positions. so no try/except needed.
    text = raw[: exc.pos].decode("utf-8", errors="replace")

    cut = text.rfind("],")
    if cut <= 0:
        return None

    candidate = text[: cut + 1] + "]"
    try:
        data = json.loads(candidate)
    except json.JSONDecodeError:
        return None

    if not isinstance(data, list):
        return None

    logger.warning(
        "Salvaged {} CDX rows for {} after malformed JSON at char {} "
        "(dropped the trailing malformed portion)",
        len(data), domain, exc.pos,
    )
    return data


# An attempt is only sent with at least this share of the time one attempt is
# meant to have. A retry used to leave with whatever was left before the
# deadline: measured on an index that does not answer, the second request of a
# preflight had 4.9 s where the first had 45, a full index walk on archive.org
# for a request that could not succeed.
_MIN_ATTEMPT_SHARE = 0.5
# A slow answer is worth waiting for, a connection that is not made is not.
_CONNECT_SECONDS = 15


def _is_own_timeout(exc: BaseException, connected: bool | None) -> bool:
    """True when what ended the request is our own deadline on an index that
    was reached and has not answered yet. That is not a refusal and says
    nothing about this server's address: it pauses the index alone
    (archive_health.record_index_timeout).

    A deadline that falls before the connection is even made is another
    matter (`connected` is False): an address being dropped without an answer
    looks exactly like that, so it keeps feeding the breaker that pauses
    everything, as every expiry used to."""
    if isinstance(exc, aiohttp.ClientResponseError):
        return False
    return archive_events.classify_exception(exc) == "timeout" and connected is not False


def _connection_trace() -> aiohttp.TraceConfig:
    """Notes, on the dict passed as trace_request_ctx, whether the request got
    as far as a connection: {"connected": False} while one is being opened,
    True once it is open or one was reused."""
    trace = aiohttp.TraceConfig()

    async def _opening(_session, ctx, _params) -> None:
        state = getattr(ctx, "trace_request_ctx", None)
        if isinstance(state, dict):
            state["connected"] = False

    async def _open(_session, ctx, _params) -> None:
        state = getattr(ctx, "trace_request_ctx", None)
        if isinstance(state, dict):
            state["connected"] = True

    trace.on_connection_create_start.append(_opening)
    trace.on_connection_create_end.append(_open)
    trace.on_connection_reuseconn.append(_open)
    return trace


async def fetch_cdx_snapshots(
    domain: str,
    *,
    max_snapshots: int = 50000,
    deadline_seconds: int = _LEGACY_CDX_DEADLINE_SECONDS,
    request_timeout: int = 120,
    retries: int | None = None,
    server_limit: int | None = None,
    collapse: str | None = "timestamp:6",
    use_cache: bool = True,
    cache_ttl: int | None = _CACHE_TTL_SECONDS,
) -> dict:
    """Fetch every CDX page for ``domain`` with budget-aware pagination.

    *deadline_seconds* caps the whole call (init request + retries + resume
    pages); *request_timeout* caps a single HTTP request; *retries*
    overrides the global archive_retry_count for callers that need fail-
    fast behaviour (preflight UI probe). *server_limit* sets the CDX ``limit``
    param so archive.org stops early instead of scanning + collapsing the
    entire index for huge domains (lemonde.fr, wordpress.org) - that full
    scan is what makes the unbounded query time out.

    Before any request: a cached answer is returned as it is, a query that
    failed a moment ago fails again at once (_raise_if_unanswered), and a
    caller asking for an index that is already being fetched waits for that
    fetch instead of sending its own.
    """
    if use_cache:
        cached = await _load_cache(domain, ttl=cache_ttl, collapse=collapse)
        if cached is not None:
            return cached
    _raise_if_unanswered(domain, collapse)

    # Two people opening the scope page of one domain at the same moment each
    # sent their own copy of the heaviest request this server makes.
    key = (domain, collapse, server_limit, max_snapshots)
    loop = asyncio.get_running_loop()
    flight = _inflight.get(key)
    if flight is None or flight[0].done() or flight[0].get_loop() is not loop:
        # Its requests are counted apart, then whole in each caller's scan:
        # a scan that waited for another account's read and showed none of
        # its requests told that somebody else was reading this index.
        cost = archive_events.new_tally()
        task = loop.create_task(_fetch_cdx_live(
            domain, max_snapshots=max_snapshots, deadline_seconds=deadline_seconds,
            request_timeout=request_timeout, retries=retries, server_limit=server_limit,
            collapse=collapse, use_cache=use_cache,
        ), context=archive_events.apart(cost))
        flight = [task, 0, cost]
        _inflight[key] = flight

        def _landed(_task, key=key, flight=flight) -> None:
            if _inflight.get(key) is flight:
                _inflight.pop(key, None)
            if not _task.cancelled():
                _task.exception()      # read, so asyncio does not report it as lost
        task.add_done_callback(_landed)
    flight[1] += 1
    try:
        # Shielded: one caller going away (a cancelled scan) must not take the
        # answer from the others.
        return await asyncio.shield(flight[0])
    finally:
        flight[1] -= 1
        archive_events.count_shared(flight[2])
        if flight[1] == 0 and not flight[0].done():
            # Nobody is waiting any more: stop asking.
            flight[0].cancel()


def _inventory_cap() -> int:
    """URL_INVENTORY_MAX, the addresses an inventory keeps; 0 builds none."""
    try:
        return max(0, int(getattr(settings, "url_inventory_max", 0) or 0))
    except (TypeError, ValueError):
        return 0


def _revisits(rows: list[dict]) -> list[dict]:
    """The rows of captures that repeat an earlier one: the archive came back,
    found the same content and stored only that. The index gives them no
    status and no type, so they are never chosen for download, but their
    digest tells which page was still there at that date
    (services/known_captures.py)."""
    return [{"timestamp": r["timestamp"], "url": r["url"], "digest": r["digest"]}
            for r in rows if r.get("mimetype") == "warc/revisit" and r.get("digest")]


async def _feed_inventory(inventory: url_inventory.Builder | None, rows: list[dict]) -> None:
    """Hand one page of parsed rows to the inventory, off the event loop. It
    never costs the index: a failure there only loses the inventory."""
    if inventory is None or not rows:
        return
    try:
        await asyncio.to_thread(inventory.add_rows, rows)
    except Exception as exc:
        logger.warning("URL inventory: rows not counted: {!r}", exc)


async def _finish_inventory(inventory: url_inventory.Builder, collapse: str | None) -> bytes | None:
    try:
        return await asyncio.to_thread(
            inventory.finish_packed, _inventory_cap(), url_inventory.sampling_of(collapse))
    except Exception as exc:
        logger.warning("URL inventory not built: {!r}", exc)
        return None


async def _fetch_cdx_live(
    domain: str,
    *,
    max_snapshots: int,
    deadline_seconds: int,
    request_timeout: int,
    retries: int | None,
    server_limit: int | None,
    collapse: str | None,
    use_cache: bool,
) -> dict:
    """The requests behind fetch_cdx_snapshots, for one index nobody else is
    already fetching."""
    params = build_cdx_params(domain, limit=server_limit, collapse=collapse)

    timeout = aiohttp.ClientTimeout(total=request_timeout)
    last_error: Exception | None = None
    last_was_own_timeout = False
    asked_to_wait = 0.0      # a pause archive.org asked for that outlasts this call
    all_snapshots: list[dict] = []
    deadline = time.monotonic() + deadline_seconds
    if retries is None:
        retries = settings.archive_retry_count
    # What one attempt is meant to have, and the least it is sent with.
    full_attempt = min(float(request_timeout), float(deadline_seconds))
    least_attempt = full_attempt * _MIN_ATTEMPT_SHARE
    attempts_sent = 0
    # The URL inventory, built from every row as it is parsed (see
    # services/url_inventory.py). Built here because these rows are the only
    # ones: the cache keeps the usable captures, and the scan the pages it
    # chose. None when URL_INVENTORY_MAX is 0.
    inventory = url_inventory.Builder(domain) if _inventory_cap() > 0 else None

    # Circuit breaker: if archive.org is already in cooldown, fail fast instead
    # of adding load to a host that is struggling (protects the server IP).
    paused = _index_paused_reason()
    if paused:
        raise RuntimeError(paused)

    # Same identity as the scraper (services/identity.py). archive.org's only
    # written requirement for automated access is a descriptive User-Agent
    # naming the tool and its version; this session used to send none, so every
    # index request went out as aiohttp's default "Python/3.x aiohttp/3.y".
    # The session headers cover the resume pages too, which reuse it.
    headers = {"User-Agent": await identity.current_user_agent()}
    async with aiohttp.ClientSession(timeout=timeout, headers=headers,
                                     trace_configs=[_connection_trace()]) as session:
        no_silent_retry(session)
        for attempt in range(1 + retries):
            # Honour the wall-clock budget BEFORE issuing another retry.
            # Without this a 120s-per-request timeout × 4 retries can sit
            # for 8+ minutes on a flaky archive.org while the user just
            # wanted a quick preflight.
            if time.monotonic() > deadline:
                break
            # Stopwatch starts INSIDE the slot, on purpose. It used to start
            # here, before acquiring the global concurrency permit and the rate
            # token, so the "archive.org latency" it produced was really our own
            # queueing plus their response time, and it grew whenever we were
            # busy. What is recorded below is the HTTP request alone.
            _request_seconds = 0.0
            _rate_limited = False
            _throttle_wait = 0.0
            # Start of the attempt, including the wait for a permit and a rate
            # token. _request_start below times the HTTP call alone and feeds
            # record_latency; this one times what the incident log reports, so a
            # failure that happened while queueing is not read as archive.org
            # being slow.
            _attempt_start = time.monotonic()
            # Filled in by the connection trace: did the request reach them.
            _reached = {"connected": None}
            try:
                async with archive_rate.index_slot(_get_global_sem(), max_wait=deadline - time.monotonic()):
                    # The wait may have outlasted the start of a pause: this
                    # request left during a hard block decided meanwhile.
                    paused = _index_paused_reason()
                    if paused:
                        raise _Paused(paused)
                    # Recomputed here, not before the slot: waiting for a permit
                    # and a rate token spends the deadline too, and on a busy
                    # process that wait is the larger part.
                    attempt_timeout = _attempt_timeout(deadline, request_timeout)
                    if attempt_timeout <= 0 or attempt_timeout < least_attempt:
                        # Not sent: too little time left for it to succeed.
                        raise archive_rate.NoSlot(
                            f"no turn within {deadline_seconds}s to ask the capture index")
                    _request_start = time.monotonic()
                    attempts_sent += 1
                    archive_events.note_request("cdx")
                    async with session.get(
                        CDX_URL, params=params, allow_redirects=False,
                        timeout=aiohttp.ClientTimeout(total=attempt_timeout, sock_connect=_CONNECT_SECONDS),
                        trace_request_ctx=_reached,
                    ) as resp:
                        if resp.status == 429:
                            # Rate-limited: count it toward the breaker and stop
                            # early once it trips rather than sleeping +
                            # retrying into the wall. The sleep happens after
                            # the slot is released, so a retry wait no longer
                            # holds one of the few global permits.
                            archive_health.record_failure()
                            _rate_limited = True
                            # Our own back-off, or Retry-After when it asks
                            # for longer: never a shorter wait than before.
                            # It starts now and holds every request back,
                            # like the pause a page sets (see
                            # _slow_everything_down).
                            _throttle_wait = max(
                                30.0 * 2 ** min(_throttled["in_a_row"], 4),
                                _asked_pause(resp.headers) or 0.0)
                            _throttled["in_a_row"] += 1
                            _slow_everything_down(_throttle_wait)
                            await archive_events.record(
                                "http_429", endpoint="cdx", http_status=429,
                                retry_after_raw=resp.headers.get("Retry-After"),
                                server_time_ms=archive_events.server_time_ms_from(
                                    resp.headers),
                                elapsed_ms=int((time.monotonic() - _attempt_start) * 1000),
                                rate_at_event=archive_rate.current_rate_per_minute(),
                                domain=domain,
                            )
                        else:
                            if resp.status == 503:
                                # Asked to wait: the pause is everyone's, as
                                # for a page, and the retry below waits for
                                # it. A 503 without Retry-After changes
                                # nothing.
                                _asked = _asked_pause(resp.headers)
                                if _asked is not None:
                                    _throttle_wait = _asked
                                    _slow_everything_down(_asked)
                            resp.raise_for_status()
                            raw = await resp.read()
                            _request_seconds = time.monotonic() - _request_start

            except _Paused as exc:
                # Nothing was sent, so nothing is remembered as unanswered.
                raise RuntimeError(str(exc)) from None
            except archive_rate.PausedTooLong as exc:
                # A pause archive.org asked for ends after this call must
                # answer. It used to be waited out all the same, one of the
                # few permits held: a scope page announced at 90 s at most
                # turned for ten minutes.
                raise RuntimeError(
                    f"archive.org asked for a pause; cooling down for {math.ceil(exc.seconds)}s "
                    "before more requests") from None
            except archive_rate.NoSlot as exc:
                if last_error is None:
                    # Nobody was asked anything: other requests of this
                    # server had the turn. Nothing to remember either.
                    raise RuntimeError(f"{exc}; cooling down before more requests") from None
                break
            except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
                last_error = exc
                if isinstance(exc, aiohttp.ClientConnectorCertificateError):
                    # It went to the breaker, retried three times, and the
                    # person read that archive.org had refused the request.
                    logger.error("CDX: {}: {}", _UNTRUSTED_REASON, exc.certificate_error)
                    raise CdxUntrusted(_UNTRUSTED_REASON) from exc
                if not_reached(exc):
                    # A DNS or network failure of this machine went to the
                    # breaker, paused every scan, and was read as archive.org
                    # refusing the request.
                    logger.warning("CDX: {}: {}", _UNREACHABLE_REASON, exc)
                    raise CdxUnreachable(_UNREACHABLE_REASON) from exc
                if archive_events.classify_exception(exc) == "conn_refused":
                    # The connection itself refused. It went to the breaker
                    # as a soft failure and was asked again 5 s later, then
                    # by the fallback query: five connections to an address
                    # that refuses them, for one index, and the rate never
                    # came down. A page stops at the first refusal, since
                    # retrying only confirms the block and deepens it: the
                    # index now does the same.
                    archive_rate.report_refusal()
                    archive_health.record_hard_block()
                    await _record_index_failure(exc, domain, _attempt_start, endpoint="cdx")
                    _remember_unanswered(domain, collapse, "blocked", _BLOCKED_REASON)
                    raise CdxBlocked(_BLOCKED_REASON) from exc
                # Our own deadline on an index that was reached is not a
                # refusal: it used to open the breaker that pauses every scan
                # (two slow preflights did it, for 179 s). It now counts
                # towards a pause of the index alone. Everything else, an
                # error they answered or a connection that failed, goes to the
                # breaker as before.
                last_was_own_timeout = _is_own_timeout(exc, _reached["connected"])
                if (not isinstance(exc, aiohttp.ClientResponseError)
                        and archive_events.classify_exception(exc) == "timeout"):
                    # Every expiry counts here, so the index is left alone
                    # after five of them whatever their cause.
                    archive_health.record_index_timeout()
                if not last_was_own_timeout:
                    archive_health.record_failure()
                # Name what happened. This single branch used to swallow a 503,
                # an expiry and a TCP refusal alike, which is why an IP block
                # during the index phase was indistinguishable from a slow
                # archive.org.
                await _record_index_failure(exc, domain, _attempt_start, endpoint="cdx")
                if (isinstance(exc, aiohttp.ClientResponseError)
                        and exc.status in _REFUSAL_STATUSES):
                    # The same answer every time, so no retry here and no
                    # fallback query from the caller. It still went to the
                    # breaker and the incident log above, like any failure:
                    # should a 403 ever mean this server is blocked, five of
                    # them still pause every scan.
                    refusal = (f"archive.org refuses the capture index for {domain} "
                               f"(HTTP {exc.status})")
                    _remember_unanswered(domain, collapse, "refused", refusal)
                    raise CdxRefused(refusal) from exc
                if archive_health.is_open() or archive_health.index_is_open():
                    # archive.org is unhealthy; bail out instead of hammering.
                    break
                # Not less than a pause archive.org asked for with this very
                # answer: waited here, the retry does not sit on one of the
                # few global permits until the pause is over.
                delay = max(5 * (2 ** attempt), _throttle_wait)
                if attempt >= retries or deadline - (time.monotonic() + delay) < least_attempt:
                    asked_to_wait = _throttle_wait
                    # No retry will be sent after it: do not wait for one. The
                    # wait used to be slept anyway, 10 s past the deadline in
                    # the measured case, before the failure was reported.
                    break
                # repr(exc) ensures bare TimeoutError() shows as "TimeoutError()"
                # instead of an empty string, which was misleading in logs.
                logger.warning(
                    "CDX request failed: {} ; retrying in {}s (attempt {}/{})",
                    repr(exc), delay, attempt + 1, 1 + retries,
                )
                await asyncio.sleep(delay)
                continue

            if _rate_limited:
                last_error = None
                last_was_own_timeout = False
                if archive_health.is_open():
                    last_error = RuntimeError("rate-limited (429), breaker open")
                    break
                wait = _throttle_wait
                if attempt >= retries or deadline - (time.monotonic() + wait) < least_attempt:
                    asked_to_wait = wait
                    # The pause holds for every request either way
                    # (_slow_everything_down); this call has no retry to wait
                    # for.
                    break
                logger.warning(
                    "CDX rate-limited (429), waiting {}s (attempt {}/{})",
                    wait, attempt + 1, 1 + retries,
                )
                await asyncio.sleep(wait)
                continue

            # Why the index read stops short of its end, None when it does
            # not: "interrupted" (a failure, the deadline, a pause, an answer
            # cut short) or "limit" (as much as asked for was read).
            partial = None
            try:
                data = json.loads(raw)
            except json.JSONDecodeError as exc:
                # archive.org occasionally streams a truncated/malformed row
                # inside an otherwise huge payload. Try to recover the valid
                # prefix instead of failing the whole preflight.
                partial = "interrupted"
                data = _salvage_partial_cdx_json(raw, exc, domain)
                if data is None:
                    logger.error(
                        "CDX returned malformed JSON for {} at char {} and could not be salvaged",
                        domain, exc.pos,
                    )
                    if await _met_a_wall(raw, resp, domain, "cdx", _attempt_start):
                        _remember_unanswered(domain, collapse, "blocked", _WALL_REASON)
                        raise CdxBlocked(_WALL_REASON) from exc
                    unreadable = f"CDX returned malformed JSON at position {exc.pos}"
                    _remember_unanswered(domain, collapse, "error", unreadable)
                    raise RuntimeError(unreadable) from exc

            archive_health.record_index_success()
            _throttled["in_a_row"] = 0
            if not data or len(data) < 2:
                logger.info("No archived snapshots found for {}", domain)
                archive_health.record_success()
                result = {"snapshots": [], "total_found": 0, "files": []}
                if inventory is not None:
                    result["urls_packed"] = await _finish_inventory(inventory, collapse)
                if use_cache:
                    # Kept for an hour (_EMPTY_CACHE_TTL_SECONDS): it was not
                    # kept at all, so a domain with nothing archived cost a
                    # request on every look.
                    await _save_cache(domain, result, collapse)
                return result

            resume_key, data = detect_and_strip_resume_key(data)
            # The HTML/200 selection archive.org used to make for us. Applied
            # here rather than only in filter_snapshots so every caller, the
            # preflight included, sees exactly the rows the filtered query used
            # to return, and so max_snapshots keeps counting usable captures.
            raw_rows = parse_cdx_rows(data)
            all_snapshots = [s for s in raw_rows if is_usable_capture(s)]
            revisits = _revisits(raw_rows)
            files = site_files.rows_of(raw_rows)
            await _feed_inventory(inventory, raw_rows)

            if resume_key:
                logger.info(
                    "CDX returned {} usable snapshots of {} rows with resumeKey, fetching more...",
                    len(all_snapshots), len(raw_rows),
                )
                extra, stopped = await _fetch_cdx_resume(
                    session, domain, resume_key,
                    deadline=deadline,
                    remaining=max(0, max_snapshots - len(all_snapshots)),
                    collapse=collapse, server_limit=server_limit,
                    inventory=inventory, revisits=revisits, files=files,
                    retries=retries, least_attempt=least_attempt,
                )
                all_snapshots.extend(extra)
                partial = partial or stopped

            logger.info(
                "CDX returned {} snapshots for {} ({} rows fetched)",
                len(all_snapshots), domain, len(raw_rows),
            )
            archive_health.record_latency(_request_seconds)
            archive_health.record_success()
            result = {"snapshots": all_snapshots, "total_found": len(all_snapshots)}
            if partial:
                # Read without a word, a partial index was served and kept
                # as a whole one: the hosts at the end of the alphabet, www
                # among them, were missing from the scan and its report.
                result["partial"] = partial
            if revisits:
                result["revisits"] = revisits
            # The scripts, robots.txt and sitemaps of the same answer, kept
            # beside the pages for a scan that asks for them. Present even
            # when empty: an index without the list is one from before it.
            result["files"] = files
            if inventory is not None:
                result["urls_packed"] = await _finish_inventory(inventory, collapse)
            if use_cache:
                await _save_cache(domain, result, collapse)
            return result

    if asked_to_wait:
        # Not an index that failed: they asked to wait, and the pause itself
        # holds back the next call.
        raise RuntimeError(
            f"archive.org asked for a pause; cooling down for {math.ceil(asked_to_wait)}s "
            "before more requests")

    # Name the exception type, not just its text: a bare TimeoutError stringifies
    # to nothing, which is exactly what made these failures unreadable. The type
    # is also what lets classify_failure tell "we gave up waiting" apart from
    # "archive.org answered with an error", two causes that need opposite
    # sentences to the person who ran the scan.
    if last_error is None:
        reason = "rate-limited (429)"
    else:
        reason = f"{type(last_error).__name__}: {last_error}".rstrip(": ")
    failure = f"CDX API unreachable after {attempts_sent} attempts: {reason}"
    # Not asked again for a few minutes: see _raise_if_unanswered.
    _remember_unanswered(domain, collapse,
                         "timeout" if last_was_own_timeout else "error", failure)
    raise RuntimeError(failure)


def _index_paused() -> bool:
    """No index request may leave: the breaker is open, or the index is left
    alone after its run of expiries."""
    return archive_health.is_open() or archive_health.index_is_open()


class _Paused(Exception):
    """A pause began while the request waited its turn."""


def _index_paused_reason() -> str | None:
    """Why no index request may leave, None when one may. The text is read by
    routers.scan.classify_failure."""
    if archive_health.is_open():
        return (f"archive.org is rate-limiting us; cooling down for "
                f"{archive_health.seconds_remaining()}s before more requests")
    # The index alone is being left alone, after a run of requests it did not
    # answer in time (archive_health.record_index_timeout).
    if archive_health.index_is_open():
        return (f"archive.org's capture index is not answering; cooling down for "
                f"{archive_health.index_seconds_remaining()}s before asking it again")
    return None


async def _fetch_cdx_resume(
    session: aiohttp.ClientSession,
    domain: str,
    resume_key: str,
    *,
    deadline: float | None = None,
    remaining: int | None = None,
    collapse: str | None = "timestamp:6",
    server_limit: int | None = None,
    inventory: url_inventory.Builder | None = None,
    revisits: list[dict] | None = None,
    files: list[dict] | None = None,
    retries: int = 0,
    least_attempt: float = 0.0,
) -> tuple[list[dict], str | None]:
    """Fetch remaining CDX pages, bounded by ``deadline`` and ``remaining``.
    Returns the usable captures and why the walk stopped before the end of
    the index: "interrupted" (a failure, the deadline, a pause, a page cut
    short) or "limit" (the budget or the number of pages reached), None
    when it reached the end.

    Without a remaining-snapshot budget this loop will happily pull the
    full archive (250k+ on huge domains like wordpress.org / stripe.com),
    which dominates the user-perceived scan time on a depth=quick run.

    Each page is asked with the ``collapse`` of the first one and with a
    ``limit``. It used to carry neither: the default collapse, even after a
    first page asked in fallback with collapse=urlkey, and no limit at all,
    that is the whole rest of the index in one answer, read into memory in
    one piece, the heaviest request this server could send.

    A page answered 503 is asked again as the first page is: ``retries``
    times at most, 5, 10 and 20 s apart or after the pause asked for, and
    only with ``least_attempt`` seconds still left before the deadline. It
    used to end the walk, and the index was read in part. A refusal, a pause
    of the breaker or any other failure still ends it at once.
    """
    all_extra: list[dict] = []
    current_key = resume_key
    max_pages = 50
    tries = 0           # how many times the current page was asked again
    # Set to None when the walk reaches the end of the index; any other way
    # out of the loop is an interruption, unless marked as the limit.
    stopped: str | None = "limit"

    for page in range(max_pages):
        stopped = "interrupted"
        if deadline is not None and time.monotonic() > deadline:
            logger.warning(
                "CDX resume deadline reached for {} after page {}; stopping with {} extra rows",
                domain, page, len(all_extra),
            )
            break
        # The breaker was looked at for the first page only: opened by
        # another scan's failures, it let the walk go on, up to 50 heavy
        # pages, through the cooldown meant to let the address recover.
        if _index_paused():
            logger.warning("CDX resume stopped for {} after page {}: archive.org is paused",
                           domain, page)
            break
        if remaining is not None and len(all_extra) >= remaining:
            logger.info(
                "CDX resume snapshot budget reached for {} ({} rows); stopping",
                domain, len(all_extra),
            )
            stopped = "limit"
            break
        page_limit = None
        if remaining is not None:
            # What is still wanted, raised by the share of rows that are not
            # usable captures, as the first page's limit is.
            page_limit = max(1, int((remaining - len(all_extra)) * CDX_DILUTION_FACTOR))
        if server_limit is not None:
            page_limit = server_limit if page_limit is None else min(page_limit, server_limit)
        params = build_cdx_params(domain, resume_key=current_key, limit=page_limit,
                                  collapse=collapse)

        throttled = False
        throttle_wait = 0.0
        least = 0.0     # what a request sent after the wait must still have
        _attempt_start = time.monotonic()
        _reached = {"connected": None}
        try:
            async with archive_rate.index_slot(
                    _get_global_sem(),
                    max_wait=None if deadline is None else deadline - time.monotonic()):
                # Same clamp as the first page: a page started just under the
                # deadline must not then run for a full request timeout on top.
                kwargs = {}
                if deadline is not None:
                    left = deadline - time.monotonic()
                    if left <= 0:
                        break
                    kwargs["timeout"] = aiohttp.ClientTimeout(total=left)
                # The wait for the slot may have outlasted a pause decided
                # meanwhile.
                if _index_paused():
                    logger.warning("CDX resume stopped for {} after page {}: archive.org is paused",
                                   domain, page)
                    break
                archive_events.note_request("cdx_resume")
                async with session.get(CDX_URL, params=params, allow_redirects=False,
                                       trace_request_ctx=_reached, **kwargs) as resp:
                    # Counted under their own endpoint: a resume page is not
                    # bounded by `limit` the way the first one is, so the two do
                    # not break for the same reasons and merging them would hide
                    # that. This whole branch used to `break` in silence, so a
                    # resume page answering 503 existed nowhere.
                    _incident = archive_events.classify_status(resp.status)
                    if _incident is not None:
                        await archive_events.record(
                            _incident, endpoint="cdx_resume",
                            http_status=resp.status,
                            retry_after_raw=resp.headers.get("Retry-After"),
                            server_time_ms=archive_events.server_time_ms_from(
                                resp.headers),
                            elapsed_ms=int((time.monotonic() - _attempt_start) * 1000),
                            rate_at_event=archive_rate.current_rate_per_minute(),
                            domain=domain,
                        )
                    if resp.status == 429:
                        throttled = True
                        # As on the first page: our back-off or Retry-After,
                        # whichever is longer, and for every request.
                        throttle_wait = max(
                            30 * (2 ** min(page, 3)), _asked_pause(resp.headers) or 0.0)
                        _slow_everything_down(throttle_wait)
                        archive_health.record_failure()
                    elif resp.status != 200:
                        asked = _asked_pause(resp.headers) if resp.status == 503 else None
                        if asked is not None:
                            # The walk stops here either way; the pause that
                            # was asked for still holds for the pages.
                            _slow_everything_down(asked)
                        if resp.status >= 500:
                            # Counted, as on the first page: a failure of
                            # theirs here used to reach no breaker.
                            archive_health.record_failure()
                        logger.warning("CDX resume page {} returned {}", page + 1, resp.status)
                        if resp.status != 503 or tries >= retries:
                            break
                        # Their front door answers 503 when it has no room,
                        # whatever the question: the same page answers a few
                        # seconds later (routers/scan._fetch_index).
                        throttled, least = True, least_attempt
                        throttle_wait = max(5.0 * 2 ** tries, asked or 0.0)
                        tries += 1
                    else:
                        raw = await resp.read()
        except archive_rate.NoSlot as exc:
            logger.warning("CDX resume stopped for {} after page {}: {}", domain, page, exc)
            break
        except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
            # Fed to the breaker as on the first page: a refusal as a block
            # (CdxBlocked there), an expiry towards the index's own pause, any
            # other failure as a failure; archive.org not reached, not at all.
            if not_reached(exc):
                logger.warning("CDX resume stopped on page {}: {}", page + 1, exc)
                break
            if archive_events.classify_exception(exc) == "conn_refused":
                archive_rate.report_refusal()
                archive_health.record_hard_block()
            else:
                if (not isinstance(exc, aiohttp.ClientResponseError)
                        and archive_events.classify_exception(exc) == "timeout"):
                    archive_health.record_index_timeout()
                if not _is_own_timeout(exc, _reached["connected"]):
                    archive_health.record_failure()
            await _record_index_failure(exc, domain, _attempt_start,
                                        endpoint="cdx_resume")
            logger.warning("CDX resume fetch failed on page {}: {}", page + 1, exc)
            break

        if throttled:
            # Outside the slot: a retry wait must not hold one of the few global
            # permits. And there is no point waiting past the deadline.
            wait = throttle_wait
            if deadline is not None and deadline - (time.monotonic() + wait) < least:
                logger.warning(
                    "CDX resume asked to wait on {} and the {}s wait would leave too little "
                    "before the deadline; stopping with {} extra rows", domain, wait, len(all_extra),
                )
                break
            logger.warning("CDX resume asked to wait, waiting {}s", wait)
            await asyncio.sleep(wait)
            continue

        salvaged = False
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            data = _salvage_partial_cdx_json(raw, exc, domain)
            if data is None:
                await _met_a_wall(raw, resp, domain, "cdx_resume", _attempt_start)
                logger.warning(
                    "CDX resume page {} returned malformed JSON; stopping pagination", page + 1,
                )
                break
            salvaged = True

        next_key, data = detect_and_strip_resume_key(data)
        raw_rows = parse_cdx_rows(data)
        # Same HTML/200 selection as the first page: the server no longer does
        # it. A page can be non-empty yet yield nothing usable, so pagination
        # stops on raw rows, not on usable ones, or a page of images would end
        # the walk early.
        snapshots = [s for s in raw_rows if is_usable_capture(s)]
        if not raw_rows:
            stopped = "interrupted" if salvaged else None
            break
        await _feed_inventory(inventory, raw_rows)
        if revisits is not None:
            revisits.extend(_revisits(raw_rows))
        if files is not None:
            files.extend(site_files.rows_of(raw_rows))

        all_extra.extend(snapshots)
        logger.info(
            "CDX resume page {} returned {} usable of {} rows (total extra: {})",
            page + 1, len(snapshots), len(raw_rows), len(all_extra),
        )

        if salvaged:
            # Its end, and the key to the next page with it, were lost.
            break
        if next_key is None:
            stopped = None
            break
        current_key, tries = next_key, 0
        stopped = "limit"     # if this was the last page the walk may ask for

    return all_extra, stopped
