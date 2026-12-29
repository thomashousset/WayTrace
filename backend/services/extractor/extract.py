"""Per-page extraction orchestrator.

The categories are declared in the registry (registry.py), which gives
``CATEGORY_EXTRACTORS`` and the order they run. ``extract_page`` builds a
single ``ExtractionContext`` per call and dispatches to each extractor that
is enabled.

To add a category, see registry.py: one module ``<name>_extract.py`` with its
extractor and its ``CATEGORY = CategorySpec(...)``, nothing to add here.
"""
from __future__ import annotations

import bisect
import hashlib
import html as _html_unescape
import json
import math
import re
from bisect import bisect_right
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Callable
from urllib.parse import unquote, urlparse

from loguru import logger
from selectolax.parser import HTMLParser

from . import guards, prefilter
from .declared_links import note_mail_links
from .helpers import (
    first_group,
    national_phone_key,
    email_matches,
    bucket_key,
    is_email_excluded,
    json_decoded,
    json_unescaped,
    limit_nesting,
    normalize_phone,
    owner_label,
    remove_nodes,
    phone_display,
    strip_wayback_artifacts,
    ts_to_month,
    update_entity,
    without_code,
)
from .link_keys import base_of, link_key, object_key, resolve
from .patterns import (
    API_KEY_PATTERNS,
    CF_EMAIL_RE,
    CLOUD_BUCKET_PATTERNS,
    EMAIL_ESCAPED_AT_RE,
    EMAIL_JS_CONCAT_RE,
    EMAIL_OBFUSCATED_AT_RE,
    EMAIL_OBFUSCATION_MARK_RE,
    EMAIL_RE,
    PEM_PRIVATE_KEY_BEGIN_RE,
    PHONE_RE,
    SOCIAL_PATTERNS,
    TRACKER_PATTERNS,
)
from .adsense_extract import extract_adsense_ids
from .comment_credentials import iter_comments, read_comment
from .connstring_extract import _split_userinfo, extract_connection_strings
from .crypto_extract import extract_crypto_addresses
from .favicon_extract import extract_favicons
from .french_business_ids_extract import HOSTS_BY_SIREN, _luhn_ok, extract_french_business_ids, siren_of
from .hidden_fields_extract import extract_hidden_fields
from .hosting_extract import detect_hosting
from .iframe_extract import extract_iframe_sources
from .internal_ips_extract import extract_internal_ips
from .js_urls_extract import extract_js_urls
from .labelled_phones import _LABEL_RE, labelled_phones
from .kept import SHOWN, count_variant, cut, keep_also, merge_kept
from .jsonld_structured_extract import extract_jsonld_structured
from .masked_emails import backwards, masked_emails, unescaped, unmasked
from .meta_info_extract import extract_meta_info, extract_title
from .page_text import PageText, frameless, page_text, quiet_tree
from .outgoing_links_extract import extract_outgoing_links
from .persons_extract import extract_persons
from .postal_text import extract_postal_text
from .secret_values import sha8
from .technologies_extract import extract_technologies
from .verification_extract import extract_verification_tags
from .assets_extract import extract_assets
from .analytics_ids_extract import extract_analytics_ids
from .analytics_ids_extract import _ID_DENYLIST as _TRACKER_ID_DENYLIST, _TEMPLATE_ID_RE
from .cookie_consent_extract import extract_cookie_consent
from .rss_feeds_extract import extract_rss_feeds
from .github_repos_extract import extract_github_repos
from .sitemaps_extract import extract_sitemaps
from .pgp_keys_extract import extract_pgp_keys
from .bug_bounty_extract import extract_bug_bounty_programs
from .captcha_providers_extract import extract_captcha_providers
from .status_pages_extract import extract_status_pages
from .job_boards_extract import extract_job_boards
from .auth_providers_extract import extract_auth_providers
from .support_chat_extract import extract_support_chat
from .email_marketing_extract import extract_email_marketing
from .payment_processors_extract import extract_payment_processors
from .mobile_apps_extract import extract_mobile_apps
from .cdn_accounts_extract import extract_cdn_accounts
from .http_headers_extract import extract_http_headers


# ---------------------------------------------------------------------------
# Context
# ---------------------------------------------------------------------------


@dataclass
class ExtractionContext:
    """Shared state passed to every per-category extractor.

    Holds the parsed document and the accumulator so extractors don't each
    re-parse the HTML or duplicate glue code.
    """
    tree: HTMLParser
    raw_text: str
    visible_text: str
    domain: str
    month: str
    accum: dict
    html: str
    # Original page URL. needed to resolve relative hrefs (e.g. /favicon.ico).
    page_url: str = ""
    # Optional Wayback-captured response headers for the archived page
    # (keys are the real header names, lowercased. the x-archive-orig-
    # prefix has been stripped upstream). Lets subdomain mining on CSP /
    # CORS work even when http_headers hasn't been populated yet.
    response_headers: dict | None = None
    # "script", "robots" or "sitemap" when it is not a page (file_reader.py).
    file: str | None = None
    # What several categories read of the page, computed once by the first
    # that asks (helpers.page_links, prefilter.lowered): name -> value.
    cache: dict = field(default_factory=dict)


# Subdomain regex cache (per-domain, lazy). Bounded: one compiled pattern per
# scanned domain, kept for ever, grew without limit on a long-lived server.
_SUBDOMAIN_RE_CACHE_SIZE = 64

# Origin hostnames built from a customer host kept whole: Akamai, Cloudflare
# origin names and S3 virtual-host buckets. The S3 region part has no hyphen
# inside a piece, so it cannot be split two ways.
_ORIGIN_SUFFIX = (
    r"\.(?:edgesuite\.net|edgekey\.net|akamaized\.net|cdn\.cloudflare\.net"
    r"|s3(?:[.\-][a-z0-9]+)*\.amazonaws\.com)(?![a-zA-Z0-9\-]|\.[a-zA-Z0-9])"
)


@lru_cache(maxsize=_SUBDOMAIN_RE_CACHE_SIZE)
def _get_subdomain_re(domain: str) -> re.Pattern:
    # Whole host, both ends bounded. One label used to be allowed, so
    # a.b.example.fr came out as the made-up b.example.fr; and nothing
    # stopped the match on the right, so shop.example.fr.attacker.net and
    # blog.example.frites.com came out as shop./blog.example.fr. The left
    # guard keeps a match from starting inside a longer name; the right
    # guard refuses a domain that is only the prefix of another one.
    #
    # A dot or hyphen just before is still fine when nothing label-like
    # precedes it: *.api.example.fr (CSP, certificate), "...vpn." or a
    # "-staging." list item. A dot just after is fine before a capital
    # (a sentence glued on: "extranet.example.fr.Pour") and before the
    # CDN/S3 origin names that carry the host whole
    # (static.example.fr.edgesuite.net, assets.example.fr.s3.amazonaws.com).
    pat = re.compile(
        rf"(?:(?<![a-zA-Z0-9\-.])|(?<=(?<![a-zA-Z0-9\-])[.\-]))"
        rf"((?:[a-zA-Z0-9](?:[a-zA-Z0-9\-]{{0,61}}[a-zA-Z0-9])?\.)+{re.escape(domain)})"
        rf"(?:(?![a-zA-Z0-9\-]|\.[a-z0-9])|(?={_ORIGIN_SUFFIX}))"
    )
    # Gated on the domain itself: a page that never names it is not scanned.
    return prefilter.gate(pat)


# ---------------------------------------------------------------------------
# Per-category extractors
# ---------------------------------------------------------------------------


# Asset extensions we never want to enter the endpoints bucket. they
# inflate the list with WebP / woff2 / map noise that buries real paths.
_ENDPOINT_EXT_SKIP = re.compile(
    r"\.(?:png|jpe?g|gif|svg|webp|bmp|ico|woff2?|ttf|otf|eot|map)(?:\?|$)",
    re.IGNORECASE,
)

# Paths that are effectively app routes or API surfaces. Always accept as
# an endpoint even if a shallow substring test would otherwise flag them
# as asset-like (e.g. /wp-json lives under /wp- prefixes).
_ENDPOINT_ALLOWLIST_SUBSTRINGS = (
    "/wp-json/", "/api/", "/rest/", "/graphql", "/v1/", "/v2/", "/v3/",
    "/oauth", "/.well-known/",
)
_ENDPOINT_ALLOWLIST_EXACT = {
    "/admin", "/login", "/logout", "/signin", "/signup", "/register",
    "/auth", "/account", "/dashboard", "/profile",
}
_ENDPOINT_ALLOWLIST_PREFIXES = (
    "/admin/", "/login/", "/auth/", "/signin/", "/signup/",
    "/account/", "/dashboard/", "/profile/",
)
# Dedicated-extractor paths or low-value noise, dropped from both buckets.
_ENDPOINT_DROP_EXACT = {
    "/favicon.ico", "/robots.txt", "/sitemap.xml", "/sitemap_index.xml",
    "/apple-touch-icon.png", "/apple-touch-icon-precomposed.png",
}
# URL-encoded inline SVG placeholders that leak into href attributes.
_SVG_DATAURL_RE = re.compile(r"%3csvg", re.IGNORECASE)


def _is_endpoint_allowlisted(path: str) -> bool:
    if path in _ENDPOINT_ALLOWLIST_EXACT:
        return True
    for sub in _ENDPOINT_ALLOWLIST_SUBSTRINGS:
        if sub in path:
            return True
    for pref in _ENDPOINT_ALLOWLIST_PREFIXES:
        if path.startswith(pref):
            return True
    return False
# Attributes that declare an API / URL on arbitrary elements. htmx uses
# hx-*, Alpine/AngularJS use ng-href, Webflow wires data-href on buttons.
_ENDPOINT_DATA_ATTRS = (
    "data-url", "data-endpoint", "data-api", "data-href", "data-action",
    "data-src", "hx-get", "hx-post", "hx-put", "hx-delete", "hx-patch",
    "ng-href", "formaction",
)
# Inline script path harvester. Matches quoted strings that look like
# absolute paths: e.g. fetch("/api/v1/users"), {url: '/admin/whatever'}.
# Bounded to 200 chars to avoid a runaway match on a base64 blob.
_INLINE_URL_RE = re.compile(
    r"""["'`](/[A-Za-z0-9_\-./]{1,200}(?:\?[^"'`\s]{0,200})?)["'`]"""
)

# A path segment made only of date/time format tokens (YYYY, MM, DD, hh:mm...).
# Used to drop moment.js/dayjs format strings mistaken for endpoints.
_DATE_FORMAT_SEG_RE = re.compile(r"[YMDHhmsSAaZz][YMDHhmsSAaZz:.\-\s]*")


# A path of the Wayback Machine's own: /web/<timestamp>[im_]/... Not /web/
# alone, which a Liferay portal or a Symfony front controller is under.
_WAYBACK_PATH_RE = re.compile(r"/web/\d{1,14}[a-z_]{0,3}/")


def _record_endpoint(ctx: ExtractionContext, raw: str, on_page: bool = False) -> None:
    """Canonicalise and store a path endpoint, diverting assets into the
    dedicated ``assets`` bucket so real app routes don't drown in CSS/JS noise.

    ``on_page``: an address the page leads to (a link, a form, a redirect, a
    frame), read from where the page is, as a browser does: "admin/login.asp"
    there is /admin/login.asp, and "/login" on extranet. is extranet.'s. A
    route on a host other than the domain and www. is known by both
    (``host``): /login on the site and on its extranet are two routes.
    """
    if not raw:
        return
    raw = raw.strip()
    if not raw or raw.startswith(("#", "javascript:", "mailto:", "tel:", "data:", "blob:")):
        return
    # SVG data-url placeholders sometimes leak past the data: prefix filter
    # because some templates URL-encode the leading chars.
    if _SVG_DATAURL_RE.search(raw):
        return
    candidate = (resolve(base_of(ctx), raw) or raw) if on_page and ctx.page_url else raw
    if candidate.startswith("//"):
        candidate = "https:" + candidate
    try:
        parsed = urlparse(candidate)
    except ValueError:
        return
    link_domain = (parsed.hostname or "").lower()
    path = (parsed.path or "/").rstrip("/") or "/"
    # Endpoints are absolute routes. A bare relative token like "museum" from
    # a legacy <a href="museum"> is not a reliable path, so drop it rather than
    # record it as the endpoint "museum".
    if not path.startswith("/"):
        return
    # Drop Wayback self-references.
    if link_domain == "web.archive.org" or _WAYBACK_PATH_RE.match(path):
        return
    # Only record when path-only or same-domain. A dot boundary, not a bare
    # endswith: evilexample.fr is not example.fr, and its /admin/login would
    # otherwise land in the target's admin endpoints.
    if link_domain and not (link_domain == ctx.domain or link_domain.endswith("." + ctx.domain)):
        return
    if len(path) > 256:
        return
    # Hard-drop paths that have their own dedicated extractor.
    if path in _ENDPOINT_DROP_EXACT:
        return
    host = link_domain if link_domain not in ("", ctx.domain, f"www.{ctx.domain}") else ""
    key, where = (f"{host}{path}", {"host": host}) if host else (path, {})

    # Route asset-shaped paths to the `assets` bucket unless an allowlist
    # rule (e.g. /wp-json/, /api/) explicitly promotes them back to endpoints.
    from .assets_extract import classify_asset_path, is_asset_path
    allowlisted = _is_endpoint_allowlisted(path)
    if not allowlisted:
        # A document a link leads to is one of linked_documents, not a file
        # of the site as well.
        if on_page and _DOC_EXTENSIONS.search(path) and is_asset_path(path):
            return
        asset_type = classify_asset_path(path)
        if asset_type is not None:
            update_entity(
                ctx.accum["assets"], key, ctx.month,
                {"path": path, "type": asset_type, **where},
            )
            return
        if is_asset_path(path):
            update_entity(
                ctx.accum["assets"], key, ctx.month,
                {"path": path, "type": classify_asset_path(path) or "other", **where},
            )
            return
        # Legacy suffix filter: drop asset extensions we didn't route above
        # (e.g. .map without a known suffix hit).
        if _ENDPOINT_EXT_SKIP.search(path):
            return
    update_entity(ctx.accum["endpoints"], key, ctx.month, {"path": path, **where})


