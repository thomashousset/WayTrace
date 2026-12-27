"""Process-wide circuit breaker for archive.org.

If archive.org starts timing out or rate-limiting (429), we MUST stop hitting it
rather than retry into the wall - hammering a slow archive.org is what gets the
server IP throttled or banned. After a few failures in a short window the breaker
"opens": every archive.org call then fails fast (no network request) for a
cooldown, letting the IP recover. A single success closes it again.

Shared by the CDX client and the scraper so one signal calms the whole app.
"""
from __future__ import annotations

import threading
import time

from config import settings

_FAIL_WINDOW = 120        # seconds: failures are counted within this window
_FAIL_THRESHOLD = 5       # this many soft failures (timeout/429/5xx) trips it
_COOLDOWN = 180           # seconds the breaker stays open after a soft trip
# The streak above is cleared by every clean response, so with three requests
# in flight and half of them failing it almost never reached five in a row: the
# scan went on at full rate against a service answering 503 every other time,
# each failure retried. This second rule looks at the last answers, good and
# bad together, and trips when half of them failed. Half, not less: one
# answer in ten failing is ordinary archive.org weather, and at a lower bar
# the pauses would outlast the scan on an ordinary bad day (at a 10 % failure
# rate, 6 in 20 comes up about every 300 requests; 10 in 20 practically never).
_RECENT_OUTCOMES = 20     # answers looked at, the most recent ones
_RECENT_FAIL_THRESHOLD = 10   # this many failed among them (half) trips it

# A "hard block" is a TCP-level connection REFUSAL - the signature of archive.org
# firewalling our IP, not mere throttling. It needs a very different response: a
# refused IP will not recover in 3 minutes, and every retry only confirms the
# block, so we trip fast and stay closed for a long cooldown.
_HARD_FAIL_THRESHOLD = 2  # this many refusals in the window = "we are blocked"
# Hard-block cooldown is now dynamic (escalating) - see settings.archive_hard_*
# and record_hard_block(): short on a first/isolated refusal, longer only when
# refusals recur close together.

# archive.org can also refuse in words: a 403, or a page saying that access is
# blocked (services/refusals.py). One alone may be about the address asked
# for; this many in a row on different addresses, with no good answer in
# between, is about this server, and so are a few more on whatever addresses
# (a site may have a single page, archived a hundred times). Somebody or something decided it, it is no
# accident of the network, so the pause starts long and doubles up to
# archive_hard_cooldown_max.
_REFUSED_ANSWERS_THRESHOLD = 3
_REFUSED_ANSWERS_ANY = 5         # in a row, the same address or not
_REFUSED_ANSWERS_WINDOW = 3600   # seconds: older refusals no longer count
_REFUSED_COOLDOWN = 900          # 15 min: first pause after such a run

# "Slow mode" is advisory UX only (the breaker is the real ban protection). It
# must reflect SUSTAINED slowness, not archive.org's normal per-request jitter:
# the same CDX query routinely answers in 3s / 15s / 50s while archive.org is
# perfectly fine overall. So we look at the MEDIAN of several recent calls, not
# the last single one - one spike no longer trips the banner.
_SLOW_LATENCY = 8.0       # seconds: median this slow over recent calls = "slow"
_SLOW_MIN_SAMPLES = 3     # need at least this many recent calls before judging
_LAT_WINDOW = 300         # seconds: latency samples older than this are ignored
_LAT_MAX_SAMPLES = 12     # keep at most this many recent samples
_SLOW_FAIL_THRESHOLD = 2  # this many recent failures also reads as "slow"

# The capture index (CDX) answers in 3 s or in 50 s from one hour to the next,
# and when it has not answered within the time we allow, that deadline is
# ours: archive.org refused nothing. Those expiries used to be counted with
# the failures above, so two slow preflights, or one and a click on "try
# again", paused every scan of the instance for three minutes. They are now
# counted apart and pause the index alone, and the pages of a healthy scan go
# on. Same threshold and same pause, over a longer window: an attempt is now
# only sent with time to succeed (cdx._MIN_ATTEMPT_SHARE), so expiries come 90 s
# apart, and one person going through slow domains one after the other would
# never have had five of them inside two minutes.
_INDEX_FAIL_WINDOW = 600
_index_fails: list[float] = []
_index_open_until: float = 0.0
_index_timeouts_total: int = 0   # since the process started, for diagnosis

