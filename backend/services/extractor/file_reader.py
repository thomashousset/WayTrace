"""Reading a script, a robots.txt, a sitemap, a security.txt or an ads.txt
(services/site_files.py).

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
from urllib.parse import urlsplit

from .connstring_extract import mask_connection_strings
from .helpers import is_email_excluded, is_on_domain, update_entity
from .js_urls_extract import urls_in_script
from .link_keys import link_key
from .outgoing_links_extract import _is_intent
from .patterns import EMAIL_PLACEHOLDER_DOMAINS, EMAIL_RE
from .sensitive_paths_extract import _SCRIPT_PATH_RE, _record as _record_sensitive
from .url_credentials_extract import mask_url_passwords

SCRIPT, ROBOTS, SITEMAP, SECURITY, ADS = "script", "robots", "sitemap", "security", "ads"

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

# A quoted path, with the ":id", "{id}", "[id]" and "*" a route is written
# with, or a template literal up to its first variable, or after the one it
# begins with: `${base}/internal/orders`.
_ROUTE_RE = re.compile(
    r"""(?:["'`]|`\$\{[A-Za-z0-9_$.]{1,80}\})(/[A-Za-z0-9_][A-Za-z0-9_\-./:{}*~\[\]]{0,200})(?:\?[^"'`\s]{0,200})?"""
    r"""(?:["'`]|(?=\$\{))""")
# What libraries write between quotes that is no route: the end of a tag, the
# flags of an expression, a date, a unit after a number ("${price}/mois").
_NOT_A_ROUTE_RE = re.compile(
    r"/(?:[a-z]{1,2}|h[1-6]|[0-9]+|div|span|table|tbody|thead|tfoot|colgroup|select|option|optgroup|script|style|svg"
    r"|img|pre|sub|sup|code|font|label|button|form|input|textarea|body|html|head|title|link|meta|iframe|object|embed"
    r"|param|ins|del|big|nav|main|small|strong|section|article|aside|header|footer|figure|fieldset|legend|math|text"
    r"|path|defs|foreignobject|gim?|top|bottom|left|right|index"
    r"|mois|mes|monat|month|jour|day|year|semaine|week|woche|personne|auto)/?", re.I)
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

def _without_licences(text: str, banners: list | None = None) -> str:
    """``text`` with the banners of the libraries it bundles (/*! ... */)
    blanked, at the same length: the addresses and the names they hold are
    those of the authors of the library. ``banners`` gets them."""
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
        if banners is not None:
            banners.append(text[start:end])
        out += [text[at:start], " " * (end - start)]
        at = end
        start = text.find("/*", end)
    out.append(text[at:])
    return "".join(out)


def _code(ctx) -> str:
    code = ctx.cache.get("code")
    if code is None:
        banners = ctx.cache["banners"] = []
        code = ctx.cache["code"] = _without_licences(ctx.raw_text, banners)
    return code


def _own_lines(ctx) -> str:
    """The lines of the banners that name an address of the domain: the
    header the site's developer wrote on their own file (``@author``). Their
    passwords masked first."""
    _code(ctx)
    at = "@" + ctx.domain.lower()
    lines = [line for banner in ctx.cache["banners"] if at in banner.lower()
             for line in mask_connection_strings(mask_url_passwords(banner)).splitlines() if at in line.lower()]
    return "\n".join(lines)


def _script_urls_of(ctx) -> list[dict]:
    found = ctx.cache.get("urls")
    if found is None:
        found = ctx.cache["urls"] = urls_in_script(_code(ctx), set())
    return found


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
    for found in _script_urls_of(ctx):
        url = found["url"]
        host = url.split("://", 1)[-1].split("/", 1)[0].split(":", 1)[0].lower()
        # "https://${host}/" leaves the scheme alone: no address.
        if "://" not in url or not host:
            continue
        # A share button of a network, not an address of the site.
        if not is_on_domain(host, ctx.domain) and _is_intent(url):
            continue
        if not any(host == known or host.endswith("." + known) for known in _LIBRARY_HOSTS):
            _record_link(ctx, "js_urls", found)


def _script_sensitive_paths(ctx) -> None:
    code = _code(ctx)
    # A route, a quoted path ("/.env"), or a whole address of the domain.
    paths = [m.group(1) for m in _ROUTE_RE.finditer(code) if _is_a_route(m.group(1))]
    paths += [m.group(1) for m in _SCRIPT_PATH_RE.finditer(code)]
    paths += [found["url"] for found in _script_urls_of(ctx)]
    for path in dict.fromkeys(paths):
        _record_sensitive(ctx, path, "script")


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


def _emails_of_the_site(extract: Callable) -> Callable:
    """The addresses of the script, and those of the domain its banners name."""
    def read(ctx) -> None:
        whole = ctx.raw_text
        own = _own_lines(ctx)
        ctx.raw_text = _code(ctx) + ("\n" + own if own else "")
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
        ctx.raw_text = (_ESCAPED_CHAR_RE.sub(" ", _code(ctx)).replace("\\\\", "\\")
                        .replace("file:///${", " ").replace("file://${", " "))
        try:
            extract(ctx)
        finally:
            ctx.raw_text = whole
    return read


_CODE_HOST_RE = re.compile(r"github\.com|gitlab\.com|bitbucket\.org|npmjs\.(?:com|org)")


def _script_profiles(extract: Callable) -> Callable:
    """The accounts of a code host named in a script are the authors of its
    libraries."""
    def read(ctx) -> None:
        whole = ctx.raw_text
        ctx.raw_text = _CODE_HOST_RE.sub(" ", _code(ctx))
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
        path = m.group(1).split("?", 1)[0].rstrip("$")
        if path.endswith("*") and path.count("*") == 1 and path[-2:-1].isalnum():
            # /compte* says what /compte says.
            path = path[:-1]
        elif "*" in path:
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
        if "<loc" in ctx.raw_text.lower():
            found = (_html.unescape(m.group(1)) for m in _LOC_RE.finditer(ctx.raw_text))
        else:
            # A sitemap in text: one address a line.
            found = (line for line in map(str.strip, ctx.raw_text.splitlines())
                     if line.lower().startswith(("http://", "https://")) and 4 < len(line) <= 2000 and " " not in line)
        found = ctx.cache["loc"] = list(dict.fromkeys(found))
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


# --- security.txt and ads.txt ------------------------------------------------
#
# Read field by field, never in their free text: the comments of a
# security.txt and the records of an ads.txt name people and networks that are
# not the site. A file that a host or a site builder serves for every site it
# holds is not the site's: what it gives is ``cited``, its domains are no
# other domain of the site.

# A field of a security.txt (RFC 9116): a name, a colon, a value to the end of
# the line. A signed file escapes the lines that begin with a dash, and its
# signature follows the fields.
_FIELD_RE = re.compile(r"^(?:- )?[ \t]*([A-Za-z][A-Za-z\-]{0,30})[ \t]*:[ \t]*(\S[^\r\n]{0,500})", re.M)
_SIGNATURE = "-----BEGIN PGP SIGNATURE-----"
_RFC_FIELDS = frozenset({"contact", "expires", "encryption", "acknowledgments", "preferred-languages", "canonical",
                         "policy", "hiring", "csaf"})
# A variable of an ads.txt or app-ads.txt, and one of its records: the ad
# system, the account of the seller there, DIRECT or RESELLER (IAB Tech Lab).
_VARIABLE_RE = re.compile(r"^[ \t]*(contact|ownerdomain|managerdomain)[ \t]*=[ \t]*([^\s,#]{1,300})", re.I | re.M)
_RECORD_RE = re.compile(r"^[ \t]*[a-z0-9][a-z0-9.\-]{0,252}[ \t]*,[ \t]*[^,\r\n#]{1,200},[ \t]*(?:direct|reseller)\b",
                        re.I | re.M)
_WEB_RE = re.compile(r"https?://[^\s<>\"'`]{4,500}", re.I)
_DOMAIN_RE = re.compile(r"(?:[a-z0-9](?:[a-z0-9\-]{0,61}[a-z0-9])?\.){1,10}[a-z]{2,24}")
_DAY_RE = re.compile(r"\d{4}-\d{2}-\d{2}")


def _text(ctx) -> str:
    return ctx.raw_text.lstrip("\ufeff")


def _said(ctx, pattern: re.Pattern, key: str) -> list[tuple[str, str]]:
    """(name, value) of the fields of a security.txt or the variables of an
    ads.txt, in the order written; a signature is not read."""
    found = ctx.cache.get(key)
    if found is None:
        text = _text(ctx).split(_SIGNATURE, 1)[0]
        found = ctx.cache[key] = [(m.group(1).lower(), m.group(2).strip()) for m in pattern.finditer(text)]
    return found


def _fields(ctx, name: str) -> list[str]:
    return [value for field, value in _said(ctx, _FIELD_RE, "fields") if field == name]


def _variables(ctx, name: str) -> list[str]:
    return [value for field, value in _said(ctx, _VARIABLE_RE, "variables") if field == name]


def _contacts(ctx) -> list[str]:
    return _fields(ctx, "contact") if ctx.file == SECURITY else _variables(ctx, "contact")


def _mailbox(value: str) -> str | None:
    """The address of a mailto: or of an address written alone."""
    address = (value[7:] if value[:7].lower() == "mailto:" else value).split("?", 1)[0].strip().lower()
    return address if EMAIL_RE.fullmatch(address) and not is_email_excluded(address) else None


def _web(value: str) -> str | None:
    """A web address, not one of the examples of the standard
    (https://example.com/pgp-key.txt) left in a template."""
    return value if _WEB_RE.fullmatch(value) and not _example(_host_of(value)) else None


def _host_of(address: str) -> str:
    if "://" not in address:
        return address.rpartition("@")[2].lower()
    try:
        return (urlsplit(address).hostname or "").lower()
    except ValueError:
        return ""


def _example(host: str) -> bool:
    return any(is_on_domain(host, d) for d in EMAIL_PLACEHOLDER_DOMAINS)


def _is_the_host_s(ctx) -> bool:
    """Whether the file is one a host or a site builder serves for every site
    it holds: a mailbox it gives, its Canonical or its OWNERDOMAIN is theirs,
    and none of its addresses is the site's."""
    said = ctx.cache.get("host_s")
    if said is None:
        from services.value_keys import _PROVIDERS
        theirs = [_host_of(m) for v in _contacts(ctx) if (m := _mailbox(v))]
        if ctx.file == SECURITY:
            theirs += [_host_of(u) for v in _fields(ctx, "canonical") if (u := _web(v))]
            mine = theirs + [_host_of(u) for v in _fields(ctx, "contact") if (u := _web(v))]
        else:
            theirs += [v.lower() for v in _variables(ctx, "ownerdomain")]
            mine = theirs
        said = ctx.cache["host_s"] = (
            any(is_on_domain(h.removeprefix("www."), p) for h in theirs for p in _PROVIDERS)
            and not any(is_on_domain(h, ctx.domain) for h in mine))
    return said


def _record(ctx, category: str, key: str, info: dict, cited: bool) -> None:
    """update_entity, the value ``cited`` while only the file of a host gave it."""
    store = ctx.accum[category]
    if cited and key not in store:
        info = {**info, "cited": True}
    update_entity(store, key, ctx.month, info)
    if not cited:
        store[key].pop("cited", None)


def _found_by(extract: Callable, text: str, month: str, category: str) -> list[tuple[str, dict]]:
    """(key, fields) of what an extractor of the pages finds in ``text``, on a
    store of its own: what an account is is the extractor's to say, whether it
    is the site's is the file's."""
    found: dict = {category: {}}
    extract(text, month, found)
    return [(key, {k: v for k, v in entry.items()
                   if k not in ("first_seen", "last_seen", "occurrences", "cited") and k[:1] != "_"})
            for key, entry in found[category].items()]


def _disclosure_emails(ctx) -> None:
    cited = _is_the_host_s(ctx)
    for value in _contacts(ctx):
        if (mailbox := _mailbox(value)) is not None:
            _record(ctx, "emails", mailbox, {"value": mailbox}, cited)


def _security_programs(ctx) -> None:
    """A Contact that is a web address: the programme on a bug bounty
    platform, or the form of the site. A Policy only when it is on a
    platform."""
    from .bug_bounty_extract import extract_bug_bounty_programs
    cited = _is_the_host_s(ctx)
    for name in ("contact", "policy"):
        for url in filter(None, map(_web, _fields(ctx, name))):
            found = _found_by(extract_bug_bounty_programs, url, ctx.month, "bug_bounty_programs")
            if not found and name == "contact":
                found = [(f"security.txt:{url.lower()}", {"platform": "security.txt", "handle": "", "pivot_url": url})]
            for key, info in found:
                _record(ctx, "bug_bounty_programs", key, info, cited)


def _security_keys(ctx) -> None:
    """An Encryption: a fingerprint (openpgp4fpr:), a keyserver, or the
    address of the key."""
    from .pgp_keys_extract import extract_pgp_keys
    cited = _is_the_host_s(ctx)
    for value in _fields(ctx, "encryption"):
        found = _found_by(lambda text, month, accum: extract_pgp_keys(ctx.tree, text, month, accum),
                          value, ctx.month, "pgp_keys")
        if not found and (url := _web(value)):
            found = [(f"url:{url.lower()}", {"kind": "url", "identifier": url})]
        for key, info in found:
            _record(ctx, "pgp_keys", key, info, cited)


def _security_jobs(ctx) -> None:
    from .job_boards_extract import extract_job_boards
    cited = _is_the_host_s(ctx)
    for url in filter(None, map(_web, _fields(ctx, "hiring"))):
        found = _found_by(extract_job_boards, url, ctx.month, "job_boards") or [
            (f"security.txt:{url.lower()}", {"platform": "security.txt", "slug": "", "pivot_url": url})]
        for key, info in found:
            _record(ctx, "job_boards", key, info, cited)


def _security_domains(ctx) -> None:
    from .related_domains_extract import add_stated
    strength = "weak" if _is_the_host_s(ctx) else "declared"
    for url in filter(None, map(_web, _fields(ctx, "canonical"))):
        add_stated(ctx, "security_canonical", url, _host_of(url), strength)


def _file_itself(ctx) -> dict:
    """The entry of the file, among the sitemaps and other files of the site."""
    from .sitemaps_extract import _emit
    _emit(ctx.accum, ctx.page_url, ctx.file, ctx.month)
    return ctx.accum["sitemaps_and_robots"][ctx.page_url.split("#", 1)[0]]


def _security_file(ctx) -> None:
    """The file, and the last day it said it held to (Expires)."""
    if not any(name in _RFC_FIELDS for name, _ in _said(ctx, _FIELD_RE, "fields")):
        return
    entry = _file_itself(ctx)
    expires = max((v[:10] for v in _fields(ctx, "expires") if _DAY_RE.match(v)), default="")
    if expires > entry.get("expires", ""):
        entry["expires"] = expires


def _ads_publishers(ctx) -> None:
    """Google's records: the account, DIRECT or RESELLER, under the key a page
    gives it. It is the site's only when a page shows it too (``read_in``):
    alone it is a line of the file, which ties no sites (value_keys.py)."""
    from .adsense_extract import extract_ads_txt
    store = ctx.accum["adsense_ids"]
    app = urlsplit(ctx.page_url).path.lower() == "/app-ads.txt"
    for ad in extract_ads_txt(_text(ctx), app=app):
        key = f"{ad['type']}:{ad['id']}"
        update_entity(store, key, ctx.month, ad)
        store[key].setdefault("relationship", ad["relationship"])


def _ads_domains(ctx) -> None:
    """OWNERDOMAIN names the owner of the site; MANAGERDOMAIN the one it gave
    its space to sell, not a domain of its own."""
    from .related_domains_extract import add_stated
    host_s = _is_the_host_s(ctx)
    for name, relation in (("ownerdomain", "ads_owner"), ("managerdomain", "ads_manager")):
        for value in _variables(ctx, name):
            domain = value.lower().rstrip(".")
            if _DOMAIN_RE.fullmatch(domain) and not _example(domain):
                add_stated(ctx, relation, value, domain,
                           "declared" if relation == "ads_owner" and not host_s else "weak")


def _ads_file(ctx) -> None:
    """The file, and how many sellers it allows."""
    sellers = len(_RECORD_RE.findall(_text(ctx)))
    if not sellers and not _said(ctx, _VARIABLE_RE, "variables"):
        return
    entry = _file_itself(ctx)
    entry["sellers"] = max(entry.get("sellers", 0), sellers)


_OWN: dict[str, dict[str, Callable]] = {
    SCRIPT: {"endpoints": _script_endpoints, "js_urls": _script_urls, "sensitive_paths": _script_sensitive_paths},
    ROBOTS: {"endpoints": _robots_endpoints, "sensitive_paths": _robots_sensitive_paths,
             "sitemaps_and_robots": _robots_sitemaps},
    SITEMAP: {"endpoints": _sitemap_endpoints, "sensitive_paths": _sitemap_sensitive_paths,
              "linked_documents": _sitemap_documents, "sitemaps_and_robots": _sitemap_sitemaps},
    SECURITY: {"emails": _disclosure_emails, "bug_bounty_programs": _security_programs, "pgp_keys": _security_keys,
               "job_boards": _security_jobs, "related_domains": _security_domains, "sitemaps_and_robots": _security_file},
    ADS: {"emails": _disclosure_emails, "adsense_ids": _ads_publishers, "related_domains": _ads_domains,
          "sitemaps_and_robots": _ads_file},
}
_SHARED = {SCRIPT: _SAME_IN_A_SCRIPT, ROBOTS: ("subdomains", "emails", "internal_hosts"),
           SITEMAP: ("subdomains", "internal_hosts"), SECURITY: ("subdomains",), ADS: ("subdomains",)}
_made: dict[str, dict[str, Callable]] = {}


def readers(kind: str, extractors: dict[str, Callable]) -> dict[str, Callable]:
    """category -> what fills it from a file of this kind. A category that is
    not there is not read in it."""
    table = _made.get(kind)
    if table is None:
        table = {name: extractors[name] for name in _SHARED[kind]}
        if kind == SCRIPT:
            table.update({name: _on_the_code(table[name]) for name in _NOT_IN_LICENCES})
            table["emails"] = _emails_of_the_site(extractors["emails"])
            # Both read the shares of a network, escaped the same way there.
            table["server_paths"] = _script_server_paths(table["server_paths"])
            table["internal_hosts"] = _script_server_paths(table["internal_hosts"])
            table["social_profiles"] = _script_profiles(table["social_profiles"])
        table.update(_OWN[kind])
        _made[kind] = table
    return table
