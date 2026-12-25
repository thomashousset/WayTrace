"""A report shows its favicons from the instance, never from web.archive.org.

Opening a report made the reader's browser load each favicon from
web.archive.org, with no action of theirs: archive.org received the reader's
address, the domain investigated (in the path) and the instance's origin (in
the Referer), for every reader of a shared link. The scan already downloads
those icons to hash them; it now keeps the bytes of the raster ones (bounded,
typed by their first bytes, never an SVG), stores them with the scan, and the
instance serves them under /api/s/{url_id}/favicons/{n}. No request is added
for that: the bytes are those just hashed. The page loads no image from any
other host, the exported file embeds the icons, and the policy says so.
"""
import asyncio
import base64
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

import db
from config import settings
from models import ScanConfig
from services import archive_rate, favicon_hash
from services.favicon_hash import hash_favicons, image_type, keeping, numbered_icons
from services.html_export import build_standalone_html
from store import JobStore, store
from tests.fake_archive import FakeArchive, FakeResponse, quiet_scraper

ROOT = Path(__file__).resolve().parents[2]
APP = (ROOT / "frontend" / "app.js").read_text(encoding="utf-8")

PNG = b"\x89PNG\r\n\x1a\n" + bytes(range(256)) * 4
GIF = b"GIF89a" + b"\x01\x00\x01\x00" + bytes(64)
JPEG = b"\xff\xd8\xff\xe0" + bytes(64)
WEBP = b"RIFF\x40\x00\x00\x00WEBPVP8 " + bytes(64)
ICO = b"\x00\x00\x01\x00\x01\x00" + bytes(range(256)) * 4
SVG = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'
NOW = datetime.now(timezone.utc)


# --- what is kept --------------------------------------------------------------

@pytest.mark.parametrize("data,kind", [
    (PNG, "image/png"), (GIF, "image/gif"), (JPEG, "image/jpeg"), (WEBP, "image/webp"), (ICO, "image/x-icon"),
    (SVG, None), (b"<html><body>not found</body></html>", None),
    (b"\x00\x00\x02\x00\x01\x00" + bytes(32), None),      # a cursor, not an icon
    (b"\x00\x00\x01\x00\x00\x00" + bytes(32), None),      # an icon directory with no image
    (b"", None), (b"GIF8", None),
])
def test_the_type_of_an_icon_is_told_by_its_first_bytes(data, kind):
    assert image_type(data) == kind


@pytest.fixture
def archive(monkeypatch):
    quiet_scraper(monkeypatch)
    monkeypatch.setattr(settings, "archive_rate_per_minute", 100000)
    monkeypatch.setattr(settings, "archive_rate_max", 100000)
    archive_rate.reset()

    def _install(plan):
        return FakeArchive(plan, latency=0).install(monkeypatch, favicon_hash)
    return _install


def _icons():
    return [{"url": "https://ex.com/favicon.ico", "first_seen": "2020-01"},
            {"url": "https://ex.com/icon.svg", "first_seen": "2021-01"},
            {"url": "https://ex.com/apple-touch-icon.png", "first_seen": "2022-01"},
            {"url": "https://ex.com/huge.png", "first_seen": "2023-01"}]


def _plan(n, url):
    if url.endswith("icon.svg"):
        return FakeResponse(body=SVG)
    if url.endswith("huge.png"):
        return FakeResponse(body=PNG + bytes(favicon_hash._KEEP_MAX_BYTES))
    return FakeResponse(body=ICO if url.endswith(".ico") else PNG)


