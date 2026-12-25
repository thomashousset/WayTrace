"""Politeness towards Common Crawl: its own governors, breakers and budget.

Nothing here touches archive.org's state. archive_rate and archive_health hold
one governor and one breaker for the whole process, and a pause or a block they
record holds every archive.org request; a 503 from Common Crawl must not stop a
Wayback scan, and an archive.org block must not stop a Common Crawl one. So
Common Crawl has its own, one pair per host, since the two do not share a
machine: the capture index (index.commoncrawl.org, one small shared server that
answers 503 as soon as it is pushed) and the records (data.commoncrawl.org, a
CDN in front of the crawl files).

  * Breaker: archive_health's circuit breaker, same thresholds read from that
    module so the two cannot drift, own state. Five soft failures in two
    minutes, or half of the last twenty answers, open it for three minutes;
    two TCP refusals open it as a block, with the escalating cooldown of the
    archive_hard_* settings.
  * RateGovernor: a token bucket whose rate adapts the way archive_rate's
    does (slow up, fast down), read from settings named after its lane
    (cc_index_rate_per_minute, cc_index_rate_max...). Where archive.org
    throttles by dropping connections, Common Crawl answers 503 ("SlowDown")
    or 429: those halve the rate here and pause the lane, for Retry-After
    when the answer gives one and for at least ten seconds otherwise, doubled
    on each retry.
  * The index takes ONE connection at a time, all scans and preflights of the
    process together, whatever the settings say; the records take
    cc_data_concurrency.
  * RequestBudget: what one scan may send, index and records together,
    retries and redirect hops included.

Every request goes through request(), which applies all of it. Common Crawl's
answers are not recorded in archive_events: that log and its totals are what a
scan reports as its cost to archive.org.

Based on the Common Crawl support written by Magnus1990P in his fork (MIT),
whose governor never slowed down on a 503 and shared four connections between
the two hosts.
"""
from __future__ import annotations

import asyncio
import random
import threading
import time
from dataclasses import dataclass
from typing import Awaitable, Callable

import aiohttp

from config import settings
from services import archive_health as _ah
from services.net_guard import BlockedAddressError, guarded_get, is_commoncrawl_url

# Least back-off after a 503 or a 429 without Retry-After, doubled on each
# retry. Ten seconds is what the fork quotes Common Crawl as asking for (not
# verified here).
MIN_BACKOFF_SECONDS = 10.0
# Longest Retry-After honoured, as for archive.org (scraper._RETRY_AFTER_CAP_SECONDS).
RETRY_AFTER_CAP_SECONDS = 600.0
# An attempt is not sent with less time than this before its deadline.
_MIN_ATTEMPT_SECONDS = 2.0
# Statuses that mean "too much, slow down": the rate halves and the lane pauses.
_SLOW_DOWN = frozenset({429, 502, 503, 504})


def _now() -> float:
    return time.monotonic()


# ---------------------------------------------------------------------------
# Breaker
# ---------------------------------------------------------------------------

