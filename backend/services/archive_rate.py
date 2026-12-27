"""Process-wide, self-tuning rate governor for archive.org.

Concurrency caps bound how many requests run at once; they do NOT bound the
request *rate*. A burst - CDX pagination, several scans, a wave of retries - can
still spike the aggregate rate past archive.org's tolerance and get the whole
server IP throttled or connection-blocked (which has happened).

Every archive.org call in the process (CDX, page scrape, favicon) draws a
token from ONE shared bucket, so the aggregate rate is bounded regardless of how
many scans or users are active.

The rate is not a fixed guess. archive.org publishes no limit and its tolerance
is dynamic, so we ADAPT it (AIMD, like TCP congestion control):

  * start at settings.archive_rate_per_minute,
  * additive-increase by _step after _increase_interval seconds with no refusal,
  * multiplicative-decrease (halve) on the FIRST connection-refusal, and on a
    429 or a 503 that carries Retry-After,
  * clamped to [_min, _max].

Whatever these settings say, no more than config.ARCHIVE_RATE_HARD_CAP requests
leave in any sixty seconds: every token is counted.

The bucket also carries the pauses: hold() stops every token, for every caller,
until archive.org's Retry-After (or our own back-off) is over.

The bias is deliberately slow-up / fast-down: we creep toward the sustainable
rate and retreat hard the instant archive.org pushes back, so the IP is never
driven past the edge. Callers feed the loop via report_success()/report_refusal().
"""
from __future__ import annotations

import asyncio
import math
import threading
import time
from collections import deque
from contextlib import AsyncExitStack, asynccontextmanager

from config import ARCHIVE_RATE_HARD_CAP, settings


class _AdaptiveRate:
    """Holds the current requests-per-second, adjusted by AIMD feedback."""

    def __init__(self):
        self._lock = threading.Lock()
        self._rate = settings.archive_rate_per_minute / 60.0
        self._last_refusal = 0.0
        self._last_increase = time.monotonic()
        # True from a refusal until the rate has climbed back to its start:
        # a settings change must not undo what archive.org asked for.
        self._slowed = False

    def rate_per_sec(self) -> float:
        # The ceiling bounds the rate at every read, not only on the way up:
        # the starting rate used to escape it (ARCHIVE_RATE_PER_MINUTE=200
        # under a ceiling of 80 ran at 200), and so did a ceiling lowered
        # while the process was running.
        _lo, hi = self._bounds()
        return max(min(self._rate, hi), 1e-6)

    def _bounds(self) -> tuple[float, float]:
        hi = settings.archive_rate_max / 60.0
        # A floor above factor x ceiling leaves a refusal nothing to cut: with
        # the floor at 60 under a ceiling of 80, "halve" meant 75 -> 60. The
        # floor gives way so that one refusal at the ceiling is still cut by
        # the whole factor. A .env copied from an older .env.example pins
        # ARCHIVE_RATE_MIN=60, so this cannot rest on the default alone.
        lo = min(settings.archive_rate_min / 60.0,
                 hi * settings.archive_rate_decrease_factor)
        return lo, hi

    def report_success(self) -> None:
        """A clean archive.org response. After a long enough quiet streak (no
        refusals, no recent bump), nudge the rate up one small step."""
        now = time.monotonic()
        lo, hi = self._bounds()
        interval = settings.archive_rate_increase_interval
        with self._lock:
            if (
                now - self._last_refusal >= interval
                and now - self._last_increase >= interval
                and self._rate < hi
            ):
                self._rate = min(hi, self._rate + settings.archive_rate_step / 60.0)
                self._last_increase = now
            if self._slowed and self._rate >= min(settings.archive_rate_per_minute / 60.0, hi):
                self._slowed = False

    def report_refusal(self) -> None:
        """archive.org refused a connection or asked us to slow down
        (throttle/block signal). Halve the rate at once and hold off
        increasing for a full interval."""
        now = time.monotonic()
        lo, hi = self._bounds()
        with self._lock:
            self._last_refusal = now
            self._last_increase = now
            self._slowed = True
            # From the rate in force: a start above the ceiling is not what
            # the bucket was running at.
            self._rate = max(lo, min(self._rate, hi) * settings.archive_rate_decrease_factor)

    def reconfigure(self, paused: bool) -> None:
        """Take a changed starting rate without forgetting a slow-down.

        Nothing slowed the rate down: the new start applies whole. A refusal
        lowered it and it has not climbed back: the lower of the two is kept.
        A pause is in progress (`paused`): whatever asked for it counts as a
        refusal of the new start, so the rate that follows the pause is at
        most the start cut by the factor, and never above the rate in force."""
        now = time.monotonic()
        lo, hi = self._bounds()
        start = settings.archive_rate_per_minute / 60.0
        with self._lock:
            in_force = min(self._rate, hi)
            if paused:
                self._last_refusal = now
                self._last_increase = now
                self._slowed = True
                self._rate = min(in_force, max(
                    lo, min(start, hi) * settings.archive_rate_decrease_factor))
            elif self._slowed:
                self._rate = min(in_force, start)
            else:
                self._rate = start
                self._last_increase = now

    def resume(self, rate: float) -> bool:
        """Take up a rate another process was held to (requests per second),
        when it is lower than the one in force: as after a refusal, it then
        climbs back from there. Never raises the rate."""
        now = time.monotonic()
        lo, hi = self._bounds()
        with self._lock:
            if rate >= min(self._rate, hi) - 1e-9:
                return False
            self._rate = max(lo, rate)
            self._slowed = True
            self._last_refusal = now
            self._last_increase = now
            return True

    def reset(self) -> None:
        with self._lock:
            self._rate = settings.archive_rate_per_minute / 60.0
            self._last_refusal = 0.0
            self._last_increase = time.monotonic()
            self._slowed = False


