"""related_domains: the other domains a site names as its own.

Not any outgoing link: a statement of the site about another domain, with the
kind of statement. ``canonical`` (its reference version is elsewhere: an
alias, a migration), ``hreflang`` (its sites by country), ``meta_refresh``,
``js_redirect`` (the move to a new brand), ``frameset`` (domain masking: the
real site in a frame, often on a free host), ``og_url``, ``amphtml`` and
``mobile_alternate``, the organisations of its JSON-LD (parent, subsidiary,
brand, ``sameAs`` that names a whole domain other than a social network), and
its headers: the origin CORS allows, the domain of its cookies. A domain is
"other" when it is neither the target nor one of its subdomains.

What the site only cites is left out: the brand of a product it sells, the
federation it is a member of, its page on a directory (a ``sameAs`` with a
path), a frame of a partner beside its own frames (iframe_sources has it), and
its content security policy, where the payment and login providers are
(csp_sources lists them). On a host of personal pages or a network, the
address of the account is the value: two pages on one free host are not one
site.

``js_redirect`` is read in short inline scripts only (one that does nothing
else but redirect) and is the one weak statement; the rest is ``declared``.

The files of the site add theirs (file_reader.py): ``security_canonical``,
the other addresses its security.txt says it is published at;
``ads_owner``, the OWNERDOMAIN of its ads.txt, the business domain of its
owner; and ``ads_manager``, its MANAGERDOMAIN, the one it gave its space to
sell, weak since it is not the site's. A file a host serves for every site it
holds makes weak statements only.
"""
from __future__ import annotations

import json
import re
from urllib.parse import parse_qs, urlparse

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
# Hosts where each address is somebody else's site, some also under a
# language (fr.geocities.com).
_SHARED_HOSTS = frozenset("""
    perso.wanadoo.fr perso.orange.fr perso.club-internet.fr pagesperso-orange.fr membres.lycos.fr multimania.com
    ifrance.com geocities.com angelfire.com members.tripod.com members.aol.com members.xoom.com fortunecity.com
    users.skynet.be sites.google.com etsy.com home.t-online.de
""".split())
_PAGES = (".htm", ".html", ".php", ".asp", ".cgi")


def _shared(host: str) -> bool:
    host = host.removeprefix("www.")
    label, _, rest = host.partition(".")
    return host in _SHARED_HOSTS or (len(label) == 2 and rest in ("geocities.com", "etsy.com"))


# The first segments that name a kind of page, the account after them:
# sites.google.com/site/club, linkedin.com/company/acme, reddit.com/r/acme.
_KINDS = frozenset("site view shop home company in school showcase channel c user r u pg groups".split())
# Where an address sits in a neighbourhood (geocities.com/Area51/Zone/1234,
# angelfire.com/ca/name), or the account further down (facebook.com/pages/
# Name/123, linkedin.com/pub/name/1a/2b), the whole folder is kept.
_NEIGHBOURHOODS = ("geocities.com", "angelfire.com", "fortunecity.com", "etsy.com")
_DEEPER = frozenset(("pages", "people", "pub"))


def _account_path(host: str, url: str) -> str:
    """The path of the account an address is on, on a shared host or a
    network: perso.wanadoo.fr/pierre.martin of any of its pages, and
    facebook.com/profile.php?id=... with its id."""
    parsed = urlparse(url.strip())
    parts = [p for p in parsed.path.split("/") if p]
    first = parts[0].lower() if parts else ""
    if first == "profile.php":
        ids = parse_qs(parsed.query).get("id")
        return f"/profile.php?id={ids[0]}" if ids else ""
    if first in _KINDS:
        parts = parts[:2]
    elif first not in _DEEPER and not host.removeprefix("www.").endswith(_NEIGHBOURHOODS):
        parts = parts[:1]
    if parts and parts[-1].lower().endswith(_PAGES):
        parts = parts[:-1]
    return "".join("/" + p for p in parts)
_MAX_INLINE_REDIRECT = 2000
_MAX_JSONLD = 200_000
_JSONLD_KEYS = ("parentOrganization", "subOrganization", "brand", "owns", "department")
# What a site sells: its brand is somebody else's.
_PRODUCT_TYPES = frozenset(("Product", "ProductModel", "ProductGroup", "IndividualProduct", "SomeProducts", "Vehicle", "Car"))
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