def _cat_endpoints(ctx: ExtractionContext) -> None:
    """Harvest internal paths from every reasonable DOM source.

    The old implementation only looked at ``<a href>`` and
    ``<form action>``. Modern SPAs declare their API surface in inline
    scripts, htmx attributes, and preload tags. we now sweep all three.
    """
    # <a href>, <area href> (the zones of an image map), <form action> and
    # <frame src>, from where the page is.
    for node in ctx.tree.css("a[href], area[href], frame[src]"):
        _record_endpoint(ctx, node.attributes.get("href") or node.attributes.get("src") or "", on_page=True)
    for node in ctx.tree.css("form[action]"):
        action = (node.attributes.get("action") or "").strip()
        if action and action != "#":
            _record_endpoint(ctx, action, on_page=True)
    # The pages a page of frames shows (_extract_page kept its tree).
    for node in ctx.cache.get("framed_tree", ctx.tree).css("frame[src]"):
        _record_endpoint(ctx, node.attributes.get("src") or "", on_page=True)

    # Asset selectors (link/script/img/media) are handled by extract_assets,
    # so _cat_endpoints no longer double-records them. Real endpoint paths
    # coming from those elements still surface via extract_assets diverting
    # non-asset-looking paths back to the endpoints bucket through
    # _record_endpoint, and manifest-style JSON references are caught below
    # via the meta[refresh] / anchor fallbacks.

    # meta http-equiv=refresh points at a redirect target.
    for node in ctx.tree.css('meta[http-equiv="refresh"]'):
        content = node.attributes.get("content") or ""
        m = re.search(r"url\s*=\s*([^;]+)", content, re.IGNORECASE)
        if m:
            _record_endpoint(ctx, m.group(1).strip().strip("'\""), on_page=True)

    # data-*/htmx attributes on arbitrary elements.
    for node in ctx.tree.css("*"):
        attrs = node.attributes or {}
        for key in _ENDPOINT_DATA_ATTRS:
            if key in attrs:
                _record_endpoint(ctx, attrs.get(key) or "")

    # Inline <script> content. SPA API surface. Cap per-script body
    # size (200 KB) so a giant minified bundle doesn't dominate regex time.
    for node in ctx.tree.css("script"):
        if node.attributes.get("src"):
            continue  # external scripts → <script src> branch above
        body = node.text() or ""
        if len(body) > 200_000:
            continue
        body = json_unescaped(body)
        for m in _INLINE_URL_RE.finditer(body):
            cand = m.group(1)
            # Date/time format strings ("/YYYY/MM/DD", "/DD/MM/YYYY hh:mm") are a
            # classic false positive from moment.js/dayjs config in inline JS.
            # Skip when every path segment is only date-format tokens.
            path_part = cand.split("?", 1)[0]
            segs = [s for s in path_part.split("/") if s]
            if segs and all(_DATE_FORMAT_SEG_RE.fullmatch(s) for s in segs):
                continue
            _record_endpoint(ctx, cand)


# A narrow TLD whitelist applied only to the bracketed-obfuscation branch;
# otherwise English prose like "below", "inside", "above" matches the
# reassembler. Expand if a real email with an unlisted TLD gets missed.
_OBFUSCATED_EMAIL_TLD_WHITELIST = frozenset({
    "com", "org", "net", "io", "co", "ai", "app", "dev", "fr", "de", "es",
    "it", "uk", "us", "ca", "eu", "gov", "edu", "mil", "info", "biz", "me",
    "tv", "cc", "be", "nl", "pl", "pt", "se", "no", "fi", "dk", "ch", "at",
    "cz", "ro", "jp", "cn", "kr", "in", "br", "mx", "ar", "au", "nz",
    "tech", "cloud", "xyz", "site", "online", "store", "shop",
})


def _decode_cloudflare_email(hex_str: str) -> str | None:
    """Reverse Cloudflare's email-protection XOR obfuscation.

    The payload format: the first byte of the hex blob is the XOR key,
    remaining bytes hold the XOR'd email. Return ``None`` if the result
    isn't a plausible email so we don't emit garbage.
    """
    try:
        raw = bytes.fromhex(hex_str)
    except ValueError:
        return None
    if len(raw) < 2:
        return None
    key = raw[0]
    try:
        out = "".join(chr(c ^ key) for c in raw[1:])
    except ValueError:
        return None
    return out if EMAIL_RE.fullmatch(out) else None


# JSON-encoded HTML (e.g. window.__INITIAL_STATE__) escapes `<` and `>`
# as `\u003c` / `\u003e`. When the email regex matches inside that text
# the local-part can pick up a stray `u003e` prefix from a preceding
# `</a>` escape. Reject local-parts that start with that pattern.
_EMAIL_JSON_ESCAPE_LEAK_RE = re.compile(r"^u00[0-9a-f]{2}", re.IGNORECASE)


_LOCAL_PART_CHARS = frozenset(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._%+-"
)


def _whole_emails(txt: str):
    """EMAIL_RE matches, minus the tails of over-long local parts.

    EMAIL_RE caps the local part at 64 characters so it cannot rescan long
    runs. On a longer local part it then starts later, inside the run, and
    returns a plausible-looking address made of its last words, one nobody
    ever wrote. Such a match is preceded, within the same run, by a word
    character; a genuine one is preceded only by punctuation (`--foo@x.com`).
    """
    for m in email_matches(txt):
        start = j = m.start()
        while j > 0 and txt[j - 1] in _LOCAL_PART_CHARS:
            j -= 1
        if any(c.isalnum() or c == "_" for c in txt[j:start]):
            continue
        yield m


# How far back a URL's "://" is looked for before an address-shaped match.
_URL_USERINFO_LOOKBACK = 300
_URL_RUN_END = frozenset("\"'<>`")
# jdbc:oracle:thin:crm/ just before, with the start of the password when it
# has a character an address does not ("Pa$$w0rd"): the password of an Oracle
# login.
_ORACLE_LOGIN_RE = re.compile(r"jdbc:oracle:(?:thin|oci8?):[A-Za-z0-9_$#.\-]{1,60}/[^\s\"'<>@/`]{0,120}", re.IGNORECASE)


def _in_url_userinfo(txt: str, start: int, address: str) -> bool:
    """True when the address-shaped text at *start* is the ``user:password@``
    part of a URL.

    ``https://deploy:S3cret@staging.acme.fr/`` and
    ``mysql://root:S3cret@db.acme.fr/prod`` both read as the mailbox
    ``s3cret@...``: the password came out, lowercased, as an email address.
    So did the password of an Oracle login, ``jdbc:oracle:thin:crm/S3cret@db``.
    The URL is rebuilt from its ``://`` to the end of the match and split the
    way the connection-string masker splits it; the match is a credential when
    its ``@`` is the one that closes the userinfo, or stands before it.
    ``mailto://`` is the one scheme whose authority really is a mailbox.
    """
    look = json_unescaped(txt[max(0, start - _URL_USERINFO_LOOKBACK):start])
    oracle = look.lower().rfind("jdbc:oracle:")
    if oracle != -1 and _ORACLE_LOGIN_RE.fullmatch(look, oracle):
        return True
    i = look.rfind("://")
    if i == -1:
        return False
    for ch in look[i + 3:]:
        if ch in _URL_RUN_END or ch.isspace():
            return False
    if look[:i].lower().endswith("mailto"):
        return False
    parts = _split_userinfo("x" + look[i:] + address)
    if parts is None:
        return False
    userinfo_at = len(parts[0]) + len(parts[1])
    return 1 + len(look) - i + address.index("@") <= userinfo_at


_SAMPLE_EMAIL_RE = re.compile(r"placeholder\s{0,3}=\s{0,3}(?:\"[^\"@<>]{1,60}@[^\"<>]{3,80}\"|'[^'@<>]{1,60}@[^'<>]{3,80}')", re.IGNORECASE)


def _sample_emails(text: str) -> set[str]:
    """The addresses a page only gives as the example of a form field."""
    fields = [m.group() for m in _SAMPLE_EMAIL_RE.finditer(text)]
    found = {m.group().lower() for field in set(fields) for m in email_matches(field)}
    if not found:
        return found
    low, shown = prefilter.lowered(text), "\n".join(fields).lower()
    return {address for address in list(found)[:50] if low.count(address) == shown.count(address)}


def _decoded(ctx: ExtractionContext) -> str:
    """The text of the page to read names and addresses in (json_decoded),
    decoded once for the categories that do."""
    text = ctx.cache.get("json_decoded")
    if text is None:
        text = ctx.cache["json_decoded"] = json_decoded(ctx.raw_text)
    return text


def _cat_emails(ctx: ExtractionContext) -> None:
    """Extract emails from raw HTML + three obfuscation variants commonly
    seen on WP/Drupal/Cloudflare pages.

    Branches:
      1. Plain EMAIL_RE on raw_text (covers mailto:, inline, JSON-LD).
      2. html.unescape the raw_text to catch ``foo&#64;bar.com`` and
         ``&#x40;`` numeric entities, re-run EMAIL_RE.
      3. CF_EMAIL_RE hits ``<a data-cfemail="…">``. XOR-decode.
      4. EMAIL_OBFUSCATED_AT_RE matches ``foo [at] bar [dot] com``-style
         textual dodges; reassemble and re-validate with EMAIL_RE so
         prose never emits noise.
      5. EMAIL_JS_CONCAT_RE catches ``"foo" + "@" + "bar.com"``.
    """
    seen: set[str] = set()

    # The sample values of a form ("nom@domaine.fr") are nobody's address.
    samples = _sample_emails(ctx.raw_text)

    def _emit(email: str) -> None:
        email = unmasked(email).lower()
        if email in samples:
            return
        local = email.split("@", 1)[0]
        if _EMAIL_JSON_ESCAPE_LEAK_RE.match(local):
            return
        if email in seen:
            return
        seen.add(email)
        if not is_email_excluded(email):
            update_entity(ctx.accum["emails"], email, ctx.month, {"value": email})

    # Written backwards, an address can read as another one.
    turned = backwards(ctx)
    mirrors = {address[::-1] for address in turned}
    for address in turned:
        _emit(address)
    # 1 + 2: plain + entity-decoded pass (the same text on a page without
    # one), the escapes of a string undone: "\ncontact@" is contact@.
    text = _decoded(ctx)
    decoded_page = _html_unescape.unescape(text)
    for txt in (text,) if decoded_page == text else (text, decoded_page):
        for m in _whole_emails(txt):
            if m.group().lower() in mirrors or _in_url_userinfo(txt, m.start(), m.group()):
                continue
            _emit(unescaped(txt, m.start(), m.group()))
    # 3: Cloudflare
    for m in CF_EMAIL_RE.finditer(ctx.raw_text):
        decoded = _decode_cloudflare_email(m.group(1) or m.group(2))
        if decoded:
            _emit(decoded)
    # 3b: an "@" written as %40, \u0040 or \x40 (mailto links, JSON). The
    # escapes are decoded on a copy and only the addresses that hold such an
    # escape are taken from it.
    if EMAIL_ESCAPED_AT_RE.search(text):
        decoded_text = EMAIL_ESCAPED_AT_RE.sub("@", text)
        decoded_text = re.sub(r"%2[eE]|\\u002[eE]|\\x2[eE]", ".", decoded_text)
        for m in _whole_emails(decoded_text):
            if m.group() not in text and not _in_url_userinfo(decoded_text, m.start(), m.group()):
                _emit(m.group())
    # 4: [at]/[dot] textual obfuscation. scan visible_text only to reduce
    # FPs on raw HTML attributes. Additionally require the reassembled
    # TLD to be in a short public-suffix list so English prose like
    # "click [at] the [dot] below" doesn't register as click@the.below.
    marked = EMAIL_OBFUSCATION_MARK_RE.search(ctx.visible_text)
    for m in EMAIL_OBFUSCATED_AT_RE.finditer(ctx.visible_text) if marked else ():
        tld = m.group(3).lower()
        if tld not in _OBFUSCATED_EMAIL_TLD_WHITELIST:
            continue
        candidate = f"{m.group(1)}@{m.group(2)}.{tld}"
        if EMAIL_RE.fullmatch(candidate):
            _emit(candidate)
    # 5: JS concatenation
    for m in EMAIL_JS_CONCAT_RE.finditer(ctx.raw_text):
        _emit(f"{m.group(1)}@{m.group(2)}")
    # 6: what a page hides in words, tags, attributes or scripts.
    for address in masked_emails(ctx, seen, _in_url_userinfo):
        _emit(address)
    # The names these addresses spell are looked for in the text.
    ctx.cache["emails"] = seen
    note_mail_links(ctx)


