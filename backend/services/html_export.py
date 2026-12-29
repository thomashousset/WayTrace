"""Build a standalone HTML snapshot of a scan.

The page a server sends is index.html, which then asks that server for
/styles.css, its scripts and its font files under /fonts/. A downloaded copy has
no server under it, so those references resolve to nothing and the page would
render as unstyled markup with no scan on it. The stylesheet and the scripts
are therefore inlined into the document, and the scan data is injected as a
`<script>window.__WAYTRACE_PRELOAD__ = {...};</script>` right before
`</head>`. The frontend JS detects this preload and skips the API round-trip,
rendering directly from the inlined data.

The result really is self-contained: open it from disk, offline, no server.
It also stays that way: the file carries its own Content-Security-Policy that
allows the inlined script and styles and nothing else, so opening a report
never tells a third party who is reading it. Whatever would reach for the
network is taken out: links to another host, preload links, and from the
stylesheet the @import rules and any @font-face that points at a file.

The fonts are not embedded. The page's own font rules sit in index.html,
switched off, and the page only switches them on when it carries no preload:
an exported report is set in the system fonts named after them in the same
stacks. The favicons the scan kept are embedded as data: images (the page
reads them from `favicon_images` in the preload); one it did not keep shows
its placeholder.
"""
from __future__ import annotations

import base64
import html as _html
import json
import re
from pathlib import Path

from loguru import logger

_FRONTEND_PATH = (
    Path(__file__).resolve().parent.parent.parent / "frontend" / "index.html"
)

_CSS_LINK = '<link rel="stylesheet" href="/styles.css">'
# In the order the page loads them: app.js uses the others.
_JS_FILES = ("display.js", "demo.js", "hints.js", "strata.js", "years.js", "query.js", "scenes.js", "pivots.js",
             "casefile.js", "eras.js", "crossscan.js", "caseexport.js", "pagehistory.js", "cards.js", "cardview.js", "terms.js",
             "watch.js", "sitefiles.js", "scanarchive.js", "app.js")


# What an exported report may do once opened from disk: run the script and the
# styles inlined in it, show data: images, and nothing more. No connection of
# any kind (default-src 'none' covers fetch, images, fonts, frames), so a
# report never phones home and a value that somehow slipped through the
# escaping below has nowhere to send what it reads. frame-ancestors cannot be
# set from a <meta>, the rest can.
_EXPORT_CSP = (
    "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
    "img-src data:; font-src data:; base-uri 'none'; form-action 'none'"
)
_CSP_META = f'<meta http-equiv="Content-Security-Policy" content="{_EXPORT_CSP}">'

# References that would make a browser reach for the network: a <link> to
# another host (preconnect included), and a stylesheet @import. No @import can
# resolve from a file on disk, so all of them go; the URL is matched as a
# quoted string first because the font one has semicolons inside it.
_CSS_IMPORT_RE = re.compile(
    r"""@import\s+(?:url\(\s*(?:"[^"]*"|'[^']*'|[^)]*)\s*\)|"[^"]*"|'[^']*')[^;]*;""",
    re.IGNORECASE)
_REMOTE_LINK_RE = re.compile(
    r"""[ \t]*<link\b[^>]*\bhref\s*=\s*['"]?(?:https?:)?//[^>]*>\n?""", re.IGNORECASE)
# The same goes for files the page expects next to it on the server: a font
# declared with a /fonts/ URL, or a <link rel="preload">, points at nothing
# once the page is a single file, and each one is a failed request (and a
# policy violation in the console) every time the report is opened. Text falls
# back to the system fonts named in the same stack.
_PRELOAD_LINK_RE = re.compile(
    r"""[ \t]*<link\b[^>]*\brel\s*=\s*['"]?(?:preload|modulepreload|prefetch)\b[^>]*>\n?""",
    re.IGNORECASE)
# What the page says of WayTrace and not of the report: its author, what it
# tells search engines and link previews, its icons and its manifest, which a
# file on a disk has nothing next to. The report is the investigator's; the
# mark of the tool that made it is written in the file instead (_icon).
_ABOUT_THE_SITE_RE = re.compile(
    r"""[ \t]*(?:<meta\b[^>]*\b(?:name\s*=\s*['"]?(?:author|description|twitter:[\w:.-]*)|property\s*=\s*['"]?og:[\w:.-]*)\b[^>]*>"""
    r"""|<link\b[^>]*\brel\s*=\s*['"]?(?:icon|shortcut icon|apple-touch-icon|manifest|author|canonical)\b[^>]*>"""
    r"""|<script\b[^>]*\btype\s*=\s*['"]?application/ld\+json\b[^>]*>.*?</script\s*>)\n?""",
    re.IGNORECASE | re.DOTALL)
_TITLE_RE = re.compile(r"<title\b[^>]*>.*?</title\s*>", re.IGNORECASE | re.DOTALL)
# The notes of its head, which speak of the site and of who runs it.
_HEAD_NOTE_RE = re.compile(r"^[ \t]*<!--.*?-->[ \t]*\n?", re.MULTILINE | re.DOTALL)
_FONT_FACE_RE = re.compile(r"@font-face\s*\{[^}]*\}", re.IGNORECASE)
_NON_DATA_URL_RE = re.compile(r"""url\(\s*['"]?(?!data:)""", re.IGNORECASE)


