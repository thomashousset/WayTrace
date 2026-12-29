"""Coverage for the static-asset surface served by main.py.

These routes have no business logic but are part of the public contract:
- Direct share URLs (path-only /s/{url_id}) must serve the SPA shell so
  pasted/email-stripped links don't 404.
- /favicon.ico must be a multi-resolution ICO (browsers pick the best frame).
- /manifest.webmanifest must be valid JSON with all icon sizes referenced.
- /icons/* must be mounted from the frontend bundle.
"""
import json
import os
import struct
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from main import app


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.mark.anyio
async def test_root_serves_html_shell():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        r = await c.get("/")
    assert r.status_code == 200
    assert "<!DOCTYPE html>" in r.text
    assert "<title>" in r.text


@pytest.mark.anyio
async def test_share_url_path_only_serves_shell():
    """A direct /s/{url_id} URL (no hash fragment) must serve the SPA shell.

    Without this, pasted links and email-stripped URLs 404 because the
    backend only knows about /api/s/{url_id}, not /s/{url_id}. The JS in
    the shell promotes the path to the hash router on boot.
    """
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        r = await c.get("/s/anyTokenHere123")
    assert r.status_code == 200
    assert "<!DOCTYPE html>" in r.text


@pytest.mark.anyio
async def test_favicon_ico_is_multi_resolution():
    """favicon.ico must contain every frame size, from 16 to 256.

    Modern browsers, Windows pinned-tab UI, and HiDPI desktops look for
    32x32+ frames; a single 16x16 ICO renders blurry everywhere except
    the address bar, and a shortcut on a desktop asks for 256.
    """
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        r = await c.get("/favicon.ico")
    assert r.status_code == 200
    body = r.content
    # ICO header: reserved(2) + type(2) + count(2)
    _, ico_type, count = struct.unpack("<HHH", body[:6])
    assert ico_type == 1, "not an ICO file"
    # From a tab to a desktop icon: 256 is written 0. Each frame is a PNG of
    # the size its entry says, and the mark of icon.svg (test_brand.py).
    sizes = []
    for i in range(count):
        width, height, _, _, _, _, length, at = struct.unpack("<BBBBHHII", body[6 + 16 * i:22 + 16 * i])
        frame = body[at:at + length]
        assert frame[:8] == b"\x89PNG\r\n\x1a\n"
        assert struct.unpack(">II", frame[16:24]) == (width or 256, height or 256)
        sizes.append(width or 256)
    assert sizes == [16, 24, 32, 48, 64, 128, 256]


@pytest.mark.anyio
async def test_manifest_references_icons():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        r = await c.get("/manifest.webmanifest")
    assert r.status_code == 200
    manifest = json.loads(r.content)
    assert manifest["name"] == "WayTrace"
    icon_sizes = {icon["sizes"] for icon in manifest["icons"]}
    # Must include at least 192 and 512 for Add-to-Home-Screen on Android.
    assert "192x192" in icon_sizes
    assert "512x512" in icon_sizes
    # Must include at least one maskable icon for adaptive Android launchers.
    assert any(i.get("purpose") == "maskable" for i in manifest["icons"])


@pytest.mark.anyio
async def test_icons_mount_serves_png():
    """The /icons mount must serve the PNG bundle (not 404)."""
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        r = await c.get("/icons/icon-192.png")
    assert r.status_code == 200
    assert r.headers["content-type"] == "image/png"
    # First 4 bytes of any PNG are the signature.
    assert r.content[:4] == b"\x89PNG"


# --- Entry files: a real 304, and compression ---------------------------------
# /, /styles.css and /app.js are sent with "Cache-Control: no-cache", which
# asks the browser to check before reusing its copy. The check never succeeded:
# the server sent an ETag and then ignored the one that came back, so every
# page load transferred all three files again, uncompressed (540 KB).

import asyncio
from email.utils import formatdate, parsedate_to_datetime
from pathlib import Path

import main
from config import settings

_FRONTEND = Path(main.__file__).resolve().parent.parent / "frontend"
ENTRY = [("/app.js", "app.js", "text/javascript"),
         ("/styles.css", "styles.css", "text/css"),
         ("/", "index.html", "text/html")]


@pytest.fixture
def no_instance_defaults(monkeypatch):
    # "/" is the file on disk only when no default theme or name is injected.
    monkeypatch.setattr(settings, "default_theme", "")
    monkeypatch.setattr(settings, "instance_name", "")


async def _get(path, headers=None):
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        return await c.get(path, headers=headers or {})


