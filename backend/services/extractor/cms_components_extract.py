"""cms_components: the plugins, themes and modules of a CMS, with their version.

``technologies`` says WordPress; it does not say that ``revslider 4.1.4`` was
online from 2014-03 to 2015-01, the window in which a vulnerable plugin was
served, which only a dated archive can tell. Each version is its own finding
(key ``cms:kind:slug:version``), so each has its own period. Read from asset
paths (WordPress, Joomla, Drupal, TYPO3, Magento, SPIP) and from the comments
plugins sign the page with.

WordPress hands its own version to every asset that declares none: a
component whose ``?ver=`` equals the core version seen on the same page (its
generator tag, the version of its own scripts) gets no version. Nor does one
whose ``?ver=`` is the time a cache was emptied (``?ver=1732813633``) or a
hash: each emptying made a new "version", forty of them for the three
components of the first real site read. Nor a library a component bundles
(``elementor/assets/lib/swiper/swiper.min.js?ver=8.1.0``, jQuery BlockUI in
WooCommerce, ``2.7.0-wc.6.2.1``): on one page, a component has the version
most of its files carry. And a page that links to another site's
``/wp-content/`` names a component of that site, not of the target.

The generator tag gives the version of the CMS and of a few known extensions,
under the name of their folder: each of them dated, where ``technologies``
names the CMS without a version.
"""
from __future__ import annotations

import re

from .helpers import update_entity
from .registry import KEY, CategorySpec, Rule
from .technologies_extract import _foreign_link, foreign_host

_QUERY_VER = r"(?:\?(?:[^\"'\s<>#&;]{0,200}&(?:amp;|#038;)?){0,10}ver=(?P<ver>[0-9][0-9A-Za-z.\-]{0,20}))?"
_WP_COMPONENT_RE = re.compile(
    r"/wp-content/(?P<dir>plugins|themes|mu-plugins)/(?P<slug>[A-Za-z0-9_.\-]{2,80})/(?P<file>[^\s\"'<>?#]{0,300})"
    + _QUERY_VER)
_WP_CORE_RE = re.compile(
    r"/wp-includes/(?:js/(?:wp-emoji-release\.min|wp-embed\.min|wp-util\.min|comment-reply(?:\.min)?)"
    r"|css/dist/block-library/style(?:\.min)?)"
    r"\.(?:js|css)\?(?:[^\"'\s<>#&;]{0,200}&(?:amp;|#038;)?){0,10}ver=(\d{1,2}\.\d{1,2}(?:\.\d{1,2})?)\b")
_WP_COMMENT_RE = re.compile(
    r"<!--[^>]{0,120}?\b(Yoast SEO(?: Premium)?|All in One SEO(?: Pack)?(?: Pro)?|Rank Math|WP Rocket|W3 Total Cache"
    r"|WP Super Cache|WP Fastest Cache|LiteSpeed Cache|Jetpack|SEOPress|Slider Revolution|Autoptimize)\b"
    r"[^>]{0,60}?(?:\bv| )(\d{1,3}(?:\.\d{1,4}){1,3})")
_JOOMLA_RE = re.compile(r"/(?:components|modules|plugins/[a-z]{2,30})/((?:com|mod|plg)_[a-z0-9_]{2,60})/")
_DRUPAL_RE = re.compile(
    r"/sites/(?:all|default|[a-z0-9.\-]{2,80})/(modules|themes)/(?:(?:contrib|custom)/)?([a-z0-9_]{2,60})/"
    r"|/(modules|themes)/(?:contrib|custom)/([a-z0-9_]{2,60})/")
_TYPO3_RE = re.compile(r"/typo3conf/ext/([a-z0-9_]{2,60})/")
_MAGENTO_RE = re.compile(
    r"/static/(?:version\d{1,12}/)?frontend/([A-Za-z0-9_]{2,40}/[A-Za-z0-9_\-]{2,40})/[a-z]{2}_[A-Z]{2}/"
    r"(?:([A-Z][A-Za-z0-9]{1,40}_[A-Z][A-Za-z0-9]{1,40})/)?|/skin/frontend/([a-z0-9_\-]{2,40}/[a-z0-9_\-]{2,40})/")