# Raw regex rejections for the visible-text phone regex. Each pattern
# matches a specific false-positive family (dates, IPs, GPS, salaries,
# version numbers, CSS pixels, year-prefixed IDs).
_PHONE_REJECT_PATTERNS = [
    re.compile(r"^\d{4}[-/.]\d{2}[-/.]\d{2}$"),       # YYYY-MM-DD dates (whole)
    re.compile(r"^(19|20)\d{6}$"),                     # YYYYMMDD digit-only dates
    re.compile(r"^\d{1,3}\.\d{1,3}\.\d{1,3}"),         # IP / semver prefix
    re.compile(r"^\d+\.\d+\.\d+"),                      # version numbers
    re.compile(r"^\d{7,}$"),                            # long bare digit sequences
    re.compile(r"^\d+px"),                              # CSS pixel values
    re.compile(r"(?<!\d)\d+\.\d{3,}"),                  # GPS decimal degrees
    re.compile(r"\d[\s,]*000"),                         # salary/price ranges
    re.compile(r"^20\d{2}[-/]\d{3,}$"),                # year-prefixed IDs
]

# Keywords that, when present within a small window before a phone-like
# match, turn it from a coincidence into a signal. Branch 3 of PHONE_RE
# (two-digit groups joined by separators) is noisy on technical pages -
# port ranges, RFC numbers, dash-joined identifiers. so we demand a
# near-by keyword to accept it. International-prefix matches (leading "+")
# and paren-area-code matches already carry enough signal on their own.
# French additions (joindre, appeler, ligne, accueil, standard, num[ée]ro)
# catch natural prose around French contact pages where the literal
# "téléphone" rarely appears within the preceding window.
# "au" alone used to be a keyword ("nous joindre au 01..."), so in "du 01 02
# 2020 au 03 04 2021" the second date was a phone. The verbs that open such a
# phrase are keywords themselves.
_PHONE_CONTEXT_KEYWORDS = re.compile(
    r"(?:phone|tel(?:ephone)?|t[ée]l(?:[ée]phone)?|fax|call|mobile|"
    r"whatsapp|viber|contact|hotline|numero|num[ée]ro|"
    r"joindre|appel(?:er|ez)?|compos(?:er|ez)|ligne|accueil|standard|"
    r"n[°o]\s*(?:vert|azur|indigo)|"
    r"nous\s+(?:joindre|appeler|contacter))",
    re.IGNORECASE,
)
_PHONE_CONTEXT_WINDOW = 80

# data-* attributes commonly used to wire phone numbers into JS widgets
# (click-to-call buttons, masked dial-out, analytics).
_PHONE_DATA_ATTRS = ("data-phone", "data-tel", "data-telephone", "data-mobile")

# Keys inside JSON blobs (any <script>, not just JSON-LD) that carry
# phone numbers. Schema.org uses "telephone"; many CRMs use "phone" /
# "phoneNumber"; widgets nest under "tel" / "mobile".
_PHONE_JSON_KEYS = ("telephone", "phone", "phonenumber", "tel", "mobile")

# Match a JSON-style key/value pair like "telephone":"+33 1 …".
# The value is captured raw so the phone validators can normalise it;
# bounded to 6-40 chars so we don't drag in unrelated long strings.
_PHONE_JSON_KV_RE = re.compile(
    r"""["']({keys})["']\s*:\s*["']([^"']{{6,40}})["']""".format(
        keys="|".join(_PHONE_JSON_KEYS),
    ),
    re.IGNORECASE,
)

# A French phone, post-normalization. Accepts +33/0033/0 prefix, second
# digit 1-7 or 9 (skips 08 premium and the impossible 00), 10 total
# national digits. Used as a strong-signal validator when no keyword is
# nearby.
_FR_PHONE_DIGITS_RE = re.compile(r"^(?:\+?33|0)[1-79]\d{8}$")


# A French number, the way the French write it: 01 42 68 53 00, 01.42.68.53.00,
# 01-42-68-53-00, 01/42/68/53/00, 0142685300, +33 1 42 68 53 00,
# +33 (0)1 42 68 53 00, 0033 1 42 68 53 00, (+33) 1 42 68 53 00, 00 33 1 42
# 68 53 00, (0)1 42 68 53 00. The national part is either
# bare or separated between every pair: "01 02 2020" cannot be read as
# 01 02 20 20. It runs before the generic pattern, which knew none of the
# dotted forms (every match holding a dot was dropped as a decimal), read
# the "(0)" form as its last eight digits, and needs separators.
_FR_PHONE_RE = re.compile(
    r"(?<![\w.,+/\-])"
    r"(?P<prefix>(?:\(?(?:\+|00\s?)33\)?|\(33\))[\s.\-]?(?:\(0\)[\s.\-]?)?|(?<!\d )\(0\)\s?|0)"
    r"[1-9](?P<sep>\d{8}|(?:[\s.\-/]\d{2}){4})"
    r"(?!\d|[.\-/]\d)"
)
# Freephone and shared-cost numbers written in threes or in pairs: 0 800 123
# 456, 0 800 12 34 56.
_FR_SPECIAL_PHONE_RE = re.compile(
    r"(?<![\w.,+/\-])0\s?8\d{2}(?:(?:[\s.]\d{3}){2}|(?:[\s.]\d{2}){3})(?!\d|[.\-/]\d)")
# Another country's number with its trunk "(0)", +32 (0)2 555 01 02: read
# whole, or the generic pattern keeps its tail as a second number.
_TRUNK_ZERO_PHONE_RE = re.compile(
    r"(?<![\w.,+/\-])(?:\+|00\s?)(?!33)[1-9]\d{0,2}[\s.\-]?\(0\)[\s.\-]?[1-9](?:[\s.\-]?\d){6,10}(?!\d|[.\-/]\d)")

# A dotted number other than French is kept in one shape only, the North
# American 800.555.1234, and next to a keyword: elsewhere dots are decimals.
_DOTTED_NANP_RE = re.compile(r"^\(?[2-9]\d{2}\)?\.[2-9]\d{2}\.\d{4}$")

# Rejected whatever the keyword around them.
_PHONE_NEVER_RE = (
    # A date: 03 04 2021, 12-05-2021, 2021/05/12, 2023-45-678901 (an order).
    re.compile(r"^\d{2}[\s\-/.]\d{2}[\s\-/.](?:19|20)\d{2}$"),
    re.compile(r"^(?:19|20)\d{2}[\s\-/.]\d{1,2}[\s\-/.]"),
    # Years: "mobile first since 2012 2013", archives 2021 2020 2019.
    re.compile(r"^(?:19|20)\d{2}(?:[\s\-/.](?:19|20)\d{2})+$"),
    # No country code starts +0, and a North American area code never starts
    # with 0 or 1: "+10 20 30 40 points" is a score.
    re.compile(r"^\+(?:0|1[\s\-.]?\(?[01])"),
)
# Identifiers that precede a number: SIREN, SIRET, VAT, company register.
# "Immatriculée au Registre du Commerce et des Sociétés de Quimper sous le
# numéro 512 340 084" puts the number far from the words.
_BUSINESS_ID_CONTEXT_RE = re.compile(
    r"\b(?:SIRE[NT]|R\.?\s?C\.?\s?S\.?|TVA|VAT|APE|NAF|capital|registre du commerce|immatricul\w{1,4}|inscrite?)\b",
    re.IGNORECASE)
_BUSINESS_ID_WINDOW = 90
# Eleven digits: FR 71 512 340 084, a VAT number; 53 35 08765 35 after
# "déclaration d'activité", the number of a training body.
_VAT_START_RE = re.compile(r"\bFR[\s.]?$")
_TRAINING_ID_RE = re.compile(r"d\wclaration d['’ ]activit\w", re.IGNORECASE)
# "Königstraße 12 70173 Stuttgart", "8 mai 1945 38100 Grenoble": a house
# number or a year, then a postal code.
_HOUSE_THEN_CODE_RE = re.compile(r"^[1-9]\d{0,3}\s\d{5}$")
# "Capital de 10 069 020 €": a sum.
_MONEY_AFTER_RE = re.compile(r"\s{0,3}(?:€|euros?\b|EUR\b)", re.IGNORECASE)


def _counts_up(raw: str) -> bool:
    """36 38 40 42 44: sizes, or any list that counts by one step."""
    groups = raw.split()
    if len(groups) < 4 or any(len(g) != 2 or not g.isdigit() for g in groups):
        return False
    steps = {int(b) - int(a) for a, b in zip(groups, groups[1:])}
    return len(steps) == 1 and 0 not in steps


def _placeholder_phone(digits: str) -> bool:
    """01 23 45 67 89, 06 12 34 56 78, 1234567, 00 00 00 00 00: the numbers
    a template prints. A counting run of seven or a digit eight times."""
    if digits.startswith(("0102030405", "102030405")):
        return True
    run = up = 1
    for a, b in zip(digits, digits[1:]):
        run = run + 1 if a == b else 1
        up = up + 1 if int(b) == int(a) + 1 else 1
        if run >= 8 or up >= 7:
            return True
    return False


def _looks_like_business_id(text: str, start: int, digits: str) -> bool:
    """A SIREN or SIRET printed after its name ("RCS Nîmes B 732 829 320") is
    not a phone, though it has a phone's shape."""
    if len(digits) == 11:
        return "1" <= text[start:start + 1] <= "9" and bool(
            _VAT_START_RE.search(text[max(0, start - 4):start])
            or _TRAINING_ID_RE.search(text, max(0, start - 120), start))
    if len(digits) not in (9, 14):
        return False
    if not _BUSINESS_ID_CONTEXT_RE.search(text, max(0, start - _BUSINESS_ID_WINDOW), start):
        return False
    return _luhn_ok(digits)


def _has_phone_context(text: str, match_start: int) -> bool:
    window_start = max(0, match_start - _PHONE_CONTEXT_WINDOW)
    return bool(_PHONE_CONTEXT_KEYWORDS.search(text[window_start:match_start]))


def _is_valid_french_phone(digits_only: str) -> bool:
    """True for plausibly-real French national/international numbers.

    Strict gate: 10 national digits starting 0[1-79], or +33 then [1-79]
    plus eight digits. Rejects 0[08]xxx (00 = malformed; 08 = premium /
    often noise), and everything outside the 10-digit French dial plan.
    """
    return bool(_FR_PHONE_DIGITS_RE.fullmatch(digits_only))


# What a phone written in an attribute or a JSON value may hold besides its
# digits. Anything else (letters, "_", "h" between two digits) means the value
# is something else that holds digits: "9h00 - 18h00 lundi", "field_5f3c1a9",
# "Contactez-nous au 12345678 poste".
_PHONE_EXTENSION_RE = re.compile(r"(?<!\s)\s*(?:ext\.?|x|poste)\s*\d{1,5}$", re.IGNORECASE)
_PHONE_FOREIGN_CHAR_RE = re.compile(r"[^\d\s.\-()+/]")


def _phone_key(ctx: ExtractionContext, raw: str, digits_only: str) -> str:
    """The key of a number read on this page: helpers.national_phone_key, with
    the language the page declares."""
    if "lang" not in ctx.cache:
        root = ctx.tree.css_first("html")
        ctx.cache["lang"] = (root.attributes.get("lang") if root else "") or ""
    key = national_phone_key(digits_only, raw, ctx.domain, ctx.cache["lang"])
    # One number of the page, one key: "01 42 68 53 00" and tel:0142685300 on
    # a page in German keep the key the number got first.
    known = ctx.cache.get("phones", {}).get(key[-8:])
    if known and known[-9:] == key[-9:] and {known[:-9], key[:-9]} == {"0", "33"}:
        return known
    return key


def _keep_phone(ctx: ExtractionContext, raw: str, normalized: str, key: str) -> None:
    ctx.cache.setdefault("phones", {}).setdefault(key[-8:], key)
    update_entity(
        ctx.accum["phones"], key, ctx.month,
        {
            "raw": raw, "normalized": normalized,
            "value": phone_display(key, normalized),
        },
    )


def _emit_phone(ctx: ExtractionContext, raw: str) -> None:
    """Validate then accumulate a phone candidate from any source."""
    raw = (raw or "").strip()
    if not raw:
        return
    # The extension is not part of the number ("... poste 12").
    raw = _PHONE_EXTENSION_RE.sub("", raw).strip()
    if not raw or _PHONE_FOREIGN_CHAR_RE.search(raw):
        return
    normalized = normalize_phone(raw)
    digits_only = re.sub(r"[^\d]", "", normalized)
    if len(digits_only) < 7 or len(digits_only) > 15:
        return
    if _placeholder_phone(digits_only) or any(p.search(raw) for p in _PHONE_NEVER_RE):
        return
    _keep_phone(ctx, raw, normalized, _phone_key(ctx, raw, digits_only))