_controller = _AdaptiveRate()

# No token is handed out before this time.monotonic() instant. See hold().
_hold_until: float = 0.0
# Who asked for the pause that ends then: "asked", archive.org (a Retry-After
# or a 429), or "own", this server after answers it did not like.
_hold_reason: str = "own"

# Since the process started, for diagnosis: how many times the rate was cut,
# how many pauses were decided and how many seconds they added up to.
_counts = {"refusals": 0, "pauses": 0, "paused_seconds": 0.0}


class TokenBucket:
    """Token bucket whose refill rate is read live from the adaptive controller,
    so a rate change (up or down) takes effect on the very next acquire()."""

    def __init__(self, capacity: float):
        self._capacity = max(capacity, 1.0)
        self._tokens = self._capacity
        self._updated = time.monotonic()
        self._lock = asyncio.Lock()
        # When the last ones were handed out: never more than
        # ARCHIVE_RATE_HARD_CAP in any sixty seconds. The rate alone does not
        # bound a minute, the burst comes on top of it.
        self._handed_out: deque[float] = deque(maxlen=ARCHIVE_RATE_HARD_CAP)

    async def acquire(self, max_wait: float | None = None) -> None:
        give_up_at = None if max_wait is None else time.monotonic() + max_wait
        while True:
            async with self._lock:
                now = time.monotonic()
                # Checked on every pass, so a hold decided or lengthened
                # while this caller slept is waited out too.
                wait = _hold_until - now
                if give_up_at is not None and wait > 0 and _hold_until > give_up_at:
                    raise PausedTooLong(wait)
                if wait <= 0:
                    rate = _controller.rate_per_sec()
                    # Nothing accrues during a hold: the refill starts where
                    # the hold ended.
                    since = max(self._updated, _hold_until)
                    self._tokens = min(
                        self._capacity, self._tokens + (now - since) * rate
                    )
                    self._updated = now
                    # A sleep of exactly the missing time can leave the count
                    # a rounding error short of one token, and the wait then
                    # asked for too short to move a clock.
                    if self._tokens >= 1.0 - 1e-9:
                        full = len(self._handed_out) == ARCHIVE_RATE_HARD_CAP
                        wait = self._handed_out[0] + 60.0 - now if full else 0.0
                        if wait <= 0:
                            self._tokens = max(0.0, self._tokens - 1.0)
                            self._handed_out.append(now)
                            return
                    else:
                        wait = (1.0 - self._tokens) / rate
            await asyncio.sleep(wait)

    def resize(self, capacity: float) -> None:
        """A new burst allowance, on the same bucket. The tokens it holds are
        kept, down to the new capacity: a change of setting hands out none."""
        self._capacity = max(capacity, 1.0)
        self._tokens = min(self._tokens, self._capacity)


_bucket: TokenBucket | None = None


def _get_bucket() -> TokenBucket:
    global _bucket
    if _bucket is None:
        _bucket = TokenBucket(capacity=settings.archive_rate_burst)
        if hold_remaining() > 0:
            # First asked for during a pause: empty, as hold() leaves a
            # bucket, or its whole burst would leave when the pause ends.
            _bucket._tokens = 0.0
    return _bucket


class NoSlot(Exception):
    """The caller's time ran out before a request could be sent."""


class PausedTooLong(NoSlot):
    """Requests are held back for longer than the caller has. Raised as soon
    as it is known, not at the end of the caller's time: archive.org may ask
    for an hour."""

    def __init__(self, seconds: float):
        super().__init__(f"requests to archive.org are held back for {math.ceil(seconds)}s")
        self.seconds = seconds