def test_the_icons_hashed_are_kept_without_a_request_more(archive):
    plain = archive(_plan)
    assert asyncio.run(hash_favicons(_icons(), "ex.com")) == 4
    without = len(plain.sent)

    again = archive(_plan)
    favs, kept = _icons(), []

    async def scan():
        with keeping(kept):
            return await asyncio.wait_for(hash_favicons(favs, "ex.com"), timeout=30)
    assert asyncio.run(scan()) == 4
    # The same requests, to the same addresses: keeping costs archive.org nothing.
    assert len(again.sent) == without == 4
    # Every icon is hashed; only the raster ones under the bound are kept.
    assert all("md5" in f for f in favs)
    by_url = {item["url"]: (kind, data) for item, kind, data in kept}
    assert set(by_url) == {"https://ex.com/favicon.ico", "https://ex.com/apple-touch-icon.png"}
    assert by_url["https://ex.com/favicon.ico"] == ("image/x-icon", ICO)
    assert by_url["https://ex.com/apple-touch-icon.png"] == ("image/png", PNG)


def test_outside_a_scan_that_asks_nothing_is_kept():
    item = {"url": "https://ex.com/favicon.ico"}
    assert favicon_hash.keep_icon(item, PNG) is False
    kept = []
    with keeping(kept):
        assert favicon_hash.keep_icon(item, PNG) is True
        assert favicon_hash.keep_icon(item, SVG) is False
    assert favicon_hash.keep_icon(item, PNG) is False
    assert len(kept) == 1


def test_the_numbers_are_stable_and_one_image_is_stored_once(monkeypatch):
    a = {"url": "/a.ico", "first_seen": "2010-01"}
    b = {"url": "/b.png", "first_seen": "2012-01"}
    c = {"url": "/c.png", "first_seen": "2011-01"}             # same bytes as b
    marks, rows = numbered_icons([(b, "image/png", PNG), (a, "image/x-icon", ICO), (c, "image/png", PNG)])
    assert [(m[0]["url"], m[1]) for m in marks] == [("/a.ico", 0), ("/c.png", 1), ("/b.png", 1)]
    assert rows == [(0, "image/x-icon", ICO), (1, "image/png", PNG)]


def test_a_scan_keeps_no_more_than_its_bounds(monkeypatch):
    monkeypatch.setattr(favicon_hash, "_KEEP_MAX_ICONS", 2)
    many = [({"url": f"/{i}.png", "first_seen": f"20{10 + i}-01"}, "image/png", PNG + bytes([i])) for i in range(5)]
    marks, rows = numbered_icons(many)
    assert len(rows) == 2 and [m[1] for m in marks] == [0, 1]
    monkeypatch.setattr(favicon_hash, "_KEEP_MAX_ICONS", 16)
    monkeypatch.setattr(favicon_hash, "_KEEP_MAX_TOTAL", len(PNG) * 3 + 3)
    marks, rows = numbered_icons(many)
    assert len(rows) == 3 and sum(len(r[2]) for r in rows) <= favicon_hash._KEEP_MAX_TOTAL
    # Nothing that is not one of the served types gets a number.
    assert numbered_icons([({"url": "/x.svg"}, "image/svg+xml", SVG)]) == ([], [])


# --- stored with the scan, through the pipeline ----------------------------------

@pytest_asyncio.fixture
async def base(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "database_url", str(tmp_path / "wt.db"))
    await db.init_db(settings.database_url)
    yield
    db._db_path = None