def _standalone_css(css: str) -> str:
    """The stylesheet without what only works with a server under it."""
    css = _CSS_IMPORT_RE.sub("", css)
    return _FONT_FACE_RE.sub(
        lambda m: "" if _NON_DATA_URL_RE.search(m.group(0)) else m.group(0), css)


def _safe_json(obj) -> str:
    """JSON encoding safe for inclusion in a <script> tag.

    Closing the element (``</script``) is only one of the ways out. ``<!--``
    followed by ``<script`` puts the HTML parser in a state where the real
    ``</script>`` no longer ends the block, so a single archived page title
    containing ``<!--<script`` swallowed the whole document and the export
    opened blank. Rather than chase sequences, no ``<``, ``>`` or ``&`` is left
    in the data at all: as \\uXXXX escapes they mean the same to JavaScript and
    nothing to the HTML parser. U+2028 and U+2029 are valid in JSON but end a
    line in older JavaScript engines.
    """
    return (json.dumps(obj, default=str, ensure_ascii=False)
            .replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
            .replace("\u2028", "\\u2028").replace("\u2029", "\\u2029"))


def _neutralise(text: str, tag: str) -> str:
    """Stop an asset from closing the block it is being inlined into.

    ``</script`` inside app.js, or ``</style`` inside styles.css, ends the
    element wherever it appears, string literal or not. Backslash-escaping the
    slash keeps both files valid where the sequence could legitimately occur
    (a JS string or regex, a CSS string) and inert where it could not.

    In a script, ``<!--`` is neutralised too, for the reason given in
    _safe_json; ``\\x3c`` reads as ``<`` in a JS string, template or regex.
    """
    text = text.replace(f"</{tag}", f"<\\/{tag}")
    if tag == "script":
        text = text.replace("<!--", "\\x3c!--")
    return text


def _read_sibling(path: Path, name: str) -> str | None:
    try:
        return (path.parent / name).read_text(encoding="utf-8")
    except OSError as exc:
        # A packaging variant that ships index.html without its assets should
        # still get an export, just a degraded one, rather than a 500.
        logger.warning("HTML export could not inline {}: {}", name, exc)
        return None


def _favicon_images(favicons: dict | None) -> dict[str, str]:
    """The kept favicons of a scan, {n: (type, bytes)}, as data: URLs by
    number. Only the raster types the instance itself serves."""
    from services.favicon_hash import IMAGE_TYPES, image_type
    out = {}
    for n, (kind, data) in sorted((favicons or {}).items()):
        if kind in IMAGE_TYPES and image_type(data) == kind:
            out[str(int(n))] = f"data:{kind};base64,{base64.b64encode(data).decode('ascii')}"
    return out


def _icon(path: Path) -> str:
    """The mark in the tab of the file, as on the site: icon.svg, written in
    the document since nothing is next to it."""
    svg = _read_sibling(path, "icons/icon.svg")
    if svg is None:
        return ""
    return f'<link rel="icon" href="data:image/svg+xml;base64,{base64.b64encode(svg.encode()).decode("ascii")}">'


def build_standalone_html(job: dict, *, frontend_path: Path | None = None,
                          favicons: dict | None = None) -> str:
    """Return a complete, self-contained HTML page with the scan data inlined.

    ``favicons`` are the icons kept with the scan (db.get_scan_favicons),
    embedded so the file shows them without asking anyone for anything."""
    path = frontend_path or _FRONTEND_PATH
    html = path.read_text(encoding="utf-8")
    images = _favicon_images(favicons)
    if images:
        job = {**job, "favicon_images": images}

    # Before anything is inlined, so only the page's own markup is searched.
    html = _ABOUT_THE_SITE_RE.sub("", _PRELOAD_LINK_RE.sub("", _REMOTE_LINK_RE.sub("", html)))
    # Named after the domain it is about, as the file is.
    html = _TITLE_RE.sub(lambda _m: f"<title>{_html.escape(str(job.get('domain') or 'WayTrace'))}</title>", html, count=1)
    head, end, body = html.partition("</head>")
    if end:
        html = _HEAD_NOTE_RE.sub("", head) + end + body

    css = _read_sibling(path, "styles.css")
    if css is not None and _CSS_LINK in html:
        css = _standalone_css(css)
        html = html.replace(
            _CSS_LINK, f"<style>\n{_neutralise(css, 'style')}\n</style>", 1
        )
    for name in _JS_FILES:
        tag = f'<script src="/{name}"></script>'
        js = _read_sibling(path, name) if tag in html else None
        if js is not None:
            html = html.replace(
                tag, f"<script>\n{_neutralise(js, 'script')}\n</script>", 1
            )

    inline = f"{_icon(path)}<script>window.__WAYTRACE_PRELOAD__ = {_safe_json(job)};</script>"
    if "</head>" in html:
        html = html.replace("</head>", f"{inline}</head>", 1)
    else:
        html = inline + html

    # First thing in <head>: a policy only binds what the parser meets after it.
    head = re.search(r"<head\b[^>]*>", html, re.IGNORECASE)
    if head:
        html = html[:head.end()] + _CSP_META + html[head.end():]
    else:
        html = _CSP_META + html
    return html
