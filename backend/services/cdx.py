from __future__ import annotations

import asyncio
import gzip
import json
import time
from pathlib import Path

import aiohttp
from loguru import logger

from config import settings
from services import archive_events, archive_health, archive_rate, identity
from services.filters import is_usable_capture  # the HTML/200 selection CDX used to do
from services.scraper import _get_global_sem  # shared archive.org concurrency cap
# Retry-After is read and bounded here exactly as it is for a page.
from services.scraper import _BACKOFF_MIN_SECONDS, _RETRY_AFTER_CAP_SECONDS, _parse_retry_after

CDX_URL = "https://web.archive.org/cdx/search/cdx"

# Default wall-clock deadline for the /api/scan flow's CDX phase: bounds how
# long the paginated CDX index fetch may run before the scan proceeds with
# whatever pages were indexed so far.
_LEGACY_CDX_DEADLINE_SECONDS = 240

# Statuses that are archive.org's answer about the domain rather than a failure
# of the request. The Wayback Machine answers 403 for the domains it does not
# serve (x.com, reddit.com and twitter.com in production, and only those).
_REFUSAL_STATUSES = frozenset({403, 451})


class CdxRefused(RuntimeError):
    """archive.org refused the capture index for this domain. Asking again
    gets the same answer, so callers neither retry nor fall back."""


def _asked_pause(headers) -> float | None:
    """The pause a Retry-After header asks for, in seconds, within the bounds
    the scraper keeps for a page. None when the header is absent or is not a
    number of seconds."""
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
    archive_rate.hold(seconds)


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


def _cache_path(domain: str) -> Path:
    safe = domain.replace("/", "_").replace(":", "_")
    return _CACHE_DIR / f"{safe}.json.gz"


def _load_cache_sync(domain: str, ttl: int | None = None) -> dict | None:
    p = _cache_path(domain)
    if not p.exists():
        return None
    try:
        with gzip.open(p, "rt", encoding="utf-8") as f:
            data = json.load(f)
        if ttl is not None:
            age = time.time() - data.get("cached_at", 0)
            if age > ttl:
                logger.info("CDX cache stale for {} (age {}s > {}s)", domain, int(age), ttl)
                return None
        logger.info("CDX cache hit for {} ({} snapshots)", domain, data.get("total_found", 0))
        return data
    except (OSError, EOFError, json.JSONDecodeError) as exc:
        logger.debug("CDX cache read failed for {}: {}", domain, exc)
        return None


def _save_cache_sync(domain: str, result: dict) -> None:
    try:
        _CACHE_DIR.mkdir(parents=True, exist_ok=True)
        with gzip.open(_cache_path(domain), "wt", encoding="utf-8") as f:
            json.dump({**result, "cached_at": time.time()}, f)
        logger.info("CDX cached for {} ({} snapshots)", domain, result.get("total_found", 0))
    except Exception as exc:
        logger.warning("CDX cache write failed: {}", exc)


async def _load_cache(domain: str, ttl: int | None = None) -> dict | None:
    return await asyncio.to_thread(_load_cache_sync, domain, ttl)


async def _save_cache(domain: str, result: dict) -> None:
    await asyncio.to_thread(_save_cache_sync, domain, result)