@pytest.mark.anyio
@pytest.mark.parametrize("path,name,media", ENTRY)
async def test_entry_file_is_served_compressed(path, name, media, no_instance_defaults):
    r = await _get(path, {"Accept-Encoding": "gzip"})
    assert r.status_code == 200
    assert r.headers["content-encoding"] == "gzip"
    assert r.headers["content-type"].startswith(media)
    assert "Accept-Encoding" in r.headers["vary"]
    raw = (_FRONTEND / name).read_bytes()
    assert r.content == raw                      # httpx decoded it: same bytes
    # What crossed the wire is a fraction of the file.
    assert int(r.headers["content-length"]) < len(raw) * 0.45


@pytest.mark.anyio
@pytest.mark.parametrize("path,name,media", ENTRY)
async def test_entry_file_is_served_plain_to_a_client_that_asks_for_it(
        path, name, media, no_instance_defaults):
    r = await _get(path, {"Accept-Encoding": "identity"})
    assert r.status_code == 200
    assert "content-encoding" not in r.headers
    assert r.content == (_FRONTEND / name).read_bytes()


@pytest.mark.anyio
@pytest.mark.parametrize("path,name,media", ENTRY)
@pytest.mark.parametrize("encoding", ["gzip", "identity"])
async def test_if_none_match_gets_a_304(path, name, media, encoding, no_instance_defaults):
    first = await _get(path, {"Accept-Encoding": encoding})
    etag = first.headers["etag"]
    # A strong validator: quoted, no W/ prefix.
    assert etag.startswith('"') and etag.endswith('"')
    again = await _get(path, {"Accept-Encoding": encoding, "If-None-Match": etag})
    assert again.status_code == 304
    assert again.content == b""
    assert "content-length" not in again.headers or again.headers["content-length"] == "0"
    # A 304 repeats the headers a cache needs to keep its copy.
    assert again.headers["etag"] == etag
    assert again.headers["cache-control"] == "no-cache"
    # A list, or the weak form a compressing proxy rewrites it to, still match.
    for sent in (f'"nope", {etag}', f"W/{etag}", "*"):
        assert (await _get(path, {"Accept-Encoding": encoding,
                                  "If-None-Match": sent})).status_code == 304


@pytest.mark.anyio
@pytest.mark.parametrize("path,name,media", ENTRY)
async def test_a_stale_etag_gets_the_file(path, name, media, no_instance_defaults):
    r = await _get(path, {"If-None-Match": '"0123456789abcdef0123456789abcdef"'})
    assert r.status_code == 200
    assert r.content == (_FRONTEND / name).read_bytes()


@pytest.mark.anyio
async def test_the_two_encodings_do_not_share_an_etag(no_instance_defaults):
    # A strong ETag names exact bytes, and the two bodies differ.
    plain = (await _get("/app.js", {"Accept-Encoding": "identity"})).headers["etag"]
    packed = (await _get("/app.js", {"Accept-Encoding": "gzip"})).headers["etag"]
    assert plain != packed
    r = await _get("/app.js", {"Accept-Encoding": "gzip", "If-None-Match": plain})
    assert r.status_code == 200


@pytest.mark.anyio
@pytest.mark.parametrize("path,name,media", ENTRY)
async def test_if_modified_since_gets_a_304(path, name, media, no_instance_defaults):
    first = await _get(path)
    stamp = first.headers["last-modified"]
    assert (await _get(path, {"If-Modified-Since": stamp})).status_code == 304
    before = formatdate(parsedate_to_datetime(stamp).timestamp() - 3600, usegmt=True)
    assert (await _get(path, {"If-Modified-Since": before})).status_code == 200
    assert (await _get(path, {"If-Modified-Since": "not a date"})).status_code == 200
    # When both are sent the ETag decides alone (RFC 9110 13.1.3).
    r = await _get(path, {"If-Modified-Since": stamp, "If-None-Match": '"other"'})
    assert r.status_code == 200


@pytest.mark.anyio
async def test_an_edited_file_is_served_at_once_with_a_new_etag(tmp_path, monkeypatch):
    # The dev compose file mounts frontend/ live: an edit must not wait for a
    # restart, and the browser's old ETag must stop matching.
    (tmp_path / "app.js").write_text("var v = 1;", encoding="utf-8")
    monkeypatch.setattr(main, "FRONTEND_DIR", tmp_path)
    one = await _get("/app.js")
    assert one.text == "var v = 1;"
    (tmp_path / "app.js").write_text("var v = 2; // edited", encoding="utf-8")
    two = await _get("/app.js", {"If-None-Match": one.headers["etag"]})
    assert two.status_code == 200
    assert two.text == "var v = 2; // edited"
    assert two.headers["etag"] != one.headers["etag"]