def _cat_phones(ctx: ExtractionContext) -> None:
    # Visible-text scan: strip JS/CSS/SVG so coords/rgba/parking-page
    # blobs never reach the regex. ctx.visible_text comes from the shared
    # tree.text() which walks every text node, including noise tags.
    text = quiet_tree(ctx).text(separator=" ")
    # What a label introduces is read whole, "(0221) 47 10 02 - 30"; the
    # generic pattern stops at the dash, on a number that is not one.
    page = page_text(ctx)
    labelled = [(raw, re.sub(r"\D", "", normalize_phone(raw))) for raw in labelled_phones(page.text, page.tables)]
    beginnings = {digits[:n] for _raw, digits in labelled for n in range(max(7, len(digits) - 4), len(digits))}

    def _record(raw: str) -> None:
        normalized = normalize_phone(raw)
        _keep_phone(ctx, raw, normalized, _phone_key(ctx, raw, re.sub(r"[^\d]", "", normalized)))

    # French numbers first, in every way they are written; the generic
    # pattern below skips what they already cover.
    taken: list[tuple[int, int]] = []
    for pattern in (_FR_PHONE_RE, _FR_SPECIAL_PHONE_RE):
        for match in pattern.finditer(text):
            raw = match.group()
            digits_only = re.sub(r"[^\d]", "", normalize_phone(raw))
            if _placeholder_phone(digits_only[-9:]) or _looks_like_business_id(text, match.start(), digits_only):
                continue
            # A bare 0142685300, or an 08 number, is also the shape of an
            # identifier: it needs a keyword. The other forms carry their own
            # signal (separators, or the +33 prefix).
            groups = match.groupdict()
            national = re.sub(r"[^\d]", "", raw)[-9:]
            separated = pattern is _FR_SPECIAL_PHONE_RE or not (groups.get("sep") or "").isdigit()
            prefixed = (groups.get("prefix") or "0") != "0"
            strong = (separated or prefixed) and national[0] != "8"
            if not strong and not _has_phone_context(text, match.start()):
                continue
            taken.append(match.span())
            _record(raw)
    for match in _TRUNK_ZERO_PHONE_RE.finditer(text):
        taken.append(match.span())
        _record(match.group())

    taken.sort()
    taken_starts = [a for a, _b in taken]
    for match in PHONE_RE.finditer(text):
        raw = match.group().strip()
        # Spans already read as French numbers do not overlap one another:
        # the one that starts last before this match's end is the only one
        # that can cover it.
        i = bisect.bisect_left(taken_starts, match.end()) - 1
        if i >= 0 and taken[i][1] > match.start():
            continue
        normalized = normalize_phone(raw)
        digits_only = re.sub(r"[^\d]", "", normalized)
        if len(digits_only) < 7 or len(digits_only) > 15:
            continue
        if any(p.search(raw) for p in _PHONE_NEVER_RE) or _placeholder_phone(digits_only) or digits_only in beginnings:
            continue
        if "." in raw:
            # Any string containing a decimal point (prices, floats, CSS,
            # versions) is dropped, except the North American dotted form
            # next to a keyword. French dotted numbers were read above.
            if _DOTTED_NANP_RE.match(raw) and _has_phone_context(text, match.start()):
                _record(raw)
            continue
        if any(p.match(raw) or p.search(raw) for p in _PHONE_REJECT_PATTERNS):
            continue
        before = text[max(0, match.start() - 3):match.start()]
        # "C+11 14 17 20": a "+" glued to a word is not a country code.
        # "030 / 123 45 67": the area code sits before a slash this pattern
        # cannot read; the tail alone is a wrong number.
        if (raw.startswith("+") and before[-1:].isalnum()) or before.rstrip().endswith("/"):
            continue
        if _looks_like_business_id(text, match.start(), digits_only) or _counts_up(raw):
            continue
        if ((_HOUSE_THEN_CODE_RE.match(raw) and not _LABEL_RE.search(text[max(0, match.start() - 45):match.start()]))
                or _MONEY_AFTER_RE.match(text, match.end())):
            continue
        # Accept unconditionally if the match carries its own signal
        # (international prefix, parenthesised area code, or a strict
        # French-shape match); otherwise require a phone-ish keyword in
        # the preceding window.
        has_signal = (
            raw.startswith("+")
            or "(" in raw
            or _is_valid_french_phone(digits_only)
        )
        if not has_signal and not _has_phone_context(text, match.start()):
            continue
        _keep_phone(ctx, raw, normalized, _phone_key(ctx, raw, digits_only))

    # Phones from <a href="tel:..."> always count. the scheme itself is
    # explicit intent.
    for node in ctx.tree.css('a[href^="tel:"]'):
        href = node.attributes.get("href", "")
        # tel:+33%201%2042... : the %20 used to become digits of the number.
        _emit_phone(ctx, unquote(href[4:]))

    # data-phone / data-tel / data-telephone / data-mobile. explicit
    # intent on any element (commonly buttons / spans wired to click-to-
    # call JS handlers).
    for attr in _PHONE_DATA_ATTRS:
        for node in ctx.tree.css(f"[{attr}]"):
            value = node.attributes.get(attr) or ""
            _emit_phone(ctx, value)

    # JSON-blob phone keys inside ANY <script> (not just JSON-LD): CRM
    # widgets, hydration payloads, wp-block-data, inline window.* config
    # blobs that carry "telephone":"…" / "phone":"…". The key whitelist
    # keeps this from harvesting arbitrary strings.
    for node in ctx.tree.css("script"):
        body = guards.regex_text(node.text() or "")
        if not body:
            continue
        # Cheap pre-check on potentially large script bodies before the
        # full regex pass.
        lower = body.lower()
        if not any(k in lower for k in _PHONE_JSON_KEYS):
            continue
        for m in _PHONE_JSON_KV_RE.finditer(body):
            _emit_phone(ctx, m.group(2))

    # Numbers behind a label or in a column headed "Phone", in the groupings
    # the patterns above do not know. One already read keeps its form.
    for raw, digits in labelled:
        normalized = normalize_phone(raw)
        if (digits[-8:] in ctx.cache.get("phones", ()) or _placeholder_phone(digits) or _placeholder_phone(digits[1:])
                or any(p.search(raw) for p in _PHONE_NEVER_RE)):
            continue
        _keep_phone(ctx, raw, normalized, digits)


def _record_subdomain(ctx: ExtractionContext, raw_sub: str, source: str) -> None:
    """Normalise and store a subdomain candidate with a provenance label.

    Called for *structured* sources (DOM attrs, headers, snapshot URLs).
    The hex-prefix trim in the raw-text branch is deliberately NOT applied
    here because ``api`` / ``cdn`` / ``dev`` / ``fr`` would all be
    mis-classified as hex prefixes and truncated.
    """
    sub = (raw_sub or "").lower().strip().rstrip(".")
    if not sub or sub == ctx.domain or sub == f"www.{ctx.domain}":
        return
    if not sub.endswith("." + ctx.domain):
        return
    # Reject any host containing a non-LDH (letter / digit / hyphen / dot)
    # character. guards against IDN homographs (xn--… is allowed because
    # it is plain ASCII; raw unicode is not) and stray punctuation captured
    # by upstream parsers.
    if not re.fullmatch(r"[a-z0-9.-]+", sub):
        return
    label = sub.split(".", 1)[0]
    if not label or label.startswith("-") or label.endswith("-"):
        return
    # Canonical key strips a leading "www." so we don't store both
    # ``www.foo.bar`` and ``foo.bar`` as separate subdomains. Keep the
    # original sub in the metadata so the user can see if the www variant
    # was actually observed.
    canonical = sub[4:] if sub.startswith("www.") and sub != f"www.{ctx.domain}" else sub
    if canonical == ctx.domain:
        return
    update_entity(
        ctx.accum["subdomains"], canonical, ctx.month,
        {"value": canonical, "source": source},
    )


def _record_subdomain_from_url(
    ctx: ExtractionContext, raw_url: str, source: str
) -> None:
    """Extract the hostname from a URL string and record it as a subdomain.

    Handles scheme-relative ``//host/path`` URLs and silently ignores
    malformed inputs. Used by the DOM-attr, JSON-LD and snapshot-URL
    mining branches.
    """
    if not raw_url:
        return
    candidate = raw_url.strip()
    if not candidate or candidate.startswith(("#", "mailto:", "tel:", "javascript:", "data:", "blob:")):
        return
    if candidate.startswith("//"):
        candidate = "https:" + candidate
    try:
        host = urlparse(candidate).hostname or ""
    except ValueError:
        return
    if host:
        _record_subdomain(ctx, host, source)


# DOM attribute selectors swept for same-owner subdomain hostnames. We
# intentionally include <a href> here even though _cat_endpoints already
# touches it. the goal is hostname extraction, not path bucketing, and
# the two registries are independent.
_SUBDOMAIN_HOST_SELECTORS = (
    ("a[href]", "href"),
    ("img[src]", "src"),
    ("script[src]", "src"),
    ("link[href]", "href"),
    ("iframe[src]", "src"),
    ("source[src]", "src"),
    ("video[src]", "src"),
    ("audio[src]", "src"),
    ("embed[src]", "src"),
    ("object[data]", "data"),
    ("form[action]", "action"),
)
# srcset is multi-URL. handled separately because it needs comma-splitting
# and the URL is the first whitespace-separated token of each entry.
_SUBDOMAIN_SRCSET_SELECTORS = ("img[srcset]", "source[srcset]")
# JSON-LD keys whose values are URLs we should mine for subdomains. Lower-
# cased to match keys case-insensitively.
_JSONLD_URL_KEYS = {"url", "sameas", "@id", "logo", "image", "thumbnailurl", "contenturl"}


# Headers whose values commonly list additional same-owner subdomains:
# CSP enumerates approved script/connect/img origins, CORS lists allowed
# origins, Permissions-Policy delegates features to specific origins,
# Link: rel=preload/preconnect references first-party CDN hosts, Via
# may mention proxy/front-door subdomains.
_HEADER_SUBDOMAIN_SOURCES = (
    "content-security-policy",
    "content-security-policy-report-only",
    "access-control-allow-origin",
    "permissions-policy",
    "feature-policy",
    "link",
    "via",
)


def _cat_subdomains(ctx: ExtractionContext) -> None:
    """Harvest subdomains from five sources:

    1. The page text via the per-domain regex (original behaviour;
       includes inline JS strings like ``"url":"https://api.x.com/…"``).
    2. DOM attribute hostnames. ``<a href>``, ``<img src>``,
       ``<script src>``, ``<link href>``, ``<iframe src>``, srcset, etc.
       The regex anchors on the apex domain so this branch never picks
       up foreign hosts.
    3. JSON-LD ``url`` / ``sameAs`` / ``@id`` / ``logo`` / ``image``
       fields. many sites declare canonical URLs on additional same-
       owner hosts here.
    4. ``<link rel="dns-prefetch|preconnect|preload|prerender">`` -
       site-author-declared same-owner hosts, high confidence.
    5. HTTP response headers exposed by Wayback (x-archive-orig-*):
       Content-Security-Policy, CORS, Permissions-Policy, Link, Via.

    The CDX snapshot URLs themselves are mined separately at finalize time
    (see ``finalize._mine_subdomains_from_snapshot_urls``) because pages
    whose scrape failed (html=None) never reach this function.
    """
    subdomain_re = _get_subdomain_re(ctx.domain)
    # "\nwww.acme.example", "\u002Fapi.acme.example": the escapes of a string undone.
    raw_text = _decoded(ctx)

    # 1. Text-based extraction (preserves original FP guards). Inline JS
    # strings like '"url":"https://api.x.com/v2"' fall out of this branch
    # because the regex matches anywhere in the document body.
    for match in subdomain_re.finditer(raw_text):
        sub = match.group(0).lower()
        if sub == ctx.domain or sub == f"www.{ctx.domain}":
            continue
        idx = match.start()
        # Skip URL-percent-encoded fragments. The regex starts on the
        # alnum char immediately AFTER the '%' (e.g. matches "2Fwww.acme.io"
        # inside "%2Fwww.acme.io"), so the previous character is the '%'
        # itself. The original guard checked two chars back, which never
        # fired in real captures.
        if idx >= 1 and raw_text[idx - 1] == "%":
            continue
        # Legacy hex-prefix trim. handles backslash-x escape leftovers
        # like "\\x32Fwww.acme.io" where the regex caught a tail. Apply
        # only when the preceding character looks like an encoding artefact
        # (backslash or another hex digit). Otherwise plain labels like
        # 'api', 'cdn', 'dev', 'fr' would all get amputated to 'pi', 'dn',
        # 'v', 'r'.
        prev = raw_text[idx - 1] if idx >= 1 else ""
        # A doubled backslash opens a Windows share (\\fs01.ad.acme.fr),
        # whose first label is a name, not an escape tail.
        unc = raw_text[idx - 2:idx] == "\\\\"
        if not unc and (prev == "\\" or (prev and prev.lower() in "0123456789abcdef")):
            if re.match(r"^[0-9a-f]{1,2}[a-z]", sub):
                clean = re.sub(r"^[0-9a-f]{1,2}", "", sub)
                if clean and clean[0] != ".":
                    sub = clean
                else:
                    continue
        # Re-check apex after possible trim.
        if sub == ctx.domain or sub == f"www.{ctx.domain}":
            continue
        # Same canonicalization rule as _record_subdomain: strip a www.
        # prefix unless it would collapse to the apex.
        canonical = sub[4:] if sub.startswith("www.") and sub != f"www.{ctx.domain}" else sub
        if canonical == ctx.domain:
            continue
        update_entity(
            ctx.accum["subdomains"], canonical, ctx.month,
            {"value": canonical, "source": ctx.file or "html"},
        )

    # 2. DOM attribute hostnames. the cheapest, highest-signal source.
    for sel, attr in _SUBDOMAIN_HOST_SELECTORS:
        for node in ctx.tree.css(sel):
            _record_subdomain_from_url(ctx, node.attributes.get(attr) or "", "dom")
    # srcset values are comma-separated "<url> <descriptor>" pairs.
    for sel in _SUBDOMAIN_SRCSET_SELECTORS:
        for node in ctx.tree.css(sel):
            val = node.attributes.get("srcset") or ""
            for token in val.split(","):
                _record_subdomain_from_url(
                    ctx, token.strip().split(" ", 1)[0], "srcset"
                )

    # 3. JSON-LD structured data. walk the parsed object graph and pull
    # URL-bearing fields. selectolax already gave us the script bodies for
    # free; json.loads failures fall back to a regex sweep so half-broken
    # blobs still contribute.
    for node in ctx.tree.css('script[type="application/ld+json"]'):
        body = node.text() or ""
        if not body.strip():
            continue
        try:
            data = json.loads(body)
        except (json.JSONDecodeError, ValueError):
            for m in subdomain_re.finditer(guards.regex_text(body)):
                _record_subdomain(ctx, m.group(0), "jsonld")
            continue
        _walk_jsonld_for_subdomains(ctx, data)

    # 4. DNS preload hints. site-author declarations, high signal.
    # Iterate all link tags and inspect rel value ourselves. selectolax
    # has limited CSS-attribute-selector coverage so we do it in Python
    # for robustness.
    _DNS_HINT_RELS = {"dns-prefetch", "preconnect", "preload", "prerender"}
    for node in ctx.tree.css("link[rel]"):
        rel = (node.attributes.get("rel") or "").strip().lower()
        if not any(tok in _DNS_HINT_RELS for tok in rel.split()):
            continue
        _record_subdomain_from_url(
            ctx, node.attributes.get("href") or "", "dns-hint"
        )

    # 5. HTTP-header re-mining. Prefer the raw response_headers passed
    # through the context (populated by the analyze pipeline). it's
    # available before _cat_http_headers runs, which matters because the
    # registry order is 'subdomains' first.
    for header_name, value in (ctx.response_headers or {}).items():
        if header_name.lower() not in _HEADER_SUBDOMAIN_SOURCES:
            continue
        for m in subdomain_re.finditer(str(value)):
            _record_subdomain(ctx, m.group(0), f"header:{header_name.lower()}")


