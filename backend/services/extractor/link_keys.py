"""One key per address, however the pages write it.

A finding that is a link used to be known by what the ``href`` said. A site
that moved to https, or from relative to absolute links, then "removed" every
document, feed, frame and outgoing link it still had, and showed them as new
next to it; and two different ``bilan.pdf``, linked from two folders, were
one document seen for ten years.

The key is the address the link leads to from the page it is on, without
what does not change the resource: the scheme, ``www.``, the default port,
the fragment. The finding itself keeps the first writing.
"""
from __future__ import annotations

import re
from urllib.parse import urljoin

from .helpers import bucket_key

_DEFAULT_PORT_RE = re.compile(r":(?:80|443)$")
_HOST_END_RE = re.compile(r"[/?]")


def base_of(ctx) -> str:
    """The address the relative links of the page start from: its own, or
    that of its ``<base href>``."""
    base = ctx.cache.get("base")
    if base is None:
        base = ctx.page_url
        node = ctx.tree.css_first("base[href]")
        if node is not None:
            base = resolve(base, node.attributes.get("href") or "") or base
        ctx.cache["base"] = base
    return base


def resolve(base: str, href: str) -> str:
    """The absolute address of ``href``, "" when it cannot be read."""
    href = href.strip()
    if href[:8].lower().startswith(("http://", "https://")) and "/." not in href:
        return href     # already one, as most outgoing links are
    try:
        return urljoin(base, href)
    except ValueError:
        return ""


def link_key(address: str) -> str:
    """The key of an absolute address (any other text is its own key)."""
    scheme, sep, rest = address.partition("://")
    if not sep or not scheme.isalnum():
        return address
    rest = rest.partition("#")[0]
    end = _HOST_END_RE.search(rest)
    at = end.start() if end else len(rest)
    host, path = _DEFAULT_PORT_RE.sub("", rest[:at].lower()), rest[at:]
    if host.startswith("www."):
        host = host[4:]
    return f"{host}{path}" if path.startswith("/") else f"{host}/{path}"


def object_key(url: str) -> str:
    """The key of an object of a cloud bucket: the bucket, then the object,
    whichever of the provider's forms the URL has (``acme.s3.amazonaws.com/x``,
    ``s3.eu-west-3.amazonaws.com/acme/x``). ``url`` as cloud_buckets keeps it."""
    bucket = bucket_key(url)
    provider, _, name = bucket.partition(":")
    if not name:
        return url
    host, _, path = url.split("://", 1)[-1].partition("/")
    # Path-style: the first segment is the bucket (or, on Firebase, what
    # leads to it). An Azure bucket is its host and first segment already.
    head = name if provider != "azure" else name.partition("/")[2]
    if head and not host.startswith(head + "."):
        for lead in (head, f"v0/b/{head}/o", f"v0/b/{head}"):
            if path.lower() == lead or path.lower().startswith((lead + "/", lead + "?")):
                path = path[len(lead):].lstrip("/")
                break
    return f"{bucket}/{path}"