@pytest.mark.anyio
async def test_the_page_with_injected_defaults_also_revalidates(monkeypatch):
    monkeypatch.setattr(settings, "config_panel_enabled", True)
    monkeypatch.setattr(settings, "default_theme", "terminal")
    monkeypatch.setattr(settings, "instance_name", "My Lab")
    first = await _get("/")
    assert "My Lab" in first.text
    # Its content follows a setting, not a file: no date to go by, only the ETag.
    assert "last-modified" not in first.headers
    etag = first.headers["etag"]
    assert (await _get("/", {"If-None-Match": etag})).status_code == 304
    monkeypatch.setattr(settings, "instance_name", "Renamed")
    changed = await _get("/", {"If-None-Match": etag})
    assert changed.status_code == 200 and "Renamed" in changed.text


# --- Fonts are served from here, and the policy no longer names a CDN --------

@pytest.mark.anyio
async def test_fonts_are_served_with_a_long_cache():
    fonts = sorted(p.name for p in (_FRONTEND / "fonts").glob("*.woff2"))
    assert fonts, "frontend/fonts holds no woff2 file"
    for name in fonts:
        r = await _get(f"/fonts/{name}", {"Accept-Encoding": "gzip"})
        assert r.status_code == 200, name
        assert r.headers["content-type"] == "font/woff2"
        assert r.content[:4] == b"wOF2"
        assert r.headers["cache-control"] == "public, max-age=31536000, immutable"
        # woff2 is already compressed: gzip on top only burns CPU.
        assert "content-encoding" not in r.headers
    # And like the icons, a font the browser already has costs a 304.
    again = await _get(f"/fonts/{fonts[-1]}", {"If-None-Match": r.headers["etag"]})
    assert again.status_code == 304
    assert (await _get("/fonts/nope.woff2")).status_code == 404


@pytest.mark.anyio
async def test_the_policy_allows_no_third_party_font_or_style_host():
    csp = (await _get("/")).headers["content-security-policy"]
    policy = {d.split()[0]: d.split()[1:] for d in csp.split(";") if d.strip()}
    assert policy["style-src"] == ["'self'", "'unsafe-inline'"]
    assert policy["font-src"] == ["'self'", "data:"]
    assert "googleapis" not in csp and "gstatic" not in csp
    # The interface still relies on inline handlers; removing this is its own job.
    assert "'unsafe-inline'" in policy["script-src"]
    assert policy["connect-src"] == ["'self'"] and policy["frame-ancestors"] == ["'none'"]


# --- API responses are compressed too, the progress stream is not -------------

@pytest.mark.anyio
async def test_a_large_api_response_is_compressed(tmp_path, monkeypatch):
    from datetime import datetime, timedelta, timezone
    import db as dbmod
    monkeypatch.setattr(settings, "database_url", str(tmp_path / "wt.db"))
    await dbmod.init_db(str(tmp_path / "wt.db"))
    try:
        now = datetime.now(timezone.utc)
        results = {"emails": [{"value": f"user{i}@example.com", "first_seen": "2020-01",
                               "last_seen": "2021-01", "occurrences": i} for i in range(400)]}
        await dbmod.save_job(url_id="big1", domain="example.com", client_ip="1.1.1.1",
                             created_at=now, expires_at=now + timedelta(days=7),
                             status="completed", meta={}, results=results)
        r = await _get("/api/s/big1", {"Accept-Encoding": "gzip"})
        assert r.status_code == 200
        assert r.headers["content-encoding"] == "gzip"
        assert r.json()["results"] == results
        small = await _get("/api/health", {"Accept-Encoding": "gzip"})
        assert "content-encoding" not in small.headers       # not worth the header
    finally:
        dbmod._db_path = None


