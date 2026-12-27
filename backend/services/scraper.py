from __future__ import annotations

import asyncio
import codecs
import errno
import random
import re
import time
from collections import Counter, deque
from contextlib import asynccontextmanager
from urllib.parse import unquote

import aiohttp
from loguru import logger

from config import settings
from services import archive_events, archive_health, archive_rate, page_cache, refusals
from services.net_guard import BlockedAddressError, GuardedResolver, guarded_wayback_get, no_silent_retry
from store import job_ref, store

WAYBACK_URL = "https://web.archive.org/web/{timestamp}id_/{url}"

# Single-source User-Agent reused by the CDX collector and this scraper.
from services import identity

# Upper bound on a honored Retry-After: an hour. It was ten minutes, and a
# server asking for an hour was asked again every ten minutes of it. Nobody
# sits through the wait: a scan that cannot send another request before its
# deadline ends with what it has (_give_up_on_a_long_pause), the queue waits
# (services/background_tasks.py) and the scope page answers at once
# (archive_rate.PausedTooLong).
_RETRY_AFTER_CAP_SECONDS = 3600
# A pause longer than this that ends after the scan ends it. A shorter one at
# the very end is an ordinary scan meeting its deadline.
_LONG_PAUSE_SECONDS = 120.0
# Floor for any back-off wait. keeps us from retrying immediately on a
# Retry-After: 0 or on a delayed clock skew.
_BACKOFF_MIN_SECONDS = 2.0
# Cap on the HTML bytes we will materialise for a single snapshot. Archive.org
# does occasionally hold multi-megabyte pages, and selectolax on 50+ MB of HTML
# burns RAM quickly. 10 MB covers 99.9% of real pages we care about.
_MAX_HTML_BYTES = 10 * 1024 * 1024
# How much of a body one read asks for. aiohttp returns what it has buffered,
# at most this, so the size only bounds a single copy.
_READ_CHUNK_BYTES = 64 * 1024
# A body this small is read and dropped on a 404, so the connection goes back
# to the pool instead of being closed with the answer half sent.
_DRAIN_MAX_BYTES = 64 * 1024
# The text of an error is waited for this long at most: it only helps to tell
# a refusal from an exclusion, and the refusal must be acted on at once.
_ERROR_BODY_SECONDS = 5.0

# archive.org throttles aggressive clients by dropping the TCP connection or
# stalling, NOT only via HTTP 429. These connection-level failures are the real
# rate-limit signal for the Wayback replay endpoints and must feed the same
# back-off + circuit breaker as a 429, otherwise the scraper keeps hammering a
# server that is already refusing it (the cause of the "hundreds of errors, 0
# 429s" scans and of the IP getting connection-blocked).
_THROTTLE_ERRORS = (
    aiohttp.ClientConnectorError,
    aiohttp.ClientOSError,
    # How aiohttp raises a reset since 3.10: a ConnectionResetError that is
    # not a ClientOSError. Missing here, a scan archive.org kept resetting
    # never backed off and never stopped asking.
    aiohttp.ClientConnectionResetError,
    aiohttp.ServerDisconnectedError,
    aiohttp.ServerConnectionError,
    aiohttp.ServerTimeoutError,
    aiohttp.ClientPayloadError,
    asyncio.TimeoutError,
)


# The longest header line and header field read from an answer. aiohttp's
# 8190 bytes are less than what a memento can carry: the Content-Security-Policy
# of the archived site, a Link header that repeats a long address. Past them,
# the answer was lost.
HEADER_LINE_MAX = 65536


def _unreadable(exc: BaseException) -> bool:
    """An answer this client could not parse: too many or malformed headers,
    or a body whose Content-Encoding is not what it says. Not a cut."""
    if isinstance(exc, aiohttp.ClientResponseError):
        return True
    return isinstance(exc, aiohttp.ClientPayloadError) and "content-encoding" in str(exc).lower()


# A scan stops asking for pages once archive.org has cut the connection on at
# least _CUTS_TO_GIVE_UP of its requests, and on at least _CUTS_PER_PAGE_TO_GIVE_UP
# requests for every page it downloaded. archive.org once reset 312 requests
# over 19 minutes for the 85 pages of one domain, for 7 pages in the end. A failed page goes back to the end of the queue, so every page makes its
# first try before any makes its second, and a rule on a page's own retries
# would only fire at the very end. The ratio keeps a healthy scan going: its
# cuts come at the end, on the retries of a few failing pages, or mid-scan
# against hundreds of pages already downloaded.
# The same rule ends a scan whose pages archive.org says it does not serve
# (services/refusals.py): nothing is wrong with this server, but the pages left
# would get the same answer. And one whose requests do not leave this machine
# (not_reached): its DNS or its network is down.
_CUTS_TO_GIVE_UP = 10
_CUTS_PER_PAGE_TO_GIVE_UP = 10


async def read_body(content, cap: int) -> tuple[bytearray, bool, BaseException | None]:
    """Read a response body to its end, or until it passes `cap` bytes.

    Returns (body, capped, error). `content.read(n)` returns what is already
    buffered, at most n bytes, not n bytes: called once, as this module did,
    it kept the first network segment of each page (1 to 7 % of a 1.7 MB page
    on a local server) and left the rest unread, which also made aiohttp close
    the connection instead of reusing it, one TCP and TLS handshake per page.
    Read to the end, the connection goes back to the pool.

    `capped` is true when the body is longer than `cap`: it is cut there and
    the rest is not downloaded. `error` is what broke the transfer off, if
    anything did; the bytes received until then are returned with it, and the
    caller decides whether they are worth keeping.
    """
    body = bytearray()
    try:
        while True:
            chunk = await content.read(_READ_CHUNK_BYTES)
            if not chunk:
                return body, False, None
            body += chunk
            if len(body) > cap:
                del body[cap:]
                return body, True, None
    except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
        return body, False, exc


async def error_body(content) -> bytes:
    """The text of an error answer, as much of it as came in a few seconds."""
    try:
        body, _, _ = await asyncio.wait_for(
            read_body(content, _DRAIN_MAX_BYTES), _ERROR_BODY_SECONDS)
    except asyncio.TimeoutError:
        return b""
    return bytes(body)


async def drain_body(content, cap: int = _DRAIN_MAX_BYTES) -> None:
    """Read and drop a short body so its connection can be reused. Best
    effort: a longer body, or one that fails, just closes the connection as
    not reading it did."""
    await read_body(content, cap)


