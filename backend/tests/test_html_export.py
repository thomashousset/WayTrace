"""Tests for the standalone HTML export builder."""
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from config import settings
from db import init_db, save_job
from main import app
from services.html_export import build_standalone_html


@pytest.fixture
def anyio_backend():
    return "asyncio"


def test_inlines_preload_data_as_valid_json():
    html = build_standalone_html({
        "url_id": "abc",
        "domain": "x.com",
        "status": "completed",
        "results": {"emails": []},
    })
    assert "window.__WAYTRACE_PRELOAD__ = " in html
    # Extract the JSON between the marker and the closing script tag
    marker = "window.__WAYTRACE_PRELOAD__ = "
    start = html.find(marker) + len(marker)
    end = html.find(";</script>", start)
    payload_raw = html[start:end]
    # The block is JSON as it stands: what is escaped is escaped as \\uXXXX.
    payload = json.loads(payload_raw)
    assert payload["domain"] == "x.com"


def test_escapes_script_break_in_domain_field():
    payload_str = "evil</script><script>alert(1)//"
    html = build_standalone_html({
        "url_id": "x",
        "domain": payload_str,
        "status": "completed",
        "results": {},
    })
    # The literal </script><script> must not appear in the inlined block
    marker = "window.__WAYTRACE_PRELOAD__ = "
    start = html.find(marker)
    end = html.find(";</script>", start)
    block = html[start:end]
    assert "</script><script>alert" not in block


def test_inline_appears_before_head_close():
    html = build_standalone_html({"url_id": "a", "domain": "b.com",
                                   "status": "completed", "results": {}})
    if "</head>" in html:
        idx_inline = html.find("__WAYTRACE_PRELOAD__")
        idx_head_close = html.find("</head>")
        assert idx_inline < idx_head_close


@pytest_asyncio.fixture(autouse=True)
async def fresh_db(tmp_path, monkeypatch):
    db_path = str(tmp_path / "wt.db")
    monkeypatch.setattr(settings, "database_url", db_path)
    await init_db(db_path)
    yield
    import db as _db
    _db._db_path = None


@pytest_asyncio.fixture
async def client():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


@pytest.mark.anyio
async def test_export_endpoint_returns_html_attachment(client):
    now = datetime.now(timezone.utc)
    await save_job(
        url_id="exp1", domain="example.com", client_ip="1.1.1.1",
        created_at=now, expires_at=now + timedelta(days=7),
        status="completed",
        meta={"snapshots_analyzed": 5},
        results={"emails": [{"value": "a@b.c"}]},
    )
    r = await client.get("/api/s/exp1/export.html")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/html")
    cd = r.headers["content-disposition"]
    assert "attachment" in cd
    assert "waytrace-example.com" in cd
    body = r.text
    assert "__WAYTRACE_PRELOAD__" in body
    assert "example.com" in body


@pytest.mark.anyio
async def test_export_endpoint_404_when_unknown(client):
    r = await client.get("/api/s/nope/export.html")
    assert r.status_code == 404


@pytest.mark.anyio
async def test_export_endpoint_410_when_expired(client):
    now = datetime.now(timezone.utc)
    await save_job(
        url_id="oldexp", domain="x.com", client_ip="1.1.1.1",
        created_at=now - timedelta(days=8),
        expires_at=now - timedelta(hours=1),
        status="completed", meta={}, results={},
    )
    r = await client.get("/api/s/oldexp/export.html")
    assert r.status_code == 410


@pytest.mark.anyio
async def test_export_sanitizes_unsafe_domain_in_filename(client):
    now = datetime.now(timezone.utc)
    await save_job(
        url_id="weird", domain="../../etc/passwd",
        client_ip="1.1.1.1",
        created_at=now, expires_at=now + timedelta(days=7),
        status="completed", meta={}, results={},
    )
    r = await client.get("/api/s/weird/export.html")
    assert r.status_code == 200
    cd = r.headers["content-disposition"]
    # No slashes / colons / quotes in the suggested filename
    assert "/" not in cd.split('"')[1]
    assert "\\" not in cd.split('"')[1]


# --- The export must actually work offline -----------------------------------
# Every test above asserts on a substring of the HTML. None ever opened the
# file. The frontend was split into index.html + styles.css + app.js at some
# point, and from then on the "standalone" export shipped two dead <link>/
# <script> references: opened from disk it rendered an unstyled home page with
# no scan on it at all, and nothing here noticed.