_SPIP_RE = re.compile(r"/plugins(?:-dist)?/(?:auto/)?([a-z0-9_\-]{2,60})/v?(\d{1,3}(?:\.\d{1,4}){1,3})/")
_WP_KIND = {"plugins": "plugin", "mu-plugins": "plugin", "themes": "theme"}
# Where a component keeps the libraries it bundles, and the libraries
# themselves: their version is theirs.
_BUNDLED_DIR_RE = re.compile(r"/(?:libs?|vendors?|bower(?:_components)?|packages|node_modules)/")
_BUNDLED_FILES = ("jquery", "bootstrap", "swiper", "js.cookie")
# A name in a generator tag, and its version: "Elementor 3.10.0; features: ...".
_GENERATED_RE = re.compile(r"^(?P<name>[A-Za-z][A-Za-z !]{1,30}?)!?\s{1,5}v?(?P<ver>\d{1,3}(?:\.\d{1,4}){0,3})(?![\w.])")
# Those a generator tag names, by the name it gives: (cms, kind, folder).
_GENERATORS = {
    "wordpress": ("wordpress", "core", "wordpress"), "joomla": ("joomla", "core", "joomla"),
    "drupal": ("drupal", "core", "drupal"), "spip": ("spip", "core", "spip"),
    "elementor": ("wordpress", "plugin", "elementor"), "wp rocket": ("wordpress", "plugin", "wp-rocket"),
    "woocommerce": ("wordpress", "plugin", "woocommerce"), "slider revolution": ("wordpress", "plugin", "revslider"),
    "site kit by google": ("wordpress", "plugin", "google-site-kit"),
}


def _record(ctx, cms: str, kind: str, slug: str, version: str) -> None:
    key = f"{cms}:{kind}:{slug}:{version}"
    value = f"{cms} {kind} {slug}" + (f" {version}" if version else "")
    update_entity(ctx.accum["cms_components"], key, ctx.month,
                  {"value": value, "cms": cms, "kind": kind, "slug": slug, "version": version})


def _generated(ctx) -> list[tuple[str, str, str, str]]:
    """(cms, kind, folder, version) of what the generator tags name."""
    out = []
    for node in ctx.tree.css('meta[name="generator"]'):
        content = (node.attributes.get("content") or "").split(" - ", 1)[0]
        for chunk in content.split(";")[:10]:
            m = _GENERATED_RE.match(re.sub(r"^\s*(?:powered|generated) by\s+", "", chunk, flags=re.I).strip())
            known = _GENERATORS.get(m.group("name").strip().lower()) if m else None
            if known:
                out.append((*known, m.group("ver")))
    return out


def _foreign(ctx) -> dict[str, set[str]]:
    """path from /wp-content/ -> the hosts of another site a link or an image
    of the page takes it from."""
    out: dict[str, set[str]] = {}
    if not ctx.domain or "/wp-content/" not in ctx.raw_text:
        return out
    for node in ctx.tree.css("a[href], img[src]"):
        url = (node.attributes.get("href" if node.tag == "a" else "src") or "").strip()
        at = url.lower().find("/wp-content/")
        if at > 0 and (_foreign_link(node, url, ctx.domain) if node.tag == "a" else foreign_host(url, ctx.domain)):
            host = url[:at].rsplit("//", 1)[-1].split("@")[-1].split(":", 1)[0].lower()
            out.setdefault(url[at:].split("?", 1)[0].split("#", 1)[0].lower(), set()).add(host)
    return out


def _host_before(text: str, at: int) -> str:
    """The host written just before a path, "" when it is relative."""
    before = text[max(0, at - 260):at]
    if "//" not in before:
        return ""
    host = before.rsplit("//", 1)[1]
    return "" if any(c in host for c in "\"' <>=()") else host.split("@")[-1].split(":", 1)[0].lower()


