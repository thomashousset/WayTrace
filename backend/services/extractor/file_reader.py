"""Reading a script, a robots.txt or a sitemap (services/site_files.py).

These captures are not markup. The extractors made for a document have
nothing to find in them and some to invent: a title in the template of a
framework, a phone number in the digits of minified code, a BIC in a
constant. ``readers`` gives, for each kind of file, the categories that hold
there and what fills them: the extractor of the pages where it reads plain
text (a key is written the same way in a script), and one of this module where
the extractor walks the document.

What each category is left out for, in a script: it needs tags (titles, meta,
forms, links, feeds, icons, frames, resources, structured data), it reads
digits or capital letters by their shape (phones, company numbers of any
country, bank details, crypto addresses), it is written for a reader (names,
postal addresses), or libraries fill it with themselves (error
messages, repositories, server code quoted in templates). Measured on
published minified code: see tests/test_file_reader.py.
"""
from __future__ import annotations

import html as _html
import re
from typing import Callable

from .js_urls_extract import urls_in_script
from .link_keys import link_key
from .sensitive_paths_extract import _record as _record_sensitive

SCRIPT, ROBOTS, SITEMAP = "script", "robots", "sitemap"

# Categories read in a script by the extractor of the pages, on its text.
_SAME_IN_A_SCRIPT = (
    "api_keys", "cloud_buckets", "assigned_secrets", "url_credentials", "connection_strings", "pgp_keys",
    "internal_ips", "internal_hosts", "server_paths", "cloud_resource_ids", "baas_configs", "microsoft365_tenants",
    "subdomains", "emails", "analytics_trackers", "analytics_ids", "adsense_ids", "cookie_consent",
    "auth_providers", "captcha_providers", "payment_processors", "support_chat", "email_marketing",
    "cdn_accounts", "status_pages", "job_boards", "bug_bounty_programs", "mobile_apps", "invite_links",
    "messaging_handles", "shared_documents", "paste_and_file_hosting", "darknet_addresses", "social_profiles",
    "js_libraries", "cms_components", "usernames",
)

# --- scripts ---------------------------------------------------------------

# A quoted path, with the ":id", "{id}" and "*" a route is written with, or a
# template literal up to its first variable.
_ROUTE_RE = re.compile(
    r"""["'`](/[A-Za-z0-9_][A-Za-z0-9_\-./:{}*~]{0,200})(?:\?[^"'`\s]{0,200})?(?:["'`]|(?=\$\{))""")
# What libraries write between quotes that is no route: the end of a tag, the
# flags of an expression, a date.
_NOT_A_ROUTE_RE = re.compile(
    r"/(?:[a-z]{1,2}|h[1-6]|[0-9]+|div|span|table|tbody|thead|tfoot|colgroup|select|option|optgroup|script|style|svg"
    r"|img|pre|sub|sup|code|font|label|button|form|input|textarea|body|html|head|title|link|meta|iframe|object|embed"
    r"|param|ins|del|big|nav|main|small|strong|section|article|aside|header|footer|figure|fieldset|legend|math|text"
    r"|path|defs|foreignobject|gim?|top|bottom|left|right|index)/?", re.I)
# A file of a machine, not of a site.
_ON_A_DISK_RE = re.compile(
    r"/(?:(?:s?bin|usr|proc|etc|opt|snap|var|tmp|lib|node_modules)(?:/|$)|dev/(?:null|std|shm|tty|fd)|home/web_user)", re.I)
_LETTERS_RE = re.compile(r"[A-Za-z]{2}")
# Addresses that libraries carry in their messages and licences.
_LIBRARY_HOSTS = (
    "reactjs.org", "react.dev", "fb.me", "legacy.reactjs.org", "vuejs.org", "angular.io", "angular.dev", "angularjs.org",
    "github.com", "raw.githubusercontent.com", "jquery.com", "jquery.org", "jqueryui.com", "getbootstrap.com",
    "npmjs.com", "npms.io", "npmjs.org", "mozilla.org", "whatwg.org", "ecma-international.org", "tc39.es", "webpack.js.org",
    "lodash.com", "underscorejs.org", "momentjs.com", "opensource.org", "apache.org", "gnu.org", "mit-license.org",
    "stackoverflow.com", "wikipedia.org", "caniuse.com", "chromium.org", "webkit.org", "ietf.org", "example.com",
    "example.org", "feross.org", "sheetjs.com", "openjsf.org", "nodejs.org", "babeljs.io", "polyfill.io", "goo.gl",
    "bit.ly", "blueimp.net", "d3js.org", "mths.be", "redux.js.org", "reactrouter.com", "nextjs.org", "nuxt.com",
    "nuxtjs.org", "greensock.com", "gsap.com", "modernizr.com", "requirejs.org", "sizzlejs.com", "jsperf.com",
    "microsoft.com", "adobe.com", "ns.adobe.com", "purl.org", "xmlsoap.org", "openxmlformats.org", "sourceforge.net",
    "tinymce.com", "tiny.cloud", "ckeditor.com", "fontawesome.com", "swiperjs.com", "typescriptlang.org",
    "date-fns.org", "mui.com", "material-ui.com", "emotion.sh", "styled-components.com", "highcharts.com", "zloirock.ru",
    "core-js.io", "sass-lang.com", "json-schema.org", "rfc-editor.org", "googlesource.com", "aka.ms", "code.google.com",
    "opencollective.com", "patreon.com", "paypal.me", "bugzilla.mozilla.org", "bugs.jquery.com",
)