def _built():
    return build_standalone_html({
        "url_id": "abc", "domain": "x.com",
        "status": "completed", "results": {"emails": []},
    })


def test_the_file_shows_the_mark_in_its_tab():
    """The links of the page to its icons point at a server the file does not
    have: the mark of the site is written in the file, as data its policy lets
    an image be."""
    import base64
    html = _built()
    head = html[:html.index("</head>")]
    icons = re.findall(r"<link\b[^>]*\brel=\"icon\"[^>]*>", head)
    assert len(icons) == 1, icons
    written = re.fullmatch(r'<link rel="icon" href="data:image/svg\+xml;base64,([A-Za-z0-9+/=]+)">', icons[0])
    svg = os.path.join(os.path.dirname(__file__), "..", "..", "frontend", "icons", "icon.svg")
    with open(svg, "rb") as fh:
        assert written and base64.b64decode(written.group(1)) == fh.read()
    assert "img-src data:" in head


def test_export_references_no_external_asset():
    html = _built()
    assert 'href="/styles.css"' not in html
    assert 'src="/app.js"' not in html


def test_export_inlines_the_stylesheet_and_the_script():
    from services.html_export import _FRONTEND_PATH
    html = _built()
    css = (_FRONTEND_PATH.parent / "styles.css").read_text(encoding="utf-8")
    js = (_FRONTEND_PATH.parent / "app.js").read_text(encoding="utf-8")
    # A distinctive line from each file, not the whole body: enough to prove
    # the content travelled, cheap enough not to diff 500 KB.
    font_token = next(l.strip() for l in css.splitlines() if l.strip().startswith("--font:"))
    assert font_token in html
    assert "__WAYTRACE_PRELOAD__" in js and js.count("function") > 50
    assert "window.__WAYTRACE_PRELOAD__" in html
    assert "</style>" in html and "<script>" in html


def test_export_weighs_what_the_three_files_weigh():
    from services.html_export import _FRONTEND_PATH
    total = sum((_FRONTEND_PATH.parent / n).stat().st_size
                for n in ("index.html", "styles.css", "app.js"))
    assert len(_built().encode("utf-8")) > total * 0.9


def test_export_neutralises_closing_tags_hidden_in_the_assets(tmp_path):
    # A stylesheet or a script carrying its own closing tag in a string would
    # break out of the block it is inlined into. Neither file does today; both
    # keep changing.
    (tmp_path / "index.html").write_text(
        '<html><head><link rel="stylesheet" href="/styles.css"></head>'
        '<body><script src="/app.js"></script></body></html>', encoding="utf-8")
    (tmp_path / "styles.css").write_text(
        'body{content:"</style><script>alert(1)</script>"}', encoding="utf-8")
    (tmp_path / "app.js").write_text(
        'var s = "</script><img src=x onerror=alert(1)>";', encoding="utf-8")
    html = build_standalone_html(
        {"url_id": "a", "domain": "b.com", "status": "completed", "results": {}},
        frontend_path=tmp_path / "index.html")
    assert "</style><script>alert(1)" not in html
    assert "</script><img src=x" not in html


# --- A value from an archived page must not be able to break the file --------
# Everything in a report was written by someone else. One page title containing
# "<!--<script" was enough: the HTML parser entered the state where </script>
# no longer closes the block, the data swallowed the rest of the document, and
# the export opened as a blank page with no error anywhere.

_HOSTILE_VALUES = [
    "Acme <!--<script> corp",
    "hello <!--<SCRIPT/ world",
    "evil</script><script>alert(1)//",
    "</SCRIPT ><img src=x onerror=alert(1)>",
    "--> <script>alert(2)</script> <!--",
    "]]> & &lt;script&gt; &amp;",
    "line\u2028separator\u2029here",
]


def _preload_block(html: str) -> str:
    marker = "window.__WAYTRACE_PRELOAD__ = "
    start = html.index(marker) + len(marker)
    return html[start:html.index(";</script>", start)]


def _hostile_job():
    return {
        "url_id": "abc", "domain": "x.com", "status": "completed",
        "meta": {"note": _HOSTILE_VALUES[0]},
        "results": {"html_titles": [{"value": v} for v in _HOSTILE_VALUES]},
    }