class Breaker:
    """archive_health's circuit breaker, for one Common Crawl host."""

    def __init__(self, name: str, label: str):
        self.name = name
        self.label = label
        self._lock = threading.Lock()
        self.reset()

    def reset(self) -> None:
        with self._lock:
            self._fails: list[float] = []
            self._recent: list[tuple[float, bool]] = []
            self._hard_fails: list[float] = []
            self._open_until = 0.0
            self._tripped_hard = False
            self._hard_streak = 0
            self._last_hard_trip_at = 0.0
            self._latencies: list[tuple[float, float]] = []
            self._last_success_at = 0.0

    def is_open(self) -> bool:
        with self._lock:
            return time.time() < self._open_until

    def seconds_remaining(self) -> int:
        with self._lock:
            return max(0, int(self._open_until - time.time()))

    def is_hard_block(self) -> bool:
        with self._lock:
            return self._tripped_hard and time.time() < self._open_until

    def _note(self, now: float, failed: bool) -> None:
        self._recent.append((now, failed))
        self._recent[:] = [o for o in self._recent if o[0] > now - _ah._FAIL_WINDOW][-_ah._RECENT_OUTCOMES:]

    def record_failure(self) -> None:
        now = time.time()
        with self._lock:
            self._fails[:] = [t for t in self._fails if t > now - _ah._FAIL_WINDOW]
            self._fails.append(now)
            self._note(now, True)
            recent = sum(1 for _t, failed in self._recent if failed)
            if len(self._fails) >= _ah._FAIL_THRESHOLD or recent >= _ah._RECENT_FAIL_THRESHOLD:
                self._open_until = max(self._open_until, now + _ah._COOLDOWN)
                self._fails.clear()
                self._recent.clear()

    def record_hard_block(self) -> None:
        now = time.time()
        with self._lock:
            self._hard_fails[:] = [t for t in self._hard_fails if t > now - _ah._FAIL_WINDOW]
            self._hard_fails.append(now)
            if len(self._hard_fails) >= _ah._HARD_FAIL_THRESHOLD:
                if self._last_hard_trip_at and now - self._last_hard_trip_at <= settings.archive_hard_streak_reset:
                    self._hard_streak += 1
                else:
                    self._hard_streak = 0
                cooldown = min(settings.archive_hard_cooldown_max,
                               settings.archive_hard_cooldown_base * (2 ** self._hard_streak))
                self._open_until = now + cooldown
                self._tripped_hard = True
                self._last_hard_trip_at = now
                self._hard_fails.clear()
                self._fails.clear()
                self._recent.clear()

    def record_success(self) -> None:
        now = time.time()
        with self._lock:
            self._last_success_at = now
            self._fails.clear()
            self._note(now, False)
            if now >= self._open_until:
                self._open_until = 0.0
                self._tripped_hard = False

    def record_response(self) -> None:
        """An answer that is neither a failure nor a clean page (a 404)."""
        with self._lock:
            self._note(time.time(), False)

    def record_latency(self, seconds: float) -> None:
        now = time.time()
        with self._lock:
            self._latencies.append((now, seconds))
            self._latencies[:] = [x for x in self._latencies if x[0] > now - _ah._LAT_WINDOW][-_ah._LAT_MAX_SAMPLES:]

    def status(self) -> dict:
        with self._lock:
            now = time.time()
            cooldown = max(0, int(self._open_until - now))
            hard = self._tripped_hard
            recent_fail = len([t for t in self._fails if t > now - _ah._FAIL_WINDOW])
        if cooldown > 0:
            msg = (f"{self.label} is refusing connections from this server. Common Crawl "
                   f"requests are paused for about {max(1, round(cooldown / 60))} min."
                   if hard else
                   f"{self.label} asked this server to slow down. Common Crawl requests are "
                   f"paused for about {cooldown}s.")
            return {"state": "paused", "cooldown_remaining": cooldown, "blocked": hard, "message": msg}
        if recent_fail >= _ah._SLOW_FAIL_THRESHOLD:
            return {"state": "slow", "cooldown_remaining": 0,
                    "message": f"{self.label} is slow right now."}
        return {"state": "ok", "cooldown_remaining": 0, "message": ""}

    def snapshot(self) -> dict:
        with self._lock:
            now = time.time()
            return {
                "open": now < self._open_until,
                "hard_block": self._tripped_hard and now < self._open_until,
                "cooldown_remaining": max(0, int(self._open_until - now)),
                "recent_failures": len([t for t in self._fails if t > now - _ah._FAIL_WINDOW]),
                "seconds_since_last_success": (
                    int(now - self._last_success_at) if self._last_success_at else None),
            }


# ---------------------------------------------------------------------------
# Rate governor
# ---------------------------------------------------------------------------

# Floor of the adaptive rate, as a share of its start; how often it may climb,
# and by how much; how hard a slow-down cuts it.
_FLOOR_SHARE = 0.2
_INCREASE_INTERVAL = 120.0
_STEP_SHARE = 0.25
_DECREASE_FACTOR = 0.5


