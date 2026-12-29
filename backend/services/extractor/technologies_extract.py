"""Technology fingerprint extractor.

Writes to ``accum["technologies"]`` from three sources:
1. ``<meta name="generator">`` and ``<meta name="powered-by">`` tags.
2. HTML comments matching ``TECH_COMMENT_RE`` (e.g. ``<!-- Powered by Drupal -->``).
3. ``<script src>`` and ``<link href>`` URLs matched against ``SCRIPT_TECH_PATTERNS``.
4. CMS fingerprints from ``CMS_CLASS_INDICATORS`` on ``class``/``id`` attributes.

A version no other category gives is one more finding of its technology,
with a period of its own ("Microsoft FrontPage 6.0" beside "Microsoft
FrontPage"): from the generator tag, and from the Server and X-Powered-By
headers, the only place where Apache, PHP or nginx give theirs. Those of a CMS
and of its extensions are in cms_components, those of a library in
js_libraries: written here too, each version was in the report twice.
"""
from __future__ import annotations

import re
from urllib.parse import urlparse

from selectolax.parser import HTMLParser

from .helpers import update_entity
from .patterns import (
    CMS_CLASS_INDICATORS,
    CMS_OWN_PATHS,
    SCRIPT_TECH_PATTERNS,
    TECH_COMMENT_RE,
)


_TECH_ALIASES = {
    "wp": "WordPress", "wordpress.org": "WordPress", "wordpress.com": "WordPress",
    "joomla!": "Joomla",
}


# Text in front of a link to the CMS project's own site that makes it the
# site's credit line ("Powered by Joomla!", "Propulsé par Drupal"), not a
# directory entry or a review.
_POWERED_BY_RE = re.compile(
    r"(?:powered\s+by|propuls[ée]\s+par|r[ée]alis[ée]\s+avec|built\s+with|"
    r"made\s+with|fait\s+avec|motoris[ée]\s+par|runs\s+on|running\s+on)\s*$",
    re.IGNORECASE,
)


# A version as it is written: digits first, three at most before the first
# dot (a year or a time is no version), then what the vendor adds (1.0.1t,
# 5.4.45-0+deb7u2).
_VERSION_RE = re.compile(r"v?(\d{1,3}(?:\.\d{1,5}){0,3}(?:[-+~.a-z][a-z0-9.+~\-]{0,30})?)", re.I)
_PRODUCT_RE = re.compile(r"[A-Za-z][A-Za-z0-9._+\-]{0,40}")
# "Apache/2.2.22 (Debian)": the comments of a Server header are not products.
_COMMENT_RE = re.compile(r"\([^()]{0,300}\)")
# The headers that give a version alone, and of what.
_VERSION_HEADERS = {"x-aspnet-version": "ASP.NET", "x-aspnetmvc-version": "ASP.NET MVC"}


def _versioned(accum: dict, month: str, tech: str, version: str | None, source: str | None = None) -> None:
    """The finding of ``tech`` at ``version``, keyed by both: the first page
    read gave its version to the whole period of the technology. ``source``
    names the header it was read in: a capture with the body of another does
    not share its headers (captures._from_headers)."""
    m = _VERSION_RE.fullmatch(version or "")
    if m:
        update_entity(accum["technologies"], f"{tech.lower()} {m.group(1).lower()}", month,
                      {"technology": tech, "version": m.group(1), **({"source": source} if source else {})})


def _server_versions(headers: dict | None) -> list[tuple[str, str, str]]:
    """(product, version, header) the Server and X-Powered-By headers name,
    as "Apache/2.2.22 (Debian) PHP/5.4.45" writes them. A product just after a
    word without a version is left out: "W3 Total Cache/0.9.4.1" is not
    Cache 0.9.4.1, and which words make its name cannot be told. Two headers
    of one name come joined by a comma, which starts a name again."""
    lower = {k.lower(): v for k, v in (headers or {}).items() if isinstance(k, str) and isinstance(v, str)}
    out = []
    for name in ("server", "x-powered-by"):
        for part in _COMMENT_RE.sub(" ", lower.get(name, "")).split(","):
            loose = False
            for token in part.split():
                product, _, version = token.partition("/")
                if version and not loose and _PRODUCT_RE.fullmatch(product):
                    out.append((product, version, name))
                loose = not version
    out += [(product, lower[name].strip(), name) for name, product in _VERSION_HEADERS.items() if lower.get(name)]
    return out