@pytest.fixture
def pipeline(monkeypatch):
    """The real run_scan, with the index, the download and the icon download
    stood in. The icon double hands its bytes over as the real one does."""
    import routers.scan as scan_module
    import store as store_module
    fresh = JobStore()
    monkeypatch.setattr(store_module, "store", fresh)
    monkeypatch.setattr(scan_module, "store", fresh)
    calls = []

    async def _favicons(favicons, domain):
        calls.append(len(favicons))
        for item in favicons:
            data = SVG if item["url"].endswith(".svg") else PNG
            item["md5"] = hashlib.md5(data).hexdigest()
            favicon_hash.keep_icon(item, data)
        return len(favicons)
    monkeypatch.setattr(scan_module, "hash_favicons", _favicons)

    async def _index(domain, **kw):
        return {"snapshots": [{"url": "https://fav.example/", "timestamp": "20200101000000",
                               "status": "200", "mimetype": "text/html", "digest": "A"}], "total_found": 1}
    monkeypatch.setattr(scan_module, "fetch_cdx_snapshots", _index)

    async def _scrape(selected, job_id, on_page=None, stats=None, deadline=None):
        pages = []
        for s in selected:
            page = {"url": s["url"], "timestamp": s["timestamp"],
                    "html": '<html><head><link rel="icon" href="/favicon.png">'
                            '<link rel="icon" type="image/svg+xml" href="/icon.svg"></head>'
                            '<body><p>hello</p></body></html>'}
            if on_page:
                await on_page(page)
            pages.append(page)
        if stats is not None:
            stats.update({"budget_exhausted": False, "dropped": 0, "requested": len(selected),
                          "requests": len(selected), "connections": 1})
        return pages
    monkeypatch.setattr(scan_module, "scrape_snapshots", _scrape)
    return scan_module, fresh, calls


@pytest.mark.asyncio
async def test_a_scan_stores_the_icons_it_hashed_and_names_them_on_their_findings(base, pipeline):
    scan_module, fresh, calls = pipeline
    res = await fresh.create_job("fav.example", "9.9.9.9")
    await scan_module.run_scan(res["job_id"], ScanConfig())
    job = await db.get_job_by_url_id(res["url_id"])
    assert job["status"] == "completed" and calls == [2]
    favs = {f["url"]: f for f in job["results"]["favicons"]}
    png = next(f for u, f in favs.items() if u.endswith("favicon.png"))
    svg = next(f for u, f in favs.items() if u.endswith("icon.svg"))
    assert png["image"] == 0 and "image" not in svg        # an SVG is hashed, never kept
    assert await db.get_scan_favicons(res["url_id"]) == {0: ("image/png", PNG)}
    # Deleted with its scan.
    await db.delete_job(res["url_id"])
    assert await db.get_scan_favicons(res["url_id"]) == {}


# --- served by the instance -----------------------------------------------------

@pytest_asyncio.fixture
async def client(tmp_path):
    from main import app
    await store._reset_for_tests()
    await db.init_db(str(tmp_path / "wt.db"))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c
    await store._reset_for_tests()
    db._db_path = None


async def _seed(url_id, icons, *, expires=NOW + timedelta(days=1)):
    results = {"favicons": [{"value": f"https://fav.example/{n}.png", "url": f"https://fav.example/{n}.png",
                             "image": n, "first_seen": "2020-01", "last_seen": "2024-01",
                             "source_url": "https://web.archive.org/web/20200101000000/https://fav.example/"}
                            for n, _k, _d in icons]}
    await db.save_job(url_id=url_id, domain="fav.example", client_ip=None, created_at=NOW, expires_at=expires,
                      status="completed", meta={}, results=results)
    await db.save_scan_favicons(url_id, icons)


@pytest.mark.asyncio
async def test_a_kept_icon_is_served_with_the_headers_of_every_scan_route(client):
    await _seed("scanF", [(0, "image/png", PNG), (1, "image/x-icon", ICO)])
    r = await client.get("/api/s/scanF/favicons/0")
    assert r.status_code == 200 and r.content == PNG
    assert r.headers["content-type"] == "image/png"
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["cache-control"] == "no-store"
    assert r.headers["referrer-policy"] == "no-referrer"
    assert "noindex" in r.headers["x-robots-tag"]
    r = await client.get("/api/s/scanF/favicons/1")
    assert r.status_code == 200 and r.headers["content-type"] == "image/x-icon" and r.content == ICO


@pytest.mark.asyncio
async def test_what_is_not_a_kept_icon_of_a_live_scan_is_refused(client):
    await _seed("scanG", [(0, "image/png", PNG)])
    assert (await client.get("/api/s/scanG/favicons/1")).status_code == 404
    assert (await client.get("/api/s/scanG/favicons/-1")).status_code == 404
    assert (await client.get("/api/s/scanG/favicons/x")).status_code == 422
    assert (await client.get("/api/s/nope/favicons/0")).status_code == 404
    await _seed("scanOld", [(0, "image/png", PNG)], expires=NOW - timedelta(minutes=1))
    assert (await client.get("/api/s/scanOld/favicons/0")).status_code == 410