# The encodings a page may declare and be decoded with. Python knows many more
# codecs, and the label comes from the archived page: "idna" or
# "unicode_escape" on ten megabytes is not something to run on request.
_PAGE_ENCODINGS = frozenset({
    "utf-8", "ascii", "cp1252", "mac-roman", "mac-cyrillic",
    "iso8859-1", "iso8859-2", "iso8859-3", "iso8859-4", "iso8859-5",
    "iso8859-6", "iso8859-7", "iso8859-8", "iso8859-9", "iso8859-10",
    "iso8859-13", "iso8859-14", "iso8859-15", "iso8859-16",
    "cp1250", "cp1251", "cp1253", "cp1254", "cp1255", "cp1256", "cp1257",
    "cp1258", "cp874", "cp866", "koi8-r", "koi8-u", "tis-620",
    "shift_jis", "cp932", "euc_jp", "iso2022_jp", "gbk", "gb2312", "gb18030",
    "big5", "big5hkscs", "euc_kr", "cp949",
})
# What browsers decode as windows-1252 whatever the label says: pages declared
# ISO-8859-1 are full of the curly quotes and euro signs only 1252 has.
_LATIN1_FAMILY = frozenset({"iso8859-1", "ascii", "cp1252"})
_CHARSET_PARAM_RE = re.compile(r"charset\s*=\s*[\"']?\s*([A-Za-z0-9._:-]{1,40})", re.I)
# <meta charset="x">, <meta http-equiv="Content-Type" content="...; charset=x">
# and the XML declaration of an XHTML page.
_META_CHARSET_RE = re.compile(
    rb"<meta\b[^>]{0,400}?charset\s*=\s*[\"']?\s*([A-Za-z0-9._:-]{1,40})"
    rb"|<\?xml\b[^>]{0,100}?encoding\s*=\s*[\"']([A-Za-z0-9._:-]{1,40})",
    re.I,
)
_META_SCAN_BYTES = 4096
_HIGH_BYTES = bytes(range(0x80, 0x100))
_HIGH_RUN_RE = re.compile(rb"[\x80-\xff]{3,}")
# Labels browsers accept and Python does not.
_OLD_LABELS = {
    "windows-31j": "cp932", "windows-874": "cp874", "dos-874": "cp874", "windows-949": "cp949", "ksc_5601": "cp949",
    "ks_c_5601-1989": "cp949", "x-mac-cyrillic": "mac-cyrillic", "x-mac-ukrainian": "mac-cyrillic",
    "mac": "mac-roman", "csmacintosh": "mac-roman", "koi": "koi8-r", "koi8": "koi8-r", "koi8-ru": "koi8-u",
    "iso-8859-8-i": "iso8859-8", "gb_2312-80": "gb18030", "x-x-big5": "big5", "cn-big5": "big5",
}
# The encoding browsers use for a label narrower than what the pages hold: ㈱
# and ① are in Windows' Shift_JIS and not in the standard one.
_WIDER = {"shift_jis": "cp932", "gb2312": "gb18030", "gbk": "gb18030", "euc_kr": "cp949", "iso8859-9": "cp1254",
          "tis-620": "cp874", "iso8859-11": "cp874"}
_UNDECLARED_BYTES = 200_000


def _page_encoding(label: str | None) -> str | None:
    """The codec for a declared charset label, or None when the label is
    missing, unknown, or not one a page is decoded with."""
    if not label:
        return None
    label = label.strip().lower()
    # "x-sjis", "x-euc-jp", "x-mac-roman": the names of the years before the
    # registered ones, that browsers still know.
    for known in (_OLD_LABELS.get(label, label), label.removeprefix("x-")):
        try:
            name = codecs.lookup(known).name
        except (LookupError, ValueError):
            continue
        name = _WIDER.get(name, name)
        if name in _PAGE_ENCODINGS:
            return name
    return None


def _undeclared(raw) -> str | None:
    """The encoding of a page that declares none (or UTF-8, which its bytes
    belie) and is not UTF-8, when its bytes say it is not a Western one:
    there, an accent stands alone between two unaccented letters; elsewhere
    whole words are made of high bytes. Japanese is told by five different
    hiragana, Russian by eight different Cyrillic letters, one of them a
    capital (Hebrew's letters fall where Russian has its small ones), and
    the vowels and common consonants a Russian text is made of."""
    raw = bytes(raw[:_UNDECLARED_BYTES])
    high = len(raw) - len(raw.translate(None, _HIGH_BYTES))
    if high < 20 or sum(map(len, _HIGH_RUN_RE.findall(raw))) * 2 < high:
        return None
    for name in ("euc_jp", "cp932"):
        text = raw.decode(name, "replace")
        found = [c for c in text if "\u3041" <= c <= "\u3096"]
        if (len(set(found)) >= 5 and len(found) * 10 >= sum(1 for c in text if c > "\x7f")
                and text.count("\ufffd") * 50 <= len(text)):
            return name
    share = {}
    for name in ("cp1251", "koi8-r"):
        letters = [c for c in raw.decode(name, "replace") if "\u0410" <= c <= "\u044f"]
        russian = len(set(letters)) >= 8 and any(c <= "\u042f" for c in letters)
        share[name] = sum(1 for c in letters if c in "оеаинтсрвл") / high if russian else 0
    best = max(share, key=share.get)
    return best if share[best] >= 0.4 else None


def _mostly_utf8(raw) -> str | None:
    """`raw` as UTF-8 when it is UTF-8 with a few broken sequences, else None.

    A UTF-8 page with one stray byte, or cut in the middle of a character by
    the size cap, is still a UTF-8 page: read as windows-1252 every accent in
    it would come out as two wrong characters. In a windows-1252 page nearly
    every accented letter is a broken UTF-8 sequence on its own."""
    text = raw.decode("utf-8", "replace")
    high = len(raw) - len(raw.translate(None, _HIGH_BYTES))
    return text if text.count("\ufffd") * 4 <= high else None


