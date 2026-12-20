"""Extract the client IP from a Starlette/FastAPI request, spoof-resistant.

The only address nobody can forge is the peer of the TCP connection. Every
header that claims to carry the "real" client (X-Real-IP, X-Forwarded-For,
CF-Connecting-IP) is plain text the sender may have typed, unless a reverse
proxy we control overwrote it on the way in. Whether such a proxy exists is
something only the operator knows, so the headers are believed only when a
setting says so: settings.trust_proxy_headers for a reverse proxy, and
settings.trust_cloudflare for Cloudflare. With neither, a direct client cannot
pick its own identity to slip under the per-IP scan cap.
"""
from __future__ import annotations

import ipaddress

from loguru import logger

from config import settings


def rate_key(value: str) -> str:
    """The identity a per-IP limit should count against.

    An IPv6 client is handed a whole /64 by its provider and can pick any
    address inside it, so counting full addresses gave one person billions of
    fresh buckets. The /64 is what one subscriber controls; it is the IPv6
    equivalent of one IPv4 address. Anything that is not an IPv6 address (an
    IPv4, an email, a user id) comes back unchanged.
    """
    try:
        addr = ipaddress.ip_address(value)
    except (ValueError, TypeError):
        return value
    if addr.version == 6 and addr.ipv4_mapped is None:
        return str(ipaddress.ip_network(f"{addr}/64", strict=False))
    if addr.version == 6:
        return str(addr.ipv4_mapped)
    return value


def _header(headers, name: str) -> str | None:
    """The address a proxy header vouches for, or None.

    A proxy APPENDS the peer it saw to X-Forwarded-For, so the last entry is
    the one written by the proxy next to us; the first is whatever the client
    sent. Anything that is not an IP address is discarded: the value ends up
    in the database and in the per-IP counters."""
    value = headers.get(name) if hasattr(headers, "get") else None
    if not value:
        return None
    candidate = value.split(",")[-1].strip()
    try:
        return str(ipaddress.ip_address(candidate))
    except ValueError:
        return None


# Said once per process. An instance upgraded behind a reverse proxy keeps
# working with the setting off, but every visitor then counts as the proxy, so
# the per-IP cap quietly becomes a cap for everybody: worth one line in the log.
_untrusted_header_noted = False


def _note_untrusted_headers(headers) -> None:
    global _untrusted_header_noted
    if _untrusted_header_noted or not hasattr(headers, "get"):
        return
    if headers.get("X-Real-IP") or headers.get("X-Forwarded-For"):
        _untrusted_header_noted = True
        logger.warning(
            "A request carries X-Real-IP / X-Forwarded-For but TRUST_PROXY_HEADERS "
            "is off, so the header is ignored. If a reverse proxy you control sets "
            "it, set TRUST_PROXY_HEADERS=1: until then every visitor shares the "
            "proxy's address and the per-IP scan cap with it.")


def get_client_ip(request) -> str:
    headers = getattr(request, "headers", {}) or {}
    names: tuple[str, ...] = ()
    # X-Forwarded-For before X-Real-IP: every common proxy appends the peer
    # it saw to the first (Caddy, Traefik, HAProxy, Apache, nginx as usually
    # configured), and only some set the second. Behind one that does not,
    # a client's own X-Real-IP went through untouched and was believed
    # first, a way around MAX_ACTIVE_PER_IP and the queue's fairness.
    if settings.trust_cloudflare:
        # Cloudflare fronts the app: the real client is in CF-Connecting-IP.
        names = ("CF-Connecting-IP", "X-Forwarded-For", "X-Real-IP")
    elif settings.trust_proxy_headers:
        # A reverse proxy the operator declared: believe what it set.
        names = ("X-Forwarded-For", "X-Real-IP")
    else:
        _note_untrusted_headers(headers)
    for name in names:
        ip = _header(headers, name)
        if ip:
            return ip
    client = getattr(request, "client", None)
    if client and getattr(client, "host", None):
        return client.host
    return "0.0.0.0"
