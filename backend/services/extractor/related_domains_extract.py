"""related_domains: the other domains a site names as its own.

Not any outgoing link: a statement of the site about another domain, with the
kind of statement. ``canonical`` (its reference version is elsewhere: an
alias, a migration), ``hreflang`` (its sites by country), ``meta_refresh``,
``js_redirect`` (the move to a new brand), ``frameset`` (domain masking: the
real site in a frame, often on a free host), ``og_url``, ``amphtml`` and
``mobile_alternate``, the organisations of its JSON-LD (parent, subsidiary,
brand, ``sameAs`` other than social networks), and its headers: the origin
CORS allows, the sites its policy lets embed it or receive its forms, the
domain of its cookies. A domain is "other" when it is neither the target nor
one of its subdomains.

``js_redirect`` is read in short inline scripts only (one that does nothing
else but redirect) and is the one weak statement; the rest is ``declared``.
"""
from __future__ import annotations

import json
import re
from urllib.parse import urlparse

from .helpers import is_on_domain, update_entity
from .registry import KEY, CategorySpec, Rule

_JS_REDIRECT_RE = re.compile(
    r"""(?:window\.|document\.|top\.|self\.|parent\.)?location(?:\.href)?\s{0,3}=\s{0,3}["'](https?://[^"'\s]{4,300})["']"""
    r"""|location\.(?:replace|assign)\(\s{0,3}["'](https?://[^"'\s]{4,300})["']""")
_REFRESH_URL_RE = re.compile(r"url\s{0,3}=\s{0,3}['\"]?([^'\";\s]{4,300})", re.IGNORECASE)
_COOKIE_DOMAIN_RE = re.compile(r"(?:^|[,;])\s{0,3}domain=\.?([a-z0-9.\-]{3,253}\.[a-z]{2,24})", re.IGNORECASE)
_SOCIAL_RE = re.compile(
    r"(?:^|\.)(?:facebook|twitter|x|linkedin|instagram|youtube|tiktok|pinterest|github|wikipedia|wikidata|google"
    r"|apple|t|telegram|threads|mastodon|vimeo|medium|tumblr|reddit|snapchat|discord)\.(?:com|org|me|net|social)$")
_MAX_INLINE_REDIRECT = 2000
_MAX_JSONLD = 200_000
_JSONLD_KEYS = ("parentOrganization", "subOrganization", "brand", "owns", "department", "memberOf")
_WEAK = frozenset({"js_redirect"})


def _host(url: str) -> str:
    url = url.strip()
    if url.startswith("//"):
        url = "https:" + url
    elif "://" not in url:
        return ""
    try:
        return (urlparse(url).hostname or "").lower().rstrip(".")
    except ValueError:
        return ""