def decode_html(raw, content_type: str | None = None) -> tuple[str, str]:
    """Decode a page body. Returns (text, encoding used).

    Wayback's `id_` replay returns the bytes as the site sent them, in the
    site's encoding. Everything used to be decoded as UTF-8 with replacement,
    which turned every accent of an ISO-8859-1 or Windows-1252 page (most
    French sites of the 2000s) into U+FFFD: names, cities and e-mail
    addresses came out damaged or lost.

    In order: a byte-order mark; the charset of the original Content-Type
    header; the charset the document declares in its first bytes; then UTF-8
    if the bytes are UTF-8, Japanese or Russian when the bytes leave no doubt
    (_undeclared), and Windows-1252 otherwise. A declaration is not
    believed against the bytes: a body that is well-formed UTF-8 with
    multi-byte characters is UTF-8 whatever was declared (a server-wide
    "charset=ISO-8859-1" on UTF-8 pages is a classic), and a page declared
    UTF-8 that is not falls through to the next candidate.
    """
    for bom, name in ((codecs.BOM_UTF8, "utf-8"), (codecs.BOM_UTF16_LE, "utf-16-le"),
                      (codecs.BOM_UTF16_BE, "utf-16-be")):
        if raw.startswith(bom):
            return raw[len(bom):].decode(name, "replace"), name
    m = _CHARSET_PARAM_RE.search(content_type or "")
    declared = [_page_encoding(m.group(1)) if m else None]
    m = _META_CHARSET_RE.search(bytes(raw[:_META_SCAN_BYTES]))
    declared.append(_page_encoding((m.group(1) or m.group(2)).decode("ascii")) if m else None)
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        text = None
    if text is not None:
        if text.isascii():
            # Seven-bit bytes only: UTF-8 reads them right, unless they are an
            # escape-based encoding such as ISO-2022-JP.
            if "iso2022_jp" in declared or b"\x1b$B" in raw or b"\x1b$@" in raw:
                return raw.decode("iso2022_jp", "replace"), "iso2022_jp"
        return text, "utf-8"
    for name in declared:
        if name is None:
            continue
        if name == "utf-8":
            text = _mostly_utf8(raw)
            if text is not None:
                return text, name
            continue
        if name in _LATIN1_FAMILY:
            return raw.decode("cp1252", "replace"), "windows-1252"
        text = raw.decode(name, "replace")
        # A wrong label decodes to mostly replacement characters.
        if text.count("\ufffd") * 50 <= len(text):
            return text, name
    text = _mostly_utf8(raw)
    if text is not None:
        return text, "utf-8"
    name = _undeclared(raw) if all(d in (None, "utf-8") for d in declared) else None
    if name is not None:
        return raw.decode(name, "replace"), name
    return raw.decode("cp1252", "replace"), "windows-1252"


def escapes_archived_site(url: str) -> bool:
    """True when the `..` segments of an archived URL climb above its own site.

    The URL is appended to https://web.archive.org/web/<timestamp>/ and the
    HTTP client resolves dot segments over the whole path before sending, so
    "http://example.com/../../../save/x" was requested as
    https://web.archive.org/save/x: a link in an archived page, or a snapshot
    URL sent to the API, chose which archive.org endpoint this server called,
    under its IP and its User-Agent. Percent-encoded segments count, at any
    depth of encoding, since the client or archive.org decodes them. A `..`
    that stays inside the site ("/css/../favicon.ico") is harmless and
    accepted.
    """
    head = re.split(r"[?#]", url or "", maxsplit=1)[0]
    for _ in range(4):
        decoded = unquote(head)
        if decoded == head:
            break
        head = decoded
    else:
        return True   # still encoded after four rounds: nobody writes that by accident
    m = re.match(r"(?i)https?://([^/\\]*)(.*)$", head, re.S)
    if not m:
        return True
    host, path = m.groups()
    if not host.strip(".") or ".." in host:
        return True
    depth = 0
    for segment in re.split(r"[/\\]", path):
        if segment == "..":
            depth -= 1
            if depth < 0:
                return True
        elif segment not in ("", "."):
            depth += 1
    return False


class RequestHeld(Exception):
    """A redirect hop was not sent because archive.org started refusing this
    server while its chain was being followed. Not a network failure: the
    caller reports the page as blocked, or lets it go."""


class _PacedHop:
    def __init__(self, session, url: str, kwargs: dict, on_send=None, time_left=None):
        self._session, self._url, self._kwargs = session, url, kwargs
        self._on_send, self._time_left = on_send, time_left
        self._request = None

    async def __aenter__(self):
        while True:
            try:
                await archive_rate.acquire(self._time_left() if self._time_left else None)
            except archive_rate.PausedTooLong:
                raise RequestHeld(self._url) from None
            if archive_health.is_hard_block():
                raise RequestHeld(self._url)
            if not archive_health.is_open():
                break
            # The breaker opened between two hops. Waited out here: giving
            # the chain up would mean asking for its first hop again later.
            await asyncio.sleep(max(1.0, min(archive_health.seconds_remaining(), 20)))
        if self._on_send is not None:
            self._on_send()
        self._request = self._session.get(self._url, **self._kwargs)
        return await self._request.__aenter__()

    async def __aexit__(self, *exc):
        if self._request is None:
            return False
        return await self._request.__aexit__(*exc)


class PacedRedirects:
    """What guarded_wayback_get is given as the session.

    A capture that redirects costs one request per hop, and only the first one
    took a rate token: the others, up to five, left unpaced and went out
    during a pause. Each hop after the first now waits for its own token,
    which also waits out a pause, and for the breaker to close if it opened
    meanwhile. The first request is paced by the caller, as before, and
    counted by it; `on_hop` is called as each of the others is sent.
    `time_left()`, when given, is how long a hop may wait for a pause to end:
    past it, RequestHeld."""

    def __init__(self, session, on_hop=None, time_left=None):
        self._session = session
        self._on_hop = on_hop
        self._time_left = time_left
        self._hops = 0
        self.url = ""       # the last address asked for: the one that answered

    def get(self, url, **kwargs):
        self._hops += 1
        self.url = url
        if self._hops == 1:
            return self._session.get(url, **kwargs)
        return _PacedHop(self._session, url, kwargs, self._on_hop, self._time_left)


_REPLAY_RE = re.compile(r"/web/([0-9]{14})[a-z_]*/(https?://.+)\Z", re.I | re.S)


def _capture_served(snap: dict, address: str) -> tuple[str, str]:
    """(timestamp, url) of the capture behind the address that answered.

    Asked for a capture it cannot give, archive.org redirects to the nearest
    one it can, which may be ten years away. The page then kept the date it
    was asked at, and a value that only exists in 2022 was first seen in 2012.
    Unchanged when nothing redirected, or when the address cannot be read."""
    served = _REPLAY_RE.search(address or "")
    if served is None or served.group(1).startswith(snap["timestamp"]):
        return snap["timestamp"], snap["url"]
    return served.group(1), served.group(2)


def _is_connection_refused(exc: BaseException) -> bool:
    """True when the OS actively rejected the TCP connect (errno 111) - the
    signature of archive.org firewalling our IP, versus a timeout or a mid-stream
    drop. aiohttp wraps the OS error on ClientConnectorError.os_error."""
    err = getattr(exc, "os_error", None) or exc
    return isinstance(err, ConnectionRefusedError) or getattr(err, "errno", None) == 111

def not_reached(exc: BaseException) -> bool:
    """True when the request never reached archive.org from this machine: the
    name did not resolve, or there is no network here (errno 101). Neither is
    an answer of archive.org, nor a sign of a block. "No route to host" (113)
    is left out: a firewall on the way can answer it too."""
    if isinstance(exc, aiohttp.ClientConnectorDNSError):
        return True
    err = getattr(exc, "os_error", None) or exc
    return getattr(err, "errno", None) == errno.ENETUNREACH