class RateGovernor:
    """Requests per minute for one lane, adapted to what the server answers,
    with pauses every caller of the lane waits out."""

    def __init__(self, prefix: str, burst: float):
        self._prefix = prefix
        self._burst = max(1.0, float(burst))
        self.reset()

    def _start(self) -> float:
        return getattr(settings, f"{self._prefix}_rate_per_minute") / 60.0

    def _bounds(self) -> tuple[float, float]:
        hi = getattr(settings, f"{self._prefix}_rate_max") / 60.0
        start = min(self._start(), hi)
        return max(start * _FLOOR_SHARE, 1e-3), hi

    def reset(self) -> None:
        self._rate = self._start()
        self._last_refusal = 0.0
        self._last_increase = _now()
        self._tokens = self._burst
        self._updated = _now()
        self._hold_until = 0.0
        self.refusals = 0
        self.pauses = 0
        self.paused_seconds = 0.0

    def rate_per_sec(self) -> float:
        lo, hi = self._bounds()
        return max(min(self._rate, hi), lo)

    def current_rate_per_minute(self) -> float:
        return round(self.rate_per_sec() * 60.0, 1)

    def report_success(self) -> None:
        now = _now()
        lo, hi = self._bounds()
        if (now - self._last_refusal >= _INCREASE_INTERVAL
                and now - self._last_increase >= _INCREASE_INTERVAL and self._rate < hi):
            self._rate = min(hi, self._rate + max(1.0, self._start() * 60.0 * _STEP_SHARE) / 60.0)
            self._last_increase = now

    def report_refusal(self) -> None:
        now = _now()
        lo, hi = self._bounds()
        self.refusals += 1
        self._last_refusal = now
        self._last_increase = now
        self._rate = max(lo, min(self._rate, hi) * _DECREASE_FACTOR)

    def hold(self, seconds: float) -> None:
        """No token for anyone on this lane for `seconds`; the bucket is
        emptied, so the lane does not come back in a burst."""
        now = _now()
        until = now + max(0.0, seconds)
        if until > self._hold_until:
            self.pauses += 1
            self.paused_seconds += until - max(self._hold_until, now)
            self._hold_until = until
        self._tokens = 0.0

    def hold_remaining(self) -> float:
        return max(0.0, self._hold_until - _now())

    async def acquire(self) -> None:
        # No lock: nothing is awaited between reading the bucket and taking
        # the token, and the event loop runs one task at a time.
        while True:
            now = _now()
            wait = self._hold_until - now
            if wait <= 0:
                rate = self.rate_per_sec()
                since = max(self._updated, self._hold_until)
                self._tokens = min(self._burst, self._tokens + (now - since) * rate)
                self._updated = now
                if self._tokens >= 1.0 - 1e-9:
                    self._tokens = max(0.0, self._tokens - 1.0)
                    return
                wait = (1.0 - self._tokens) / rate
            await asyncio.sleep(max(wait, 1e-3))


# ---------------------------------------------------------------------------
# Lanes
# ---------------------------------------------------------------------------

class _LoopSemaphore:
    """A process-wide semaphore rebuilt for a new event loop (tests run one
    loop per case) or a new size (a changed setting; requests in flight
    keep the old one until they finish)."""

    def __init__(self, size: Callable[[], int]):
        self._size = size
        self._sem: asyncio.Semaphore | None = None
        self._loop = None
        self._built_size = 0

    def get(self) -> asyncio.Semaphore:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None
        size = max(1, int(self._size()))
        if self._sem is None or self._loop is not loop or self._built_size != size:
            self._sem = asyncio.Semaphore(size)
            self._loop = loop
            self._built_size = size
        return self._sem


@dataclass
class Lane:
    name: str                      # "index" | "data"
    breaker: Breaker
    rate: RateGovernor
    sem: _LoopSemaphore
    # Decides every address of the lane, redirects included. Replaced in the
    # tests by one that accepts their loopback server.
    url_allowed: Callable[[str], bool] = is_commoncrawl_url

    def __post_init__(self):
        self.sent = 0
        self.answers: dict[str, int] = {}

    def count(self, outcome: str) -> None:
        self.answers[outcome] = self.answers.get(outcome, 0) + 1


INDEX = Lane("index", Breaker("index", "Common Crawl's index"),
             RateGovernor("cc_index", burst=1), _LoopSemaphore(lambda: 1))
DATA = Lane("data", Breaker("data", "Common Crawl's data server"),
            RateGovernor("cc_data", burst=2), _LoopSemaphore(lambda: settings.cc_data_concurrency))
LANES = (INDEX, DATA)


def reset() -> None:
    """Forget every pause, cut, failure and count. For tests."""
    for lane in LANES:
        lane.breaker.reset()
        lane.rate.reset()
        lane.sent = 0
        lane.answers = {}


def status() -> dict:
    """ok / slow / paused for Common Crawl as a whole: the worse of the two."""
    order = {"ok": 0, "slow": 1, "paused": 2}
    parts = {lane.name: lane.breaker.status() for lane in LANES}
    worst = max(parts.values(), key=lambda s: order.get(s["state"], 0))
    return {**worst, "index": parts["index"]["state"], "data": parts["data"]["state"]}