def _without_licences(text: str) -> str:
    """``text`` with the banners of the libraries it bundles (/*! ... */)
    blanked, at the same length: the addresses and the names they hold are
    those of the authors of the library."""
    out, at = [], 0
    start = text.find("/*")
    while start != -1:
        if text[start + 2:start + 3] not in ("!", "*"):
            start = text.find("/*", start + 2)
            continue
        end = text.find("*/", start + 3)
        if end == -1:
            break
        end += 2
        out += [text[at:start], " " * (end - start)]
        at = end
        start = text.find("/*", end)
    out.append(text[at:])
    return "".join(out)


def _code(ctx) -> str:
    code = ctx.cache.get("code")
    if code is None:
        code = ctx.cache["code"] = _without_licences(ctx.raw_text)
    return code


def _is_a_route(path: str) -> bool:
    if "//" in path or path.startswith("/.") and "/" not in path[1:] and len(path) < 5:
        return False
    if not _LETTERS_RE.search(path) or _NOT_A_ROUTE_RE.fullmatch(path) or _ON_A_DISK_RE.match(path):
        return False
    from .extract import _DATE_FORMAT_SEG_RE
    return not all(_DATE_FORMAT_SEG_RE.fullmatch(s) for s in path.split("/") if s)


def _script_endpoints(ctx) -> None:
    from .extract import _record_endpoint
    for m in _ROUTE_RE.finditer(_code(ctx)):
        path = m.group(1)
        if _is_a_route(path):
            _record_endpoint(ctx, path)


def _script_urls(ctx) -> None:
    from .extract import _record_link
    for found in urls_in_script(_code(ctx), set()):
        host = found["url"].split("://", 1)[-1].split("/", 1)[0].split(":", 1)[0].lower()
        if not any(host == known or host.endswith("." + known) for known in _LIBRARY_HOSTS):
            _record_link(ctx, "js_urls", found)


def _script_sensitive_paths(ctx) -> None:
    for m in _ROUTE_RE.finditer(_code(ctx)):
        if _is_a_route(m.group(1)):
            _record_sensitive(ctx, m.group(1), "script")


def _on_the_code(extract: Callable) -> Callable:
    """An extractor of the pages, on the script without its licences."""
    def read(ctx) -> None:
        whole = ctx.raw_text
        ctx.raw_text = _code(ctx)
        try:
            extract(ctx)
        finally:
            ctx.raw_text = whole
    return read


_ESCAPED_CHAR_RE = re.compile(r"\\{1,2}(?:u[0-9a-fA-F]{4}|x[0-9a-fA-F]{2})")


def _script_server_paths(extract: Callable) -> Callable:
    """The paths of a script as its strings say them: "C:\\\\www" is C:\\www,
    "\\\\Google" is no network share, and "\\u0a0a-\\u0a28" are characters."""
    def read(ctx) -> None:
        whole = ctx.raw_text
        ctx.raw_text = _ESCAPED_CHAR_RE.sub(" ", _code(ctx)).replace("\\\\", "\\").replace("file://${", " ")
        try:
            extract(ctx)
        finally:
            ctx.raw_text = whole
    return read


def _script_profiles(extract: Callable) -> Callable:
    """GitHub names in a script are the authors of its libraries."""
    def read(ctx) -> None:
        whole = ctx.raw_text
        ctx.raw_text = _code(ctx).replace("github.com", " ")
        try:
            extract(ctx)
        finally:
            ctx.raw_text = whole
    return read


# Those that would take the author of a library for somebody of the site.
_NOT_IN_LICENCES = ("emails", "status_pages", "messaging_handles", "usernames")

# --- robots.txt --------------------------------------------------------------