def _walk_jsonld_for_subdomains(ctx: ExtractionContext, obj) -> None:
    """Recursively walk a JSON-LD-shaped object and feed URL-like values
    into the subdomain recorder. Handles dict/list/string mix.
    """
    if isinstance(obj, dict):
        for k, v in obj.items():
            key = (k or "").lower() if isinstance(k, str) else ""
            if isinstance(v, str):
                if key in _JSONLD_URL_KEYS:
                    _record_subdomain_from_url(ctx, v, "jsonld")
            elif isinstance(v, (list, tuple)):
                for item in v:
                    if isinstance(item, str):
                        if key in _JSONLD_URL_KEYS:
                            _record_subdomain_from_url(ctx, item, "jsonld")
                    else:
                        _walk_jsonld_for_subdomains(ctx, item)
            elif isinstance(v, dict):
                _walk_jsonld_for_subdomains(ctx, v)
    elif isinstance(obj, (list, tuple)):
        for item in obj:
            _walk_jsonld_for_subdomains(ctx, item)


def _is_placeholder_id(tid: str) -> bool:
    """True for documentation/boilerplate IDs (GTM-XXXXXX, G-XXXXXXXXXX, ...).

    The sibling analytics_ids extractor denies these via _ID_DENYLIST; the
    tracker extractor covers the same identifiers and must agree, otherwise the
    same placeholder is dropped in one module and leaks into the other.
    """
    if tid in _TRACKER_ID_DENYLIST or _TEMPLATE_ID_RE.match(tid):
        return True
    body = tid.split("-", 1)[-1].replace("-", "")
    return bool(body) and set(body.upper()) == {"X"}


def _cat_analytics_trackers(ctx: ExtractionContext) -> None:
    for tracker_type, pattern in TRACKER_PATTERNS.items():
        for match in pattern.finditer(ctx.raw_text):
            # A pattern with several forms puts the id in the group of its form.
            tid = first_group(match)
            if _is_placeholder_id(tid):
                continue
            key = f"{tracker_type}:{tid}"
            update_entity(
                ctx.accum["analytics_trackers"], key, ctx.month,
                {"type": tracker_type, "id": tid},
            )


_SOCIAL_EXCLUDE_HANDLES = {
    "share", "intent", "sharer", "dialog", "plugins", "widgets",
    "platform", "about", "help", "settings", "privacy", "terms",
    "login", "signup", "search", "explore", "notifications",
    "linkedin", "facebook", "twitter", "instagram", "youtube",
    "necolas", "nicgirault",  # normalize.css and similar lib authors
}

# Platform-specific first-path segments that are UI routes, not user
# handles (github.com/features, instagram.com/reel/<id>, facebook.com/tr -
# the Meta Pixel beacon, twitter.com/home, …). Kept per-platform on
# purpose: a Twitter account literally named "features" is still a real
# handle, so these must not leak into the global exclude set.
_SOCIAL_RESERVED_BY_PLATFORM = {
    # The routes of the code hosts, and the groups of GitLab, Atlassian,
    # Docker and npm themselves (gitlab.com/pages/hugo, the examples of GitLab
    # Pages). "library" holds the official images of Docker Hub.
    "gitlab": {
        "users", "groups", "projects", "dashboard", "admin", "api", "snippets", "profile",
        "public", "uploads", "assets", "oauth", "gitlab-org", "gitlab-com", "pages", "gitlab-examples",
    },
    "bitbucket": {
        "account", "dashboard", "repo", "product", "blog", "support", "snippets", "site",
        "socialauth", "atlassian", "tutorials", "features", "plans",
    },
    "npm": {"create", "npm"},
    "docker": {"library", "docker"},
    "github": {
        "features", "pricing", "marketplace", "topics", "sponsors",
        "enterprise", "codespaces", "collections", "trending", "readme",
        "security", "customer-stories", "team", "pulls", "issues", "new",
        "orgs", "organizations", "apps", "join", "pricing", "contact",
        "site", "events", "resources", "solutions", "mobile", "git-guides", "articles",
    },
    "instagram": {"reel", "reels", "stories", "tv", "accounts", "directory", "legal"},
    "facebook": {
        "tr", "pages", "groups", "events", "watch", "gaming",
        "profile.php", "marketplace", "bookmarks",
        "media", "reel", "fbml", "full_data_use_policy", "cookies",
        # Routes taken for pages: people/<name>/<id>, the hashtag and help
        # pages, a short link (l.php), the Graph API version (v2.8).
        "people", "hashtag", "policy", "policies", "legal", "help", "business",
        "ads", "login", "photo", "photos", "video", "videos", "notes", "l",
    },
    "twitter": {"home", "hashtag", "messages", "compose", "tos", "privacy",
                "account", "articles", "download", "jobs", "personalization", "statuses"},
    "x": {"home", "hashtag", "messages", "compose"},
    "pinterest": {"pin", "search", "categories", "ideas", "today", "business"},
    "telegram": {"addstickers", "addemoji", "addtheme", "proxy", "socks", "setlanguage", "login", "iv"},
}
# The hosts of a platform that show an account. help., support., policy.,
# pic., graph., docs., developers., business. and the like hold the
# platform's own pages: a cookie policy that links to them names no account.
_PROFILE_HOST_RE = re.compile(
    r"(?:www\.)?(?:(?:m|mobile|mbasic|web|touch|gist|raw|music|[a-z]{2}(?:-[a-z]{2,4})?)\.)?", re.IGNORECASE)
# A language as first segment: twitter.com/en/privacy, facebook.com/fr_FR/,
# x.com/fr. On GitHub two letters before a "/" are a user (github.com/tj/x).
# Only the forms of a locale: la_cave or le_mag are accounts.
_LANGUAGE_ROUTES = frozenset(("twitter", "x", "facebook", "instagram", "pinterest"))
_LANGUAGES = frozenset(("fr", "en", "de", "es", "it", "pt", "nl"))
_LANGUAGE_RE = re.compile(r"[a-z]{2}_[A-Z]{2}|[a-z]{2}-(?:[a-z]{2}|hans|hant)")
# What follows a language: a page (/privacy, /tos), not a trailing "/" or a tweet.
_LANGUAGE_PAGE_RE = re.compile(r"/(?!status/)[A-Za-z]")


# LinkedIn falls back to an opaque "ACoA…" member identifier when a
# profile slug isn't available (e.g. when the URL was generated from a
# tracking link). These IDs aren't usable handles and pollute the
# social_profiles list. drop them.
_LINKEDIN_ANON_HANDLE_RE = re.compile(r"^ACoA[A-Za-z0-9_\-]{20,}$")

# Not a handle: a file name (twitter.com/logo.png under /assets/), a script
# (policy.php), a Graph API version (v2.8), a year (the xmlns:fb namespace,
# facebook.com/2008/fbml, on countless pages of 2010-2015).
_NOT_A_HANDLE_RE = re.compile(
    r"\.(?:png|jpe?g|gif|svg|ico|webp|php|html?|js|css|xml)$|^v\d+\.\d+$|^(?:19|20)\d{2}$",
    re.IGNORECASE,
)
# The punctuation of the sentence a URL ends ("facebook.com/AcmeFR.").
_HANDLE_TRAILING_RE = re.compile(r"[.,;:]+$")
# LinkedIn: the pub/ form carries its id after the name (/pub/jean/1a/2b/3c).
_LINKEDIN_PUB_TAIL_RE = re.compile(r"(?:/[0-9a-z]{1,3}){1,3}", re.IGNORECASE)
_LINKEDIN_SEGMENT_RE = re.compile(r"linkedin\.com/([a-z]+)/", re.IGNORECASE)
_YOUTUBE_SEGMENT_RE = re.compile(r"youtube\.com/(channel/|@|user/|c/)", re.IGNORECASE)
# The code hosts a library names its author on, in the banner of a script.
_CODE_HOSTS = frozenset({"github", "gitlab", "bitbucket", "npm"})
# Read only where the instance reads the personal-data categories
# (registry.switched_off): a contributor of Google Maps is a reviewer.
_PERSONAL_PLATFORMS = frozenset({"google_maps"})
# A photo under a Creative Commons licence is credited to the account of its
# author ('"Sunset" by <a href=flickr.com/photos/<nsid>>J. Martin</a> is
# licensed under CC BY 2.0'): a photographer, not the site.
_LICENCE_RE = re.compile(r"creative ?commons|\bCC[ \-]BY\b", re.IGNORECASE)
_CREDIT_WINDOW = 200


def _host_is_a_path_segment(text: str, start: int) -> bool:
    """True when the platform host found at *start* is a folder name of a
    path (/assets/twitter.com/icon.svg), not the host of a link: a link's
    host follows "//" or starts the text, a path segment follows one "/"."""
    return start >= 1 and text[start - 1] == "/" and (start < 2 or text[start - 2] != "/")


def _cat_social_profiles(ctx: ExtractionContext) -> None:
    _read_social_profiles(ctx, ctx.raw_text)
    # The links of a JSON block, "https:\/\/www.linkedin.com\/company\/acme".
    if "\\/\\/" in ctx.raw_text:
        links = {m.group().replace("\\/", "/") for m in _ESCAPED_URL_RE.finditer(ctx.raw_text)}
        if links:
            _read_social_profiles(ctx, "\n".join(sorted(links)))


_ESCAPED_URL_RE = re.compile(r"https?:\\/\\/[^\s\"'<>]{4,300}")


def _read_social_profiles(ctx: ExtractionContext, page: str) -> None:
    bare = None
    for platform, pattern in SOCIAL_PATTERNS.items():
        if platform in _PERSONAL_PLATFORMS and _registry.personal() & _registry.switched_off():
            continue
        text = page
        # The author of a library is named in its banner, in the code of a
        # script: that account is not the site's.
        if platform in _CODE_HOSTS and pattern.search(page):
            bare = without_code(page) if bare is None else bare
            text = bare
        for match in pattern.finditer(text):
            handle = _HANDLE_TRAILING_RE.sub("", match.group(1).rstrip("/"))
            if not handle or len(handle) < 2:
                continue
            if handle.lower() in _SOCIAL_EXCLUDE_HANDLES:
                continue
            if _NOT_A_HANDLE_RE.search(handle):
                continue
            # The host may begin with "www." or a country label: the match
            # starts at the platform name, so look before that label.
            host_start = match.start()
            while host_start > 0 and (text[host_start - 1].isalnum() or text[host_start - 1] in ".-"):
                host_start -= 1
            if _host_is_a_path_segment(text, host_start) or not _PROFILE_HOST_RE.fullmatch(text, host_start, match.start()):
                continue
            if platform in _LANGUAGE_ROUTES and (
                    handle.lower() in _LANGUAGES or _LANGUAGE_RE.fullmatch(handle)
                    or (len(handle) == 2 and _LANGUAGE_PAGE_RE.match(text, match.end()))):
                continue
            reserved = _SOCIAL_RESERVED_BY_PLATFORM.get(platform)
            if reserved and handle.lower() in reserved:
                continue
            if platform == "linkedin" and _LINKEDIN_ANON_HANDLE_RE.match(handle):
                continue
            if platform == "flickr" and _LICENCE_RE.search(
                    text, max(0, match.start() - _CREDIT_WINDOW), match.end() + _CREDIT_WINDOW):
                continue
            # One account on twitter.com and on x.com: one profile, under the
            # platform name and URL it was first seen with.
            key = f"{'twitter' if platform == 'x' else platform}:{handle.lower()}"
            yt = _YOUTUBE_SEGMENT_RE.search(match.group(0)) if platform == "youtube" else None
            # The address up to the account, as the page wrote it.
            head = text[match.start():match.start(1)]
            url_map = {
                "twitter": f"https://twitter.com/{handle}",
                "x": f"https://x.com/{handle}",
                "facebook": f"https://facebook.com/{handle}",
                "instagram": f"https://instagram.com/{handle}",
                "telegram": f"https://t.me/{handle}",
                # The path type is part of the address: youtube.com/<id> of a
                # channel id is a dead link, /channel/<id> is the channel.
                "youtube": f"https://youtube.com/{yt.group(1) if yt else ''}{handle}",
                "github": f"https://github.com/{handle}",
                "tiktok": f"https://tiktok.com/@{handle}",
                "snapchat": f"https://snapchat.com/add/{handle}",
                "discord": f"https://discord.gg/{handle}",
                "pinterest": f"https://pinterest.com/{handle}",
                "google_plus": f"https://plus.google.com/{handle}",
                "google_maps": f"https://www.google.com/maps/contrib/{handle}",
                # The language of the page (/fr/company/) and the kind of npm
                # account (~user, org/name) are part of the address.
                "viadeo": f"https://{head}{handle}",
                "npm": f"https://{head}{handle}",
                "xing": f"https://www.xing.com/companies/{handle}",
                "flickr": f"https://www.flickr.com/photos/{handle}",
                "gitlab": f"https://gitlab.com/{handle}",
                "bitbucket": f"https://bitbucket.org/{handle}",
                "docker": f"https://hub.docker.com/u/{handle}",
                "bluesky": f"https://bsky.app/profile/{handle}",
            }
            if platform == "linkedin":
                # The kind of page is part of the address: a school, a
                # company and a person are three different pages. Every
                # non-company page used to be rebuilt as /in/.
                seg = _LINKEDIN_SEGMENT_RE.search(match.group(0))
                segment = seg.group(1).lower() if seg else "in"
                url = f"https://linkedin.com/{segment}/{handle}"
                if segment == "pub":
                    tail = _LINKEDIN_PUB_TAIL_RE.match(text, match.end())
                    if tail:
                        url += tail.group(0)
            else:
                url = url_map.get(platform, "")
            update_entity(
                ctx.accum["social_profiles"], key, ctx.month,
                {"platform": platform, "handle": handle, "url": url},
            )