_lock = threading.Lock()
_fails: list[float] = []
_recent: list[tuple[float, bool]] = []   # (timestamp, failed), last _RECENT_OUTCOMES
_hard_fails: list[float] = []
_refused_answers: list[tuple[float, str]] = []   # (timestamp, address), since the last good answer
_open_until: float = 0.0
_tripped_hard: bool = False
_hard_streak: int = 0            # consecutive hard-block trips (drives cooldown escalation)
_last_hard_trip_at: float = 0.0
_last_hard_pause: float = 0.0    # seconds the last hard trip paused for
_last_latency: float = 0.0
_last_latency_at: float = 0.0
_latencies: list[tuple[float, float]] = []  # (timestamp, seconds), recent only
_last_success_at: float = 0.0    # time.time() of the last clean answer, 0 = none yet


def _median(vals: list[float]) -> float:
    s = sorted(vals)
    n = len(s)
    if n == 0:
        return 0.0
    mid = n // 2
    return s[mid] if n % 2 else (s[mid - 1] + s[mid]) / 2.0


def is_open() -> bool:
    """True when archive.org is in cooldown - callers must NOT make a request."""
    with _lock:
        return time.time() < _open_until


def seconds_remaining() -> int:
    with _lock:
        return max(0, int(_open_until - time.time()))


def is_hard_block() -> bool:
    """True when the breaker is open because of a hard IP block (connection
    refused), as opposed to soft throttling. Callers use this to abort rather
    than wait: a refused IP will not recover within a scan's lifetime."""
    with _lock:
        return _tripped_hard and time.time() < _open_until


def block_unproven() -> bool:
    """True from a hard block until archive.org answers cleanly again
    (record_success): during its pause, and after it, while nobody knows yet
    whether this server is still refused."""
    with _lock:
        return _tripped_hard


def record_failure() -> None:
    """Log a soft failure (timeout / 429 / 5xx). Trips after _FAIL_THRESHOLD.

    A trip also halves the request rate, once. The breaker alone paused for
    three minutes and then went back at the same rate into the same answers:
    a scan that met answer after answer 503 without Retry-After tripped it
    again and again, spent most of its time paused, and its rate never moved
    from 80 a minute. Coming back at half the rate is both
    gentler on archive.org and faster for the scan."""
    global _open_until
    now = time.time()
    tripped = False
    with _lock:
        _fails[:] = [t for t in _fails if t > now - _FAIL_WINDOW]
        _fails.append(now)
        _note_outcome(now, True)
        recent_fails = sum(1 for _t, failed in _recent if failed)
        if len(_fails) >= _FAIL_THRESHOLD or recent_fails >= _RECENT_FAIL_THRESHOLD:
            tripped = now >= _open_until
            # Never sooner than the end of a longer pause already running.
            _open_until = max(_open_until, now + _COOLDOWN)
            _fails.clear()
            _recent.clear()
    if tripped:
        # Imported here: archive_rate is the governor, this module the
        # breaker, and neither needs the other at import time.
        from services import archive_rate
        archive_rate.report_refusal()


def record_index_timeout() -> None:
    """The capture index did not answer within our own deadline. Counted
    apart from record_failure(): after _FAIL_THRESHOLD of them within
    _INDEX_FAIL_WINDOW the index is left alone for _COOLDOWN seconds
    (index_is_open), and nothing else is paused."""
    global _index_open_until, _index_timeouts_total
    now = time.time()
    with _lock:
        _index_timeouts_total += 1
        _index_fails[:] = [t for t in _index_fails if t > now - _INDEX_FAIL_WINDOW]
        _index_fails.append(now)
        if len(_index_fails) >= _FAIL_THRESHOLD:
            _index_open_until = now + _COOLDOWN
            _index_fails.clear()