class _Limiter:
    """A semaphore whose size can change while it is held.

    ARCHIVE_GLOBAL_CONCURRENCY saved on the Settings page used to replace the
    semaphore: the requests holding the old one went on while the new one
    handed out its whole count, so saving the same value of 3 during a scan
    put 4 to 6 requests in flight, and lowering it during an incident only
    took effect once the scan was over. Resized instead, the requests in
    flight count against the new size, and none starts until there is room
    under it."""

    def __init__(self, size: int):
        self._size = max(1, int(size))
        self._used = 0
        self._waiters: deque[asyncio.Future] = deque()

    async def __aenter__(self):
        while self._used >= self._size:
            waiter = asyncio.get_running_loop().create_future()
            self._waiters.append(waiter)
            await waiter
        self._used += 1
        return self

    async def __aexit__(self, *exc):
        self._used -= 1
        self._wake()
        return False

    def resize(self, size: int) -> None:
        self._size = max(1, int(size))
        self._wake()

    def _wake(self) -> None:
        # Every waiter looks again, in the order they came: a release, or a
        # larger size, lets in as many as there is room for.
        while self._waiters:
            waiter = self._waiters.popleft()
            if not waiter.done():
                waiter.set_result(None)


# Process-wide budget of simultaneous archive.org requests, shared by every
# running scan. Each scan still holds its own per-scan semaphore
# (max_concurrent_scrapes); this one caps the aggregate so N parallel scans
# never exceed archive_global_concurrency in flight. Lazily created so it binds
# to the running event loop.
_global_sem: _Limiter | None = None


def _get_global_sem() -> _Limiter:
    # Bind lazily to the running loop and rebuild if the loop changed. An
    # asyncio.Semaphore is pinned to the loop that first awaited it, and tests
    # (and any future multi-loop use) run on a fresh loop per case, so a cached
    # semaphore from a dead loop would raise "bound to a different event loop".
    global _global_sem
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = None
    if _global_sem is None or getattr(_global_sem, "_wt_loop", None) is not loop:
        _global_sem = _Limiter(settings.archive_global_concurrency)
        try:
            _global_sem._wt_loop = loop
        except Exception:
            pass
    return _global_sem


def reset_global_semaphore() -> None:
    """Apply the current archive_global_concurrency (self-host config panel
    hot apply) to the limiter in use, the requests in flight included (see
    _Limiter). One bound to another event loop is dropped, as before."""
    global _global_sem
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = None
    if _global_sem is not None and loop is not None and getattr(_global_sem, "_wt_loop", None) is loop:
        _global_sem.resize(settings.archive_global_concurrency)
        return
    _global_sem = None


def _spread_order(n: int) -> list[int]:
    """Indexes 0..n-1 in the order their downloads start.

    The selection is sorted by date and the downloads used to start in that
    order, so a scrape cut short by its budget always lost the most recent
    pages: reports that stopped in 2008 for an archive that runs to 2026. In bit-reversed order every prefix is spread over the whole
    selection, so a cut thins every period a little instead.
    """
    bits = max(1, (n - 1).bit_length())
    return sorted(range(n), key=lambda i: int(format(i, f"0{bits}b")[::-1], 2))


# Seconds from a Retry-After header value, a number of seconds or a date.
_parse_retry_after = archive_events.retry_after_seconds


# Wayback preserves the original upstream response headers, prefixed with
# ``x-archive-orig-``. The http_headers extractor wants them prefix-stripped
# and lower-cased (e.g. "server", "x-powered-by", "set-cookie").
_ARCHIVE_ORIG_PREFIX = "x-archive-orig-"


def _orig_response_headers(headers) -> dict:
    out: dict[str, str] = {}
    for k, v in headers.items():
        kl = k.lower()
        if kl.startswith(_ARCHIVE_ORIG_PREFIX):
            name = kl[len(_ARCHIVE_ORIG_PREFIX):]
            out[name] = (out[name] + ", " + v) if name in out else v
    return out


async def _collect(tasks: list, deadline: float | None, stats: dict | None,
                   budget: int, job_id: str) -> list[dict]:
    """Wait for the page tasks, up to `deadline` if one is set, and return the
    finished pages in snapshot order. Past the deadline the unfinished tasks
    are cancelled and counted in `stats` as dropped."""
    results: list[dict] = []
    if deadline is None:
        results = list(await asyncio.gather(*tasks))
    else:
        pending = set(tasks)
        while pending:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            done, pending = await asyncio.wait(
                pending, timeout=remaining, return_when=asyncio.FIRST_COMPLETED
            )
            if not done:
                break  # budget exhausted with nothing newly completed
        # Back in snapshot order, as gather() returns them: the page index
        # keeps the first pages of this list, so completion order would
        # make it depend on which downloads happened to be fast.
        for t in tasks:
            if t.done() and not t.cancelled() and t.exception() is None:
                results.append(t.result())
        if pending:
            dropped = len(pending)
            for t in pending:
                t.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
            if stats is not None:
                stats["budget_exhausted"] = True
                stats["dropped"] = dropped
            logger.warning(
                "Scrape deadline reached for job {} (budget {}s or scan timeout): "
                "kept {} pages, dropped {} slow/pending", job_ref(job_id), budget, len(results), dropped,
            )
    return results


