"""Best-effort favicon hashing.

Surfaces an MD5/SHA-256 per favicon so identical brand icons can be pivoted
across sites (same operator). The favicon bytes are NOT part of the
scraped pages, so the server fetches each archived favicon once from
archive.org. This adds a tiny amount of load (a handful of small files per
scan), so it is hard-gated:

  * the circuit breaker (services.archive_health) short-circuits the whole pass
    when archive.org is already struggling - we never pile on,
  * a strict per-scan cap on the number of favicons hashed,
  * the process-wide archive.org concurrency semaphore is reused so this never
    raises the aggregate request rate,
  * every fetch is best-effort: any error just leaves that favicon un-hashed.

It must never block or fail a scan.

The bytes it downloads are also what the report shows. The page used to load
each icon from web.archive.org itself, so every reader of a report, the
person a link was sent to included, handed archive.org their address, the
domain investigated and the instance's origin, without having asked for
anything. A scan that hashes inside ``keeping(kept)`` now leaves the raster
icons it read in ``kept``; the scan stores them with its results and the
instance serves them (GET /api/s/{url_id}/favicons/{n}). Not one request more
goes to archive.org: these are the bytes just hashed.
"""
from __future__ import annotations

import asyncio
import base64
import contextlib
import contextvars
import hashlib
import re
import time

import aiohttp
from loguru import logger

from config import settings
from services import archive_events, archive_health, archive_rate, refusals
from services.net_guard import GuardedResolver, guarded_wayback_get, no_silent_retry
from services import identity
from services.scraper import (
    HEADER_LINE_MAX, PacedRedirects, _get_global_sem, error_body, escapes_archived_site, read_body,
)

# A favicon is tiny; cap the read so a mislabelled large asset can't hurt us.
_MAX_FAVICON_BYTES = 512 * 1024
# Hash at most this many distinct favicons per scan (keeps added archive.org
# load negligible even on huge domains).
_MAX_FAVICONS = 16
_FETCH_TIMEOUT = 15
# A pause archive.org asked for is waited out up to this long; past it the
# icons are left out, rather than hold the end of the scan for them.
_LONGEST_PAUSE = 30.0

_TS_RE = re.compile(r"/web/(\d+)")

# What a scan keeps of the icons it hashed, to show them from this server.
# An icon over the first bound is shown as a placeholder; past the other two
# a scan keeps no more (one row of 16 icons at most, half a megabyte).
_KEEP_MAX_BYTES = 128 * 1024
_KEEP_MAX_ICONS = _MAX_FAVICONS
_KEEP_MAX_TOTAL = 512 * 1024
# The types an icon is kept and served as, told by its first bytes, never by
# the Content-Type archive.org answered or the extension of its address. No
# SVG: a document that can carry script is not served as it is, and turning
# it into pixels would take a dependency. Anything else is not kept.
IMAGE_TYPES = ("image/png", "image/gif", "image/jpeg", "image/webp", "image/x-icon")