def diagnostics() -> dict:
    return {lane.name: {
        "rate_per_minute": lane.rate.current_rate_per_minute(),
        "pause_remaining": round(lane.rate.hold_remaining(), 1),
        "refusals": lane.rate.refusals, "pauses": lane.rate.pauses,
        "paused_seconds": round(lane.rate.paused_seconds, 1),
        "requests": lane.sent, "answers": dict(lane.answers),
        "breaker": lane.breaker.snapshot(),
    } for lane in LANES}


# ---------------------------------------------------------------------------
# Errors and budget
# ---------------------------------------------------------------------------

class CcError(Exception):
    """A Common Crawl request that did not give what was asked. `code` is
    what a page's or a crawl's error becomes."""

    code = "cc_error"

    def __init__(self, message: str = "", code: str | None = None):
        super().__init__(message or self.code)
        if code is not None:
            self.code = code


class CcPaused(CcError):
    code = "commoncrawl_paused"


class CcBlocked(CcError):
    code = "blocked"


class CcBudgetSpent(CcError):
    code = "cc_budget"


class CcDisabled(CcError):
    """COMMONCRAWL_ENABLED was turned off: no request is sent any more, a
    scan in progress included."""
    code = "commoncrawl_disabled"


class CcDeadline(CcError):
    code = "cc_deadline"


class CcHttpError(CcError):
    def __init__(self, status: int, body: bytes = b""):
        code = "http_404" if status in (404, 410) else (
            "http_503" if status == 503 else "http_5xx" if status >= 500 else "http_4xx")
        super().__init__(f"HTTP {status}", code)
        self.status = status
        self.body = body


class CcTransportError(CcError):
    code = "conn"


class RequestBudget:
    """Requests one scan may send to Common Crawl. 0 or less: no bound."""

    def __init__(self, limit: int | None = None):
        self.limit = settings.cc_request_budget if limit is None else int(limit)
        self.used = 0
        self.by_lane = {"index": 0, "data": 0}
        self.exhausted = False

    def take(self, lane: str) -> None:
        if self.limit > 0 and self.used >= self.limit:
            self.exhausted = True
            raise CcBudgetSpent(f"request budget of {self.limit} spent")
        self.used += 1
        self.by_lane[lane] = self.by_lane.get(lane, 0) + 1

    def left(self) -> int | None:
        return None if self.limit <= 0 else max(0, self.limit - self.used)


# ---------------------------------------------------------------------------
# One polite request
# ---------------------------------------------------------------------------

def retry_after_seconds(value: str | None) -> float | None:
    """Seconds from a Retry-After header (a number of seconds only)."""
    if not value:
        return None
    try:
        return max(0.0, float(value.strip()))
    except (TypeError, ValueError):
        return None


def _is_refused(exc: BaseException) -> bool:
    err = getattr(exc, "os_error", None) or exc
    return isinstance(err, ConnectionRefusedError) or getattr(err, "errno", None) == 111


async def drain(resp, cap: int = 64 * 1024) -> bytes:
    """Read a short body (an error page) so the connection can be reused."""
    out = bytearray()
    try:
        while len(out) <= cap:
            chunk = await resp.content.read(16 * 1024)
            if not chunk:
                break
            out += chunk
    except (aiohttp.ClientError, asyncio.TimeoutError):
        pass
    return bytes(out[:cap])


async def _token(lane: Lane, deadline: float) -> bool:
    """A token of the lane's governor, or False if none comes before the
    deadline."""
    left = deadline - _now() - _MIN_ATTEMPT_SECONDS
    if left <= 0 or lane.rate.hold_remaining() >= left:
        return False
    try:
        await asyncio.wait_for(lane.rate.acquire(), timeout=left)
    except asyncio.TimeoutError:
        return False
    return True