def record_index_success() -> None:
    """The capture index answered: its run of expiries is over."""
    global _index_open_until
    with _lock:
        _index_fails.clear()
        if time.time() >= _index_open_until:
            _index_open_until = 0.0


def index_is_open() -> bool:
    """True while the capture index is left alone after a run of expiries.
    Index requests must not be sent; page downloads are not concerned."""
    with _lock:
        return time.time() < _index_open_until


def index_seconds_remaining() -> int:
    with _lock:
        return max(0, int(_index_open_until - time.time()))


def _note_outcome(now: float, failed: bool) -> None:
    """Remember one answer for the failure-rate rule. Caller holds _lock."""
    _recent.append((now, failed))
    _recent[:] = [o for o in _recent if o[0] > now - _FAIL_WINDOW][-_RECENT_OUTCOMES:]


def record_hard_block() -> None:
    """Log a connection REFUSAL (TCP reject) - the signature of an IP block.
    Trips after _HARD_FAIL_THRESHOLD refusals. The cooldown ESCALATES only when
    trips recur inside archive_hard_streak_reset: a first/isolated refusal
    (usually temporary rate-limiting that clears in seconds) pauses briefly;
    repeated back-to-back refusals (a real block) pause progressively longer,
    capped at archive_hard_cooldown_max."""
    now = time.time()
    with _lock:
        _hard_fails[:] = [t for t in _hard_fails if t > now - _FAIL_WINDOW]
        _hard_fails.append(now)
        if len(_hard_fails) >= _HARD_FAIL_THRESHOLD:
            _trip_hard(now)


def record_refused_answer(address: str) -> bool:
    """Log an answer that refuses this server (services/refusals.py): a 403, a
    block page. Returns True when it is the one that shows a block: the
    _REFUSED_ANSWERS_THRESHOLD-th in a row on different addresses, or the
    _REFUSED_ANSWERS_ANY-th on any. The breaker is then open as for refused
    connections, and for longer. Before that it is a failure like another."""
    now = time.time()
    with _lock:
        _refused_answers[:] = [r for r in _refused_answers if r[0] > now - _REFUSED_ANSWERS_WINDOW]
        _refused_answers.append((now, address))
        blocked = (len({a for _t, a in _refused_answers}) >= _REFUSED_ANSWERS_THRESHOLD
                   or len(_refused_answers) >= _REFUSED_ANSWERS_ANY)
        if blocked:
            _trip_hard(now, refused=True)
    if not blocked:
        record_failure()
    return blocked


def _next_streak(now: float, last_trip_at: float, last_pause: float, streak: int) -> int:
    """The streak of a hard trip at `now`: one more when the last trip is
    recent (archive_hard_streak_reset), 0 for a fresh incident.

    Recent counts from the end of the pause that trip decided. It counted
    from the trip: after a pause of 16 minutes the 15 of the default were
    over before anything could be asked again, so the next block was taken for
    a fresh incident, paused for two minutes, and the 30 minutes of
    archive_hard_cooldown_max were never reached."""
    if last_trip_at and now - (last_trip_at + last_pause) <= settings.archive_hard_streak_reset:
        return streak + 1
    return 0


def _hard_cooldown(streak: int, refused: bool = False) -> float:
    """The pause of a hard trip. `refused`: decided by a run of refusing
    answers and not by refused connections."""
    if refused:
        return max(_REFUSED_COOLDOWN,
                   min(settings.archive_hard_cooldown_max, _REFUSED_COOLDOWN * (2 ** streak)))
    return min(
        settings.archive_hard_cooldown_max,
        settings.archive_hard_cooldown_base * (2 ** streak),
    )


def _trip_hard(now: float, refused: bool = False) -> None:
    """Open the breaker for a hard block at `now` (`refused`: see
    _hard_cooldown). Caller holds _lock."""
    global _open_until, _tripped_hard, _hard_streak, _last_hard_trip_at, _last_hard_pause
    _hard_streak = _next_streak(now, _last_hard_trip_at, _last_hard_pause, _hard_streak)
    _last_hard_pause = _hard_cooldown(_hard_streak, refused)
    # A longer pause already running is kept: two refused connections during
    # one of 180 s used to bring it down to 120.
    _open_until = max(_open_until, now + _last_hard_pause)
    _tripped_hard = True
    _last_hard_trip_at = now
    _hard_fails.clear()
    _refused_answers.clear()
    _fails.clear()
    _recent.clear()