@pytest.mark.asyncio
async def test_a_row_whose_bytes_are_not_its_type_is_not_served(client):
    # Whatever wrote it: an SVG under an image type never leaves.
    await _seed("scanH", [(0, "image/png", SVG), (1, "image/svg+xml", SVG)])
    assert (await client.get("/api/s/scanH/favicons/0")).status_code == 404
    assert (await client.get("/api/s/scanH/favicons/1")).status_code == 404


@pytest.mark.asyncio
async def test_the_sweep_takes_the_icons_of_the_scans_that_are_gone(client):
    await _seed("scanI", [(0, "image/png", PNG)])
    await db.save_scan_favicons("orphan", [(0, "image/png", PNG)])
    await db.delete_expired_jobs()
    assert await db.get_scan_favicons("orphan") == {}
    assert await db.get_scan_favicons("scanI") == {0: ("image/png", PNG)}


@pytest.mark.asyncio
async def test_the_table_comes_with_migration_25(tmp_path):
    path = str(tmp_path / "m.db")
    await db.init_db(path)
    try:
        conn = await db.get_db()
        try:
            version = (await (await conn.execute("PRAGMA user_version")).fetchone())[0]
            cols = [r[1] for r in await (await conn.execute("PRAGMA table_info(scan_favicons)")).fetchall()]
        finally:
            await conn.close()
        assert version >= 25 and cols == ["url_id", "n", "content_type", "data"]
        # Run again: nothing to apply, nothing raised.
        await db.init_db(path)
    finally:
        db._db_path = None


# --- the exported file ----------------------------------------------------------

def _preload(html: str) -> dict:
    m = re.search(r"window\.__WAYTRACE_PRELOAD__ = (\{.*?\});</script>", html, re.S)
    return json.loads(m.group(1))


def test_the_export_embeds_the_kept_icons_and_nothing_else():
    job = {"url_id": "e1", "domain": "fav.example", "status": "completed", "meta": {}, "results": {}}
    html = build_standalone_html(job, favicons={0: ("image/png", PNG), 1: ("image/svg+xml", SVG),
                                                2: ("image/png", SVG)})
    images = _preload(html)["favicon_images"]
    assert images == {"0": "data:image/png;base64," + base64.b64encode(PNG).decode()}
    assert "<svg xmlns" not in html.split("__WAYTRACE_PRELOAD__", 1)[1]
    # Without any, the key is not there at all.
    assert "favicon_images" not in _preload(build_standalone_html(job))


@pytest.mark.asyncio
async def test_the_export_route_embeds_the_icons_of_the_scan(client):
    await _seed("scanX", [(0, "image/png", PNG)])
    r = await client.get("/api/s/scanX/export.html")
    assert r.status_code == 200
    assert _preload(r.text)["favicon_images"]["0"].startswith("data:image/png;base64,")


# --- the policy, and the page ---------------------------------------------------

@pytest.mark.asyncio
async def test_the_policy_allows_images_from_the_instance_only(client):
    import main
    img = re.search(r"img-src ([^;]*);", main._CSP).group(1).split()
    assert img == ["'self'", "data:"]
    r = await client.get("/")
    assert "img-src 'self' data:;" in r.headers["content-security-policy"]