async def acquire(max_wait: float | None = None) -> None:
    """Wait for a slot before making an archive.org request. With `max_wait`,
    raise PausedTooLong rather than wait out a pause that ends later."""
    await _get_bucket().acquire(max_wait)


@asynccontextmanager
async def slot(semaphore: asyncio.Semaphore, max_wait: float | None = None):
    """Hold ONE archive.org request slot for the duration of the block: a
    process-wide concurrency permit (the passed semaphore) AND a rate token.
    Bounds both simultaneous connections and request rate on every path (scan
    scrape, CDX preflight/enumeration, favicon fetch). The semaphore is passed
    in (not imported) to avoid an import cycle.

    `max_wait`: seconds the caller can wait for it, NoSlot past them. The
    permits are held by the pages waiting for a pause to end, so a wait for
    one is as long as the pause."""
    if max_wait is None:
        async with semaphore:
            await acquire()
            yield
        return
    if hold_remaining() > max_wait:
        raise PausedTooLong(hold_remaining())
    started = time.monotonic()
    try:
        await asyncio.wait_for(semaphore.__aenter__(), max(0.0, max_wait))
    except asyncio.TimeoutError:
        raise (PausedTooLong(hold_remaining()) if hold_remaining() > 0 else
               NoSlot(f"no free connection to archive.org within {max_wait:.0f}s")) from None
    try:
        await acquire(max(0.0, max_wait - (time.monotonic() - started)))
        yield
    finally:
        await semaphore.__aexit__(None, None, None)


# The capture index on top of that. One of its requests makes archive.org walk
# up to 37 500 rows, and nothing told it from a page: three people opening the
# scope page of one new domain after another sent 81 a minute. This many in any
# minute is more than a person reading domains needs, and two at a time leave
# a connection to the pages (an index may take 50 s to answer: with one, a
# second person would wait for it and be told to come back).
INDEX_PER_MINUTE = 15
INDEX_AT_ONCE = 2
_index_sent: deque[float] = deque(maxlen=INDEX_PER_MINUTE)   # time.monotonic() of the last ones
_index_turns: tuple[asyncio.Semaphore, asyncio.Lock] | None = None


def _get_index_turns() -> tuple[asyncio.Semaphore, asyncio.Lock]:
    # Bound to the running loop, like scraper._get_global_sem.
    global _index_turns
    loop = asyncio.get_running_loop()
    if _index_turns is None or getattr(_index_turns[0], "_wt_loop", None) is not loop:
        _index_turns = (asyncio.Semaphore(INDEX_AT_ONCE), asyncio.Lock())
        _index_turns[0]._wt_loop = loop
    return _index_turns


@asynccontextmanager
async def index_slot(semaphore: asyncio.Semaphore, max_wait: float | None = None):
    """slot(), for a request to the capture index: its own turn first,
    INDEX_AT_ONCE requests at a time and INDEX_PER_MINUTE in any sixty
    seconds."""
    if max_wait is not None and hold_remaining() > max_wait:
        raise PausedTooLong(hold_remaining())
    started = time.monotonic()

    def _left() -> float | None:
        return None if max_wait is None else max(0.0, max_wait - (time.monotonic() - started))

    async def _in_time(waited) -> None:
        try:
            await asyncio.wait_for(waited, _left())
        except asyncio.TimeoutError:
            raise (PausedTooLong(hold_remaining()) if hold_remaining() > 0 else
                   NoSlot(f"the capture index was busy with other requests for {max_wait:.0f}s")) from None

    turns, counting = _get_index_turns()
    async with AsyncExitStack() as held:
        await _in_time(turns.acquire())
        held.callback(turns.release)
        # One at a time from the count to the moment the request leaves, or
        # the other one would count without it.
        await _in_time(counting.acquire())
        try:
            while len(_index_sent) == INDEX_PER_MINUTE:
                wait = _index_sent[0] + 60.0 - time.monotonic()
                if wait <= 0:
                    break
                left = _left()
                if left is not None and wait > left:
                    raise NoSlot(f"{INDEX_PER_MINUTE} requests to the capture index in the last minute")
                await asyncio.sleep(wait)
            await held.enter_async_context(slot(semaphore, _left()))
            _index_sent.append(time.monotonic())
        finally:
            counting.release()
        yield


def report_success() -> None:
    """Feedback: a clean archive.org response (drives the adaptive increase)."""
    _controller.report_success()


def report_refusal() -> None:
    """Feedback: archive.org refused a connection, or answered 429 or a 503
    with Retry-After (drives the hard decrease)."""
    _counts["refusals"] += 1
    _controller.report_refusal()


