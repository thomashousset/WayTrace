"""cms_components: the plugins, themes and modules of a CMS, with their version.

``technologies`` says WordPress; it does not say that ``revslider 4.1.4`` was
online from 2014-03 to 2015-01, the window in which a vulnerable plugin was
served, which only a dated archive can tell. Each version is its own finding
(key ``cms:kind:slug:version``), so each has its own period. Read from asset
paths (WordPress, Joomla, Drupal, TYPO3, Magento, SPIP) and from the comments
plugins sign the page with.

WordPress hands its own version to every asset that declares none: a
component whose ``?ver=`` equals the core version seen on the same page gets
no version. Nor does one whose ``?ver=`` is the time a cache was emptied
(``?ver=1732813633``) or a hash: each emptying made a new "version", forty of
them for the three components of the first real site read.
"""
from __future__ import annotations

import re

from .helpers import update_entity
from .registry import KEY, CategorySpec, Rule

_QUERY_VER = r"(?:\?(?:[^\"'\s<>#&;]{0,200}&(?:amp;|#038;)?){0,10}ver=(?P<ver>[0-9][0-9A-Za-z.\-]{0,20}))?"
_WP_COMPONENT_RE = re.compile(
    r"/wp-content/(?P<dir>plugins|themes|mu-plugins)/(?P<slug>[A-Za-z0-9_.\-]{2,80})/[^\s\"'<>?#]{0,300}" + _QUERY_VER)
_WP_CORE_RE = re.compile(
    r"/wp-includes/(?:js/(?:wp-emoji-release\.min|wp-embed\.min|wp-util\.min)|css/dist/block-library/style(?:\.min)?)"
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


def _record(ctx, cms: str, kind: str, slug: str, version: str) -> None:
    key = f"{cms}:{kind}:{slug}:{version}"
    value = f"{cms} {kind} {slug}" + (f" {version}" if version else "")
    update_entity(ctx.accum["cms_components"], key, ctx.month,
                  {"value": value, "cms": cms, "kind": kind, "slug": slug, "version": version})


def extract_cms_components(ctx) -> None:
    text = ctx.raw_text
    core = sorted({m.group(1) for m in _WP_CORE_RE.finditer(text)})
    for version in core:
        _record(ctx, "wordpress", "core", "wordpress", version)
    for m in _WP_COMPONENT_RE.finditer(text):
        version = m.group("ver") or ""
        if version in core or (len(version) >= 8 and "." not in version):
            version = ""   # the core's ?ver=, a time or a hash: not the component's own
        _record(ctx, "wordpress", _WP_KIND[m.group("dir")], m.group("slug"), version)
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
        Rule("PIVOT", "{count} CMS component(s) and version(s)",
             "Look each version up in the vendor's changelog and in the advisories published for it: the dates "
             "say how long it was exposed", key="pivot.cms_components"),
    ),
)