def image_type(data: bytes) -> str | None:
    """The type of a raster icon from its signature, or None."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    # An ICO directory: reserved 0, type 1 (2 is a cursor), at least one image.
    if len(data) >= 6 and data[:4] == b"\x00\x00\x01\x00" and int.from_bytes(data[4:6], "little") >= 1:
        return "image/x-icon"
    return None


# The list the hashing of this scan leaves its icons in, when it is asked to
# (keeping). A context variable rather than an argument: the tasks that fetch
# the icons inherit it, and every double of hash_favicons keeps its signature.
_KEPT: contextvars.ContextVar[list | None] = contextvars.ContextVar("favicon_kept", default=None)


@contextlib.contextmanager
def keeping(kept: list):
    """Inside this block, hash_favicons appends (item, type, bytes) to
    ``kept`` for each raster icon it hashed and that is small enough."""
    token = _KEPT.set(kept)
    try:
        yield kept
    finally:
        _KEPT.reset(token)


def keep_icon(item: dict, data: bytes) -> bool:
    """Offer the bytes of an icon just hashed to the scan that asked for them,
    if any. Only an image this server can serve as it is is taken, and not
    one of a size that can ask the browser showing it for gigabytes, which
    the import of a scan refuses too."""
    # Here: scan_archive_schema reads this module.
    from services.scan_archive_schema import MAX_ICON_SIDE, image_side
    kept = _KEPT.get()
    if kept is None or not data or len(data) > _KEEP_MAX_BYTES:
        return False
    kind = image_type(data)
    if kind is None or (image_side(kind, data) or 0) > MAX_ICON_SIDE:
        return False
    kept.append((item, kind, bytes(data)))
    return True


def numbered_icons(kept: list) -> tuple[list[tuple[dict, int]], list[tuple[int, str, bytes]]]:
    """Number the icons kept by a scan: ([(item, n)], [(n, type, bytes)]).

    The same image under two addresses is stored once. Oldest first, then by
    address, so the numbers do not depend on which download ended first. The
    bounds of a scan apply here: past them an icon gets no number, and its
    finding shows a placeholder."""
    order = sorted(kept, key=lambda k: (str(k[0].get("first_seen") or ""), str(k[0].get("url") or "")))
    by_digest: dict[str, int] = {}
    marks: list[tuple[dict, int]] = []
    rows: list[tuple[int, str, bytes]] = []
    total = 0
    for item, kind, data in order:
        if kind not in IMAGE_TYPES or len(data) > _KEEP_MAX_BYTES:
            continue
        digest = hashlib.sha256(data).hexdigest()
        n = by_digest.get(digest)
        if n is None:
            if len(rows) >= _KEEP_MAX_ICONS or total + len(data) > _KEEP_MAX_TOTAL:
                continue
            n = len(rows)
            by_digest[digest] = n
            rows.append((n, kind, data))
            total += len(data)
        marks.append((item, n))
    return marks, rows


def _mmh3_x86_32(data: bytes, seed: int = 0) -> int:
    """MurmurHash3 x86 32-bit, matching the reference ``mmh3.hash()`` (signed).

    Pure-Python so the tool carries no native dependency. Fuzz-verified against
    the mmh3 C library across 1000 random inputs (0 mismatches). Used to build
    the Shodan favicon hash, which is mmh3 of the base64-encoded icon bytes.
    """
    c1 = 0xCC9E2D51
    c2 = 0x1B873593
    length = len(data)
    h1 = seed & 0xFFFFFFFF
    rounded = (length // 4) * 4
    for i in range(0, rounded, 4):
        k1 = (data[i] | (data[i + 1] << 8) | (data[i + 2] << 16) | (data[i + 3] << 24)) & 0xFFFFFFFF
        k1 = (k1 * c1) & 0xFFFFFFFF
        k1 = ((k1 << 15) | (k1 >> 17)) & 0xFFFFFFFF
        k1 = (k1 * c2) & 0xFFFFFFFF
        h1 ^= k1
        h1 = ((h1 << 13) | (h1 >> 19)) & 0xFFFFFFFF
        h1 = (h1 * 5 + 0xE6546B64) & 0xFFFFFFFF
    k1 = 0
    tail = length & 3
    if tail >= 3:
        k1 ^= data[rounded + 2] << 16
    if tail >= 2:
        k1 ^= data[rounded + 1] << 8
    if tail >= 1:
        k1 ^= data[rounded]
        k1 = (k1 * c1) & 0xFFFFFFFF
        k1 = ((k1 << 15) | (k1 >> 17)) & 0xFFFFFFFF
        k1 = (k1 * c2) & 0xFFFFFFFF
        h1 ^= k1
    h1 ^= length
    h1 ^= h1 >> 16
    h1 = (h1 * 0x85EBCA6B) & 0xFFFFFFFF
    h1 ^= h1 >> 13
    h1 = (h1 * 0xC2B2AE35) & 0xFFFFFFFF
    h1 ^= h1 >> 16
    return h1 - 0x100000000 if h1 & 0x80000000 else h1


def shodan_favicon_hash(data: bytes) -> int:
    """The Shodan ``http.favicon.hash`` value for raw favicon bytes.

    Shodan hashes the RFC 2045 base64 encoding of the icon (newline every 76
    chars, as ``base64.encodebytes`` produces), not the raw bytes.
    """
    return _mmh3_x86_32(base64.encodebytes(data))


# An icon written in the page itself. Its bytes are there: nothing to ask.
_DATA_ICON_RE = re.compile(r"data:image/[a-z0-9.+\-]{1,40};base64,", re.I)


def _data_icon(url: str) -> bytes | None:
    """The bytes of an icon written in its address, None for any other or
    for one larger than an icon is read."""
    m = _DATA_ICON_RE.match(url)
    if m is None or len(url) - m.end() > _MAX_FAVICON_BYTES * 4 // 3 + 4:
        return None
    try:
        return base64.b64decode(url[m.end():])
    except ValueError:
        return None


def _hashed(item: dict, data: bytes) -> None:
    item["md5"] = hashlib.md5(data).hexdigest()
    item["sha256"] = hashlib.sha256(data).hexdigest()
    # Shodan pivot: http.favicon.hash:<this value>
    item["shodan"] = shodan_favicon_hash(data)
    # The same bytes, for the report to show (see keeping).
    keep_icon(item, data)


def _abs_favicon(url: str, domain: str) -> str | None:
    if not url:
        return None
    if re.match(r"^https?://", url, re.IGNORECASE):
        return url
    if url.startswith("//"):
        return "https:" + url
    if url.startswith("/") and domain:
        return f"https://{domain}{url}"
    return None


def _wayback_raw_url(item: dict, domain: str) -> str | None:
    """Build the archive.org raw-bytes URL (``im_`` modifier) for a favicon."""
    abs_url = _abs_favicon(item.get("url") or "", domain)
    if not abs_url:
        return None
    # The address comes from a <link> in an archived page. With enough "../"
    # it left /web/<timestamp>im_/ and made this server call another
    # archive.org endpoint (/save/..., for one): see escapes_archived_site.
    # Whitespace and backslashes have no place in it either.
    if escapes_archived_site(abs_url) or re.search(r"[\s\\]", abs_url):
        return None
    ts = None
    m = _TS_RE.search(item.get("source_url") or "")
    if m:
        ts = m.group(1)
    if not ts:
        digits = re.sub(r"\D", "", item.get("first_seen") or "")
        if len(digits) >= 6:
            ts = (digits + "01000000")[:14]
    if not ts:
        return None
    return f"https://web.archive.org/web/{ts}im_/{abs_url}"


async def hash_favicons(favicons: list[dict], domain: str) -> int:
    """Attach md5 + sha256 to favicon items in place. Returns count hashed.

    Best-effort and breaker-gated: returns 0 immediately when the archive.org
    breaker is open, and silently skips any favicon that errors. Inside
    keeping(), the icons hashed are also left for the scan to store."""
    if not favicons:
        return 0
    # The icons written in the page: hashed from it, whatever archive.org says.
    written = 0
    for f in favicons:
        data = _data_icon((f.get("url") or "").strip())
        if data is not None and len(data) >= 16:
            _hashed(f, data)
            written += 1
    if archive_health.is_open():
        logger.info("favicon hashing skipped: archive breaker open")
        return written

    # Distinct by URL, most recent first, capped.
    seen: set[str] = set()
    targets: list[tuple[dict, str]] = []
    for f in sorted(favicons, key=lambda x: x.get("first_seen") or "", reverse=True):
        key = (f.get("url") or "").strip()
        if not key or key in seen:
            continue
        seen.add(key)
        raw = _wayback_raw_url(f, domain)
        if raw:
            targets.append((f, raw))
        if len(targets) >= _MAX_FAVICONS:
            break
    if not targets:
        return written

    timeout = aiohttp.ClientTimeout(total=_FETCH_TIMEOUT)
    headers = {"User-Agent": await identity.current_user_agent()}
    hashed = 0
    # Set at the first sign that archive.org wants less from this server: a
    # 429, a 503 that asks for a pause, a refused connection. The icons left
    # are not asked for. They used to be, 10 of 15 inside the 120 s a
    # Retry-After had asked for: this was the one path to archive.org that
    # set no pause, cut no rate and took a refusal for a soft failure.
    stopped = {"now": False}
    tasks: list[asyncio.Task] = []

    def _stop() -> None:
        # The icons waiting for a slot or a token would otherwise wait the
        # pause out before seeing they are not wanted, holding the end of
        # the scan for as long.
        stopped["now"] = True
        current = asyncio.current_task()
        for task in tasks:
            if task is not current and not task.done():
                task.cancel()

    async def _one(session: aiohttp.ClientSession, item: dict, url: str) -> None:
        nonlocal hashed
        if stopped["now"] or archive_health.is_open():
            return
        _attempt_start = time.monotonic()

        async def _refused(resp) -> None:
            # A 403 used to change nothing here: sixteen icons were asked for
            # and sixteen refused. Icons are a courtesy, one refusal is enough.
            from services.cdx import _asked_pause
            await refusals.met(
                url, endpoint="favicon", status=resp.status, headers=resp.headers,
                asked=_asked_pause(resp.headers),
                elapsed_ms=int((time.monotonic() - _attempt_start) * 1000))
            _stop()

        try:
            async with _get_global_sem():
                try:
                    await archive_rate.acquire(_LONGEST_PAUSE)
                except archive_rate.PausedTooLong:
                    _stop()
                    return
                # The breaker may have opened while this one waited its turn.
                if stopped["now"] or archive_health.is_open():
                    return
                # Counted with the scan's requests (meta.archive), as every
                # other request to archive.org is.
                archive_events.note_request("favicon")
                # The icon is asked for at the date of the page that linked
                # it, so archive.org nearly always answers with a redirect to
                # the capture it has: PacedRedirects gives that second request
                # its own rate token.
                paced = PacedRedirects(session, lambda: archive_events.note_request("favicon"))
                async with guarded_wayback_get(paced, url) as resp:
                    if resp.status != 200:
                        incident = archive_events.classify_status(resp.status)
                        if incident is not None:
                            await archive_events.record(
                                incident, endpoint="favicon", http_status=resp.status,
                                retry_after_raw=resp.headers.get("Retry-After"),
                                elapsed_ms=int((time.monotonic() - _attempt_start) * 1000),
                                rate_at_event=archive_rate.current_rate_per_minute())
                        if resp.status in (429, 503):
                            archive_health.record_failure()
                            from services.cdx import _asked_pause
                            asked = _asked_pause(resp.headers)
                            if resp.status == 429 or asked is not None:
                                # As for a page or the index: the rate comes
                                # down and every request waits, the icons
                                # left stop here.
                                archive_rate.report_refusal()
                                archive_rate.hold(max(30.0, asked or 0.0) if resp.status == 429 else asked, "asked")
                                _stop()
                        elif 400 <= resp.status < 500 and resp.status not in (404, 410):
                            verdict = refusals.read_error(
                                resp.status, resp.headers, await error_body(resp.content))
                            if verdict == refusals.REFUSED:
                                await _refused(resp)
                        return
                    # To the end of the body: one read returned the first
                    # network segment, and an icon that came in several gave
                    # an MD5, a SHA-256 and a Shodan hash of its beginning,
                    # with nothing to tell them from the right ones.
                    data, too_big, cut = await read_body(resp.content, _MAX_FAVICON_BYTES)
                    if cut is not None:
                        # Part of an icon hashes to nothing useful.
                        raise cut
                    if image_type(data) is None and refusals.is_wall(url, resp.headers, data):
                        await _refused(resp)
                        return
            if not data or too_big or len(data) < 16:
                # too big (not a real favicon) or a sub-16-byte sentinel: skip.
                archive_health.record_success()
                return
            _hashed(item, data)
            archive_health.record_success()
            hashed += 1
        except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
            kind = archive_events.classify_exception(exc)
            await archive_events.record(
                kind, endpoint="favicon",
                elapsed_ms=int((time.monotonic() - _attempt_start) * 1000),
                rate_at_event=archive_rate.current_rate_per_minute())
            if kind == "conn_refused":
                # A block, as for a page: not a soft failure.
                archive_rate.report_refusal()
                archive_health.record_hard_block()
                _stop()
            else:
                archive_health.record_failure()
        except Exception as exc:  # never let favicon hashing break a scan
            logger.debug("favicon hash error for {}: {}", url, exc)

    connector = aiohttp.TCPConnector(resolver=GuardedResolver(), limit=settings.archive_global_concurrency)
    async with aiohttp.ClientSession(timeout=timeout, connector=connector, headers=headers,
                                     max_line_size=HEADER_LINE_MAX,
                                     max_field_size=HEADER_LINE_MAX) as session:
        no_silent_retry(session)
        tasks.extend(asyncio.ensure_future(_one(session, it, u)) for it, u in targets)
        try:
            await asyncio.gather(*tasks, return_exceptions=True)
        except BaseException:
            for task in tasks:
                task.cancel()
            raise

    if hashed:
        logger.info("Hashed {}/{} favicons for {}", hashed, len(targets), domain)
    return hashed + written