def hold(seconds: float, reason: str = "own") -> None:
    """Hand out no token for the next `seconds`, to any caller. `reason`:
    "asked" when archive.org asked for the pause (a Retry-After, a 429),
    "own" when this server decided it; the one of the longest pause is kept
    (hold_reason).

    The scraper used to keep its pauses to itself, and each page looked at the
    pause once, before queueing for a slot: after a 429 with Retry-After: 20
    the pages already queued still left, 25 requests in those 20 seconds in a
    simulation. Every archive.org request takes a token here just before it is
    sent, so a pause kept here holds for the queued pages, for another scan,
    for the index and for the favicons alike.

    The bucket is emptied as well. It used to fill up during a pause and let
    six requests leave together at the end of it, towards a server that had
    just asked us to slow down; now the first one leaves one interval after
    the hold. A hold is only ever lengthened, never shortened."""
    global _hold_until, _hold_reason
    now = time.monotonic()
    until = now + max(0.0, seconds)
    if until > _hold_until:
        # Only the time this call adds: two pauses that overlap are not two
        # waits end to end.
        _counts["pauses"] += 1
        _counts["paused_seconds"] += until - max(_hold_until, now)
        _hold_until = until
        _hold_reason = reason
    if _bucket is not None:
        _bucket._tokens = 0.0


def hold_remaining() -> float:
    """Seconds left before a token can be handed out again, 0 when no hold."""
    return max(0.0, _hold_until - time.monotonic())


def hold_reason() -> str | None:
    """Who asked for the pause in progress ("asked" or "own", see hold()),
    None when there is none."""
    return _hold_reason if hold_remaining() > 0 else None


def current_rate_per_minute() -> float:
    """Live rate, for logging and the status endpoints."""
    return round(_controller.rate_per_sec() * 60.0, 1)


def counters() -> dict:
    """Rate cuts and pauses since the process started (see _counts)."""
    return {"refusals": _counts["refusals"], "pauses": _counts["pauses"],
            "paused_seconds": round(_counts["paused_seconds"], 1)}


def reconfigure() -> None:
    """The starting rate or the burst changed (Settings page, or a reset of
    the settings): apply them to the governor as it stands.

    Not reset(), which this used to be: a pause archive.org asked for is not
    a setting, and neither is the slow-down that came with it. The pause goes
    on to its end. The rate keeps what a refusal took from it (see
    _AdaptiveRate.reconfigure). The bucket keeps the tokens it has, none
    added, and stays the same object: rebuilt, the requests already waiting
    drew from the old bucket and the next ones from the new, and two left
    together where a pause ends one request at a time."""
    _controller.reconfigure(paused=hold_remaining() > 0)
    if _bucket is not None:
        _bucket.resize(settings.archive_rate_burst)


def rate_after(cuts: list[float], now: float) -> float:
    """Requests per minute this governor would run at, at most, at `now`,
    after rate cuts (a refusal, a 429, a 503 with Retry-After) at these
    instants, on one clock: each cut by the factor from the rate in force,
    then one step back up per increase interval, as if every answer since had
    been clean. The starting rate when there is no cut."""
    lo, hi = _controller._bounds()
    interval = max(float(settings.archive_rate_increase_interval), 1e-6)
    step = settings.archive_rate_step / 60.0
    rate = min(settings.archive_rate_per_minute / 60.0, hi)
    last = None
    for t in sorted(cuts):
        if last is not None:
            rate = min(hi, rate + step * int((t - last) // interval))
        rate = max(lo, rate * settings.archive_rate_decrease_factor)
        last = t
    if last is not None:
        rate = min(hi, rate + step * int(max(0.0, now - last) // interval))
    return rate * 60.0


def resume(rate_per_minute: float | None = None, hold_seconds: float = 0.0) -> bool:
    """Take up what another process was held to, or this one before a
    restart (services/archive_events.resume_from_log): a lower rate, and a
    pause still running. Neither is ever shortened or raised here; the
    rate is not counted as a cut, since this process did not meet the
    refusal. Returns whether anything changed."""
    changed = False
    if rate_per_minute is not None:
        changed = _controller.resume(rate_per_minute / 60.0)
    if hold_seconds > hold_remaining():
        # The log keeps only the pauses archive.org asked for (a 429, a 503
        # with Retry-After: archive_events.implied_state).
        hold(hold_seconds, "asked")
        changed = True
    return changed


def reset() -> None:
    """Forget everything and start again from the configured values: rate,
    bucket, and a pause in progress with them. For tests. A settings change
    goes through reconfigure()."""
    global _bucket, _hold_until, _hold_reason, _index_turns
    _bucket = None
    _index_turns = None
    _index_sent.clear()
    _hold_until = 0.0
    _hold_reason = "own"
    _counts.update({"refusals": 0, "pauses": 0, "paused_seconds": 0.0})
    _controller.reset()