def _attempt_timeout(deadline: float, request_timeout: int, now: float | None = None) -> float:
    """How long a single CDX request may take without overrunning the call.

    The deadline used to be checked only before starting an attempt, so an
    attempt that started just under it still got its full request_timeout on top.
    Observed in production on 2026-09-06: a 55 s deadline produced a 98 s call on
    mail.ru, because the second attempt started at t+50 and then ran its own 45 s.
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
        kind = archive_events.classify_status(exc.status) or "http_5xx"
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
    longer that takes. Measured 2026-09-06 on ehesp.fr, an index of only 98
    pages: 8.7 s without the filters, over 50 s with them, past the deadline the
    scan allows itself. Index size did not predict it, nginx.org (958 pages)
    took 108 s and security.nl (159 pages) 32.7 s on the same query shape.
    Dropping them is also cheaper for archive.org, a bounded range read instead
    of a full scan, at the cost of transferring rows we discard. The same
    selection is now made in ``filters.is_usable_capture``.

    ``collapse`` stays on the server. Measured on the same day, it costs
    nothing (sodebo.com answered in 19.4 s with it and 26.2 s without) and
    removing it destroys path diversity: without it, security.nl and nginx.org
    both returned 15 000 rows covering exactly **one** distinct path, the whole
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


# Approximate records per CDX "page" reported by ``showNumPages=true``.
# Archive.org's CDX indexes data into blocks of roughly this size; the
# multiplication is rough (within a factor of ~2) but sufficient for
# depth-selection thresholding. The figure is **pre-filter**: it does
# not account for the HTML/200 selection we now apply after the fetch.
#
# Measured 2026-09-06 on four domains (sodebo.com, ehesp.fr, security.nl,
# nginx.org), the usable share of the returned rows is **45 to 70 %**, not the
# 10 to 30 % this comment claimed before anyone measured it. That share sets how
# far the request limit must be raised now that the filtering happens on our
# side, so being wrong by a factor of three here would have picked a badly wrong
# multiplier. See CDX_DILUTION_FACTOR.
_CDX_RECORDS_PER_PAGE = 3000

# Multiplier applied to the request limit to compensate for the rows we now
# fetch and discard. Set from the worst usable share measured, 44.9 % on
# sodebo.com, so a request still yields about as many usable captures as the
# server-filtered query returned.
CDX_DILUTION_FACTOR = 2.5


async def cdx_size_probe(
    domain: str,
    *,
    request_timeout: int = 15,
) -> dict:
    """Cheap CDX probe. return an approximate record-count estimate.

    Hits ``cdx?url=*.<domain>/*&showNumPages=true`` and parses the
    integer-only response. One small HTTP request, ~2-10 s on a healthy
    archive.org. Used to drive the auto-depth picker before the heavy
    crawl starts.

    The result dict keys:
      * ``ok`` (bool): probe succeeded.
      * ``page_count`` (int): raw value returned by archive.org.
      * ``estimated_records`` (int): ``page_count × _CDX_RECORDS_PER_PAGE``.
      * ``error`` (str): set when ``ok=False``.
    """
    url = f"{CDX_URL}?url=*.{domain}/*&showNumPages=true"
    timeout = aiohttp.ClientTimeout(total=request_timeout)
    headers = {"User-Agent": await identity.current_user_agent()}
    try:
        async with aiohttp.ClientSession(timeout=timeout, headers=headers) as session:
            async with archive_rate.slot(_get_global_sem()), session.get(url, allow_redirects=False) as resp:
                if resp.status in (429, 503):
                    asked = _asked_pause(resp.headers)
                    if resp.status == 429:
                        # Nothing is retried here, so there is no wait of our
                        # own to share: the first back-off of an index request.
                        _slow_everything_down(max(30.0, asked or 0.0))
                    elif asked is not None:
                        _slow_everything_down(asked)
                if resp.status != 200:
                    return {
                        "ok": False, "page_count": 0, "estimated_records": 0,
                        "error": f"HTTP {resp.status}",
                    }
                raw = (await resp.text()).strip()
    except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
        return {
            "ok": False, "page_count": 0, "estimated_records": 0,
            "error": repr(exc),
        }

    try:
        page_count = int(raw)
    except ValueError:
        return {
            "ok": False, "page_count": 0, "estimated_records": 0,
            "error": f"unexpected probe payload: {raw[:60]!r}",
        }

    estimated = page_count * _CDX_RECORDS_PER_PAGE
    logger.info(
        "CDX size probe for {}: {} pages -> ~{} records",
        domain, page_count, estimated,
    )
    return {
        "ok": True, "page_count": page_count,
        "estimated_records": estimated, "error": "",
    }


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
        rows.append(
            {
                "timestamp": entry[0],
                "url": entry[1],
                "status": entry[2],
                "mimetype": entry[3],
                "digest": entry[4],
            }
        )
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
    """
    if use_cache:
        cached = await _load_cache(domain, ttl=cache_ttl)
        if cached is not None:
            return cached

    params = build_cdx_params(domain, limit=server_limit, collapse=collapse)

    timeout = aiohttp.ClientTimeout(total=request_timeout)
    last_error: Exception | None = None
    all_snapshots: list[dict] = []
    deadline = time.monotonic() + deadline_seconds
    if retries is None:
        retries = settings.archive_retry_count

    # Circuit breaker: if archive.org is already in cooldown, fail fast instead
    # of adding load to a host that is struggling (protects the server IP).
    if archive_health.is_open():
        raise RuntimeError(
            f"archive.org is rate-limiting us; cooling down for "
            f"{archive_health.seconds_remaining()}s before more requests"
        )

    # Same identity as the scraper (services/identity.py). archive.org's only
    # written requirement for automated access is a descriptive User-Agent
    # naming the tool and its version; this session used to send none, so every
    # index request went out as aiohttp's default "Python/3.x aiohttp/3.y".
    # The session headers cover the resume pages too, which reuse it.
    headers = {"User-Agent": await identity.current_user_agent()}
    async with aiohttp.ClientSession(timeout=timeout, headers=headers) as session:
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
            try:
                async with archive_rate.slot(_get_global_sem()):
                    # Recomputed here, not before the slot: waiting for a permit
                    # and a rate token spends the deadline too, and on a busy
                    # process that wait is the larger part.
                    attempt_timeout = _attempt_timeout(deadline, request_timeout)
                    if attempt_timeout <= 0:
                        if last_error is None:
                            last_error = RuntimeError(
                                f"deadline of {deadline_seconds}s reached before the "
                                "request could be sent"
                            )
                        break
                    _request_start = time.monotonic()
                    async with session.get(
                        CDX_URL, params=params, allow_redirects=False,
                        timeout=aiohttp.ClientTimeout(total=attempt_timeout),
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
                                30 * (2 ** attempt), _asked_pause(resp.headers) or 0.0)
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

            except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
                last_error = exc
                archive_health.record_failure()
                # Name what happened. This single branch used to swallow a 503,
                # an expiry and a TCP refusal alike, which is why an IP block
                # during the index phase was indistinguishable from a slow
                # archive.org. The breaker's behaviour is deliberately left
                # untouched here: this lot observes, it does not yet correct.
                await _record_index_failure(exc, domain, _attempt_start, endpoint="cdx")
                if (isinstance(exc, aiohttp.ClientResponseError)
                        and exc.status in _REFUSAL_STATUSES):
                    # The same answer every time, so no retry here and no
                    # fallback query from the caller. It still went to the
                    # breaker and the incident log above, like any failure:
                    # should a 403 ever mean this server is blocked, five of
                    # them still pause every scan.
                    raise CdxRefused(
                        f"archive.org refuses the capture index for {domain} "
                        f"(HTTP {exc.status})"
                    ) from exc
                if archive_health.is_open():
                    # archive.org is unhealthy; bail out instead of hammering.
                    break
                # Not less than a pause archive.org asked for with this very
                # answer: waited here, the retry does not sit on one of the
                # few global permits until the pause is over.
                delay = max(5 * (2 ** attempt), _throttle_wait)
                # repr(exc) ensures bare TimeoutError() shows as "TimeoutError()"
                # instead of an empty string, which was misleading in logs.
                logger.warning(
                    "CDX request failed: {} ; retrying in {}s (attempt {}/{})",
                    repr(exc), delay, attempt + 1, 1 + retries,
                )
                await asyncio.sleep(delay)
                continue

            if _rate_limited:
                if archive_health.is_open():
                    last_error = RuntimeError("rate-limited (429), breaker open")
                    break
                wait = _throttle_wait
                logger.warning(
                    "CDX rate-limited (429), waiting {}s (attempt {}/{})",
                    wait, attempt + 1, 1 + retries,
                )
                await asyncio.sleep(wait)
                continue

            try:
                data = json.loads(raw)
            except json.JSONDecodeError as exc:
                # archive.org occasionally streams a truncated/malformed row
                # inside an otherwise huge payload. Try to recover the valid
                # prefix instead of failing the whole preflight.
                data = _salvage_partial_cdx_json(raw, exc, domain)
                if data is None:
                    logger.error(
                        "CDX returned malformed JSON for {} at char {} and could not be salvaged",
                        domain, exc.pos,
                    )
                    raise RuntimeError(
                        f"CDX returned malformed JSON at position {exc.pos}"
                    ) from exc

            if not data or len(data) < 2:
                logger.info("No archived snapshots found for {}", domain)
                return {"snapshots": [], "total_found": 0}

            resume_key, data = detect_and_strip_resume_key(data)
            # The HTML/200 selection archive.org used to make for us. Applied
            # here rather than only in filter_snapshots so every caller, the
            # preflight included, sees exactly the rows the filtered query used
            # to return, and so max_snapshots keeps counting usable captures.
            raw_rows = parse_cdx_rows(data)
            all_snapshots = [s for s in raw_rows if is_usable_capture(s)]

            if resume_key:
                logger.info(
                    "CDX returned {} usable snapshots of {} rows with resumeKey, fetching more...",
                    len(all_snapshots), len(raw_rows),
                )
                extra = await _fetch_cdx_resume(
                    session, domain, resume_key,
                    deadline=deadline,
                    remaining=max(0, max_snapshots - len(all_snapshots)),
                )
                all_snapshots.extend(extra)

            logger.info(
                "CDX returned {} snapshots for {} ({} rows fetched)",
                len(all_snapshots), domain, len(raw_rows),
            )
            archive_health.record_latency(_request_seconds)
            archive_health.record_success()
            result = {"snapshots": all_snapshots, "total_found": len(all_snapshots)}
            if use_cache:
                await _save_cache(domain, result)
            return result

    # Name the exception type, not just its text: a bare TimeoutError stringifies
    # to nothing, which is exactly what made these failures unreadable. The type
    # is also what lets classify_failure tell "we gave up waiting" apart from
    # "archive.org answered with an error", two causes that need opposite
    # sentences to the person who ran the scan.
    if last_error is None:
        reason = "rate-limited (429)"
    else:
        reason = f"{type(last_error).__name__}: {last_error}".rstrip(": ")
    raise RuntimeError(
        f"CDX API unreachable after {1 + retries} attempts: {reason}"
    )


async def _fetch_cdx_resume(
    session: aiohttp.ClientSession,
    domain: str,
    resume_key: str,
    *,
    deadline: float | None = None,
    remaining: int | None = None,
) -> list[dict]:
    """Fetch remaining CDX pages, bounded by ``deadline`` and ``remaining``.

    Without a remaining-snapshot budget this loop will happily pull the
    full archive (250k+ on huge domains like wordpress.org / stripe.com),
    which dominates the user-perceived scan time on a depth=quick run.
    """
    all_extra: list[dict] = []
    current_key = resume_key
    max_pages = 50

    for page in range(max_pages):
        if deadline is not None and time.monotonic() > deadline:
            logger.warning(
                "CDX resume deadline reached for {} after page {}; stopping with {} extra rows",
                domain, page, len(all_extra),
            )
            break
        if remaining is not None and len(all_extra) >= remaining:
            logger.info(
                "CDX resume snapshot budget reached for {} ({} rows); stopping",
                domain, len(all_extra),
            )
            break
        params = build_cdx_params(domain, resume_key=current_key)

        throttled = False
        throttle_wait = 0.0
        _attempt_start = time.monotonic()
        try:
            async with archive_rate.slot(_get_global_sem()):
                # Same clamp as the first page: a page started just under the
                # deadline must not then run for a full request timeout on top.
                kwargs = {}
                if deadline is not None:
                    left = deadline - time.monotonic()
                    if left <= 0:
                        break
                    kwargs["timeout"] = aiohttp.ClientTimeout(total=left)
                async with session.get(CDX_URL, params=params,
                                       allow_redirects=False, **kwargs) as resp:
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
                    elif resp.status != 200:
                        asked = _asked_pause(resp.headers) if resp.status == 503 else None
                        if asked is not None:
                            # The walk stops here either way; the pause that
                            # was asked for still holds for the pages.
                            _slow_everything_down(asked)
                        logger.warning("CDX resume page {} returned {}", page + 1, resp.status)
                        break
                    else:
                        raw = await resp.read()
        except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
            await _record_index_failure(exc, domain, _attempt_start,
                                        endpoint="cdx_resume")
            logger.warning("CDX resume fetch failed on page {}: {}", page + 1, exc)
            break

        if throttled:
            # Outside the slot: a retry wait must not hold one of the few global
            # permits. And there is no point waiting past the deadline.
            wait = throttle_wait
            if deadline is not None and time.monotonic() + wait > deadline:
                logger.warning(
                    "CDX resume rate-limited on {} and the {}s wait would pass the "
                    "deadline; stopping with {} extra rows", domain, wait, len(all_extra),
                )
                break
            logger.warning("CDX resume rate-limited, waiting {}s", wait)
            await asyncio.sleep(wait)
            continue

        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            data = _salvage_partial_cdx_json(raw, exc, domain)
            if data is None:
                logger.warning(
                    "CDX resume page {} returned malformed JSON; stopping pagination", page + 1,
                )
                break

        next_key, data = detect_and_strip_resume_key(data)
        raw_rows = parse_cdx_rows(data)
        # Same HTML/200 selection as the first page: the server no longer does
        # it. A page can be non-empty yet yield nothing usable, so pagination
        # stops on raw rows, not on usable ones, or a page of images would end
        # the walk early.
        snapshots = [s for s in raw_rows if is_usable_capture(s)]
        if not raw_rows:
            break

        all_extra.extend(snapshots)
        logger.info(
            "CDX resume page {} returned {} usable of {} rows (total extra: {})",
            page + 1, len(snapshots), len(raw_rows), len(all_extra),
        )

        if next_key is None:
            break
        current_key = next_key

    return all_extra