async def scrape_snapshots(
    snapshots: list[dict], job_id: str, on_page=None, stats: dict | None = None,
    deadline: float | None = None, already: int = 0,
) -> list[dict]:
    """Scrape the selected archived pages.

    `on_page`, if given, is an async callback invoked with each page result as it
    completes (best-effort, wrapped so it can never affect scraping). It lets the
    caller start extraction WHILE pages are still downloading (overlap), for a
    live-findings scan. It touches none of the anti-block logic below, with one
    exception that only ever slows the scan down: while a call to it has not
    returned, no new request is sent. A caller that falls behind holds the
    download back that way instead of letting pages pile up in memory.

    `stats`, if given, is filled in with how the scrape ENDED: whether the
    wall-clock budget cut it short and how many pages were dropped, and with
    what it sent: requests (redirect hops included) and connections opened, and
    how many pages archive.org answered with another capture than the one asked
    for (redated: each is dated by the capture received). The caller
    needs this to tell the user that a report covers part of the selection,
    which it cannot infer reliably from the counts alone. With the page cache
    on (services/page_cache.py), from_cache is how many pages came from this
    server's disk, for which nothing was sent.

    A snapshot marked `once` is worth one request and no more: no retry, and
    no redirect followed. The scripts and other files read in place of pages
    are (services/site_files.py).

    `deadline`, if given, is a time.monotonic() instant past which the scrape
    stops the same way the budget does. The pipeline derives it from the scan
    timeout, so a long scan keeps what it fetched instead of being killed by
    that timeout with nothing saved. The earlier of the two wins.

    `already`: pages the scan asked for in an earlier round of the same
    download (services/same_content.py), counted in the step it publishes,
    which went back from "9/9" to "1/1" otherwise."""
    if stats is not None:
        stats.update({"budget_exhausted": False, "dropped": 0, "requested": len(snapshots),
                      "requests": 0, "connections": 0, "redated": 0})
    semaphore = asyncio.Semaphore(settings.max_concurrent_scrapes)
    timeout = aiohttp.ClientTimeout(total=settings.archive_request_timeout)
    connector = aiohttp.TCPConnector(
        resolver=GuardedResolver(),
        limit=settings.max_concurrent_scrapes + 10,
        limit_per_host=settings.max_concurrent_scrapes,
        keepalive_timeout=60,
    )
    total = len(snapshots)
    completed = 0
    update_every = max(1, total // 200)  # ~200 progress updates so the bar moves smoothly

    # Adaptive delay: starts low, increases on 429s, decreases on success streaks.
    # Global pause lets one task signal every other that the server is upset,
    # so we don't keep hammering while one worker already backed off.
    _delay_state = {"min": settings.scrape_delay_min, "max": settings.scrape_delay_max}
    _rate_limit_hits = {"count": 0}
    # Set while no page is being handed to the caller. A caller that is not
    # keeping up does not return from on_page, and no request is sent
    # meanwhile: the download waits for the extraction instead of piling up
    # pages in memory.
    _handoff_idle = asyncio.Event()
    _handoff_idle.set()
    _handoffs = {"n": 0}
    # Per-outcome tally so the final log explains exactly why pages failed
    # (connection-throttled vs 404 vs 5xx vs timeout), instead of a bare count.
    outcomes: Counter = Counter()
    # Requests whose connection archive.org cut, pages downloaded, and whether
    # the scan stopped asking (see _CUTS_TO_GIVE_UP). Per scan: another scan
    # running at the same time keeps its own count.
    # "why" is the error of the pages it did not ask for.
    _cuts = {"cut": 0, "excluded": 0, "unreachable": 0, "ok": 0, "given_up": False, "why": "abandoned"}

    def _abandoned(snap: dict) -> dict:
        return {"timestamp": snap["timestamp"], "url": snap["url"],
                "html": None, "error": _cuts["why"]}

    def _count_cut(kind: str = "cut") -> None:
        _cuts[kind] += 1
        if (not _cuts["given_up"] and _cuts[kind] >= _CUTS_TO_GIVE_UP
                and _cuts[kind] >= _CUTS_PER_PAGE_TO_GIVE_UP * _cuts["ok"]):
            _cuts["given_up"] = True
            _cuts["why"] = kind if kind in ("excluded", "unreachable") else "abandoned"
            logger.warning(
                "archive.org {} {} requests of job {} for {} pages "
                "downloaded: not asking for the pages left",
                {"excluded": "answered 'excluded' to",
                 "unreachable": "could not be reached for"}.get(kind, "cut or refused"),
                _cuts[kind], job_ref(job_id), _cuts["ok"],
            )

    # The pages an earlier scan left on disk, None unless the setting is on.
    # Read one at a time, and only while the caller keeps up: they come faster
    # than it can extract them. Nothing here is archive.org's: no slot, no
    # token, no pause, and no say in _cuts or in the breaker.
    kept = None
    if page_cache.enabled():
        kept = await page_cache.open_scan(await store.get_job(job_id), snapshots, decode_html)
    _from_cache = {"n": 0}
    _cache_turn = asyncio.Lock()
    if kept is not None and stats is not None:
        stats["from_cache"] = 0

    async def _kept_page(snap: dict) -> dict | None:
        async with _cache_turn:
            await _handoff_idle.wait()
            return await kept.page(snap)

    async def _refused(snap: dict, resp, started: float) -> dict:
        """An answer that refuses this server, whatever its status."""
        asked = _parse_retry_after(resp.headers.get("Retry-After"))
        await refusals.met(
            snap["url"], endpoint="replay", status=resp.status, headers=resp.headers,
            asked=None if asked is None else min(asked, _RETRY_AFTER_CAP_SECONDS),
            elapsed_ms=int((time.monotonic() - started) * 1000))
        _rate_limit_hits["count"] += 1
        return {"timestamp": snap["timestamp"], "url": snap["url"],
                "html": None, "error": "blocked"}

    def _time_left() -> float | None:
        return None if deadline is None else deadline - time.monotonic()

    def _give_up_on_a_long_pause() -> bool:
        """archive.org asked for a pause that ends after this scan does: no
        page will be asked for any more, and waiting for it, up to an hour
        with nothing to do, would only hold the queue up. The pages left are
        reported blocked."""
        left, held = _time_left(), archive_rate.hold_remaining()
        if (left is not None and not _cuts["given_up"]
                and held > _LONG_PAUSE_SECONDS and held >= left):
            _cuts.update(given_up=True, why="blocked")
            logger.warning(
                "archive.org asked for {:.0f}s without a request, more than job {} has left: "
                "it ends with the {} pages downloaded", held, job_ref(job_id), _cuts["ok"])
        return _cuts["given_up"]

    async def _respect_global_pause() -> None:
        remaining = archive_rate.hold_remaining()
        if remaining > 0:
            await asyncio.sleep(remaining)

    def _set_global_pause(seconds: float, reason: str = "own") -> None:
        # Kept by the rate governor, where every request takes its token: a
        # pause kept here was seen once by each page, before it queued for a
        # slot, and the pages already queued left during it. `reason`: see
        # archive_rate.hold.
        archive_rate.hold(seconds, reason)

    async def _wait_for_go() -> None:
        """Hold a page back, its scan slot taken, until a request may be sent:
        no pause running, the breaker closed, the caller ready for a page.
        Looked at again after every wait, since one may start during another.
        Not when the scan is over for this page anyway: the caller's own
        checks answer that at once."""
        while not (_cuts["given_up"] or archive_health.is_hard_block()):
            if archive_rate.hold_remaining() > 0:
                if not _give_up_on_a_long_pause():
                    await _respect_global_pause()
            elif archive_health.is_open():
                # Soft throttle (429/timeout): archive.org should recover
                # soon. Wait the breaker out in short pauses, which also
                # empties the token bucket so the scan does not come back in
                # a burst.
                _set_global_pause(max(1.0, min(archive_health.seconds_remaining(), 20)))
            elif not _handoff_idle.is_set():
                await _handoff_idle.wait()
            else:
                return

    @asynccontextmanager
    async def _page_slot():
        """Per-scan slot first, then the process-wide budget: a single scan
        is bounded to max_concurrent_scrapes while the aggregate across all
        scans never exceeds archive_global_concurrency.

        All page tasks are created up front and queue here. Between the two
        slots each one waits for the go-ahead, so a pause or an open breaker
        stops the pages that were already queued when it was decided, in
        order and without taking one of the few process-wide slots."""
        async with semaphore:
            await _wait_for_go()
            async with _get_global_sem():
                yield

    async def _wait_outside_semaphore(wait: float) -> None:
        """Sleep for *wait* seconds with a small random jitter, with the
        semaphore slot released so other tasks can make progress. A jitter of
        up to 20 % prevents all workers from thundering back in lockstep after
        a shared Retry-After wait.
        """
        jittered = wait + random.uniform(0, wait * 0.2)
        # Most often the pause a 429 has just set, a little longer: still
        # the one archive.org asked for.
        _set_global_pause(jittered, archive_rate.hold_reason() or "own")
        await asyncio.sleep(jittered)

    async def fetch_one(
        session: aiohttp.ClientSession, snap: dict
    ) -> dict:
        nonlocal completed
        url = WAYBACK_URL.format(
            timestamp=snap["timestamp"], url=snap["url"]
        )
        result = None
        if escapes_archived_site(snap["url"]):
            # Not a page of the scanned site: see escapes_archived_site.
            result = {"timestamp": snap["timestamp"], "url": snap["url"],
                      "html": None, "error": "bad_url"}
        elif kept is not None:
            result = await _kept_page(snap)
        from_cache = kept is not None and result is not None and result["html"] is not None
        received = None      # what page_cache keeps, of a page received whole

        # A while loop, not a for: a page held back before its request was
        # sent (the breaker opened while it waited for its slot) has not used
        # up a try.
        attempt = 0
        max_retries = 0 if snap.get("once") else settings.scrape_max_retries
        while result is None and attempt <= max_retries:
            if _cuts["given_up"]:
                result = _abandoned(snap)
                break

            # Hard IP block: the server is refused at the TCP level and will not
            # recover within this scan. Don't wait (that would burn 20s per
            # remaining page for nothing) - give up on this page immediately so
            # the scan finishes fast with whatever was already fetched.
            if archive_health.is_hard_block():
                result = {
                    "timestamp": snap["timestamp"], "url": snap["url"],
                    "html": None, "error": "blocked",
                }
                break

            # Pauses and the soft breaker are waited out inside _page_slot,
            # by the pages at the head of the queue. They used to be looked at
            # here, once, before the page queued: fifteen waits at most for
            # the breaker, then the page left with the breaker still open (37
            # requests in 30 s of open breaker in a simulation).
            async with _page_slot():
                # Re-check the hard block AFTER acquiring the slot. All page tasks
                # are created up front; with low concurrency, hundreds of them can
                # be queued here having passed the pre-semaphore check BEFORE the
                # breaker opened. Without this re-check they'd each still fire a
                # doomed request (errno 111) at the rate-limit cadence for minutes,
                # so the scan looked stuck and kept hammering a refusing IP.
                if archive_health.is_hard_block():
                    result = {
                        "timestamp": snap["timestamp"], "url": snap["url"],
                        "html": None, "error": "blocked",
                    }
                    break
                # Same for a scan that stopped asking while this page waited.
                if _cuts["given_up"]:
                    result = _abandoned(snap)
                    break
                # The per-request delay, slot held. It used to be slept after
                # the slot was released, by a task that had nothing left to
                # send: the next page took the slot at once and the setting
                # changed nothing (measured: same request rate at 0 s, 0.85 s
                # and 3 s). Here it is the idle time of a connection between
                # two requests, and its doubling on a 429 or a cut does slow
                # the scan down.
                await asyncio.sleep(
                    random.uniform(_delay_state["min"], _delay_state["max"])
                )
                _attempt_start = time.monotonic()
                try:
                    # Process-wide rate ceiling: spaces requests so a burst
                    # never exceeds archive.org's tolerance (IP-block guard).
                    # Also waits out a pause decided since _wait_for_go,
                    # unless it ends after the scan does.
                    try:
                        await archive_rate.acquire(_time_left())
                    except archive_rate.PausedTooLong:
                        _give_up_on_a_long_pause()
                        continue
                    # The delay and the token took time. Nothing is awaited
                    # between these checks and the request, so once a pause
                    # or a stop is decided no new request leaves.
                    if archive_health.is_hard_block():
                        result = {
                            "timestamp": snap["timestamp"], "url": snap["url"],
                            "html": None, "error": "blocked",
                        }
                        break
                    if _cuts["given_up"]:
                        result = _abandoned(snap)
                        break
                    if archive_health.is_open():
                        continue
                    hops = PacedRedirects(session, time_left=_time_left)
                    async with guarded_wayback_get(hops, url, max_redirects=0 if snap.get("once") else 5) as resp:
                        status = resp.status
                        retry_after = _parse_retry_after(resp.headers.get("Retry-After"))
                        _incident = archive_events.classify_status(status)
                        if _incident is not None:
                            await archive_events.record(
                                _incident, endpoint="replay", http_status=status,
                                retry_after_raw=resp.headers.get("Retry-After"),
                                server_time_ms=archive_events.server_time_ms_from(
                                    resp.headers),
                                elapsed_ms=int((time.monotonic() - _attempt_start) * 1000),
                                rate_at_event=archive_rate.current_rate_per_minute(),
                            )
                        if status == 429:
                            archive_health.record_failure()
                            _rate_limit_hits["count"] += 1
                            if retry_after is not None:
                                # Honour the server's number, but clamp to a
                                # sane range. too small = immediate retry,
                                # too large = denial of service against us.
                                wait = max(retry_after, _BACKOFF_MIN_SECONDS)
                                wait = min(wait, _RETRY_AFTER_CAP_SECONDS)
                            else:
                                base_wait = min(5 * (attempt + 1), 30)
                                extra = min(_rate_limit_hits["count"] * 2, 60)
                                wait = base_wait + extra
                            logger.warning(
                                "Rate-limited (429) on {}, waiting {:.1f}s (attempt {}/{}, total 429s: {}{})",
                                snap["url"], wait, attempt + 1,
                                1 + max_retries,
                                _rate_limit_hits["count"],
                                " [Retry-After honoured]" if retry_after is not None else "",
                            )
                            _delay_state["min"] = min(_delay_state["min"] * 2, 2.0)
                            _delay_state["max"] = min(_delay_state["max"] * 2, 4.0)
                            # The pause starts now, not once this task has
                            # left its slot, and the rate comes down as on a
                            # refusal: a 429 used to leave it climbing.
                            _set_global_pause(wait, "asked")
                            archive_rate.report_refusal()
                        elif status in (404, 410):
                            archive_health.record_response()
                            await drain_body(resp.content)
                            result = {"timestamp": snap["timestamp"], "url": snap["url"], "html": None, "error": "http_404"}
                            break
                        elif status == 503:
                            if retry_after is not None:
                                wait = max(retry_after, _BACKOFF_MIN_SECONDS)
                                wait = min(wait, _RETRY_AFTER_CAP_SECONDS)
                                # Asked to wait: same as a 429, and on the
                                # last try too, which used to pause nothing.
                                _set_global_pause(wait, "asked")
                                archive_rate.report_refusal()
                            else:
                                wait = 3 * (attempt + 1)
                            archive_health.record_failure()
                            if attempt >= max_retries:
                                result = {"timestamp": snap["timestamp"], "url": snap["url"], "html": None, "error": "http_503"}
                                break
                        elif status >= 500:
                            archive_health.record_failure()
                            if attempt >= max_retries:
                                result = {"timestamp": snap["timestamp"], "url": snap["url"], "html": None, "error": "http_5xx"}
                                break
                            wait = 3 * (attempt + 1)
                        elif status >= 400:
                            verdict = refusals.read_error(
                                status, resp.headers, await error_body(resp.content))
                            if verdict == refusals.REFUSED:
                                result = await _refused(snap, resp, _attempt_start)
                                break
                            result = {"timestamp": snap["timestamp"], "url": snap["url"], "html": None, "error": "http_4xx"}
                            if verdict == refusals.OTHER:
                                # Not the answer of a page, and not a known
                                # one: a failure, until pages come through.
                                archive_health.record_failure()
                                _count_cut()
                            else:
                                archive_health.record_response()
                                if verdict == refusals.EXCLUDED:
                                    result["error"] = "excluded"
                                    _count_cut("excluded")
                            break
                        else:
                            # Read with a cap so a pathological multi-MB page
                            # can't OOM the worker. If the response exceeds the
                            # cap we treat it as scraped but truncated.
                            raw, capped, cut = await read_body(resp.content, _MAX_HTML_BYTES)
                            if cut is not None and not raw:
                                # Nothing came: a failed request like another.
                                raise cut
                            if refusals.is_wall(snap["url"], resp.headers, raw):
                                result = await _refused(snap, resp, _attempt_start)
                                break
                            if capped:
                                logger.warning(
                                    "Page {} exceeded {} bytes cap. truncating",
                                    snap["url"], _MAX_HTML_BYTES,
                                )
                            orig_headers = _orig_response_headers(resp.headers)
                            html, encoding = decode_html(
                                raw, orig_headers.get("content-type") or resp.headers.get("Content-Type"))
                            served_at, served_url = _capture_served(snap, hops.url)
                            result = {
                                "timestamp": served_at,
                                "url": served_url,
                                "html": html,
                                "response_headers": orig_headers,
                                "encoding": encoding,
                            }
                            if served_at != snap["timestamp"] and stats is not None:
                                stats["redated"] += 1
                            if capped or cut is not None:
                                # The page is kept, and marked: its end is missing.
                                result["truncated"] = "size" if capped else "transfer"
                            elif kept is not None:
                                received = (hops.url, status, resp.headers, orig_headers, raw)
                            _cuts["ok"] += 1
                            if cut is not None:
                                # The transfer broke off with part of the body
                                # received. What came is kept and the page is
                                # not asked for again: before the body was
                                # read to its end this went unseen, so a retry
                                # here would be requests the scan never sent.
                                kind = archive_events.classify_exception(cut)
                                await archive_events.record(
                                    kind, endpoint="replay",
                                    elapsed_ms=int((time.monotonic() - _attempt_start) * 1000),
                                    rate_at_event=archive_rate.current_rate_per_minute(),
                                )
                                logger.debug("Body of {} cut after {} bytes: {!r}", url, len(raw), cut)
                                if kind != "timeout":
                                    # archive.org dropped the connection: the
                                    # same signal as a cut before the body. A
                                    # body still arriving when our own timeout
                                    # fell is a slow page, not a signal.
                                    archive_health.record_failure()
                                    _rate_limit_hits["count"] += 1
                                    _set_global_pause(8)
                                    _count_cut()
                                break
                            # A clean response clears the failure streak so the
                            # breaker closes once archive.org is healthy again,
                            # and feeds the adaptive rate governor (creep up).
                            archive_health.record_success()
                            archive_rate.report_success()
                            # Gradually recover delays on success
                            if _delay_state["min"] > settings.scrape_delay_min:
                                _delay_state["min"] = max(
                                    settings.scrape_delay_min,
                                    _delay_state["min"] * 0.95,
                                )
                                _delay_state["max"] = max(
                                    settings.scrape_delay_max,
                                    _delay_state["max"] * 0.95,
                                )
                            break
                except RequestHeld:
                    # archive.org started refusing this server while a
                    # redirect was being followed: back to the top of the
                    # loop, which reports the page as blocked.
                    _give_up_on_a_long_pause()
                    continue
                except BlockedAddressError as exc:
                    # A redirect to another host, or too many of them: the
                    # same answer on every try, so there is no other try.
                    logger.debug("Scrape refused for {}: {}", url, exc)
                    result = {
                        "timestamp": snap["timestamp"], "url": snap["url"],
                        "html": None, "error": "client",
                    }
                    break
                except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
                    if _unreadable(exc):
                        # archive.org answered, with what this client cannot
                        # read: the same on every try, and no sign of a
                        # throttle. It was asked four times, fed the breaker
                        # and the pauses, and counted as a cut connection.
                        await archive_events.record(
                            "unreadable", endpoint="replay",
                            elapsed_ms=int((time.monotonic() - _attempt_start) * 1000),
                            rate_at_event=archive_rate.current_rate_per_minute(),
                        )
                        archive_health.record_response()
                        logger.debug("Answer for {} could not be read: {}", url, exc)
                        result = {
                            "timestamp": snap["timestamp"], "url": snap["url"],
                            "html": None, "error": "unreadable",
                        }
                        break
                    if not_reached(exc):
                        # Nothing reached archive.org: no incident and no
                        # breaker. Tried again after the same wait, a pause of
                        # every page like the others, a name that failed to
                        # resolve for a moment comes back. Every try counts,
                        # as a cut does (_CUTS_TO_GIVE_UP): counted on its
                        # last one only, it came after the first three tries
                        # of every page, and a machine without DNS kept its
                        # scan until the deadline. Said apart from cuts.
                        logger.debug("archive.org not reached for {} (attempt {}/{}): {}",
                                     url, attempt + 1, 1 + max_retries, exc)
                        _count_cut("unreachable")
                        if attempt >= max_retries:
                            result = {
                                "timestamp": snap["timestamp"], "url": snap["url"],
                                "html": None, "error": "unreachable",
                            }
                            break
                        wait = 8 * (attempt + 1)
                    else:
                        is_throttle = isinstance(exc, _THROTTLE_ERRORS)
                        kind = archive_events.classify_exception(exc)
                        # A refusal and a mid-flight drop are counted apart: only the
                        # first says this IP is being rejected, and it is the number
                        # a rollback decision reads.
                        await archive_events.record(
                            kind, endpoint="replay",
                            elapsed_ms=int((time.monotonic() - _attempt_start) * 1000),
                            rate_at_event=archive_rate.current_rate_per_minute(),
                        )
                        logger.debug(
                            "Scrape failed for {} (attempt {}/{}): {}",
                            url, attempt + 1, 1 + max_retries, exc,
                        )
                        if _is_connection_refused(exc):
                            logger.warning(
                                "archive.org REFUSED the connection for {} (errno 111) "
                                "- adaptive_rate={}/min. Backing off + feeding the breaker.",
                                url, archive_rate.current_rate_per_minute(),
                            )
                            # Our IP is being refused: this is a block, not a blip.
                            # Halve the adaptive rate at once, feed the hard-block
                            # breaker, and stop immediately - retrying only confirms
                            # the block and deepens it.
                            archive_rate.report_refusal()
                            archive_health.record_hard_block()
                            result = {
                                "timestamp": snap["timestamp"], "url": snap["url"],
                                "html": None, "error": "blocked",
                            }
                            break
                        if is_throttle:
                            # Connection drop / stall = archive.org throttling us.
                            # Feed the breaker and back off hard + globally so every
                            # worker slows down together, exactly like a 429.
                            archive_health.record_failure()
                            _rate_limit_hits["count"] += 1
                            _delay_state["min"] = min(_delay_state["min"] * 2, 2.0)
                            _delay_state["max"] = min(_delay_state["max"] * 2, 4.0)
                            # Now, and on the last try too: the pause is for
                            # every page, not only for this one's next try.
                            _set_global_pause(8 * (attempt + 1))
                            if kind == "conn_reset":
                                _count_cut()
                        if attempt >= max_retries:
                            result = {
                                "timestamp": snap["timestamp"], "url": snap["url"],
                                "html": None, "error": "conn" if is_throttle else "client",
                            }
                            break
                        wait = (8 * (attempt + 1)) if is_throttle else (3 * (attempt + 1))

            # Slot released. do the back-off outside so others can progress.
            # No back-off for a retry that will not be sent.
            if result is None and _give_up_on_a_long_pause():
                result = _abandoned(snap)
            if result is not None:
                break
            if attempt >= max_retries:
                # A 429 on the last try. The pause it asked for is set for
                # the other pages; this one has no next try to wait for, and
                # used to sleep up to ten minutes before saying so.
                break
            await _wait_outside_semaphore(wait)
            attempt += 1

        if result is None:
            result = {"timestamp": snap["timestamp"], "url": snap["url"], "html": None, "error": "exhausted"}

        if received is not None:
            await kept.keep(snap, *received)

        outcomes["cached" if from_cache else "ok" if result.get("html") is not None
                 else result.get("error", "failed")] += 1

        # Progress after the slot is free.
        completed += 1
        _from_cache["n"] += from_cache
        if completed % update_every == 0 or completed == total:
            progress = 15 + int((completed / total) * 60)
            # With the count, how much of it cost no request: the pace of the
            # pages from disk says nothing of that of the pages still to ask for.
            await store.update_job(
                job_id, progress=progress, step=f"Scraping page {already + completed}/{already + total}",
                **({} if kept is None else {"pages_from_cache": _from_cache["n"]}),
            )

        # Hand the finished page to the caller (overlapped extraction). Best-effort:
        # a failing callback must never break the scrape.
        if on_page is not None:
            _handoffs["n"] += 1
            _handoff_idle.clear()
            try:
                await on_page(result)
            except Exception as exc:
                logger.debug("on_page callback raised (ignored): {}", exc)
            finally:
                _handoffs["n"] -= 1
                if not _handoffs["n"]:
                    _handoff_idle.set()

        if from_cache and stats is not None:
            stats["from_cache"] += 1
        return result

    headers = {"User-Agent": await identity.current_user_agent()}
    # Optional wall-clock budget for the scrape phase. archive.org latency is
    # erratic (a single page can stall 30s+), so rather than let one slow scan
    # drag on, or trip the hard job timeout and lose everything, we stop once the
    # budget is spent and keep whatever pages we already have ("fresh"). The
    # pipeline then extracts that subset and the scan completes (partial).
    budget = settings.scrape_budget_seconds
    if budget and budget > 0:
        budget_deadline = time.monotonic() + budget
        deadline = budget_deadline if deadline is None else min(deadline, budget_deadline)

    # What the scan really sent: every request, redirect hops included, and
    # every connection opened. Before the bodies were read to their end no
    # connection was reused, one handshake per page; this is where to see it.
    trace = aiohttp.TraceConfig()

    async def _count_request(_session, _ctx, _params) -> None:
        if stats is not None:
            stats["requests"] += 1

    async def _count_connection(_session, _ctx, _params) -> None:
        if stats is not None:
            stats["connections"] += 1

    trace.on_request_start.append(_count_request)
    trace.on_connection_create_end.append(_count_connection)

    async with aiohttp.ClientSession(timeout=timeout, connector=connector, headers=headers,
                                     trace_configs=[trace], max_line_size=HEADER_LINE_MAX,
                                     max_field_size=HEADER_LINE_MAX) as session:
        no_silent_retry(session)
        # Started in spread order (pages queue at the semaphore in the order
        # their tasks start), kept in snapshot order for _collect.
        tasks: list = [None] * total
        for i in _spread_order(total):
            tasks[i] = asyncio.ensure_future(fetch_one(session, snapshots[i]))
        try:
            results = await _collect(tasks, deadline, stats, budget, job_id)
        except asyncio.CancelledError:
            # The scan was cancelled or timed out from above. gather() passed
            # that on to every page task; the deadline loop does not, so
            # without this the page tasks outlived the session they use:
            # each one queued at the semaphore woke up later to a closed
            # session ("Session is closed", "Task exception was never
            # retrieved", one per page still in flight).
            for t in tasks:
                t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            raise

    success = sum(1 for r in results if r["html"] is not None)
    dropped = total - sum(outcomes.values())
    if dropped > 0:
        outcomes["budget_dropped"] += dropped
    # INFO-level breakdown so failing scans are diagnosable without DEBUG:
    # e.g. "conn=812 http_404=90 ok=298" points straight at connection
    # throttling vs missing captures.
    breakdown = " ".join(f"{k}={v}" for k, v in outcomes.most_common())
    # "throttled" rather than "429 hits": the counter is incremented both on an
    # HTTP 429 and on a connection-level drop or stall, and archive.org throttles
    # almost exclusively through the second. Reading it as a 429 count led
    # straight to the wrong conclusion during the concurrency measurements, so
    # the label now says what the number actually is.
    logger.info(
        "Scraped {}/{} pages successfully (throttled: {}) [{}] adaptive_rate={}/min",
        success, total, _rate_limit_hits["count"], breakdown,
        archive_rate.current_rate_per_minute(),
    )
    return list(results)
