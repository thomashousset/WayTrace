"""external_resources: the other hosts a page loads code and media from.

``assets`` keeps the target's own files and leaves the third-party ones out
on purpose; ``technologies`` knows fifty names. A script loaded for years
from a host nobody watches is the supply chain of the site: the analyst can
check whether that domain still has an owner (the tool contacts no one), date
a provider's arrival and departure, spot a script served from an IP address
or an agency's domain. One finding per kind of resource and host
(``script:cdn.vendor.net``), not per URL, so the list stays short.
"""
from __future__ import annotations

import re
from urllib.parse import urlparse

from .helpers import is_on_domain, update_entity
from .registry import KEY, CategorySpec, Rule

# Public CDNs, flagged so an interface can fold them away.
_KNOWN_CDN_RE = re.compile(
    r"(?:^|\.)(?:googleapis\.com|gstatic\.com|cloudflare\.com|cdnjs\.com|jsdelivr\.net|unpkg\.com|jquery\.com"
    r"|bootstrapcdn\.com|aspnetcdn\.com|akamaihd\.net|cloudfront\.net|fastly\.net|azureedge\.net|bootcdn\.net)$")
# What an archived capture may still carry: an address rewritten through the
# Wayback Machine, whose real host is inside.
_WAYBACK_PREFIX_RE = re.compile(r"^(?:https?:)?//web\.archive\.org/web/\d{1,14}[a-z_]{0,3}/")
_SELECTORS = (
    ("script[src]", "src", "script"),
    ("link[href]", "href", None),
    ("img[src]", "src", "image"),
    ("embed[src]", "src", "object"),
    ("object[data]", "data", "object"),
    ("video[src]", "src", "media"),
    ("audio[src]", "src", "media"),
    ("source[src]", "src", "media"),
)


def _kind_of_link(node) -> str | None:
    rel = (node.attributes.get("rel") or "").lower().split()
    if "stylesheet" in rel:
        return "style"
    if "preload" in rel or "modulepreload" in rel:
        return "preload"
    return None


def extract_external_resources(ctx) -> None:
    store = ctx.accum["external_resources"]
    for selector, attr, kind in _SELECTORS:
        for node in ctx.tree.css(selector):
            url = (node.attributes.get(attr) or "").strip()
            if not url or url.startswith(("data:", "blob:", "javascript:", "#")):
                continue
            url = _WAYBACK_PREFIX_RE.sub("", url)
            this_kind = kind or _kind_of_link(node)
            if this_kind is None:
                continue
            if url.startswith("//"):
                url = "https:" + url
            elif not url.lower().startswith(("http://", "https://")):
                continue
            try:
                host = (urlparse(url).hostname or "").lower().rstrip(".")
            except ValueError:
                continue
            if not host or is_on_domain(host, ctx.domain) or is_on_domain(host, "archive.org"):
                continue
            value = f"{this_kind}:{host}"
            info = {"value": value, "kind": this_kind, "host": host, "sample_url": url[:300],
                    "sri": bool(node.attributes.get("integrity")), "insecure": url.lower().startswith("http://"),
                    "known_cdn": bool(_KNOWN_CDN_RE.search(host))}
            update_entity(store, value, ctx.month, info)


CATEGORY = CategorySpec(
    name="external_resources", level="PIVOT", group="tech",
    label={"en": "Third-party resources", "fr": "Ressources tierces"},
    description={
        "en": "Other hosts the pages load scripts, styles, images and media from: the site's supply chain over "
              "time, whether a script came with an integrity hash, whether it was loaded over plain http.",
        "fr": "Autres hôtes dont les pages chargent scripts, feuilles de style, images et médias : la chaîne "
              "d’approvisionnement du site au fil du temps, avec ou sans empreinte d’intégrité, en http simple ou non.",
    },
    fields=(("value", KEY), ("kind", ""), ("host", ""), ("sample_url", "")),
    value=("value",),
    extract=extract_external_resources,
    rules=(
        Rule("PIVOT", "{count} third-party host(s) serving scripts",
             "A script runs with the page's rights: check that each host still belongs to the provider "
             "(an expired domain can be bought), and when each arrived and left",
             where=lambda item: item.get("kind") == "script", key="pivot.external_resources.scripts"),
        Rule("CONTEXT", "{count} third-party host(s) serving styles, images or media",
             "Providers the site relied on: fonts, images, players",
             where=lambda item: item.get("kind") != "script", key="context.external_resources"),
    ),
    other_fields="`sri`, `insecure`, `known_cdn`",
)