def _is_target_host(host: str, domain: str) -> bool:
    host = host.rstrip(".")
    return host == domain or host.endswith("." + domain)


def _foreign_link(node, href: str, domain: str) -> bool:
    """A navigation link to another site. Its /wp-content/ path says the
    OTHER site runs WordPress (a partner's PDF, a press article), not the
    target. Assets (src, stylesheet href) still count wherever they are
    hosted: a WordPress site often serves wp-content from a CDN host.

    Still the target's own: a proxy URL carrying the target's host as its
    first path segment (i0.wp.com/acme.fr/wp-content/...), a host named
    after the target's first label (acme.wpengine.com, acme.files.wordpress.com),
    and a credit link ("Powered by <a href=joomla.org>")."""
    if not domain or node.tag != "a" or not href:
        return False
    lower = href.lower()
    if not any(ind in lower for ind in CMS_CLASS_INDICATORS):
        return False                      # nothing in it to count anyway
    return foreign_host(href, domain) and not _POWERED_BY_RE.search(_text_before(node))


def foreign_host(url: str, domain: str) -> bool:
    """``url`` is on another site than the target: not relative, not on its
    hosts, nor one of theirs under another name (above)."""
    try:
        parsed = urlparse(url.strip())
        host = (parsed.hostname or "").lower()
    except ValueError:
        return False
    if not host or not domain:
        return False                      # relative: the target itself
    if _is_target_host(host, domain):
        return False
    first_segment = parsed.path.lstrip("/").split("/", 1)[0].lower()
    if first_segment and _is_target_host(first_segment, domain):
        return False
    return host.split(".", 1)[0] != domain.split(".", 1)[0]


def _names_cms(indicator: str, attrs: dict, href: str | None, blob: str, domain: str = "") -> bool:
    """Whether the attributes of a node say the page runs this CMS. "drupal"
    and "joomla" are words: only at the start of a class or an id
    (joomla-script-options, not the icon fa-joomla), in the host of a link
    (a credit to joomla.org), or in a path of their own on the target (the
    PDF of another Drupal site, linked or shown, is that site's)."""
    own = CMS_OWN_PATHS.get(indicator)
    if own is None:
        return indicator in blob
    names = (attrs.get("class") or "").lower().split() + [(attrs.get("id") or "").lower()]
    if any(name.startswith(indicator) for name in names):
        return True
    for url in (href, attrs.get("src")):
        if url:
            try:
                host = (urlparse(url.strip()).hostname or "").lower()
            except ValueError:
                host = ""
            if indicator in host or (own.search(url.lower()) and not foreign_host(url, domain)):
                return True
    return False


def _text_before(node, limit: int = 60) -> str:
    """Up to ``limit`` characters of the siblings just before ``node``."""
    parts, size, sib = [], 0, node.prev
    while sib is not None and size < limit:
        text = sib.text(deep=True) or ""
        parts.append(text)
        size += len(text)
        sib = sib.prev
    return "".join(reversed(parts))[-limit:]