def replay_refusals(times: list[float], blocks: list[float] | tuple = ()) -> dict:
    """The hard-block state a run of connection refusals leaves, from their
    time.time() instants, replayed in order through the rule
    record_hard_block applies: two inside _FAIL_WINDOW trip the breaker,
    trips close together escalate. `blocks` are the instants a run of refusing
    answers opened the breaker (record_refused_answer): each is a trip.
    Changes nothing.

    The breaker lives in the memory of a process. The refusals it counted
    are also in the incident log (services/archive_events.py), which every
    process of the machine reads and writes: replayed, they give the pause
    that process had decided, and the streak the next trip escalates from,
    to a server that restarts or to a process taking the turn after it."""
    pending: list[float] = []
    open_until, streak, last_trip, pause = 0.0, 0, 0.0, 0.0
    for t, refused in sorted([(t, False) for t in times] + [(t, True) for t in blocks]):
        pending = [p for p in pending if p > t - _FAIL_WINDOW]
        if not refused:
            pending.append(t)
        if refused or len(pending) >= _HARD_FAIL_THRESHOLD:
            streak = _next_streak(t, last_trip, pause, streak)
            pause = _hard_cooldown(streak, refused)
            open_until = max(open_until, t + pause)
            last_trip = t
            pending = []
    return {"open_until": open_until, "streak": streak, "last_trip_at": last_trip,
            "last_pause": pause, "pending": pending}


def resume(replayed: dict, others_since: float = 0.0) -> float:
    """Take up a state replay_refusals() rebuilt from the incident log.

    Only ever lengthens or adds: a pause already longer here is kept, and a
    refusal is added to the ones counted towards the next trip only when it
    came after `others_since`, the moment this process last let go of the
    turn (the ones before are its own, counted already). Returns the seconds
    the breaker is now open for because of it, 0 when nothing changed."""
    global _open_until, _tripped_hard, _hard_streak, _last_hard_trip_at, _last_hard_pause
    now = time.time()
    with _lock:
        if replayed["last_trip_at"] >= _last_hard_trip_at and replayed["last_trip_at"]:
            # The log saw every trip this process saw, and the others'.
            _hard_streak = replayed["streak"]
            _last_hard_trip_at = replayed["last_trip_at"]
            _last_hard_pause = replayed["last_pause"]
        took = 0.0
        if replayed["open_until"] > max(now, _open_until):
            _open_until = replayed["open_until"]
            _tripped_hard = True
            took = _open_until - now
        for t in replayed["pending"]:
            if t > others_since and t > now - _FAIL_WINDOW and t not in _hard_fails:
                _hard_fails.append(t)
        if len(_hard_fails) >= _HARD_FAIL_THRESHOLD:
            # One refusal here and one there: together, the block this
            # process would have seen had it met both.
            _trip_hard(now)
            took = _open_until - now
        return max(0.0, took)


def record_success() -> None:
    """A clean response: clear the SOFT failure streak and close a soft pause.

    It deliberately does NOT clear the hard-refusal window: an intermittent
    throttle (archive.org dropping a fraction of connections while others still
    succeed) must still accumulate toward the hard-block threshold instead of
    being reset by every good response in between - that intermittent case is
    exactly what slipped through before. The hard window ages out on its own.
    While a hard pause is in force it is left untouched so its cooldown is
    respected; once the cooldown has elapsed a success clears the hard flag."""
    global _open_until, _tripped_hard, _last_success_at
    now = time.time()
    with _lock:
        _last_success_at = now
        _fails.clear()
        _refused_answers.clear()
        _note_outcome(now, False)
        if now >= _open_until:
            _open_until = 0.0
            _tripped_hard = False


def record_response() -> None:
    """An answer that is neither a failure nor the clean page record_success()
    stands for: a 404, archive.org working and saying it has no capture. It
    counts among the recent answers, so a scan of a site full of missing
    captures does not see its few failures as half of everything, and it
    leaves the failure streak as it is. It does end a run of refusing
    answers: archive.org is answering this server."""
    with _lock:
        _refused_answers.clear()
        _note_outcome(time.time(), False)