def _cat_persons(ctx: ExtractionContext) -> None:
    extract_persons(ctx.tree, ctx.raw_text, ctx.month, ctx.accum, domain=ctx.domain, ctx=ctx)


def _cat_technologies(ctx: ExtractionContext) -> None:
    extract_technologies(ctx.tree, ctx.raw_text, ctx.month, ctx.accum, domain=ctx.domain,
                         headers=ctx.response_headers)


# Punctuation the URL pattern takes from the sentence around the URL.
_BUCKET_TRAILING_RE = re.compile(r"[).,;:'\"\]\\]+$")
# Parameters that make the URL a signed one: kept in the key, since two
# signatures are two grants.
_BUCKET_SIGNED_RE = re.compile(r"[?&](?:x-amz-signature|signature|sig|x-goog-signature)=", re.IGNORECASE)


def _bucket_url(raw: str) -> str:
    """The URL as the page meant it: JSON "\\/" and "&amp;" undone, trailing
    punctuation dropped, the host in lowercase and nothing else. Object keys
    and signatures are case-sensitive: the whole value used to be lowercased,
    so B.png and b.png were one object and a signed URL no longer worked.
    A template literal stops at its first "${": the key a script fills in
    (`.../${e.key}`) changes with each build, the object does not."""
    raw = raw.split("${", 1)[0]
    url = _BUCKET_TRAILING_RE.sub("", raw.replace("\\/", "/").replace("&amp;", "&"))
    cut = len(url)
    for stop in "/?#":
        i = url.find(stop)
        if i != -1:
            cut = min(cut, i)
    return url[:cut].lower() + url[cut:]


def _cat_cloud_buckets(ctx: ExtractionContext) -> None:
    for pattern in CLOUD_BUCKET_PATTERNS:
        for match in pattern.finditer(ctx.raw_text):
            url = _bucket_url(match.group(0))
            # One object, whatever cache-busting parameter follows it.
            key = object_key(url if _BUCKET_SIGNED_RE.search(url) else url.split("?", 1)[0].split("#", 1)[0])
            update_entity(ctx.accum["cloud_buckets"], key, ctx.month,
                          {"value": url, "bucket": bucket_key(url)})


# The prefixes of the AWS ids that are no access key (IAM user, role, group,
# instance profile, managed policy, version, certificate).
_AWS_IDS = ("AIDA", "AROA", "AGPA", "AIPA", "ANPA", "ANVA", "ASCA")


# Some "API keys" are designed to be public (frontend SDK keys, OAuth
# client IDs paired with a server-side secret). They still pivot. they
# tell you which Stripe account / Google project the operator owns -
# but treating them as a LEAK is misleading. Distinguish them so the
# highlights view can stratify severity correctly.
def _api_key_tier(key_type: str, value: str) -> str:
    """Return ``"public"`` for keys safe to embed in a webpage, else
    ``"secret"``. Public keys are PIVOT-grade; secrets are LEAK-grade."""
    if key_type == "Sentry_DSN" and re.match(r"https?://[a-f0-9]{32}:", value, re.IGNORECASE):
        # The legacy DSN with its secret key writes events as the project.
        return "secret"
    if key_type == "NewRelic" and value.startswith("NRJS-"):
        return "public"
    if key_type in ("Zapier_Webhook", "Make_Webhook"):
        # Most often the action of a form: there to be sent to.
        return "public"
    if key_type == "Twilio" or key_type == "AWS" and value.startswith(_AWS_IDS):
        # An account or API key SID, the id of an IAM user, role, group,
        # profile, policy or certificate: it names, it opens nothing. The
        # access keys (AKIA, ASIA) and the bearer tokens (ABIA) stay secret.
        return "public"
    if key_type in ("Google_API", "Google_OAuth_Client", "Mapbox", "Sentry_DSN"):
        # Mapbox pk.* and Sentry DSNs are designed to ship to the
        # browser; the OSINT value is in the org/project they reveal,
        # not in the key itself. Same for a Google AIza key found in a
        # page: it is a browser key (Maps, Firebase), restricted by
        # referrer, and Google documents embedding it. Tag as public so
        # highlights demote them from LEAK to PIVOT.
        return "public"
    if key_type == "Stripe":
        # pk_test_/pk_live_ are publishable keys. sk_*/rk_* stay secret,
        # except in test mode: a test key reads the account's test data and
        # moves no money. It still names the account, so it stays a lead.
        if value.startswith("pk_"):
            return "public"
        if value.startswith(("sk_test_", "rk_test_")):
            return "test"
        return "secret"
    return "secret"


# Some key shapes are structurally identical to common non-secret strings
# (a Twilio AC/SK SID is just "AC"/"SK" + 32 hex - the same shape as an md5
# hash or a framework react-id). They land in LEAK, where a false positive
# is actively misleading, so require a vendor keyword in the surrounding
# window. Real leaked SIDs sit next to the vendor name or the config key;
# bare AC<32hex> with no context is almost always a hash.
_API_KEY_CONTEXT_REQUIRED = {
    "Twilio": re.compile(r"twilio|account[_\-]?sid|auth[_\-]?token", re.IGNORECASE),
    # key-<32> is also how an md5 is written after "key-" (id="key-5d41...").
    "Mailgun": re.compile(r"mailgun|api:key-", re.IGNORECASE),
}
_API_KEY_CONTEXT_WINDOW = 60

# Vendors print sample keys in their docs (AWS: AKIAIOSFODNN7EXAMPLE), and
# tutorials copied onto a site carry them verbatim. A real key never spells
# EXAMPLE in capitals, so a match that does is the sample, not a leak.
_SAMPLE_KEY_MARK = "EXAMPLE"

# Documentation writes a key the way the vendor's format looks and fills it
# with nothing: sk_live_xxxxxxxx..., AKIA0000000000000000, YOUR_API_KEY_HERE.
# Tutorials copied onto a site carry them verbatim and they ranked as leaks.
# Matched against the whole key, case ignored. Every piece is long enough
# that a generated key holds it by chance less than once in 10^6.
_PLACEHOLDER_KEY_RE = re.compile(
    r"x{6}|0{8}|\*{4}|\.{4}|0123456789|1234567890|abcdefghij|qwertyuiop"
    r"|your[_\-]?(?:api[_\-]?|secret[_\-]?|access[_\-]?)?(?:key|token|secret)"
    r"|replace[_\-]?(?:me|this|with)|change[_\-]?me|insert[_\-]?(?:your|key|here)"
    r"|placeholder|example|redacted|dummy|sample[_\-]?key"
    r"|<[^<>]{0,40}>|\{\{|\$\{",
    re.IGNORECASE,
)
_KEY_BODY_RE = re.compile(r"[A-Za-z0-9]+")
_REPEATED_CHAR_RE = re.compile(r"(.)\1{5}")
# A name written in words after the prefix is a CSS class or a variable, not
# a key: glrt-container-wrapper-primary-layout,
# secret_santa...RegistrationFormHandlerV2x.
_SLUG_KEY_RE = re.compile(r"^[a-z]+[_\-](?:[a-z]{2,}[_\-]){2,}[a-z]{2,}$")
_CAMEL_KEY_RE = re.compile(r"^[a-z]+[_\-][a-z]+(?:[A-Z][a-z]{2,}){3,}[A-Za-z0-9]{0,4}$")

# Keys the vendors publish in their own documentation, as SHA-256 so that no
# file here holds them: Stripe's long-time test keys. A page that quotes one
# copied the docs.
_PUBLISHED_SAMPLE_KEYS = frozenset({
    "2cafc0970149a84f3b9e62eaf169f36f59907a3b3e31f7b82e68c69cd27f7326",
    "b1471f544ceeea31333bde7e1ecbaad6eac0d4a749412ad29bd66ef895b81c6b",
    "f2d6ca16515033e5dce14eba840b979d27b5cbae24bb3e5bf484339667f86397",
    "5895b89c8fb33402a5bfc23aad5aaf863fbb438a51e1a0bb02b0ce618c8fdf9d",
})


def _shannon_bits(text: str) -> float:
    counts: dict[str, int] = {}
    for ch in text:
        counts[ch] = counts.get(ch, 0) + 1
    n = len(text)
    return -sum(c / n * math.log2(c / n) for c in counts.values())