def extract_related_domains(ctx) -> None:
    store = ctx.accum["related_domains"]

    def add(relation: str, url: str, host: str | None = None) -> None:
        host = host if host is not None else _host(url)
        if not host or "." not in host or is_on_domain(host, ctx.domain) or is_on_domain(host, "archive.org"):
            return
        update_entity(store, f"{relation}:{host}", ctx.month, {
            "value": f"{relation}: {host}", "relation": relation, "domain": host, "evidence_url": url[:300],
            "strength": "weak" if relation in _WEAK else "declared"})

    tree = ctx.tree
    for node in tree.css("link[rel][href]"):
        rel = (node.attributes.get("rel") or "").lower().split()
        href = node.attributes.get("href") or ""
        if "canonical" in rel:
            add("canonical", href)
        elif "amphtml" in rel:
            add("amphtml", href)
        elif "alternate" in rel and node.attributes.get("hreflang"):
            add("hreflang", href)
        elif "alternate" in rel and node.attributes.get("media"):
            add("mobile_alternate", href)
    for node in tree.css("meta"):
        attrs = node.attributes
        prop = (attrs.get("property") or attrs.get("name") or "").lower()
        content = attrs.get("content") or ""
        if prop == "og:url":
            add("og_url", content)
        if (attrs.get("http-equiv") or "").lower() == "refresh":
            m = _REFRESH_URL_RE.search(content)
            if m:
                add("meta_refresh", m.group(1))
    for node in tree.css("frame[src]"):
        add("frameset", node.attributes.get("src") or "")
    for node in tree.css("script"):
        if node.attributes.get("src"):
            continue
        kind = (node.attributes.get("type") or "").lower()
        body = node.text() or ""
        if kind == "application/ld+json":
            if len(body) <= _MAX_JSONLD:
                _jsonld(body, add)
        elif len(body) < _MAX_INLINE_REDIRECT:
            for m in _JS_REDIRECT_RE.finditer(body):
                add("js_redirect", m.group(1) or m.group(2))
    headers = {str(k).lower(): v for k, v in (ctx.response_headers or {}).items() if isinstance(v, str)}
    origin = headers.get("access-control-allow-origin", "").strip()
    if origin and origin not in ("*", "null"):
        add("cors_origin", origin)
    for directive in headers.get("content-security-policy", "").split(";"):
        parts = directive.split()
        if parts and parts[0].lower() in ("frame-ancestors", "form-action"):
            relation = "csp_" + parts[0].lower().replace("-", "_")
            for source in parts[1:]:
                if "." in source and not source.startswith("'"):
                    bare = source.split("://", 1)[-1].lstrip("*.").split("/", 1)[0].split(":", 1)[0].lower()
                    add(relation, source, bare)
    for m in _COOKIE_DOMAIN_RE.finditer(headers.get("set-cookie", "")):
        add("cookie_domain", "https://" + m.group(1), m.group(1).lower())


def _jsonld(text: str, add) -> None:
    try:
        data = json.loads(text)
    except ValueError:
        return
    stack, budget = [data], 2000
    while stack and budget:
        budget -= 1
        obj = stack.pop()
        if isinstance(obj, list):
            stack.extend(obj)
            continue
        if not isinstance(obj, dict):
            continue
        for key in _JSONLD_KEYS:
            value = obj.get(key)
            for item in value if isinstance(value, list) else [value]:
                if isinstance(item, dict) and isinstance(item.get("url"), str):
                    add(f"jsonld_{key}", item["url"])
        same = obj.get("sameAs")
        for item in same if isinstance(same, list) else [same]:
            if isinstance(item, str) and not _SOCIAL_RE.search(_host(item)):
                add("jsonld_sameAs", item)
        stack.extend(v for v in obj.values() if isinstance(v, (dict, list)))


CATEGORY = CategorySpec(
    name="related_domains", level="PIVOT", group="identity",
    label={"en": "Related domains", "fr": "Domaines liés"},
    description={
        "en": "Other domains the site states are its own, with the kind of statement: canonical, hreflang, meta "
              "refresh and redirects, frames, JSON-LD organisations, allowed origins, cookie domains.",
        "fr": "Autres domaines que le site déclare comme siens, avec la nature de la déclaration : canonical, "
              "hreflang, meta refresh et redirections, cadres, organisations JSON-LD, origines autorisées, "
              "domaines des cookies.",
    },
    fields=(("value", KEY), ("relation", ""), ("domain", ""), ("strength", "")),
    value=("value",),
    extract=extract_related_domains,
    rules=(
        Rule("PIVOT", "{count} other domain(s) the site declares as its own",
             "Its other names, its country sites, the brand it moved to: scan them too",
             where=lambda item: item.get("strength") == "declared", key="pivot.related_domains"),
        Rule("CONTEXT", "{count} domain(s) a script redirected to",
             "A redirect in a script may be conditional (a share button, a campaign): confirm with the captures",
             where=lambda item: item.get("strength") != "declared", key="context.related_domains.redirects"),
    ),
    other_fields="`evidence_url`",
)