# What the site only cites or allows, held as declared by the scans that read
# it: the policy that lets a payment page or a tool frame the site or receive
# its forms, the federation it is a member of, its page in a directory (a
# sameAs with a path).
_CITED = frozenset({"csp_frame_ancestors", "csp_form_action", "jsonld_memberOf"})


def _cited(item: dict) -> bool:
    if item.get("relation") == "jsonld_sameAs":
        try:
            return urlparse(str(item.get("evidence_url") or "")).path.strip("/") != ""
        except ValueError:
            return False
    return item.get("relation") in _CITED


def extract_related_domains(ctx) -> None:
    store = ctx.accum["related_domains"]

    def add(relation: str, url: str, host: str | None = None) -> None:
        host = host if host is not None else _host(url)
        if not host or "." not in host or is_on_domain(host, ctx.domain) or is_on_domain(host, "archive.org"):
            return
        # perso.wanadoo.fr/pierre.martin/, a /~name of a university: the
        # account, the host staying in "domain".
        shown = host
        path = urlparse(url.strip()).path if "://" in url or url.strip().startswith("//") else ""
        if path.startswith("/~"):
            shown = host + "/" + path.split("/")[1]
        elif path and (_shared(host) or _SOCIAL_RE.search(host)):
            shown = host + _account_path(host, url)
        update_entity(store, f"{relation}:{shown}", ctx.month, {
            "value": f"{relation}: {shown}", "relation": relation, "domain": host, "evidence_url": url[:300],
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
    # A page of frames is read as its <noframes>: its <frame>s are in the tree
    # as parsed (extract._extract_page). A domain whose every frame shows one
    # other site masks it. A frame of another site beside those of the site is
    # a partner or an advertiser.
    frames = [src for node in ctx.cache.get("framed_tree", tree).css("frame[src]")
              if (src := (node.attributes.get("src") or "").strip()) and src.lower() != "about:blank"]
    hosts = {_host(src) for src in frames}
    if len(hosts) == 1 and "" not in hosts and not is_on_domain(next(iter(hosts)), ctx.domain):
        for src in frames:
            add("frameset", src)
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
        kind = obj.get("@type")
        product = any(isinstance(t, str) and t in _PRODUCT_TYPES for t in (kind if isinstance(kind, list) else [kind]))
        for key in _JSONLD_KEYS:
            if key == "brand" and product:
                continue
            value = obj.get(key)
            for item in value if isinstance(value, list) else [value]:
                if isinstance(item, dict) and isinstance(item.get("url"), str):
                    add(f"jsonld_{key}", item["url"])
        same = obj.get("sameAs")
        for item in same if isinstance(same, list) else [same]:
            # A page with a path is the site's entry in a directory.
            if isinstance(item, str) and not _SOCIAL_RE.search(_host(item)) and _whole_domain(item):
                add("jsonld_sameAs", item)
        stack.extend(v for k, v in obj.items() if isinstance(v, (dict, list)) and not (product and k == "brand"))


def _whole_domain(url: str) -> bool:
    try:
        parts = urlparse(url.strip())
    except ValueError:
        return False
    return parts.path in ("", "/") and not parts.query


def add_stated(ctx, relation: str, evidence: str, host: str, strength: str) -> None:
    """A domain a file of the site names (file_reader.py), on the same terms as
    one its pages name."""
    host = host.lower().rstrip(".")
    if not host or "." not in host or is_on_domain(host, ctx.domain) or is_on_domain(host, "archive.org"):
        return
    update_entity(ctx.accum["related_domains"], f"{relation}:{host}", ctx.month, {
        "value": f"{relation}: {host}", "relation": relation, "domain": host, "evidence_url": evidence[:300],
        "strength": strength})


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
             where=lambda item: item.get("strength") == "declared" and not _cited(item),
             key="pivot.related_domains"),
        Rule("CONTEXT", "{count} domain(s) a script redirected to",
             "A redirect in a script may be conditional (a share button, a campaign): confirm with the captures",
             where=lambda item: item.get("relation") == "js_redirect", key="context.related_domains.redirects"),
        Rule("CONTEXT", "{count} domain(s) cited or allowed by the site",
             "Cited, not claimed: a directory, a federation or a provider the site allows, sometimes a sister site. "
             "Confirm with the captures",
             where=_cited, key="context.related_domains.cited"),
    ),
    other_fields="`evidence_url`",
)
