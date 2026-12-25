"""SSRF guard for the archive.org fetchers.

WayTrace only ever talks to archive.org, but the Wayback replay endpoint returns
same-host 302s (nearest-capture normalization) that the scraper and favicon
fetchers must follow, so we cannot simply disable redirects on content fetches.
Two layers close the SSRF surface without breaking legitimate redirects:

1. `guarded_wayback_get` follows redirects MANUALLY and only to archive.org
   hosts, so a crafted archived 302 (`Location: http://169.254.169.254/...`,
   including a literal-IP target aiohttp would otherwise connect to directly)
   stops the chain instead of reaching an internal service.
2. `GuardedResolver` on the session connector refuses any hostname that resolves
   to a private / loopback / link-local / reserved address, covering
   DNS-rebinding of a hostname (the literal-IP path is handled by layer 1).
"""
from __future__ import annotations

import asyncio
import ipaddress
from contextlib import asynccontextmanager
from urllib.parse import urljoin, urlparse, urlunparse

import aiohttp

_REDIRECT_STATUSES = (301, 302, 303, 307, 308)
_ARCHIVE_HOSTS = ("web.archive.org", "archive.org")
# Common Crawl, the second archive (services/commoncrawl.py, off unless
# COMMONCRAWL_ENABLED): its capture index and the host its records are read
# from, and nothing else. Exact names, no suffix: a subdomain of
# commoncrawl.org is not one of the two servers this code talks to.
_COMMONCRAWL_HOSTS = ("index.commoncrawl.org", "data.commoncrawl.org")
# How much of a redirect's body is read and dropped before the next hop is
# asked for (see _drop_redirect_body). A longer body is not worth its
# download: the connection is closed instead, as it was for every redirect.
_REDIRECT_BODY_MAX_BYTES = 64 * 1024


class BlockedAddressError(aiohttp.ClientConnectionError):
    """Raised when a host/redirect target is not a permitted public archive address."""


def is_public_ip(ip: str) -> bool:
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return not (
        addr.is_private
        or addr.is_loopback
        or addr.is_link_local
        or addr.is_multicast
        or addr.is_reserved
        or addr.is_unspecified
    )


def is_archive_host(url: str) -> bool:
    try:
        host = (urlparse(url).hostname or "").lower()
    except ValueError:
        return False
    return host in _ARCHIVE_HOSTS or host.endswith(".archive.org")


def is_commoncrawl_url(url: str) -> bool:
    """True for an https address on one of the two Common Crawl hosts, on the
    default port and without credentials. Stricter than is_archive_host on
    purpose: every Common Crawl address is checked with it, the first one of
    a request as well as each redirect, and an address read from the index
    (collinfo.json names one per crawl) is never trusted as it stands."""
    if not isinstance(url, str):
        return False
    try:
        parts = urlparse(url)
        port = parts.port
    except ValueError:
        return False
    host = (parts.hostname or "").lower()
    return (parts.scheme == "https" and host in _COMMONCRAWL_HOSTS
            and port in (None, 443) and parts.username is None and parts.password is None)


def _https_redirect_target(url: str) -> str:
    """A redirect target on an archive.org host, forced onto HTTPS.

    The host allowlist alone let a hop leave TLS: a Location of
    http://web.archive.org/... was followed in clear, where anyone on the path
    can rewrite the page that then gets analysed as the domain's own, and
    https://web.archive.org:22/ was a permitted host on a port of the
    redirect's choosing. A plain-HTTP hop is upgraded rather than refused
    (archive.org serves everything over HTTPS, and the request count stays the
    same); any other scheme or an explicit non-default port is refused."""
    parts = urlparse(url)
    try:
        port = parts.port
    except ValueError:
        port = -1
    default = {"http": 80, "https": 443}.get(parts.scheme)
    if default is None or port not in (None, default) or parts.username is not None:
        raise BlockedAddressError(f"refused redirect to {url!r}")
    if parts.scheme == "http":
        return urlunparse(parts._replace(scheme="https", netloc=parts.hostname or ""))
    return url


class GuardedResolver(aiohttp.abc.AbstractResolver):
    """Wraps aiohttp's default resolver and drops non-public results, so a
    hostname that (re)resolves to an internal address is refused at connect
    time. Note: aiohttp short-circuits literal IPs past the resolver, so
    literal-IP targets are handled by the redirect allowlist, not here."""

    def __init__(self) -> None:
        self._inner = aiohttp.ThreadedResolver()

    async def resolve(self, host, port=0, family=0):
        infos = await self._inner.resolve(host, port, family)
        safe = [info for info in infos if is_public_ip(info["host"])]
        if not safe:
            raise BlockedAddressError(
                f"refused connection to non-public address for host {host!r}"
            )
        return safe

    async def close(self) -> None:
        await self._inner.close()