def _own_version(version: str, file: str, core) -> str:
    """The ?ver= of a file of a component, when it is the component's own."""
    if not version or version in core or (len(version) >= 8 and "." not in version) or "-wc." in version:
        return ""   # the core's ?ver=, a time, a hash, or WooCommerce's for a library it bundles
    path = "/" + file.lower()
    if _BUNDLED_DIR_RE.search(path) or path.rsplit("/", 1)[-1].startswith(_BUNDLED_FILES):
        return ""
    return version


def extract_cms_components(ctx) -> None:
    text = ctx.raw_text
    generated = _generated(ctx)
    core = sorted({m.group(1) for m in _WP_CORE_RE.finditer(text)}
                  | {g[3] for g in generated if g[:3] == ("wordpress", "core", "wordpress")})
    for version in core:
        _record(ctx, "wordpress", "core", "wordpress", version)
    foreign = _foreign(ctx)
    # component -> version -> its files that carry it, on this page.
    files: dict[tuple, dict[str, set]] = {}
    for m in _WP_COMPONENT_RE.finditer(text):
        hosts = foreign.get(m.group(0).split("?", 1)[0].lower()) if foreign else None
        if hosts and _host_before(text, m.start()) in hosts:
            continue
        version = _own_version(m.group("ver") or "", m.group("file"), core)
        files.setdefault(("wordpress", _WP_KIND[m.group("dir")], m.group("slug")), {}).setdefault(
            version, set()).add(m.group("file"))
    for cms, kind, slug, version in generated:
        if kind == "core":
            if cms != "wordpress":
                _record(ctx, cms, kind, slug, version)
        else:
            files.setdefault((cms, kind, slug), {}).setdefault(version, set()).add("<generator>")
    for component, versions in files.items():
        counts = {version: len(of) for version, of in versions.items() if version}
        most = max(counts.values(), default=0)
        for version in [v for v, n in counts.items() if n == most] or [""]:
            _record(ctx, *component, version)
    for m in _WP_COMMENT_RE.finditer(text):
        _record(ctx, "wordpress", "plugin", m.group(1), m.group(2))
    for m in _JOOMLA_RE.finditer(text):
        _record(ctx, "joomla", "extension", m.group(1), "")
    for m in _DRUPAL_RE.finditer(text):
        _record(ctx, "drupal", (m.group(1) or m.group(3))[:-1], m.group(2) or m.group(4), "")
    for m in _TYPO3_RE.finditer(text):
        _record(ctx, "typo3", "extension", m.group(1), "")
    for m in _MAGENTO_RE.finditer(text):
        _record(ctx, "magento", "theme", m.group(1) or m.group(3), "")
        if m.group(2):
            _record(ctx, "magento", "module", m.group(2), "")
    for m in _SPIP_RE.finditer(text):
        _record(ctx, "spip", "plugin", m.group(1), m.group(2))


CATEGORY = CategorySpec(
    name="cms_components", level="PIVOT", group="tech",
    label={"en": "CMS components", "fr": "Composants de CMS"},
    description={
        "en": "Plugins, themes and modules of the CMS (WordPress, Joomla, Drupal, TYPO3, Magento, SPIP) with their "
              "version: each version has its own period online, the window in which it was exposed.",
        "fr": "Extensions, thèmes et modules du CMS (WordPress, Joomla, Drupal, TYPO3, Magento, SPIP) avec leur "
              "version : chaque version a sa propre période en ligne, la fenêtre pendant laquelle elle était exposée.",
    },
    fields=(("value", KEY), ("cms", ""), ("kind", ""), ("slug", ""), ("version", "")),
    value=("value",),
    extract=extract_cms_components,
    rules=(
        # The title counted the components without a version too: most of them.
        Rule("PIVOT", "{count} CMS component version(s)",
             "Look each version up in the vendor's changelog and in the advisories published for it: the dates "
             "say how long it was exposed", where=lambda item: bool(item.get("version")), key="pivot.cms_components"),
        Rule("CONTEXT", "{count} CMS component(s) without a version",
             "The plugins and themes the site ran: the dates say when each came and went",
             where=lambda item: not item.get("version"), key="context.cms_components"),
    ),
)