@pytest.mark.anyio
async def test_the_progress_stream_is_not_compressed():
    # A compressor holds bytes back until it has enough of them; an event
    # stream that waits is a progress bar that does not move. The stream must
    # reach the browser as it is written, whatever its size.
    from store import store
    await store._reset_for_tests()
    try:
        res = await store.create_job("stream.example.com", client_ip="9.9.9.9")
        job = store._jobs[res["job_id"]]
        big = {"emails": [{"value": f"user{i}@example.com"} for i in range(500)]}
        job.update(status="completed", progress=100, step="done", meta={"n": 1}, results=big)

        sent = []
        first = [{"type": "http.request", "body": b"", "more_body": False}]

        async def receive():
            # The request, then silence: the client stays connected.
            if first:
                return first.pop()
            await asyncio.Event().wait()

        async def send(message):
            sent.append(message)

        path = f"/api/jobs/{res['job_id']}/stream"
        await app({"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
                   "method": "GET", "scheme": "http", "path": path, "raw_path": path.encode(),
                   "query_string": b"", "root_path": "",
                   "headers": [(b"host", b"test"), (b"accept-encoding", b"gzip, deflate, br"),
                               (b"accept", b"text/event-stream")],
                   "client": ("127.0.0.1", 1), "server": ("test", 80)}, receive, send)
    finally:
        await store._reset_for_tests()

    start = sent[0]
    headers = {k.decode().lower(): v.decode() for k, v in start["headers"]}
    assert start["status"] == 200
    assert headers["content-type"].startswith("text/event-stream")
    assert "content-encoding" not in headers
    assert headers["cache-control"] == "no-cache"            # its own, not no-store
    body = b"".join(m.get("body", b"") for m in sent[1:])
    assert len(body) > 5000                                   # far past the gzip threshold
    # Readable as sent: an SSE frame, not a gzip member.
    text = body.decode("utf-8")
    assert text.startswith("id: 1\nevent: complete\ndata: ")
    assert text.endswith("\n\n")
    assert json.loads(text.split("data: ", 1)[1])["results"] == big


@pytest.mark.anyio
async def test_the_stream_route_bypasses_compression_whatever_its_content_type():
    # Not left to the installed Starlette's list of excluded content types:
    # the versions this project accepts do not all have one.
    async def inner(scope, receive, send):
        await send({"type": "http.response.start", "status": 200,
                    "headers": [(b"content-type", b"text/plain; charset=utf-8")]})
        await send({"type": "http.response.body", "body": b"x" * 4096, "more_body": True})
        await send({"type": "http.response.body", "body": b"y" * 4096, "more_body": False})

    async def run(path):
        sent = []

        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(message):
            sent.append(message)

        mw = main._GZipExceptStreamMiddleware(inner, minimum_size=1024, compresslevel=6)
        await mw({"type": "http", "method": "GET", "path": path,
                  "headers": [(b"accept-encoding", b"gzip")]}, receive, send)
        encodings = [v for k, v in sent[0]["headers"] if k.lower() == b"content-encoding"]
        return encodings, b"".join(m.get("body", b"") for m in sent[1:])

    encodings, body = await run("/api/jobs/abc/stream")
    assert encodings == [] and body == b"x" * 4096 + b"y" * 4096
    encodings, body = await run("/api/s/abc")
    assert encodings == [b"gzip"] and len(body) < 500


# --- Responses that carry a scan token ------------------------------------------

@pytest_asyncio.fixture
async def empty_db(tmp_path, monkeypatch):
    import db as dbmod
    monkeypatch.setattr(settings, "database_url", str(tmp_path / "wt.db"))
    await dbmod.init_db(str(tmp_path / "wt.db"))
    yield
    dbmod._db_path = None


@pytest.mark.anyio
async def test_token_bearing_responses_are_not_stored_and_send_no_referrer(empty_db):
    for path in ("/s/anyTokenHere123", "/api/s/anyTokenHere123",
                 "/api/s/anyTokenHere123/export.json", "/api/s/anyTokenHere123/search?q=x"):
        r = await _get(path)
        assert r.headers["cache-control"] == "no-store", path
        assert r.headers["referrer-policy"] == "no-referrer", path
    for path in ("/api/jobs/00000000-0000-0000-0000-000000000000", "/api/local-scans"):
        assert (await _get(path)).headers["cache-control"] == "no-store", path
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        r = await c.post("/api/scan", json={"domain": "not a domain"})
    assert r.headers["cache-control"] == "no-store"


@pytest.mark.anyio
async def test_pages_without_a_token_keep_their_own_policy(no_instance_defaults):
    home = await _get("/")
    assert home.headers["cache-control"] == "no-cache"
    assert home.headers["referrer-policy"] == "strict-origin-when-cross-origin"
    health = await _get("/api/health")
    assert "cache-control" not in health.headers
    icon = await _get("/icons/icon-192.png")
    assert icon.headers["cache-control"] == "public, max-age=2592000"