def test_no_archived_value_can_leave_the_data_block():
    block = _preload_block(build_standalone_html(_hostile_job()))
    # Nothing the HTML parser reacts to is left in the data: not "</script",
    # not "<!--", not "-->", not "<script". An escape is the only form allowed.
    for ch in ("<", ">", "&", "\u2028", "\u2029"):
        assert ch not in block, f"{ch!r} survived in the data block"
    # And the escaping loses nothing: the browser reads back the same values.
    assert json.loads(block) == _hostile_job()


def test_the_document_survives_a_hostile_value():
    from selectolax.parser import HTMLParser

    def shape(html):
        tree = HTMLParser(html)
        return (len(tree.css("script")), len(tree.css("body > *")),
                tree.css_first("#view-results") is not None)

    clean = shape(_built())
    hostile = shape(build_standalone_html(_hostile_job()))
    # Same number of script blocks, same body: the data block ended where it
    # was supposed to. Before the fix the body came back empty.
    assert hostile == clean
    assert clean[0] >= 3 and clean[1] > 0 and clean[2]


def test_a_comment_opener_in_the_script_cannot_trap_the_parser(tmp_path):
    # app.js has no "<!--" today. The day a string in it does, followed
    # anywhere by "<script", the inlined copy must not hide its own closing tag.
    (tmp_path / "index.html").write_text(
        '<html><head><link rel="stylesheet" href="/styles.css"></head>'
        '<body><p id="after">still here</p><script src="/app.js"></script>'
        '<p id="tail">tail</p></body></html>', encoding="utf-8")
    (tmp_path / "styles.css").write_text("body{color:red}", encoding="utf-8")
    (tmp_path / "app.js").write_text(
        'var a = "<!--"; var b = "<script>"; var re = /<!--x/;', encoding="utf-8")
    html = build_standalone_html(
        {"url_id": "a", "domain": "b.com", "status": "completed", "results": {}},
        frontend_path=tmp_path / "index.html")
    assert "<!--" not in html
    assert 'var a = "\\x3c!--"' in html           # still "<!--" to JavaScript
    from selectolax.parser import HTMLParser
    assert HTMLParser(html).css_first("#tail") is not None


# --- The file may not talk to anyone -------------------------------------------

def test_export_carries_a_policy_that_forbids_every_connection():
    import re
    html = _built()
    meta = re.search(
        r'<meta http-equiv="Content-Security-Policy" content="([^"]+)">', html)
    assert meta, "the exported file has no Content-Security-Policy"
    policy = {d.split()[0]: d.split()[1:] for d in meta.group(1).split(";") if d.strip()}
    # Everything not named falls back to this: no fetch, no frame, no remote
    # image or font, nothing.
    assert policy["default-src"] == ["'none'"]
    # The file is one document with its script and styles inside it.
    assert policy["script-src"] == ["'unsafe-inline'"]
    assert policy["style-src"] == ["'unsafe-inline'"]
    for directive, sources in policy.items():
        for source in sources:
            assert source in ("'none'", "'unsafe-inline'", "data:"), (directive, source)
    assert "connect-src" not in policy            # left to default-src 'none'
    assert policy["base-uri"] == ["'none'"] and policy["form-action"] == ["'none'"]


def test_the_policy_comes_before_anything_it_must_govern():
    html = _built()
    at = html.index('http-equiv="Content-Security-Policy"')
    assert html.index("<head") < at
    for later in ("<script", "<style", "<link", "<title"):
        assert at < html.find(later) or later not in html, f"{later} is parsed before the policy applies"


def test_export_references_no_remote_resource():
    import re
    html = _built()
    # Markup that makes a browser fetch: nothing may point at another host.
    for tag in re.findall(r"<(?:link|script|img|iframe|source|video|audio|object|embed)\b[^>]*>",
                          html, re.I):
        assert not re.search(r"""\b(?:href|src|srcset|data)\s*=\s*["']?(?:https?:)?//""", tag, re.I), tag
    # The stylesheet: no @import, no remote url(), and no font file expected
    # beside a page that has nothing beside it.
    style = html[html.index("<style>"):html.index("</style>")]
    assert "@import" not in style
    assert not re.search(r"""url\(\s*["']?(?:https?:)?//""", style, re.I)
    for face in re.findall(r"@font-face\s*\{[^}]*\}", style, re.I):
        assert not re.search(r"""url\(\s*["']?(?!data:)""", face, re.I), face
    assert "fonts.googleapis.com" not in html and "fonts.gstatic.com" not in html
    assert not re.search(r"""<link\b[^>]*rel\s*=\s*["']?preload""", html, re.I)