def record_latency(seconds: float) -> None:
    """Record how long an archive.org call took (drives 'slow mode')."""
    global _last_latency, _last_latency_at
    now = time.time()
    with _lock:
        _last_latency = seconds
        _last_latency_at = now
        _latencies.append((now, seconds))
        cutoff = now - _LAT_WINDOW
        kept = [x for x in _latencies if x[0] > cutoff]
        _latencies[:] = kept[-_LAT_MAX_SAMPLES:]


def status() -> dict:
    """Public-facing health: ok / slow / paused, with a user message."""
    with _lock:
        now = time.time()
        cooldown = max(0, int(_open_until - now))
        hard = _tripped_hard
        # An index that does not answer in time is slowness too, as it was
        # when its expiries were counted with the failures.
        recent_fail = len([t for t in _fails if t > now - _FAIL_WINDOW]) + len(
            [t for t in _index_fails if t > now - _FAIL_WINDOW])
        index_cooldown = max(0, int(_index_open_until - now))
        fresh = [sec for (t, sec) in _latencies if t > now - _LAT_WINDOW]
        lat = _last_latency if (now - _last_latency_at) < _LAT_WINDOW else 0.0
    med = _median(fresh)
    if cooldown > 0:
        mins = max(1, round(cooldown / 60))
        msg = (
            (f"Archive.org is refusing connections from this server (it looks IP-blocked). "
             f"Scanning is paused for about {mins} min to let it recover.")
            if hard else
            (f"Scanning is paused for about {cooldown}s: archive.org is rate-limiting us. "
             "Please retry in a moment.")
        )
        return {
            "state": "paused", "cooldown_remaining": cooldown, "last_latency": round(lat, 1),
            "blocked": hard, "message": msg,
        }
    # Sustained-slow only: a slow MEDIAN over >= _SLOW_MIN_SAMPLES recent calls,
    # or a run of failures. One jittery spike (a single 15-50s CDX call while
    # archive.org is otherwise fine) must not trip the banner.
    sustained_slow = len(fresh) >= _SLOW_MIN_SAMPLES and med >= _SLOW_LATENCY
    if recent_fail >= _SLOW_FAIL_THRESHOLD or sustained_slow or index_cooldown > 0:
        sev = "very slow" if med >= _SLOW_LATENCY * 2 else "slow"
        return {
            "state": "slow", "cooldown_remaining": 0, "last_latency": round(med or lat, 1),
            "message": f"Archive.org is {sev} right now; scans may take longer than usual.",
        }
    return {"state": "ok", "cooldown_remaining": 0, "last_latency": round(lat, 1), "message": ""}


def latency_series() -> list[dict]:
    """Recent archive.org latency samples for the monitoring sparkline:
    [{"age": seconds-ago, "s": latency}], oldest first, within the window."""
    now = time.time()
    with _lock:
        return [
            {"age": int(now - ts), "s": round(sec, 2)}
            for (ts, sec) in _latencies if ts > now - _LAT_WINDOW
        ]


def snapshot() -> dict:
    with _lock:
        now = time.time()
        return {
            "open": now < _open_until,
            "hard_block": _tripped_hard and now < _open_until,
            "cooldown_remaining": max(0, int(_open_until - now)),
            "recent_failures": len([t for t in _fails if t > now - _FAIL_WINDOW]),
            "last_latency": round(_last_latency if (now - _last_latency_at) < 600 else 0.0, 1),
            # Seconds since archive.org last answered a request cleanly, None
            # when it has not yet: the first thing to look at after a block.
            "seconds_since_last_success": (
                int(now - _last_success_at) if _last_success_at else None),
            "index_paused": now < _index_open_until,
            "index_cooldown_remaining": max(0, int(_index_open_until - now)),
            "index_recent_timeouts": len(
                [t for t in _index_fails if t > now - _INDEX_FAIL_WINDOW]),
            "index_timeouts_total": _index_timeouts_total,
        }
