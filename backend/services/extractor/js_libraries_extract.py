"""js_libraries: the JavaScript libraries a page loads, with their version.

``technologies`` recognises fifty libraries by their URL, always without a
version. Here the version is read where it is written: the path of a public
CDN (``ajax.googleapis.com/ajax/libs/jquery/1.7.2/``, ``cdn.jsdelivr.net/npm
/vue@2.6.14``), the file name of a known library (``bootstrap-3.3.7.min.js``),
a ``?ver=`` parameter, the banner a library prints at the top of its code,
and Angular's ``ng-version``. Each library and version is a finding, so the
report dates every upgrade.

The file-name form is limited to a closed list of libraries: ``app.3.2.1.js``
and a bare ``jquery.min.js`` give nothing. A ``?ver=`` outside WordPress's
own scripts can be a cache buster, so it is marked ``source: query``.
No list of advisories is consulted: the report states the version and its
dates, the analyst looks the advisories up.
"""
from __future__ import annotations

import re
from urllib.parse import urlparse

from .helpers import update_entity
from .registry import KEY, CategorySpec, Rule

_VERSION = r"v?(\d{1,3}(?:\.\d{1,4}){1,3}(?:-[A-Za-z0-9.]{1,20})?)"
# (source, pattern): group 1 the library, group 2 its version (or the
# reverse, see _URL_FORMS).
_CDN_PATH_RE = re.compile(
    r"(?:ajax\.googleapis\.com/ajax/libs|cdnjs\.cloudflare\.com/ajax/libs|ajax\.aspnetcdn\.com/ajax"
    r"|cdn\.bootcdn\.net/ajax/libs)/([A-Za-z0-9._\-]{1,50})/" + _VERSION + "/")
_CDN_NPM_RE = re.compile(
    r"(?:cdn\.jsdelivr\.net/(?:npm|gh/[A-Za-z0-9_.\-]{1,60})|unpkg\.com|esm\.sh)/((?:@[a-z0-9_.\-]{1,60}/)?[a-z0-9_.\-]{1,60})"
    r"@v?(\d{1,3}(?:\.\d{1,4}){0,3}(?:-[A-Za-z0-9.]{1,20})?)")
_JQUERY_CDN_RE = re.compile(r"code\.jquery\.com/(?:(ui|mobile|color)/(\d{1,3}(?:\.\d{1,4}){1,3})/|(jquery(?:-migrate)?)-(\d{1,3}(?:\.\d{1,4}){1,3}))")
_BOOTSTRAP_CDN_RE = re.compile(r"(?:maxcdn|stackpath|netdna)\.bootstrapcdn\.com/(bootstrap|font-awesome|bootswatch)/(\d{1,3}(?:\.\d{1,4}){1,3})/")
_KNOWN = (r"jquery(?:[.\-]ui|-migrate|\.mobile)?|bootstrap|angular(?:js)?|vue|react(?:-dom)?|ember|backbone|underscore"
          r"|lodash|moment|handlebars|mustache|knockout|dojo|prototype|mootools|scriptaculous|swfobject|modernizr|d3"
          r"|three|highcharts|tinymce|ckeditor|dompurify|axios|select2|jquery\.dataTables|jquery\.fancybox|video"
          r"|pdf|socket\.io|raphael|zepto|leaflet|openlayers|jszip|crypto-js|yui|ext-all")
_FILENAME_RE = re.compile(
    r"/(" + _KNOWN + r")[.\-]v?(\d{1,3}\.\d{1,4}(?:\.\d{1,4}){0,2})"
    r"(?:[.\-](?:min|slim|pack|bundle|custom|full|all|core|prod|production|development|esm|umd)){0,4}\.js$",
    re.IGNORECASE)
_QUERY_RE = re.compile(
    r"/(jquery(?:-migrate)?|bootstrap|angular|vue|react|lodash|moment|modernizr|swfobject|underscore|backbone)"
    r"(?:\.min|\.slim|\.bundle){0,3}\.js\?(?:[^&#;]{0,100}&(?:amp;|#038;)?){0,10}v(?:er(?:sion)?)?=(\d{1,3}\.\d{1,4}(?:\.\d{1,4}){0,2})\b",
    re.IGNORECASE)
