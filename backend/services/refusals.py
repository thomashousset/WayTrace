"""Is this answer archive.org refusing this server, or its answer about a page?

A 403 used to count as a healthy answer: a scan of 3000 pages met by 3000 of
them asked for all 3000, at full pace. Not every 403 is a refusal, though, and
three cases have to be told apart:

* the capture itself. A page the site answered 403 to in 2009 is replayed with
  that status, and with the headers every replay carries (Memento-Datetime,
  x-archive-orig-*). archive.org is working.
* an exclusion. archive.org does not serve this address, for anyone, and says
  so in a header or in its text. Asking for the other pages is fine.
* everything else is a refusal aimed at this server, block pages answered
  with a 200 included. When in doubt it is a refusal.

The header and the sentences below are the ones the Wayback Machine is known
for. What a block of this server would look like has not been observed, so the
rule does not rest on recognising one: an answer that is neither a capture nor
an exclusion counts against archive.org's patience whatever it says.
"""
from __future__ import annotations

import hashlib
import re

from loguru import logger

from services import archive_events, archive_health, archive_rate

CAPTURE = "capture"      # the archived page, whatever its status
EXCLUDED = "excluded"    # archive.org does not serve this address
REFUSED = "refused"      # archive.org refused this server, or may have
OTHER = "other"          # another error, neither a page nor a known refusal

# The statuses that say no to whoever is asking.
REFUSAL_STATUSES = frozenset({401, 403, 451})

_CAPTURE_HEADERS = ("memento-datetime", "x-archive-src")
_ORIG_PREFIX = "x-archive-orig-"
_ERROR_HEADER = "x-archive-wayback-runtime-error"

_EXCLUDED_RE = re.compile(
    rb"excluded from the wayback machine|AccessControlException|blocked site error|blocked by robots",
    re.IGNORECASE)
# Sentences of a block page, for one answered with a 200. Only read on a short
# answer that carries none of the headers of a capture.
_WALL_RE = re.compile(
    rb"access (?:is |has been |was )?(?:denied|forbidden|blocked|restricted)|403 forbidden|too many requests"
    rb"|rate.?limit(?:ed|ing)?\b|(?:request|connection|traffic|address|\bip\b)[^<>]{0,60} (?:been |is |was )?(?:temporarily )?blocked"
    rb"|you (?:have been|are|were) (?:temporarily )?blocked"
    rb"|unusual (?:traffic|activity)|automated (?:requests|queries|traffic|access)|verify (?:that )?you are (?:a )?human"
    rb"|checking your browser|attention required!|complete the captcha|solve the captcha",
    re.IGNORECASE)
_WALL_MAX_BYTES = 64 * 1024
_WALL_SCAN_BYTES = 16 * 1024


def _lowered(headers) -> dict[str, str]:
    try:
        return {str(k).lower(): str(v) for k, v in headers.items()}
    except AttributeError:
        return {}


def is_capture(headers) -> bool:
    """True when the answer carries the headers the Wayback Machine puts on
    every page it replays."""
    names = _lowered(headers)
    return any(h in names for h in _CAPTURE_HEADERS) or any(n.startswith(_ORIG_PREFIX) for n in names)


def excluded_by_header(headers) -> bool:
    return bool(_EXCLUDED_RE.search(_lowered(headers).get(_ERROR_HEADER, "").encode("utf-8", "replace")))


def read_error(status: int, headers, body: bytes = b"") -> str:
    """What a 4xx other than 404, 410 and 429 means (see the module's text)."""
    if is_capture(headers):
        return CAPTURE
    if excluded_by_header(headers) or _EXCLUDED_RE.search(body[:_WALL_SCAN_BYTES]):
        return EXCLUDED
    if status in REFUSAL_STATUSES or _WALL_RE.search(body[:_WALL_SCAN_BYTES]):
        return REFUSED
    return OTHER


# What the 200 answers have looked like so far, for is_wall(): whether one
# carried the headers of a capture, and the last one that did not.
_seen = {"captures": False, "address": None, "digest": None}


def is_wall(address: str, headers, body) -> bool:
    """True when a 200 is a block page and not the archived page asked for.

    Told by its text, or, whatever its text, by being the same answer as the
    one just received for another address, once archive.org has been seen to
    put its headers on the pages it replays."""
    if is_capture(headers):
        _seen.update(captures=True, address=None, digest=None)
        return False
    digest = hashlib.sha256(body).digest()
    repeated = _seen["captures"] and digest == _seen["digest"] and address != _seen["address"]
    _seen.update(address=address, digest=digest)
    if repeated:
        return True
    return len(body) <= _WALL_MAX_BYTES and _WALL_RE.search(bytes(body[:_WALL_SCAN_BYTES])) is not None


# After one refusal, before a run of them has settled the matter: long enough
# for the answers already on their way to come back and be counted.
_PAUSE_SECONDS = 15.0


async def met(address: str, *, endpoint: str, status: int, headers,
              asked: float | None = None, elapsed_ms: int | None = None) -> bool:
    """archive.org refused a request: tell the breaker, the rate governor and
    the incident log, and hold every request back. `asked` is the pause its
    Retry-After named, if any, in seconds. Returns True once the refusals show
    a block of this server (archive_health.record_refused_answer)."""
    rate = archive_rate.current_rate_per_minute()
    blocked = archive_health.record_refused_answer(address)
    archive_rate.hold(max(_PAUSE_SECONDS, asked or 0.0), "asked" if asked else "own")
    if blocked:
        archive_rate.report_refusal()
        logger.warning(
            "archive.org refuses this server (HTTP {} on several addresses in a row): "
            "nothing more is asked for {}s", status, archive_health.seconds_remaining())
    await archive_events.record(
        "http_block" if blocked else "http_refused", endpoint=endpoint, http_status=status,
        retry_after_raw=_lowered(headers).get("retry-after"),
        server_time_ms=archive_events.server_time_ms_from(headers),
        elapsed_ms=elapsed_ms, rate_at_event=rate)
    return blocked


def reset_state_for_tests() -> None:
    _seen.update(captures=False, address=None, digest=None)