def extract_technologies(
    tree: HTMLParser, raw_text: str, month: str, accum: dict, domain: str = "",
    headers: dict | None = None,
) -> None:
    for product, version, name in _server_versions(headers):
        _versioned(accum, month, product, version, "header:" + name)
    # Imported here: cms_components imports this module.
    from .cms_components_extract import _GENERATORS

    for node in tree.css('meta[name="generator"], meta[name="powered-by"]'):
        content = (node.attributes.get("content") or "").strip()
        if not content:
            continue
        # A generator string can list multiple technologies separated by
        # commas, semicolons, or " and " (e.g. "WordPress 6.4; WP Rocket
        # 3.17; Yoast SEO"). Split on all three so each plugin counts as
        # its own fingerprint.
        # The whitespace before a separator is taken from where it starts
        # ("(?<!\s)") and is not shared between two repeats: written as
        # \s*(?:[,;]|\s+and\s+)\s*, a generator tag holding a long run of
        # spaces took cubic time (3 s for 2000 spaces, minutes for 8000).
        # "Joomla! 1.5 - Open Source Content Management", "Powered by Slider
        # Revolution 6.5.8 - responsive, Mobile-Friendly Slider Plugin for
        # WordPress with comfortable drag and drop interface.": the tagline
        # after " - " is not a list of names, nor is "Powered by" one.
        content = re.sub(r"^(?:powered|generated) by\s+", "", content.split(" - ", 1)[0], flags=re.I)
        for chunk in re.split(r"(?:(?<!\s)\s+)?[,;]\s*|(?<!\s)\s+and(?=\s)\s*", content):
            # The brand's "!" is not part of the name.
            chunk = re.sub(r"(?<=\w)!", "", chunk).strip()
            if not chunk:
                continue
            # Split off trailing semver-ish version: "WP Rocket 3.17.1.4".
            m = re.match(
                r"^(?P<tech>[A-Za-z][A-Za-z0-9 .+\-]*?)"
                r"(?:(?<!\s)\s+v?(?P<ver>\d+(?:\.\d+){0,3}[A-Za-z0-9.+\-]*))?$",
                chunk,
            )
            if m:
                tech = m.group("tech").strip()
                version = m.group("ver")
            else:
                # Fallback for unanchored chunks like "plugin-name:5.5.6":
                # first whitespace token is the technology, the second a
                # possible version. Catches weird CMS strings.
                parts = chunk.split()
                if not parts:
                    continue
                tech, version = parts[0], (parts[1] if len(parts) > 1 else None)
            if not tech or len(tech) > 80:
                continue
            # A real technology token is a word, not a fragment of a browser
            # user-agent string. Legacy pages authored in Netscape Composer set
            # <meta generator> to the UA ("Mozilla/3.0Gold (Win95; I) [Netscape]"),
            # which the split above shreds into "Mozilla/3.0Gold", "(Win95",
            # "I)", "[Netscape]". Reject anything not letter-led and free of
            # URL/UA punctuation.
            if not re.match(r"^[A-Za-z][A-Za-z0-9.+\- ]*$", tech):
                continue
            tech = _TECH_ALIASES.get(tech.lower(), tech)
            update_entity(
                accum["technologies"], tech.lower(), month,
                {"technology": tech, "version": None},
            )
            if tech.lower() not in _GENERATORS:      # cms_components dates those
                _versioned(accum, month, tech, version)

    for match in TECH_COMMENT_RE.finditer(raw_text):
        tech = match.group(1)
        update_entity(
            accum["technologies"], tech.lower(), month,
            {"technology": tech, "version": None},
        )

    # CMS class/id/asset-path indicators. Scan ONLY DOM attribute values
    # (class, id, href, src) so prose mentioning a CMS name in body text
    # doesn't get tagged as an install signal.
    seen_cms: set[str] = set()
    for node in tree.css("[class], [id], [href], [src]"):
        attrs = node.attributes or {}
        href = attrs.get("href")
        if href and _foreign_link(node, href, domain):
            href = None
        blob = " ".join(
            v for v in (
                attrs.get("class"),
                attrs.get("id"),
                href,
                attrs.get("src"),
            ) if v
        ).lower()
        if not blob:
            continue
        for indicator, tech in CMS_CLASS_INDICATORS.items():
            tech_key = tech.lower()
            if tech_key in seen_cms:
                continue
            if _names_cms(indicator, attrs, href, blob, domain):
                seen_cms.add(tech_key)
                update_entity(
                    accum["technologies"], tech_key, month,
                    {"technology": tech, "version": None},
                )

    seen_techs: set[str] = set()
    for node in tree.css("script[src], link[href]"):
        src = node.attributes.get("src", "") or node.attributes.get("href", "")
        if not src:
            continue
        for tech_name, pattern in SCRIPT_TECH_PATTERNS.items():
            if tech_name.lower() in seen_techs:
                continue
            if pattern.search(src):
                seen_techs.add(tech_name.lower())
                update_entity(
                    accum["technologies"], tech_name.lower(), month,
                    {"technology": tech_name, "version": None},
                )