_BANNERS = (
    (re.compile(r"/\*!?\s{0,3}jQuery (?:JavaScript Library )?v(\d{1,2}\.\d{1,3}(?:\.\d{1,3})?)"), "jquery"),
    (re.compile(r"\* Bootstrap v(\d{1,2}\.\d{1,3}\.\d{1,3})"), "bootstrap"),
    (re.compile(r"AngularJS v(\d{1,2}\.\d{1,3}\.\d{1,3})"), "angularjs"),
    (re.compile(r"Vue\.js v(\d{1,2}\.\d{1,3}\.\d{1,3})"), "vue"),
)
_NG_VERSION_RE = re.compile(r"\bng-version=[\"'](\d{1,3}\.\d{1,3}\.\d{1,3})[\"']")
# One library, one name whatever the CDN calls it: that of its npm package.
_RENAME = {"jquery.ui": "jquery-ui", "jquery.mobile": "jquery-mobile", "ui": "jquery-ui", "mobile": "jquery-mobile",
           "color": "jquery-color", "angular.js": "angularjs", "jqueryui": "jquery-ui", "twitter-bootstrap": "bootstrap",
           "moment.js": "moment", "lodash.js": "lodash", "three.js": "three", "mustache.js": "mustache",
           "ember.js": "ember"}


def _name(library: str, version: str) -> str:
    library = _RENAME.get(library.lower(), library.lower())
    if library == "angular" and version.startswith("1."):
        return "angularjs"   # Angular 2 and later restarted the name at 2.0
    return library


def _record(ctx, library: str, version: str, source: str, host: str) -> None:
    library = _name(library, version)
    value = f"{library}@{version}"
    update_entity(ctx.accum["js_libraries"], value, ctx.month,
                  {"value": value, "library": library, "version": version, "source": source, "host": host})


def extract_js_libraries(ctx) -> None:
    for node in ctx.tree.css("script[src], link[href]"):
        url = (node.attributes.get("src") or node.attributes.get("href") or "").strip()
        if not url or (node.tag == "link" and not url.lower().split("?", 1)[0].endswith(".css")):
            continue
        try:
            parsed = urlparse("https:" + url if url.startswith("//") else url)
        except ValueError:
            continue
        host = (parsed.hostname or "").lower()
        for pattern in (_CDN_PATH_RE, _CDN_NPM_RE, _BOOTSTRAP_CDN_RE):
            m = pattern.search(url)
            if m:
                _record(ctx, m.group(1), m.group(2), "cdn", host)
                break
        else:
            m = _JQUERY_CDN_RE.search(url)
            if m:
                _record(ctx, m.group(1) or m.group(3), m.group(2) or m.group(4), "cdn", host)
                continue
            if node.tag != "script":
                continue
            m = _FILENAME_RE.search(parsed.path or "")
            if m:
                _record(ctx, m.group(1), m.group(2), "filename", host)
                continue
            m = _QUERY_RE.search(url)
            if m:
                _record(ctx, m.group(1), m.group(2), "query", host)
    for pattern, library in _BANNERS:
        for m in pattern.finditer(ctx.raw_text):
            _record(ctx, library, m.group(1), "banner", "")
    for m in _NG_VERSION_RE.finditer(ctx.raw_text):
        _record(ctx, "angular", m.group(1), "attribute", "")


CATEGORY = CategorySpec(
    name="js_libraries", level="CONTEXT", group="tech",
    label={"en": "JavaScript libraries", "fr": "Bibliothèques JavaScript"},
    description={
        "en": "JavaScript libraries and their version (jQuery, Bootstrap, Angular, Vue, React, Lodash…), from CDN "
              "paths, file names, version parameters, banners and ng-version: every upgrade with its date.",
        "fr": "Bibliothèques JavaScript et leur version (jQuery, Bootstrap, Angular, Vue, React, Lodash…), lues dans "
              "les chemins de CDN, les noms de fichiers, les paramètres de version, les bannières et ng-version : "
              "chaque montée de version avec sa date.",
    },
    fields=(("value", KEY), ("library", ""), ("version", ""), ("source", ""), ("host", "")),
    value=("value",),
    extract=extract_js_libraries,
    rules=(
        Rule("CONTEXT", "{count} JavaScript library version(s)",
             "The dates of each version date the site's rebuilds; look the old ones up in the advisories "
             "published for them", key="context.js_libraries"),
    ),
)