def test_the_page_builds_no_image_address_on_another_host():
    # Every <img> of the page takes its address from a local file or from
    # _r2FavSrc, and _r2FavSrc only ever builds an instance path or reads an
    # embedded data: image.
    srcs = re.findall(r'<img\b[^>]*\bsrc="([^"]*)"', APP)
    # A page may also show an image it embeds itself, through _dataImg, which
    # lets only a data:image address through.
    assert srcs and all(s.startswith("/icons/") or s == "${escAttr(_r2FavSrc(f))}"
                        or s == "${escAttr(_r2FavSrc(favs[0]))}" or s == "${shot}" for s in srcs), srcs
    fav = APP[APP.index("function _r2FavSrc("):]
    fav = fav[:fav.index("\n}\n")]
    assert "web.archive.org" not in fav and "source_url" not in fav
    # An address set from script on an element made here: a script is the
    # business of script-src, not of img-src.
    for m in re.finditer(r"(\w+)\.src\s*=", APP):
        made = re.search(r"const %s = document\.createElement\('(\w+)'\)" % m.group(1),
                         APP[max(0, m.start() - 400):m.start()])
        assert made and made.group(1) == "script", APP[m.start():m.start() + 60]
    assert "new Image" not in APP


def _node():
    for cand in (os.environ.get("WT_NODE"), shutil.which("node")):
        if not cand:
            continue
        try:
            if subprocess.run([cand, "-e", "0"], capture_output=True, timeout=20).returncode == 0:
                return cand
        except (OSError, subprocess.SubprocessError):
            continue
    return None


def _fn(name: str) -> str:
    m = re.search(r"^function " + re.escape(name) + r"\(", APP, re.M)
    return APP[m.start():APP.index("\n}\n", m.start()) + 2]


def _line(prefix: str) -> str:
    return re.search(r"^" + re.escape(prefix) + r".*$", APP, re.M).group(0)


@pytest.mark.skipif(not _node(), reason="no node binary (set WT_NODE to run the page's own code)")
def test_a_favicon_is_an_instance_path_an_embedded_image_or_nothing():
    data = "data:image/png;base64," + base64.b64encode(PNG).decode()
    script = "\n".join([
        "let IS_EXPORT = false;",
        "let _r2 = { job: { url_id: 'a/b c' } };", (ROOT / "frontend" / "demo.js").read_text(encoding="utf-8"),
        _line("const FAV_DATA_RE = "), _fn("_r2FavSrc"), _fn("_r2FavArchived"),
        "const src = (m) => _r2FavSrc({ metadata: m });",
        "const out = {",
        " kept: src({ image: 2 }), none: src({}), str: src({ image: '2' }), neg: src({ image: -1 }),",
        " remote: src({ source_url: 'https://web.archive.org/web/2020/https://x.example/', url: '/favicon.ico' }),",
        "};",
        "IS_EXPORT = true;",
        f"_r2.job.favicon_images = {{ '0': {json.dumps(data)}, '1': 'https://evil.example/x.png', '2': 'data:text/html;base64,PGI+' }};",
        "out.exp = src({ image: 0 }); out.expRemote = src({ image: 1 }); out.expHtml = src({ image: 2 }); out.expNone = src({ image: 3 });",
        "out.proto = src({ image: 'constructor' });",
        "out.arch = _r2FavArchived({ metadata: { source_url: 'https://web.archive.org/web/20200101000000/https://x.example/a/', url: '../favicon.ico' } });",
        "out.archOther = _r2FavArchived({ metadata: { source_url: 'https://other.example/x/web.archive.org/web/2020/https://x.example/', url: '/f.ico' } });",
        "console.log(JSON.stringify(out));",
    ])
    out = json.loads(subprocess.run([_node(), "-e", script], capture_output=True, text=True, check=True).stdout)
    assert out["kept"] == "/api/s/a%2Fb%20c/favicons/2"
    assert out["none"] == out["str"] == out["neg"] == out["remote"] == ""
    assert out["exp"] == data
    assert out["expRemote"] == out["expHtml"] == out["expNone"] == out["proto"] == ""
    # The link a reader may open to see an icon the scan did not keep.
    assert out["arch"] == "https://web.archive.org/web/20200101000000im_/https://x.example/favicon.ico"
    assert out["archOther"] == ""