def test_remote_references_are_stripped_whatever_the_frontend_ships(tmp_path):
    # The font @import carries semicolons inside its URL: cutting at the first
    # one would leave half a rule at the top of the stylesheet.
    (tmp_path / "index.html").write_text(
        '<html><head>\n'
        '  <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>\n'
        '  <link rel="dns-prefetch" href="//cdn.example.net">\n'
        '  <link rel="preload" href="/fonts/InterVariable.woff2" as="font" type="font/woff2" crossorigin>\n'
        '  <link rel="icon" href="/favicon.ico">\n'
        '  <link rel="stylesheet" href="/styles.css"></head>'
        '<body><script src="/app.js"></script></body></html>', encoding="utf-8")
    (tmp_path / "styles.css").write_text(
        "@import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600&display=swap');\n"
        '@import "https://cdn.example.net/x.css" screen;\n'
        "@import url(local.css);\n"
        "@font-face{font-family:'Inter';src:url('/fonts/InterVariable.woff2') format('woff2');font-display:swap}\n"
        "@font-face{font-family:'Tiny';src:url(data:font/woff2;base64,AAAA) format('woff2')}\n"
        ":root{--font:'Inter',sans-serif}", encoding="utf-8")
    (tmp_path / "app.js").write_text("var a = 1;", encoding="utf-8")
    html = build_standalone_html(
        {"url_id": "a", "domain": "b.com", "status": "completed", "results": {}},
        frontend_path=tmp_path / "index.html")
    assert "fonts.g" not in html and "cdn.example.net" not in html
    assert "@import" not in html and "display=swap" not in html
    # Served fonts cannot follow the file; one embedded as data: can stay.
    assert "/fonts/" not in html and "rel=\"preload\"" not in html
    assert "@font-face{font-family:'Tiny';src:url(data:font/woff2;base64,AAAA)" in html
    assert ":root{--font:'Inter',sans-serif}\n</style>" in html
    assert "favicon.ico" not in html      # nothing is next to a file on a disk


def test_the_report_is_not_presented_as_the_site_it_was_made_on(tmp_path):
    """The page says who wrote WayTrace and how to show it in a link preview:
    a report handed to a client is the investigator's, named after its domain."""
    (tmp_path / "index.html").write_text(
        '<!DOCTYPE html><html><head><meta charset="UTF-8">\n'
        '  <title>WayTrace · the tool</title>\n'
        '  <meta name="description" content="The tool.">\n'
        '  <meta name="author" content="Jane Example">\n'
        '  <!-- Who runs the tool: Jane Example,\n       of the tool.example. -->\n'
        '  <script type="application/ld+json">{"@type":"Person","name":"Jane Example"}</script>\n'
        '  <meta name="theme-color" content="#101113">\n'
        '  <link rel="icon" type="image/png" sizes="32x32" href="/icons/icon-32.png">\n'
        '  <link rel="apple-touch-icon" sizes="180x180" href="/icons/apple-touch-icon.png">\n'
        '  <link rel="manifest" href="/manifest.webmanifest">\n'
        '  <meta property="og:title" content="The tool">\n'
        '  <meta name="twitter:card" content="summary_large_image">\n'
        '</head><body><script src="/app.js"></script></body></html>', encoding="utf-8")
    (tmp_path / "app.js").write_text("var a = 1;", encoding="utf-8")
    html = build_standalone_html({"url_id": "a", "domain": "<b>.example", "status": "completed", "results": {}}, frontend_path=tmp_path / "index.html")
    head = html[:html.index("</head>")]
    assert "Jane Example" not in html and "The tool" not in html
    assert not re.search(r"og:|twitter:|ld\+json|/icons/|manifest|name=\"description\"|<!--", head), head
    assert "<title>&lt;b&gt;.example</title>" in head and 'name="theme-color"' in head