def plausible_secret(value: str) -> bool:
    """False for a key that is a template, not a key.

    The test runs on the key's longest run of letters and digits (the random
    part: "sk_live_" and "SG." are separators away from it) and rejects what
    no generator produces: a placeholder word, a character six times in a
    row, too few distinct characters, too little entropy. The floors sit well
    under what random keys of each length reach: measured on 200 000 draws per
    alphabet (hex to base64) and length, fewer than one in 10^5 real keys falls
    below them.
    """
    if _PLACEHOLDER_KEY_RE.search(value) or _SLUG_KEY_RE.match(value) or _CAMEL_KEY_RE.match(value):
        return False
    if hashlib.sha256(value.encode("utf-8", "replace")).hexdigest() in _PUBLISHED_SAMPLE_KEYS:
        return False
    body = max(_KEY_BODY_RE.findall(value), key=len, default="")
    if len(body) < 8:
        return True
    if _REPEATED_CHAR_RE.search(body):
        return False
    if len(set(body)) < min(8, len(body) // 3):
        return False
    floor = 2.0 if len(body) < 24 else 2.5 if len(body) < 40 else 3.0
    return _shannon_bits(body) >= floor


# The Gemini API key has the same AIza shape as a Maps or Firebase browser
# key, but it is billed per call and never meant for a page. Next to the
# Gemini endpoint or SDK it is a secret, whatever the default tier says.
_GEMINI_CONTEXT_RE = re.compile(
    r"generativelanguage\.googleapis|gemini|generatecontent|googlegenerativeai|"
    r"aistudio\.google",
    re.IGNORECASE,
)
_GEMINI_CONTEXT_WINDOW = 200


# A PEM block is a few kilobytes (an RSA-4096 key: 3.2 KB). Past this
# distance the END line found belongs to another block.
_PEM_MAX_BODY_CHARS = 16_000
# What a block may hold besides base64: tags a CMS wrapped the lines in, and
# the "\n" of a key carried in a JSON string (service-account files).
_PEM_TAG_RE = re.compile(r"<[^<>]{0,200}>")
_PEM_ESCAPED_NEWLINE_RE = re.compile(r"\\[nr]")
_PEM_BASE64_RE = re.compile(r"[A-Za-z0-9+/=]+")


def _pem_private_keys(text: str):
    """``(label, fingerprint, encrypted)`` of each PEM private key in *text*.

    A key is its BEGIN line, a base64 body and the END line of the same kind.
    The header alone is not one (tutorials quote it), nor is a body of dots or
    X's. The body is never returned: the fingerprint, 16 hex digits of the
    SHA-256 of the base64 body, is enough to tell that the same key shows up
    on another page or another site.

    Linear on a page that repeats BEGIN lines: the END line of a kind is
    searched once and remembered for the BEGIN lines that precede it.
    """
    next_end: dict[str, int] = {}
    for begin in PEM_PRIVATE_KEY_BEGIN_RE.finditer(text):
        label = begin.group(1)
        marker = f"-----END {label}-----"
        end = next_end.get(label, 0)
        if end != -1 and end < begin.end():
            end = next_end[label] = text.find(marker, begin.end())
        if end == -1 or end - begin.end() > _PEM_MAX_BODY_CHARS:
            continue
        body = _PEM_ESCAPED_NEWLINE_RE.sub("\n", text[begin.end():end])
        body = _PEM_TAG_RE.sub("\n", body)
        # "Proc-Type: 4,ENCRYPTED" and "DEK-Info: ..." open an encrypted key.
        lines = [line.strip() for line in body.splitlines()]
        encrypted = label.startswith("ENCRYPTED") or any("ENCRYPTED" in line for line in lines if ":" in line)
        compact = "".join("".join(line.split()) for line in lines if ":" not in line)
        if len(compact) < 64 or len(set(compact)) < 16 or not _PEM_BASE64_RE.fullmatch(compact):
            continue
        yield label, hashlib.sha256(compact.encode("ascii")).hexdigest()[:16], encrypted


# The kind of a PEM private key, from its BEGIN line.
_PEM_KINDS = {"RSA PRIVATE KEY": "rsa", "EC PRIVATE KEY": "ec", "DSA PRIVATE KEY": "dsa",
              "OPENSSH PRIVATE KEY": "openssh", "PRIVATE KEY": "pkcs8", "ENCRYPTED PRIVATE KEY": "pkcs8_encrypted"}
# The account a Google service-account key file names, next to its key: it
# ties the key to a project (audit 05, CAT-01).
_SERVICE_ACCOUNT_RE = re.compile(
    r"[\"']client_email[\"']\s{0,3}:\s{0,3}[\"']([a-z0-9][a-z0-9\-]{2,40}@[a-z0-9\-]{4,40}\.iam\.gserviceaccount\.com)[\"']")
_SERVICE_ACCOUNT_WINDOW = 4000
# A PuTTY key file: its algorithm, then "Private-Lines: N" and N lines of
# base64. The private part is fingerprinted, never kept.
_PUTTY_RE = re.compile(r"PuTTY-User-Key-File-[23]:\s{1,3}((?:ssh|ecdsa)-[a-z0-9\-]{3,40})")
_PUTTY_PRIVATE_RE = re.compile(r"Private-Lines:\s{0,3}(\d{1,3})")
_PUTTY_MAX_DISTANCE = 8000


def _putty_private_keys(text: str):
    """``(algorithm, fingerprint)`` of each PuTTY private key file in *text*."""
    for m in _PUTTY_RE.finditer(text):
        lines = _PUTTY_PRIVATE_RE.search(text, m.end(), m.end() + _PUTTY_MAX_DISTANCE)
        if lines is None:
            continue
        body = _PEM_TAG_RE.sub("\n", _PEM_ESCAPED_NEWLINE_RE.sub("\n", text[lines.end():lines.end() + 6000]))
        wanted = int(lines.group(1))
        rows = [row.strip() for row in body.splitlines() if row.strip()][:wanted]
        compact = "".join(rows)
        if (len(rows) < wanted or len(compact) < 40 or len(set(compact)) < 16
                or not _PEM_BASE64_RE.fullmatch(compact)):
            continue
        yield m.group(1), hashlib.sha256(compact.encode("ascii")).hexdigest()[:16]


def _cat_api_keys(ctx: ExtractionContext) -> None:
    text = ctx.raw_text
    for label, fingerprint, encrypted in _pem_private_keys(text):
        value = f"{label} (sha256:{fingerprint})"
        info = {"type": "PEM_Private_Key", "value": value, "tier": "secret",
                "fingerprint": fingerprint, "encrypted": encrypted, "kind": _PEM_KINDS.get(label, "pkcs8")}
        at = text.find(f"-----BEGIN {label}-----")
        account = _SERVICE_ACCOUNT_RE.search(
            text, max(0, at - _SERVICE_ACCOUNT_WINDOW), at + _SERVICE_ACCOUNT_WINDOW) if at != -1 else None
        if account:
            info["service_account"] = account.group(1)
        update_entity(ctx.accum["api_keys"], value, ctx.month, info)
    for algorithm, fingerprint in _putty_private_keys(text):
        value = f"PuTTY {algorithm} private key (sha256:{fingerprint})"
        update_entity(ctx.accum["api_keys"], value, ctx.month,
                      {"type": "PuTTY_Private_Key", "value": value, "tier": "secret",
                       "fingerprint": fingerprint, "kind": "putty"})
    for key_type, pattern in API_KEY_PATTERNS.items():
        context_re = _API_KEY_CONTEXT_REQUIRED.get(key_type)
        for match in pattern.finditer(ctx.raw_text):
            if context_re is not None:
                lo = max(0, match.start() - _API_KEY_CONTEXT_WINDOW)
                hi = min(len(ctx.raw_text), match.end() + _API_KEY_CONTEXT_WINDOW)
                if not context_re.search(ctx.raw_text[lo:hi]):
                    continue
            secret = match.group(0)
            if _SAMPLE_KEY_MARK in secret or not plausible_secret(secret):
                continue
            tier = _api_key_tier(key_type, secret)
            if key_type == "Google_API":
                lo = max(0, match.start() - _GEMINI_CONTEXT_WINDOW)
                hi = min(len(ctx.raw_text), match.end() + _GEMINI_CONTEXT_WINDOW)
                if _GEMINI_CONTEXT_RE.search(ctx.raw_text, lo, hi):
                    tier = "secret"
            update_entity(
                ctx.accum["api_keys"], secret, ctx.month,
                {"type": key_type, "value": secret, "tier": tier},
            )


_DOC_EXTENSIONS = re.compile(
    r'\.(?:pdf|doc|docx|xls|xlsx|csv|ppt|pptx|txt|rtf|odt|ods|epub|ps)$',
    re.IGNORECASE,
)


def _cat_linked_documents(ctx: ExtractionContext) -> None:
    seen: set[str] = set()
    for node in ctx.tree.css("a[href], area[href]"):
        # Some malformed pages return None from the attribute getter even
        # though `[href]` was the selector. guard with `or ""`.
        href = (node.attributes.get("href") or "").strip()
        if not href or href.startswith("#"):
            continue
        # Test the PATH only. A doc extension living in a query value
        # (/download?file=report.docx) or before a fragment
        # (/report.pdf#page=3) must be judged on the real path, not the whole
        # href, otherwise viewers/proxies produce false positives.
        path_only = href.split("#", 1)[0].split("?", 1)[0]
        if _DOC_EXTENSIONS.search(path_only):
            # Known by where it leads: "bilan.pdf" is another document in
            # another folder, and the same one once the site is in https.
            address = resolve(base_of(ctx), path_only) or path_only
            key = link_key(address)
            if key in seen:
                continue
            seen.add(key)
            # Said when the writing alone does not tell which file it is.
            said = path_only.startswith("/") and key.startswith((ctx.domain + "/", "//")) or "//" in path_only
            ext = re.search(r'\.(\w+)$', path_only)
            ext_str = ext.group(1).lower() if ext else "unknown"
            update_entity(
                ctx.accum["linked_documents"], key, ctx.month,
                {"url": href, "extension": ext_str, **({} if said else {"address": address})},
            )


# A comment used to be left out past the first of these lengths. Longer ones are
# kept whole up to the second, in a scan until they hold the third together
# (then cut at the first), and looked into for a credential up to the fourth.
_LONG_COMMENT = 500
_COMMENT_MAX = 5_000
_LONG_COMMENTS_PER_SCAN = 1_000_000
_COMMENT_READ = 100_000
# What a cache or a template engine writes anew in the same comment on every
# page: dates, times, durations, identifiers.
_STAMP_RE = re.compile(
    r"\d{4}[-/.]\d{2}[-/.]\d{2}|\d{1,2}[ /.-]\w{2,9}[ /.-]\d{4}|\d{1,2}:\d{2}(?::\d{2})?|\d{1,9}[.,]\d{1,9}"
    r"|\b\d{10,13}\b|\b[0-9a-f]{16,64}\b|\b\d{1,6}(?= (?:queries|requ[eê]tes|ms|seconds?|secondes?)\b)", re.IGNORECASE)
_CODE_OPEN_RE = re.compile(r"<(script|style)\b[^<>]{0,2000}>", re.IGNORECASE)
_CODE_CLOSE_RES = {"script": re.compile(r"</script", re.IGNORECASE), "style": re.compile(r"</style", re.IGNORECASE)}

_COMMENT_EXCLUDE = {"wayback", "end ", "begin ", "[if ", "[endif", "<!-", "<!["}

# Substring denylist: HTML comments matching any of these are boilerplate
# CMS / analytics noise (Webflow editor, GTM scaffolding, Yoast SEO, etc.)
# rather than something a human author wrote.
_COMMENT_NOISE_SUBSTRINGS = (
    "google tag manager",
    "[attributes by finsweet]",
    "finsweet cookie consent",
    "last published:",            # Webflow editor watermark
    "powered by webflow",
    "powered by squarespace",
    "powered by wix",
    "this site is optimized with the yoast",
    "begin yoast", "end yoast",
    "facebook pixel code", "end facebook pixel code",
    "hotjar tracking code",
    "google analytics",
    "begin gtm", "end gtm",
    "matomo",
    "powered by shopify",
)


def _code_spans(raw: str) -> list[tuple[int, int]]:
    """Where the scripts and the style sheets of the page are. Old pages wrap
    theirs in "<!-- ... -->": two thousand characters of code, not a comment."""
    spans, pos = [], 0
    while (opening := _CODE_OPEN_RE.search(raw, pos)) is not None:
        closing = _CODE_CLOSE_RES[opening.group(1).lower()].search(raw, opening.end())
        pos = closing.end() if closing else len(raw)
        spans.append((opening.end(), pos))
    return spans


def _kept_comment(comment: str, limit: int) -> dict:
    """The comment within ``limit`` characters: its beginning, and what is
    around its first masked credential when that is further on."""
    at = comment.find("****")
    if len(comment) <= limit or at < limit * 0.9:
        return cut("comment", comment, limit)
    around = comment[max(0, at - limit // 4):at + limit // 4].strip()
    return {"comment": f"{comment[:limit // 2].rstrip()}… {around}…", "full_length": len(comment)}


def _cat_html_comments(ctx: ExtractionContext) -> None:
    from .assigned_secrets_extract import find_secrets, mask_secrets, without
    store = ctx.accum["html_comments"]
    code = None
    for start, body in iter_comments(ctx.raw_text):
        comment = body.strip()
        length = len(comment)
        if length < 10:
            continue
        if length > _LONG_COMMENT:
            if code is None:
                code = _code_spans(ctx.raw_text)
            i = bisect_right(code, (start, len(ctx.raw_text)))
            if i and start < code[i - 1][1]:
                continue
            comment = comment[:_COMMENT_READ]
        clear = comment
        comment, credential = read_comment(comment)
        comment = without(mask_secrets(comment), ctx.cache.get("secrets", ()))
        if not credential and "****" in comment and (secrets := find_secrets(clear)):
            credential = sha8(secrets[0].secret)
        # What a long comment is, it says at its beginning.
        lower = (comment if length <= _LONG_COMMENT else comment[:_LONG_COMMENT]).lower()
        if any(lower.startswith(exc) for exc in _COMMENT_EXCLUDE):
            continue
        if "wayback" in lower:
            continue
        if any(noise in lower for noise in _COMMENT_NOISE_SUBSTRINGS):
            continue
        # Known by its whole text. The one a cache dates anew on every page is
        # one comment, and its other dates are counted.
        rest = _STAMP_RE.sub("#", comment[80:].lower())
        key = f"{comment[:80].lower()}|{sha8(rest)}|{length if length > _COMMENT_READ else ''}|{credential}"
        known = store.get(key)
        if known is None:
            held = ctx.accum.get("_long_comments", 0)
            limit = _COMMENT_MAX if held < _LONG_COMMENTS_PER_SCAN else _LONG_COMMENT
            if length > _LONG_COMMENT:
                ctx.accum["_long_comments"] = held + min(length, limit)
            info = _kept_comment(comment, limit)
            if length > _COMMENT_READ:
                info["full_length"] = length
            if credential:
                info.update(has_credentials=True, secret_sha8=credential)
            info[SHOWN] = hash(comment)
            update_entity(store, key, ctx.month, info)
        else:
            update_entity(store, key, ctx.month)
            if known.get(SHOWN) != hash(comment):
                count_variant(known, comment)


def _cat_meta_info(ctx: ExtractionContext) -> None:
    extract_meta_info(ctx.tree, ctx.month, ctx.accum, base_url=base_of(ctx), secrets=ctx.cache.get("secrets", ()),
                      page_url=ctx.page_url)


def _cat_html_titles(ctx: ExtractionContext) -> None:
    extract_title(ctx.tree, ctx.month, ctx.accum, secrets=ctx.cache.get("secrets", ()))


def _cat_hidden_fields(ctx: ExtractionContext) -> None:
    # Pass ctx.tree so the sub-extractor doesn't re-parse the HTML. On a
    # 500-page scan this removes ~5 redundant HTMLParser allocations per
    # page × 500 pages = 2500 saved parses.
    from .assigned_secrets_extract import without
    store = ctx.accum["hidden_fields"]
    for field in extract_hidden_fields(ctx.html, tree=ctx.tree):
        shown = without(field["value"], ctx.cache.get("secrets", ()))
        if shown != field["value"]:
            field.update(value=shown, secret_sha8=sha8(field["value"]))
        key = f"{field['name']}:{field['value']}:{field.get('full_length', '')}:{field.get('secret_sha8', '')}"
        update_entity(store, key, ctx.month, field)
        # The same field in another form: where that one leads.
        keep_also("hidden_fields", store[key], (field["form_action"],))


def _cat_internal_ips(ctx: ExtractionContext) -> None:
    store = ctx.accum["internal_ips"]
    for ip_info in extract_internal_ips(ctx.raw_text):
        known = store.get(ip_info["ip"])
        update_entity(store, ip_info["ip"], ctx.month, ip_info)
        if known is None:
            continue
        # One page that uses the address outweighs those that explain it.
        if not ip_info.get("example") and known.pop("example", None):
            known.pop("contexts", None)
            known["context"] = ip_info["context"]
        merge_kept("internal_ips", known, ip_info)


def _cat_adsense_ids(ctx: ExtractionContext) -> None:
    for ad in extract_adsense_ids(ctx.raw_text):
        key = f"{ad['type']}:{ad['id']}"
        update_entity(ctx.accum["adsense_ids"], key, ctx.month, ad)


def _cat_verification_tags(ctx: ExtractionContext) -> None:
    for tag in extract_verification_tags(ctx.html, tree=ctx.tree):
        key = f"{tag['service']}:{tag['verification_id']}"
        update_entity(ctx.accum["verification_tags"], key, ctx.month, tag)


def _record_link(ctx: ExtractionContext, category: str, link: dict) -> None:
    """Store a finding that is an address (``link["url"]``) under the key of
    that address, once per page."""
    key = link_key(resolve(base_of(ctx), link["url"]) or link["url"])
    seen = ctx.cache.setdefault(f"links:{category}", set())
    if key not in seen:
        seen.add(key)
        update_entity(ctx.accum[category], key, ctx.month, link)


def _cat_iframe_sources(ctx: ExtractionContext) -> None:
    found = extract_iframe_sources(ctx.html, tree=ctx.tree, domain=ctx.domain)
    # A page of frames is read as its <noframes>: its <frame>s are in the tree
    # as parsed, where the frames of a partner are found.
    framed = ctx.cache.get("framed_tree")
    if framed is not None:
        found += extract_iframe_sources(ctx.html, tree=framed, domain=ctx.domain)
    for iframe in found:
        _record_link(ctx, "iframe_sources", iframe)


def _cat_js_urls(ctx: ExtractionContext) -> None:
    for js_url in extract_js_urls(ctx.html, tree=ctx.tree):
        _record_link(ctx, "js_urls", js_url)


def _cat_connection_strings(ctx: ExtractionContext) -> None:
    for conn in extract_connection_strings(ctx.raw_text):
        update_entity(ctx.accum["connection_strings"], conn["value"], ctx.month, conn)


def _cat_crypto_addresses(ctx: ExtractionContext) -> None:
    for addr in extract_crypto_addresses(ctx.raw_text):
        update_entity(ctx.accum["crypto_addresses"], addr["address"], ctx.month, addr)


def _cat_favicons(ctx: ExtractionContext) -> None:
    for fav in extract_favicons(ctx.html, tree=ctx.tree, page_url=ctx.page_url):
        # One icon in http and in https, with www. or without: not a new one.
        update_entity(ctx.accum["favicons"], link_key(fav["url"]), ctx.month, fav)


def _cat_outgoing_links(ctx: ExtractionContext) -> None:
    for link in extract_outgoing_links(ctx.html, ctx.domain, tree=ctx.tree):
        _record_link(ctx, "outgoing_links", link)


def _cat_hosting(ctx: ExtractionContext) -> None:
    try:
        page_host = urlparse(ctx.page_url).hostname or ""
    except ValueError:
        page_host = ""
    for host in detect_hosting(ctx.raw_text, headers=ctx.response_headers, host=page_host):
        update_entity(ctx.accum["hosting"], host["provider"], ctx.month, host)


# The French typography puts a hard space between the groups of a number.
_HARD_SPACE_RE = re.compile(r"&(?:nbsp|#160|#[xX]0*[aA]0|#8239|#[xX]202[fF]);|[\u00a0\u202f]")


def _cat_french_business_ids(ctx: ExtractionContext) -> None:
    # The name of the site, not its extension: a site in .ovh is not OVH's.
    owner = owner_label(ctx.domain)
    for entity in extract_french_business_ids(_HARD_SPACE_RE.sub(" ", ctx.raw_text)):
        # The host the legal notice names, unless the site is the host's.
        host = HOSTS_BY_SIREN.get(siren_of(entity)) if entity["type"] in ("siren", "siret", "tva_fr", "rcs") else None
        if host and owner not in host:
            continue
        update_entity(
            ctx.accum["french_business_ids"], entity["value"], ctx.month, entity,
        )


# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------


def _cat_http_headers(ctx: ExtractionContext) -> None:
    """Populate http_headers from the original response headers Wayback kept
    (x-archive-orig-*, already prefix-stripped by the scraper)."""
    for item in extract_http_headers(ctx.response_headers):
        key = f"{item['header']}:{item['value']}"
        update_entity(
            ctx.accum["http_headers"], key, ctx.month,
            {"type": item["type"], "header": item["header"], "value": item["value"]},
        )


# The extractors below write through a module of their own; these adapters
# give each the context it reads. The registry (core_categories.py) names
# every page extractor of the older categories as "extract:_cat_<category>".
def _cat_assets(ctx: ExtractionContext) -> None:
    extract_assets(ctx.tree, ctx.month, ctx.accum, base=base_of(ctx) if ctx.page_url else "", domain=ctx.domain)


def _cat_analytics_ids(ctx: ExtractionContext) -> None:
    extract_analytics_ids(ctx.tree, ctx.raw_text, ctx.month, ctx.accum)


def _cat_cookie_consent(ctx: ExtractionContext) -> None:
    extract_cookie_consent(ctx.tree, ctx.raw_text, ctx.month, ctx.accum)


def _cat_rss_feeds(ctx: ExtractionContext) -> None:
    extract_rss_feeds(ctx.tree, ctx.raw_text, ctx.page_url, ctx.month, ctx.accum)


def _cat_github_repos(ctx: ExtractionContext) -> None:
    extract_github_repos(ctx.tree, ctx.raw_text, ctx.month, ctx.accum)


def _cat_sitemaps_and_robots(ctx: ExtractionContext) -> None:
    extract_sitemaps(ctx.tree, ctx.raw_text, ctx.page_url, ctx.month, ctx.accum)


def _cat_pgp_keys(ctx: ExtractionContext) -> None:
    extract_pgp_keys(ctx.tree, ctx.raw_text, ctx.month, ctx.accum)


# The domain tells an account the page only cites from the site's own
# (helpers.is_cited); a script file cites nobody.
def _cat_bug_bounty_programs(ctx: ExtractionContext) -> None:
    extract_bug_bounty_programs(ctx.raw_text, ctx.month, ctx.accum, None if ctx.file else ctx.domain)


def _cat_captcha_providers(ctx: ExtractionContext) -> None:
    extract_captcha_providers(ctx.raw_text, ctx.month, ctx.accum, None if ctx.file else ctx.domain)


def _cat_status_pages(ctx: ExtractionContext) -> None:
    extract_status_pages(ctx.raw_text, ctx.month, ctx.accum, None if ctx.file else ctx.domain)


def _cat_job_boards(ctx: ExtractionContext) -> None:
    extract_job_boards(ctx.raw_text, ctx.month, ctx.accum, None if ctx.file else ctx.domain)


def _cat_auth_providers(ctx: ExtractionContext) -> None:
    extract_auth_providers(ctx.raw_text, ctx.month, ctx.accum)


def _cat_support_chat(ctx: ExtractionContext) -> None:
    extract_support_chat(ctx.raw_text, ctx.month, ctx.accum, domain=None if ctx.file else ctx.domain)


def _cat_email_marketing(ctx: ExtractionContext) -> None:
    extract_email_marketing(ctx.raw_text, ctx.month, ctx.accum, None if ctx.file else ctx.domain)


def _cat_payment_processors(ctx: ExtractionContext) -> None:
    extract_payment_processors(ctx.raw_text, ctx.month, ctx.accum, None if ctx.file else ctx.domain)


def _cat_mobile_apps(ctx: ExtractionContext) -> None:
    extract_mobile_apps(ctx.tree, ctx.raw_text, ctx.month, ctx.accum)


def _cat_cdn_accounts(ctx: ExtractionContext) -> None:
    extract_cdn_accounts(ctx.raw_text, ctx.month, ctx.accum)


# Last, once every function the registry names is defined: the registry
# resolves "extract:_cat_..." against this module while it is being loaded.
from . import registry as _registry  # noqa: E402
from . import file_reader  # noqa: E402

# category -> page extractor, in the order they run (registry.dispatch_order).
CATEGORY_EXTRACTORS: dict[str, Callable[[ExtractionContext], None]] = _registry.extractors()


# JSON-LD structured data fans out across multiple buckets (persons, phones,
# organizations, addresses), so it runs if any of those is requested.
_JSONLD_STRUCTURED_CATEGORIES = {"persons", "phones", "organizations", "addresses"}
# The two it alone fills: what a page lost when the pass was skipped.
_JSONLD_ONLY_CATEGORIES = ("organizations", "addresses")

# The categories the report ranks as leaks run first: a page that spends its
# time budget (guards.PAGE_TIME_BUDGET_SECONDS) has at least been read for
# them. JWTs and directory listings, the other two, are read by process_page
# whatever the time. The rest keeps the registry's order; none of the leaks
# shares a bucket with another extractor, so moving them changes no result.
_LEAKS_FIRST = _registry.leaks_first()
_RUN_ORDER = _LEAKS_FIRST + tuple(c for c in CATEGORY_EXTRACTORS if c not in _LEAKS_FIRST)
# Literals a category needs in the page before its extractor runs (registry
# ``triggers``): category -> needles of the pre-filter.
_TRIGGERS = {name: prefilter.needles(spec.triggers)
             for name, spec in _registry.REGISTRY.items() if spec.triggers}


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------


def extract_page(
    html: str, page_url: str, timestamp: str, domain: str, accum: dict,
    categories: set[str] | None = None,
    response_headers: dict | None = None,
    file: str | None = None,
) -> dict | None:
    """Extract one page into ``accum``, or one file of the site when ``file``
    says which kind (file_reader.py). Returns what the per-page limits cut
    (``guards.PageGuard.report``), None when they cut nothing."""
    with guards.page_guard(len(html)) as guard:
        _extract_page(
            html, page_url, timestamp, domain, accum, categories,
            response_headers, guard, file,
        )
        return guard.report()


def _extract_page(
    html: str, page_url: str, timestamp: str, domain: str, accum: dict,
    categories: set[str] | None,
    response_headers: dict | None,
    guard: guards.PageGuard,
    file: str | None = None,
) -> None:
    framed = None
    if file is None:
        html = strip_wayback_artifacts(html)
        framed = HTMLParser(limit_nesting(html))
        # A page of frames: the categories read its <noframes>, the
        # endpoints its <frame>s too.
        tree = frameless(html, framed)
    else:
        # Not markup: nothing of it goes through the parser of the pages.
        tree = HTMLParser("")
    # The DOM extractors read the whole tree; the regexes a bounded text,
    # with the "\/" of a page's or a script's JSON written "/".
    html = guards.regex_text(html)
    ctx = ExtractionContext(
        tree=tree,
        raw_text=json_unescaped(html) if file in (None, file_reader.SCRIPT) else html,
        visible_text=json_unescaped(guards.regex_text(tree.text(separator=" "))),
        domain=domain,
        month=ts_to_month(timestamp),
        accum=accum,
        html=html,
        page_url=page_url,
        response_headers=response_headers if file is None else None,
        file=file,
    )
    if framed is not None and framed is not tree:
        ctx.cache["framed_tree"] = framed
    if file is not None:
        # Nor does it have a text a reader sees: what is written in words on a
        # page (page_text.py) is not looked for in the code of a script.
        ctx.cache.update(quiet_tree=tree, page_text=PageText())
    readers = CATEGORY_EXTRACTORS if file is None else file_reader.readers(file, CATEGORY_EXTRACTORS)

    # Per-category isolation: one extractor's crash must not lose the page.
    # Without this, a NoneType in any single category lets extract_page_safe
    # discard EVERY category's findings for the page (lost emails, phones,
    # subdomains... all wiped by one stray .strip() on None).
    off = _registry.switched_off()
    for cat in _RUN_ORDER:
        fn = readers.get(cat)
        if fn is None:
            continue
        if categories is not None and cat not in categories:
            continue
        # The personal-data categories, unless the instance turns them on.
        if cat in off:
            continue
        # Between two categories is the only place a page can be stopped.
        if guard.out_of_time():
            guard.skipped.append(cat)
            continue
        # A category whose literals are all absent has nothing to find.
        needles = _TRIGGERS.get(cat)
        if needles is not None and not prefilter.may_hold(ctx.raw_text, needles):
            continue
        try:
            fn(ctx)
        except Exception as exc:
            logger.warning(
                "Category {} failed on {}: {}: {}",
                cat, page_url, type(exc).__name__, exc,
            )

    if file is not None:
        return
    if categories is None or categories & _JSONLD_STRUCTURED_CATEGORIES:
        if guard.out_of_time():
            guard.skipped += [
                c for c in _JSONLD_ONLY_CATEGORIES
                if categories is None or c in categories
            ]
            return
        try:
            extract_jsonld_structured(ctx.tree, ctx.raw_text, ctx.month, ctx.accum, ctx.domain)
        except Exception as exc:
            logger.warning(
                "JSON-LD structured failed on {}: {}: {}",
                page_url, type(exc).__name__, exc,
            )
        # After the JSON-LD, whose fields are surer: the text adds what it lacks.
        try:
            if categories is None or categories & set(_JSONLD_ONLY_CATEGORIES):
                extract_postal_text(page_text(ctx), ctx.month, ctx.accum, categories, ctx.domain)
        except Exception as exc:
            logger.warning("Postal text failed on {}: {}: {}", page_url, type(exc).__name__, exc)