async def request(session: aiohttp.ClientSession, lane: Lane, url: str, *,
                  read: Callable[[object], Awaitable[object]],
                  deadline: float, budget: RequestBudget | None = None,
                  params: dict | None = None, headers: dict | None = None,
                  wait_if_paused: bool = False, retries: int | None = None):
    """GET `url` on `lane` with everything this module keeps, and return what
    `read(resp)` makes of a 2xx answer.

    Before each attempt: no request while the lane's breaker is open (raise
    CcPaused, or wait it out when `wait_if_paused`, never past `deadline`),
    a slot of the lane's semaphore, a token of its governor, a request from
    the budget. A 503, 429, 502 or 504 halves the lane's rate and pauses it
    for Retry-After (capped at ten minutes) or for the back-off, then retries;
    other 4xx are final (CcHttpError); a refused connection is a block
    (CcBlocked). `read` may raise CcError for an answer that is not usable,
    which is not retried; a transfer broken while reading is retried."""
    if retries is None:
        retries = settings.cc_max_retries
    last: CcError | None = None
    attempt = 0
    while True:
        # The switch was read when the scan started only: turned off on the
        # Settings page, the Common Crawl part of a scan in progress went on
        # to its end, up to its budget of requests.
        if not settings.commoncrawl_enabled:
            raise CcDisabled("Common Crawl was turned off on this instance")
        if lane.breaker.is_hard_block():
            raise CcBlocked(f"{lane.breaker.label} refuses this server")
        if lane.breaker.is_open():
            if not wait_if_paused:
                raise CcPaused(f"Common Crawl paused: {lane.breaker.label} asked this server "
                               f"to slow down, {lane.breaker.seconds_remaining()}s left")
            pause = max(1.0, min(lane.breaker.seconds_remaining() + 1.0, 20.0))
            if _now() + pause >= deadline:
                raise last or CcDeadline("deadline reached while Common Crawl was paused")
            await asyncio.sleep(pause)
            continue
        if deadline - _now() < _MIN_ATTEMPT_SECONDS:
            raise last or CcDeadline("deadline reached")
        wait = None
        async with lane.sem.get():
            # A pause (a Retry-After of up to ten minutes, asked by an answer
            # to another request) is waited out only as far as the deadline.
            if not await _token(lane, deadline):
                raise last or CcDeadline("deadline reached while Common Crawl asked to wait")
            # The slot and the token took time: look again before sending.
            if lane.breaker.is_hard_block() or lane.breaker.is_open() or not settings.commoncrawl_enabled:
                continue
            left = deadline - _now()
            if left < _MIN_ATTEMPT_SECONDS:
                raise last or CcDeadline("deadline reached")
            if budget is not None:
                budget.take(lane.name)
            lane.sent += 1

            async def _hop() -> None:
                # A redirect hop is a request like another: its own token,
                # its own share of the budget.
                if not await _token(lane, deadline):
                    raise CcDeadline("deadline reached before a redirect could be followed")
                if budget is not None:
                    budget.take(lane.name)
                lane.sent += 1

            timeout = aiohttp.ClientTimeout(total=min(float(settings.cc_request_timeout), left))
            started = _now()
            try:
                async with guarded_get(session, url, url_allowed=lane.url_allowed,
                                       params=params, headers=headers, timeout=timeout,
                                       before_hop=_hop) as resp:
                    status = resp.status
                    asked = retry_after_seconds(resp.headers.get("Retry-After"))
                    if 200 <= status < 300:
                        value = await read(resp)
                        lane.breaker.record_success()
                        lane.breaker.record_latency(_now() - started)
                        lane.rate.report_success()
                        lane.count("ok")
                        return value
                    body = await drain(resp)
                    lane.count(f"http_{status}")
                    if status in _SLOW_DOWN or status >= 500:
                        # "SlowDown" is a 503 too: the same slow-down.
                        lane.breaker.record_failure()
                        backoff = MIN_BACKOFF_SECONDS * (2 ** attempt)
                        wait = backoff if asked is None else max(backoff, min(asked, RETRY_AFTER_CAP_SECONDS))
                        lane.rate.report_refusal()
                        lane.rate.hold(wait)
                        last = CcHttpError(status, body)
                    else:
                        if status == 403:
                            lane.breaker.record_failure()
                        else:
                            lane.breaker.record_response()
                        raise CcHttpError(status, body)
            except CcError:
                raise
            except BlockedAddressError as exc:
                # An address outside the two hosts: the same answer each time.
                raise CcError(str(exc), "client") from exc
            except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
                lane.count("refused" if _is_refused(exc) else type(exc).__name__)
                if _is_refused(exc):
                    lane.rate.report_refusal()
                    lane.breaker.record_hard_block()
                    raise CcBlocked(f"{lane.breaker.label} refused the connection") from exc
                lane.breaker.record_failure()
                wait = MIN_BACKOFF_SECONDS * (2 ** attempt)
                lane.rate.report_refusal()
                lane.rate.hold(wait)
                last = CcTransportError(f"{type(exc).__name__}: {exc}".rstrip(": "))
        if wait is None:
            continue   # looked again after the slot: paused or blocked
        if attempt >= retries:
            raise last
        jittered = wait + random.uniform(0, wait * 0.1)
        if _now() + jittered >= deadline:
            raise last
        await asyncio.sleep(jittered)
        attempt += 1