def no_silent_retry(session: aiohttp.ClientSession) -> aiohttp.ClientSession:
    """Keep aiohttp from sending a request again on its own.

    When the connection drops before the answer, aiohttp sends a GET a second
    time at once, on a new connection, without telling anyone: no trace, no
    exception. A dropped connection is how archive.org asks a client to slow
    down, and it was met with the same request 2 ms later, outside the rate
    governor and counted nowhere, the capture index included. Every retry is
    decided, paced and counted here (tests/test_one_request_one_send.py counts
    them on a real socket, since the attribute is not a public one)."""
    session._retry_connection = False
    return session


def guarded_connector(**kwargs) -> aiohttp.TCPConnector:
    """A TCPConnector that refuses non-public addresses. Extra kwargs
    (limit, limit_per_host, keepalive_timeout, ...) pass through."""
    return aiohttp.TCPConnector(resolver=GuardedResolver(), **kwargs)


async def _drop_redirect_body(resp) -> None:
    """Read a redirect's body to its end, so its connection can carry the hop.

    aiohttp only returns a connection to the pool once the whole response has
    arrived. A redirect was left as soon as its Location had been read: when
    its body was still on the way the connection was closed, and the next
    hop, to the same host, opened another one, a TCP and TLS handshake more
    for a capture that already costs two requests.

    Bounded: past _REDIRECT_BODY_MAX_BYTES, or if the transfer breaks, the
    connection is closed and the hop is followed on a new one, as before."""
    left = _REDIRECT_BODY_MAX_BYTES
    try:
        while True:
            chunk = await resp.content.read(left + 1)
            if not chunk:
                return
            left -= len(chunk)
            if left < 0:
                break
    except (aiohttp.ClientError, asyncio.TimeoutError):
        pass
    resp.close()


@asynccontextmanager
async def guarded_wayback_get(session: aiohttp.ClientSession, url: str, *,
                              max_redirects: int = 5, **kwargs):
    """`async with guarded_wayback_get(session, url) as resp:` — like
    `session.get`, but redirects are followed manually and only to archive.org
    hosts. A redirect to any other host raises BlockedAddressError."""
    kwargs["allow_redirects"] = False
    current = url
    for _ in range(max_redirects + 1):
        async with session.get(current, **kwargs) as resp:
            location = resp.headers.get("Location")
            if resp.status in _REDIRECT_STATUSES and location:
                nxt = urljoin(current, location)
                if not is_archive_host(nxt):
                    raise BlockedAddressError(f"refused cross-host redirect to {nxt!r}")
                current = _https_redirect_target(nxt)
                await _drop_redirect_body(resp)
                continue
            yield resp
            return
    raise BlockedAddressError(f"too many redirects following {url!r}")


@asynccontextmanager
async def guarded_get(session: aiohttp.ClientSession, url: str, *, url_allowed,
                      max_redirects: int = 2, before_hop=None, **kwargs):
    """`async with guarded_get(session, url, url_allowed=pred) as resp:`, for
    the archives other than archive.org (Common Crawl).

    Where guarded_wayback_get trusts its first address (the scraper builds
    it) and checks the redirects only, this one checks both: the first
    address and every redirect target must satisfy `url_allowed`, or
    BlockedAddressError is raised before anything is sent. Common Crawl's
    index names an address per crawl in collinfo.json, and an address that
    comes from a server is not let through unchecked. A redirect is never
    upgraded or rewritten: it passes the predicate as it is, or the chain
    stops. `before_hop`, if given, is awaited before each redirect hop, so the
    caller can pace a hop like a request of its own."""
    if not url_allowed(url):
        raise BlockedAddressError(f"refused request to {url!r}")
    kwargs["allow_redirects"] = False
    current = url
    for hop in range(max_redirects + 1):
        if hop and before_hop is not None:
            await before_hop()
        async with session.get(current, **kwargs) as resp:
            location = resp.headers.get("Location")
            if resp.status in _REDIRECT_STATUSES and location:
                nxt = urljoin(current, location)
                if not url_allowed(nxt):
                    raise BlockedAddressError(f"refused redirect to {nxt!r}")
                current = nxt
                await _drop_redirect_body(resp)
                continue
            yield resp
            return
    raise BlockedAddressError(f"too many redirects following {url!r}")