_RULE_RE = re.compile(r"^[ \t]*(?:dis)?allow[ \t]*:[ \t]*([^\s#]{1,300})", re.I | re.M)
_SITEMAP_LINE_RE = re.compile(r"^[ \t]*sitemap[ \t]*:[ \t]*(https?://[^\s#]{4,500})", re.I | re.M)


def _rules(ctx):
    """The paths of the rules. One with a "*" or a "$" says a pattern: only
    the folder written before it is a path of the site."""
    for m in _RULE_RE.finditer(ctx.raw_text):
        path = m.group(1)
        if path.endswith("$"):
            path = path[:-1]
        if "*" in path:
            path = path[:path.index("*")]
            path = path[:path.rfind("/") + 1]
        if path.startswith("/") and path != "/":
            yield path


def _robots_endpoints(ctx) -> None:
    from .extract import _record_endpoint
    for path in _rules(ctx):
        _record_endpoint(ctx, path)


def _robots_sensitive_paths(ctx) -> None:
    for path in _rules(ctx):
        _record_sensitive(ctx, path, "robots")


def _robots_sitemaps(ctx) -> None:
    from .sitemaps_extract import _emit
    for m in _SITEMAP_LINE_RE.finditer(ctx.raw_text):
        _emit(ctx.accum, m.group(1), "sitemap", ctx.month)


# --- sitemaps ----------------------------------------------------------------

_LOC_RE = re.compile(r"<loc>\s{0,20}(?:<!\[CDATA\[)?\s{0,20}(https?://[^\s<>\]]{4,2000})", re.I)


def _addresses(ctx) -> list[str]:
    found = ctx.cache.get("loc")
    if found is None:
        found = ctx.cache["loc"] = list(dict.fromkeys(_html.unescape(m.group(1)) for m in _LOC_RE.finditer(ctx.raw_text)))
    return found


def _sitemap_endpoints(ctx) -> None:
    from .extract import _record_endpoint
    for url in _addresses(ctx):
        _record_endpoint(ctx, url)


def _sitemap_sensitive_paths(ctx) -> None:
    for url in _addresses(ctx):
        _record_sensitive(ctx, url, "sitemap")


def _sitemap_documents(ctx) -> None:
    from .extract import _DOC_EXTENSIONS, update_entity
    for url in _addresses(ctx):
        path = url.split("#", 1)[0].split("?", 1)[0]
        if _DOC_EXTENSIONS.search(path):
            update_entity(ctx.accum["linked_documents"], link_key(path), ctx.month,
                          {"url": url, "extension": path.rsplit(".", 1)[1].lower()})


def _sitemap_sitemaps(ctx) -> None:
    from .sitemaps_extract import _classify, _emit
    for url in _addresses(ctx):
        name = url.split("?", 1)[0].rsplit("/", 1)[-1].lower()
        named = "sitemap" in name and name.endswith((".xml", ".xml.gz"))
        _emit(ctx.accum, url, _classify(url) or ("sitemap" if named else ""), ctx.month)


_OWN: dict[str, dict[str, Callable]] = {
    SCRIPT: {"endpoints": _script_endpoints, "js_urls": _script_urls, "sensitive_paths": _script_sensitive_paths},
    ROBOTS: {"endpoints": _robots_endpoints, "sensitive_paths": _robots_sensitive_paths,
             "sitemaps_and_robots": _robots_sitemaps},
    SITEMAP: {"endpoints": _sitemap_endpoints, "sensitive_paths": _sitemap_sensitive_paths,
              "linked_documents": _sitemap_documents, "sitemaps_and_robots": _sitemap_sitemaps},
}
_SHARED = {SCRIPT: _SAME_IN_A_SCRIPT, ROBOTS: ("subdomains", "emails", "internal_hosts"),
           SITEMAP: ("subdomains", "internal_hosts")}
_made: dict[str, dict[str, Callable]] = {}


def readers(kind: str, extractors: dict[str, Callable]) -> dict[str, Callable]:
    """category -> what fills it from a file of this kind. A category that is
    not there is not read in it."""
    table = _made.get(kind)
    if table is None:
        table = {name: extractors[name] for name in _SHARED[kind]}
        if kind == SCRIPT:
            table.update({name: _on_the_code(table[name]) for name in _NOT_IN_LICENCES})
            # Both read the shares of a network, escaped the same way there.
            table["server_paths"] = _script_server_paths(table["server_paths"])
            table["internal_hosts"] = _script_server_paths(table["internal_hosts"])
            table["social_profiles"] = _script_profiles(table["social_profiles"])
        table.update(_OWN[kind])
        _made[kind] = table
    return table
