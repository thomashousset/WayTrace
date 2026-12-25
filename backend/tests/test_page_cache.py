"""The archived pages kept on disk (services/page_cache.py), off by default.

- Off, nothing is written and a second scan sends what the first one sent.
- On, a second scan of the same captures sends no page request, and gives the
  same report. The rate, the pauses and what ends a scan do not change, and
  nothing is ever asked twice that was not before.
- What is kept is named after the capture, not after the digest of its body.
- It is bounded, and goes with the last scan that justifies it.
- A damaged file, a full disk or a database that does not answer never costs
  the scan.
"""
import asyncio
import errno
import gzip
import json
import os
import stat
import sys
import time
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import aiohttp
import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

import db
from config import Settings, settings
from models import ScanConfig
from services import archive_health, archive_rate, identity, page_cache, runtime_config, scraper
from store import JobStore
from tests.fake_archive import ChunkedBody, FakeArchive, FakeResponse
from tests.node_page import needs_node, page

ROOT = Path(__file__).resolve().parents[2]
DOMAIN = "kept.example"


def _body(i: int) -> bytes:
    return (f"<html><head><title>Page {i}</title></head><body>person{i}@{DOMAIN}"
            f" <a href='/p{i + 1}'>next</a></body></html>").encode()


def _capture(body: bytes, status: int = 200, piece: int = 4096, **headers) -> FakeResponse:
    """An answer as the Wayback Machine sends the page it kept."""
    return FakeResponse(status, {
        "Memento-Datetime": "Wed, 01 Jan 2020 00:00:00 GMT", "Content-Length": str(len(body)),
        "x-archive-orig-content-type": "text/html; charset=utf-8", "x-archive-orig-server": "nginx/1.18",
        **headers}, body, piece)


def _snaps(n: int = 6, first: int = 0) -> list[dict]:
    return [{"timestamp": f"{2004 + i}0101000000", "url": f"http://{DOMAIN}/p{i}"}
            for i in range(first, first + n)]


def _page_number(url: str) -> int:
    return int(url.rsplit("/p", 1)[1])


@pytest_asyncio.fixture
async def base(tmp_path, monkeypatch):
    """A database, a job store and a scraper that does not wait between pages."""
    import routers.scan as scan_module
    import store as store_module
    monkeypatch.setattr(settings, "database_url", str(tmp_path / "data" / "wt.db"))
    (tmp_path / "data").mkdir()
    for name, value in (("scrape_delay_min", 0.0), ("scrape_delay_max", 0.0), ("scrape_max_retries", 0),
                        ("archive_rate_burst", 50), ("page_cache_enabled", True),
                        ("page_cache_max_mb", 500), ("scan_retention_days", 14), ("config_panel_enabled", True)):
        monkeypatch.setattr(settings, name, value)
    archive_rate.reset()
    monkeypatch.setattr(identity, "_instance_id", "abc123")
    monkeypatch.setitem(page_cache._told, "ignored", False)
    fresh = JobStore()
    for module in (store_module, scan_module, scraper):
        monkeypatch.setattr(module, "store", fresh)

    async def _no_favicons(*a, **k):
        return 0
    monkeypatch.setattr(scan_module, "hash_favicons", _no_favicons)
    await db.init_db(settings.database_url)
    yield fresh
    db._db_path = None


@pytest.fixture
def folder(tmp_path):
    return tmp_path / "data" / "page-cache"


@pytest.fixture
def archive(monkeypatch):
    return FakeArchive(lambda _n, url: _capture(_body(_page_number(url))), latency=0).install(monkeypatch, scraper)


async def _scan(jobs, snaps, domain=DOMAIN) -> dict:
    """A whole scan, handed its captures: the saved row, results included."""
    import routers.scan as scan_module
    made = await jobs.create_job(domain, "127.0.0.1", ScanConfig(), snaps)
    await scan_module.run_scan(made["job_id"])
    return {**await db.get_job_by_url_id(made["url_id"]), "job_id": made["job_id"]}


async def _scrape(jobs, snaps, stats=None, url_id=None):
    """The download alone, for a job that is stored."""
    made = await jobs.create_job(DOMAIN, "127.0.0.1", None, None)
    pages = await scraper.scrape_snapshots(snaps, made["job_id"], stats=stats)
    await jobs.finish_job(made["job_id"])
    return pages, made["url_id"]


def _files(folder) -> list[Path]:
    return sorted(folder.glob("*.page")) if folder.is_dir() else []


async def _reasons() -> int:
    conn = await db.get_db()
    try:
        return (await (await conn.execute("SELECT COUNT(*) FROM scan_kept_pages")).fetchone())[0]
    finally:
        await conn.close()


# --- off, the default ----------------------------------------------------------

def test_it_is_off_by_default():
    stock = Settings(_env_file=None)
    assert stock.page_cache_enabled is False and stock.page_cache_max_mb == 500


@pytest.mark.asyncio
async def test_off_nothing_is_written_and_the_second_scan_asks_again(base, folder, archive, monkeypatch):
    monkeypatch.setattr(settings, "page_cache_enabled", False)
    touched = []
    for name in ("_prepare", "_write", "_load", "_clear"):
        monkeypatch.setattr(page_cache, name, lambda *a, _n=name, **k: touched.append(_n))
    updates = []
    real = base.update_job

    async def _seen(job_id, **fields):
        updates.append(fields)
        await real(job_id, **fields)
    monkeypatch.setattr(base, "update_job", _seen)

    first = await _scan(base, _snaps())
    asked = [url for _at, url in archive.sent]
    second = await _scan(base, _snaps())
    assert len(asked) == 6 and len(archive.sent) == 12
    assert sorted(url for _at, url in archive.sent[6:]) == sorted(asked)
    await page_cache.sweep()
    assert touched == [] and not folder.exists() and await _reasons() == 0
    # Nothing says a word of it either: neither the report, nor its progress.
    for scan in (first, second):
        assert "pages_from_cache" not in scan["meta"] and scan["meta"]["pages_scraped"] == 6
    assert _comparable(second) == _comparable(first)
    assert not any("pages_from_cache" in fields for fields in updates)


# --- on ------------------------------------------------------------------------

def _comparable(scan: dict) -> dict:
    """A report without what tells one run from another: its times, what it
    cost, and the order of equal findings, which is that the pages came in
    (a highlight quotes the first few: its rule and its figures are compared)."""
    meta = {k: v for k, v in scan["meta"].items()
            if k not in ("scan_duration_seconds", "timings", "archive", "requests_sent",
                         "connections_opened", "pages_from_cache")}
    results = {category: sorted(json.dumps(item, sort_keys=True) for item in items)
               for category, items in scan["results"].items()}
    results["highlights"] = [(h["key"], h.get("params")) for h in scan["results"]["highlights"]]
    return {"meta": meta, "results": results}


@pytest.mark.asyncio
async def test_a_second_scan_sends_no_page_request_and_gives_the_same_report(base, folder, archive):
    first = await _scan(base, _snaps())
    assert len(archive.sent) == 6 and len(_files(folder)) == 6
    assert first["meta"]["pages_from_cache"] == 0 and first["meta"]["pages_scraped"] == 6

    second = await _scan(base, _snaps())
    assert len(archive.sent) == 6                              # not one more
    assert second["meta"]["pages_from_cache"] == 6 == second["meta"]["pages_scraped"]
    assert _comparable(second) == _comparable(first)
    # The headers of the capture come with it: they are findings of their own.
    assert second["results"]["http_headers"] and second["results"]["emails"]


@pytest.mark.asyncio
async def test_only_the_pages_nobody_read_are_asked_for(base, archive):
    await _scan(base, _snaps(4))
    scan = await _scan(base, _snaps(6))
    assert sorted(_page_number(url) for _at, url in archive.sent[4:]) == [4, 5]
    assert scan["meta"]["pages_from_cache"] == 4 and scan["meta"]["pages_scraped"] == 6


@pytest.mark.asyncio
async def test_a_page_is_what_the_scraper_gave_whatever_its_encoding(base, monkeypatch):
    texts = {0: ("Prénom Éloïse", "cp1252", "text/html; charset=iso-8859-1"),
             1: ("Дмитрий", "cp1251", "text/html; charset=windows-1251"), 2: ("東京", "shift_jis", "text/html")}

    def plan(_n, url):
        text, codec, kind = texts[_page_number(url)]
        body = f"<html><meta charset='{codec}'><body>{text}</body></html>".encode(codec)
        return _capture(body, **{"x-archive-orig-content-type": kind})
    archive = FakeArchive(plan, latency=0).install(monkeypatch, scraper)
    downloaded, _ = await _scrape(base, _snaps(3))
    kept, _ = await _scrape(base, _snaps(3))
    assert kept == downloaded and len(archive.sent) == 3
    assert [texts[i][0] in page["html"] for i, page in enumerate(kept)] == [True] * 3


@pytest.mark.asyncio
async def test_a_page_from_disk_takes_no_token_and_says_nothing_to_the_breaker(base, archive, monkeypatch):
    await _scrape(base, _snaps())
    calls = []
    real = archive_rate.acquire

    async def _acquire(*a, **k):
        calls.append("token")
        return await real(*a, **k)
    monkeypatch.setattr(archive_rate, "acquire", _acquire)
    for name in ("record_success", "record_response", "record_failure"):
        monkeypatch.setattr(archive_health, name, lambda *a, _n=name: calls.append(_n))
    monkeypatch.setattr(archive_rate, "report_success", lambda: calls.append("report_success"))
    stats: dict = {}
    pages, _ = await _scrape(base, _snaps(), stats)
    assert calls == [] and all(p["html"] for p in pages)
    assert (stats["from_cache"], stats["requests"], stats["connections"]) == (6, 0, 0)


@pytest.mark.asyncio
async def test_what_was_kept_is_still_read_while_archive_org_refuses(base, archive, monkeypatch):
    """No request leaves during a hard block, as before: only the pages that
    need none come through."""
    await _scrape(base, _snaps(3))
    monkeypatch.setattr(archive_health, "is_hard_block", lambda: True)
    pages, _ = await _scrape(base, _snaps(5))
    assert len(archive.sent) == 3
    assert [p.get("error") for p in pages] == [None, None, None, "blocked", "blocked"]


@pytest.mark.asyncio
async def test_pages_from_disk_do_not_put_off_the_end_of_a_scan_archive_org_cuts(base, monkeypatch):
    """Ten cuts without a page downloaded end a scan. Pages from disk are no
    sign that archive.org answers, and used as one would have it asked more."""
    monkeypatch.setattr(settings, "max_concurrent_scrapes", 1)
    # The pauses that follow a cut are not what is looked at here.
    monkeypatch.setattr(archive_rate, "hold", lambda *_a: None)
    monkeypatch.setattr(archive_health, "record_failure", lambda: None)

    async def cuts(archive, snaps):
        before = len(archive.sent)
        await _scrape(base, snaps)
        return len(archive.sent) - before

    def plan(_n, url):
        i = _page_number(url)
        return _capture(_body(i)) if i < 5 else aiohttp.ServerDisconnectedError()
    archive = FakeArchive(plan, latency=0).install(monkeypatch, scraper)
    alone = await cuts(archive, _snaps(20, first=5))
    assert alone == 10
    await _scrape(base, _snaps(5))
    assert await cuts(archive, _snaps(25)) == alone


# --- what is never kept ----------------------------------------------------------

def _never() -> dict:
    page = _body(0)
    wall = b"<html><body><h1>Access denied</h1></body></html>"
    return {
        "a 404": lambda: _capture(page, 404),
        "a 403 of the page itself": lambda: _capture(page, 403),
        "a refusal": lambda: FakeResponse(403, {"Content-Length": "9"}, b"Forbidden"),
        "a 429": lambda: FakeResponse(429, {}, b"slow down"),
        "a 503": lambda: FakeResponse(503, {}, b"later"),
        "a 206": lambda: _capture(page, 206),
        "a block page answered 200": lambda: FakeResponse(200, {"Content-Length": str(len(wall))}, wall),
        "a 200 that is no capture": lambda: FakeResponse(200, {"Content-Length": str(len(page))}, page),
        "an empty page": lambda: _capture(b""),
        "a blank page": lambda: _capture(b" \r\n\t "),
        "a page of no stated length": lambda: FakeResponse(200, {"Memento-Datetime": "x"}, page),
        "a page cut on the way": lambda: _cut(page),
        "a page over the size cap": lambda: _capture(b"<html>" + b"x" * 5000),
    }


def _cut(page: bytes) -> FakeResponse:
    answer = _capture(page)
    answer.content = ChunkedBody(page, piece=16, fail_after=48, error=aiohttp.ClientPayloadError("cut"))
    return answer


@pytest.mark.asyncio
@pytest.mark.parametrize("case", list(_never()))
async def test_only_a_page_received_whole_is_kept(base, folder, monkeypatch, case):
    if case == "a page over the size cap":
        monkeypatch.setattr(scraper, "_MAX_HTML_BYTES", 1000)
    make = _never()[case]
    archive = FakeArchive(lambda _n, _url: make(), latency=0).install(monkeypatch, scraper)
    await _scrape(base, _snaps(1))
    assert len(archive.sent) == 1 and _files(folder) == []
    # And so it is asked for again, as it always was.
    archive_rate.reset()
    with archive_health._lock:
        archive_health._open_until = 0.0
    await _scrape(base, _snaps(1))
    assert len(archive.sent) == 2


# --- what names a page -------------------------------------------------------------

@pytest.mark.asyncio
async def test_two_captures_are_never_taken_for_each_other(base, monkeypatch):
    """The same bytes, hence the same digest in the index: at two URLs, at two
    dates, and declared in two charsets. Each keeps its own text and headers."""
    body = b"<html><body>caf\xe9 \xc0\xc1</body></html>"
    charsets = {"20100101000000": "windows-1252", "20110101000000": "windows-1251"}
    snaps = [{"timestamp": ts, "url": f"http://{DOMAIN}{path}"} for ts in charsets for path in ("/a", "/b")]

    def plan(_n, url):
        ts = url.split("/web/")[1][:14]
        return _capture(body, **{"x-archive-orig-content-type": f"text/html; charset={charsets[ts]}",
                                 "x-archive-orig-server": url[-1] + ts[:4]})
    archive = FakeArchive(plan, latency=0).install(monkeypatch, scraper)
    # One at a time first, so that a wrong name would give the next its page.
    for snap in snaps:
        await _scrape(base, [snap])
    assert len(archive.sent) == 4
    pages, _ = await _scrape(base, snaps)
    assert len(archive.sent) == 4
    assert [(p["timestamp"], p["url"], p["encoding"], p["response_headers"]["server"]) for p in pages] == [
        (s["timestamp"], s["url"], {"windows-1252": "windows-1252", "windows-1251": "cp1251"}[charsets[s["timestamp"]]],
         s["url"][-1] + s["timestamp"][:4]) for s in snaps]
    assert pages[0]["html"] != pages[2]["html"]


def _redirecting(plan):
    """An archive that gives another capture than the one asked for."""
    def answer(number, url):
        target = plan(url)
        if target is None:
            return _capture(_body(1), **{"x-archive-orig-server": "other"})
        return FakeResponse(302, {"Location": target, "Content-Length": "0"}, b"")
    return answer


@pytest.mark.asyncio
async def test_a_page_given_in_place_of_another_is_kept_under_its_own_name(base, folder, monkeypatch):
    asked = {"timestamp": "20120101000000", "url": f"http://{DOMAIN}/p1"}
    given = {"timestamp": "20220630101112", "url": f"http://{DOMAIN}/p1"}
    archive = FakeArchive(_redirecting(
        lambda url: url.replace(asked["timestamp"], given["timestamp"]) if asked["timestamp"] in url else None),
        latency=0).install(monkeypatch, scraper)
    [page], _ = await _scrape(base, [asked])
    assert page["timestamp"] == given["timestamp"] and len(archive.sent) == 2
    assert len(_files(folder)) == 1
    # The capture it is: nothing to ask. The one asked for: asked again, since
    # archive.org never gave it.
    [same], _ = await _scrape(base, [given])
    assert len(archive.sent) == 2 and same == page
    await _scrape(base, [asked])
    assert len(archive.sent) == 4


@pytest.mark.asyncio
async def test_a_redirect_to_another_spelling_of_the_same_capture_is_that_capture(base, monkeypatch):
    asked = {"timestamp": "20120101000000", "url": f"http://{DOMAIN}:80/p1"}
    archive = FakeArchive(_redirecting(lambda url: url.replace(":80/", "/") if ":80/" in url else None),
                          latency=0).install(monkeypatch, scraper)
    [page], _ = await _scrape(base, [asked])
    [again], _ = await _scrape(base, [asked])
    assert again == page and len(archive.sent) == 2


@pytest.mark.asyncio
async def test_an_answer_whose_address_says_nothing_is_not_kept(base, folder, monkeypatch):
    # Not the page as it was archived (no id_), or no capture at all.
    for target in ("https://web.archive.org/web/20120101000000/http://kept.example/p1",
                   "https://web.archive.org/somewhere/else"):
        FakeArchive(_redirecting(lambda url, t=target: t if "id_" in url else None),
                    latency=0).install(monkeypatch, scraper)
        await _scrape(base, [{"timestamp": "20120101000000", "url": f"http://{DOMAIN}/p1"}])
        assert _files(folder) == []


# --- on the disk --------------------------------------------------------------------

@pytest.mark.asyncio
async def test_the_folder_is_the_owners_alone_and_no_name_comes_from_a_url(base, folder, monkeypatch):
    folder.mkdir(mode=0o755)
    os.chmod(folder, 0o755)                                 # opened up by something else
    urls = [f"http://{DOMAIN}/../../etc/passwd", f"http://{DOMAIN}/a%2f..%2fb?q=<x>&n=é", f"http://{DOMAIN}/" + "a" * 900]
    snaps = [{"timestamp": "20120101000000", "url": u} for u in urls]
    FakeArchive(lambda *_a: _capture(_body(1)), latency=0).install(monkeypatch, scraper)
    previous = os.umask(0)
    try:
        await _scrape(base, snaps)
    finally:
        os.umask(previous)
    assert stat.S_IMODE(folder.stat().st_mode) == 0o700
    files = list(folder.iterdir())
    assert len(files) == 2                                  # the first climbs above its site: never asked for
    for path in files:
        assert page_cache._NAME_RE.match(path.name) and stat.S_IMODE(path.stat().st_mode) == 0o600


def _damage(path: Path, how: str) -> None:
    blob = path.read_bytes()
    head, raw = page_cache._unpack(blob)
    if how == "cut short":
        path.write_bytes(blob[:len(blob) // 2])
    elif how == "a byte changed":
        path.write_bytes(blob[:-12] + bytes([blob[-12] ^ 0xFF]) + blob[-11:])
    elif how == "empty":
        path.write_bytes(b"")
    elif how == "not compressed":
        path.write_bytes(b"<html>hello</html>")
    elif how == "a bomb":
        path.write_bytes(gzip.compress(b'{"v":1}\n' + bytes(300 * 1024 * 1024), 9))
    elif how == "another page":
        path.write_bytes(page_cache._pack({**head, "url": "http://elsewhere.example/"}, raw))
    elif how == "another format":
        path.write_bytes(page_cache._pack({**head, "v": 99}, raw))
    elif how == "headers that are not":
        path.write_bytes(page_cache._pack({**head, "headers": "x"}, raw))
    elif how == "a link":
        secret = path.with_name("secret")
        secret.write_bytes(blob)
        path.unlink()
        path.symlink_to(secret)
    else:
        os.unlink(path)
        os.mkfifo(path)


@pytest.mark.asyncio
@pytest.mark.parametrize("how", ["cut short", "a byte changed", "empty", "not compressed", "a bomb", "another page",
                                 "another format", "headers that are not", "a link", "a pipe"])
async def test_a_damaged_file_is_a_page_to_ask_for_again(base, folder, archive, how):
    [good], _ = await _scrape(base, _snaps(1))
    [path] = _files(folder)
    _damage(path, how)
    import tracemalloc
    tracemalloc.start()
    [again], _ = await asyncio.wait_for(_scrape(base, _snaps(1)), 20)
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    assert again == good and len(archive.sent) == 2
    assert peak < 60 * 1024 * 1024                          # a bomb stops at what a page may be
    # In its place, the page just downloaded.
    [path] = _files(folder)
    assert path.is_file() and not path.is_symlink()
    await _scrape(base, _snaps(1))
    assert len(archive.sent) == 2


@pytest.mark.asyncio
async def test_a_damaged_file_is_deleted_even_when_the_page_does_not_come_back(base, folder, monkeypatch, archive):
    await _scrape(base, _snaps(1))
    [path] = _files(folder)
    _damage(path, "cut short")
    monkeypatch.setattr(archive_health, "is_hard_block", lambda: True)
    [page], _ = await _scrape(base, _snaps(1))
    assert page["html"] is None and _files(folder) == []


@pytest.mark.asyncio
@pytest.mark.parametrize("where", ["nearly full", "writing", "moving", "no folder", "database"])
async def test_a_disk_that_cannot_be_written_never_costs_the_scan(base, folder, archive, monkeypatch, where):
    tries = []

    def full(*_a, **_k):
        tries.append(1)
        raise OSError(errno.ENOSPC, "No space left on device")
    if where == "nearly full":
        monkeypatch.setattr(page_cache.shutil, "disk_usage",
                            lambda _p: tries.append(1) or type("Usage", (), {"free": 100 * 1024 * 1024}))
    elif where == "writing":
        monkeypatch.setattr(page_cache.tempfile, "mkstemp", full)
    elif where == "moving":
        monkeypatch.setattr(page_cache.os, "replace", full)
    elif where == "no folder":
        folder.write_text("not a folder")
    else:
        async def _locked(*_a, **_k):
            raise RuntimeError("database is locked")
        monkeypatch.setattr(db, "justify_pages", _locked)
    archive.latency = 0.05
    scan = await _scan(base, _snaps(12))
    assert scan["status"] == "completed" and scan["meta"]["pages_scraped"] == 12 == len(archive.sent)
    if folder.is_dir():
        assert list(folder.iterdir()) == []                 # nor half a file
        # Not tried again for every page of the scan: those on their way only.
        assert len(tries) < 12 and (tries or where == "database")


# --- its bounds ----------------------------------------------------------------------

def _incompressible(i: int) -> bytes:
    import random
    return b"<html>" + random.Random(i).randbytes(300_000).hex().encode()


@pytest.mark.asyncio
async def test_past_the_size_bound_the_oldest_pages_go(base, folder, monkeypatch):
    monkeypatch.setattr(settings, "max_concurrent_scrapes", 1)
    monkeypatch.setattr(page_cache, "_max_bytes", lambda: 2_000_000)
    archive = FakeArchive(lambda _n, url: _capture(_incompressible(_page_number(url)), piece=65536),
                          latency=0).install(monkeypatch, scraper)
    for i in range(9):
        await _scrape(base, _snaps(1, first=i))
        for path in _files(folder):                         # one second apart, whatever the clock's grain
            st = path.stat()
            os.utime(path, (st.st_mtime - 1, st.st_mtime - 1))
        assert sum(p.stat().st_size for p in _files(folder)) <= 2_000_000
    assert 3 <= len(_files(folder)) < 9
    await _scrape(base, _snaps(1, first=8))                 # the latest is there
    assert len(archive.sent) == 9
    await _scrape(base, _snaps(1, first=0))                 # the oldest is not
    assert len(archive.sent) == 10


@pytest.mark.asyncio
async def test_a_bound_lowered_applies_to_what_is_there(base, folder, monkeypatch):
    FakeArchive(lambda _n, url: _capture(_incompressible(_page_number(url)), piece=65536),
                latency=0).install(monkeypatch, scraper)
    await _scrape(base, _snaps(6))
    monkeypatch.setattr(page_cache, "_max_bytes", lambda: 1_000_000)
    assert await page_cache.sweep() >= 3
    assert sum(p.stat().st_size for p in _files(folder)) <= 1_000_000


@pytest.mark.parametrize("written, used", [(0, 10), (-5, 10), (9, 10), (10, 10), (2000, 2000), (10 ** 9, 100_000)])
def test_it_always_has_a_bound(monkeypatch, written, used):
    import config
    monkeypatch.setattr(config, "adjusted_settings", {})
    monkeypatch.setenv("PAGE_CACHE_MAX_MB", str(written))
    assert Settings(_env_file=None).page_cache_max_mb == used
    assert ("page_cache_max_mb" in config.adjusted_settings) == (written != used)
    if written != used:
        with pytest.raises(ValueError):
            runtime_config.coerce("page_cache_max_mb", written)


@pytest.mark.asyncio
async def test_a_page_never_stays_longer_than_scans_do(base, folder, archive, monkeypatch):
    """Even one that a recent scan read: the limit runs from its download."""
    await _scrape(base, _snaps(2))
    old, _recent = _files(folder)
    os.utime(old, (time.time() - 15 * 86400,) * 2)
    await _scrape(base, _snaps(2))                          # not served either
    assert len(archive.sent) == 3
    os.utime(old, (time.time() - 15 * 86400,) * 2)
    assert await page_cache.sweep() == 1 and _files(folder) == [_recent]
    # Scans kept for ever: only the scans and the size bound decide.
    os.utime(_recent, (time.time() - 900 * 86400,) * 2)
    monkeypatch.setattr(settings, "scan_retention_days", 0)
    assert await page_cache.sweep() == 0 and _files(folder) == [_recent]


# --- what justifies a page --------------------------------------------------------------

@pytest_asyncio.fixture
async def client(base, monkeypatch):
    import routers.public as public
    from main import app
    monkeypatch.setattr(public, "store", base)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


@pytest.mark.asyncio
async def test_a_page_two_scans_share_goes_with_the_last_of_them(client, base, folder, archive):
    one = await _scan(base, _snaps(4))
    two = await _scan(base, _snaps(4, first=2))              # p2 and p3 are in both
    assert len(_files(folder)) == 6
    assert (await client.delete(f"/api/s/{one['url_id']}")).status_code == 200
    assert len(_files(folder)) == 4 and await _reasons() == 4
    await _scrape(base, _snaps(4, first=2))
    assert len(archive.sent) == 6                            # what the second needs is all there
    conn = await db.get_db()
    await conn.execute("DELETE FROM jobs WHERE url_id != ?", (two["url_id"],))
    await conn.commit()
    await conn.close()
    assert (await client.delete(f"/api/s/{two['url_id']}")).status_code == 200
    assert _files(folder) == []


@pytest.mark.asyncio
async def test_the_purge_takes_the_pages_of_the_expired_scans(base, folder, archive):
    gone, stays = await _scan(base, _snaps(3)), await _scan(base, _snaps(3, first=2))
    await db.expire_job_now(gone["url_id"])
    await db.delete_expired_jobs()
    assert await page_cache.sweep() == 2
    assert len(_files(folder)) == 3 and await _reasons() == 3
    assert (await db.get_job_head(stays["url_id"]))["status"] == "completed"


@pytest.mark.asyncio
async def test_the_hourly_pass_does_both(base, folder, archive, monkeypatch):
    from services import background_tasks, cdx
    monkeypatch.setattr(cdx, "_CACHE_DIR", folder.parent / "cdx-cache")
    scan = await _scan(base, _snaps(3))
    await db.expire_job_now(scan["url_id"])
    pass_ = asyncio.create_task(background_tasks.cleanup_loop())
    for _ in range(200):
        if not _files(folder):
            break
        await asyncio.sleep(0.02)
    pass_.cancel()
    assert _files(folder) == [] and await _reasons() == 0


@pytest.mark.asyncio
async def test_a_scan_removed_any_other_way_justifies_nothing(base, folder, archive):
    """Rows deleted by a query of their own, a base restored or started again:
    no page stays without a stored scan."""
    await _scan(base, _snaps(3))
    conn = await db.get_db()
    await conn.execute("DELETE FROM jobs")
    await conn.commit()
    await conn.close()
    assert await page_cache.sweep() == 3 and _files(folder) == []


@pytest.mark.asyncio
async def test_a_cancelled_scan_leaves_none_of_its_pages(client, base, folder, monkeypatch):
    import routers.scan as scan_module
    hold = asyncio.Event()

    class _Held(FakeArchive):
        def get(self, url, **kwargs):
            request = super().get(url, **kwargs)
            if _page_number(url) < 2:
                return request

            class _Never:
                async def __aenter__(self):
                    await hold.wait()

                async def __aexit__(self, *_exc):
                    return False
            return _Never()
    _Held(lambda _n, url: _capture(_body(_page_number(url))), latency=0).install(monkeypatch, scraper)
    made = await base.create_job(DOMAIN, "127.0.0.1", ScanConfig(), _snaps(4))
    task = asyncio.create_task(scan_module.run_scan(made["job_id"]))
    for _ in range(300):
        if len(_files(folder)) == 2:
            break
        await asyncio.sleep(0.01)
    assert len(_files(folder)) == 2
    assert (await client.delete(f"/api/s/{made['url_id']}")).status_code == 200
    await asyncio.wait_for(asyncio.gather(task, return_exceptions=True), 10)
    assert _files(folder) == [] and await _reasons() == 0


@pytest.mark.asyncio
async def test_a_failed_scan_leaves_its_pages_to_the_next_try(base, folder, archive, monkeypatch):
    import routers.scan as scan_module

    async def _boom(*a, **k):
        raise RuntimeError("after the download")
    with monkeypatch.context() as m:
        m.setattr(scan_module, "_known_captures", _boom)
        assert (await _scan(base, _snaps()))["status"] == "failed"
    scan = await _scan(base, _snaps())
    assert scan["status"] == "completed" and scan["meta"]["pages_from_cache"] == 6 and len(archive.sent) == 6


@pytest.mark.asyncio
async def test_leftovers_of_a_write_go_and_nothing_else_does(base, folder, archive):
    await _scrape(base, _snaps(1))
    old, new, foreign = folder / ".keep-abc.tmp", folder / ".keep-def.tmp", folder / "notes.txt"
    for path in (old, new, foreign):
        path.write_text("x")
    for path in (old, foreign):
        os.utime(path, (time.time() - 40 * 86400,) * 2)
    await page_cache.sweep()
    assert not old.exists() and new.exists() and foreign.exists() and len(_files(folder)) == 1


# --- who may switch it on ------------------------------------------------------------------

@pytest.fixture
def _saved_settings():
    keys = ("page_cache_enabled", "page_cache_max_mb")
    saved = {k: getattr(settings, k) for k in keys}
    runtime_config.reset_state_for_tests()
    yield
    for k, v in saved.items():
        setattr(settings, k, v)
    runtime_config.reset_state_for_tests()


async def _until_swept():
    while page_cache._sweeps:
        await asyncio.gather(*page_cache._sweeps)


@pytest.mark.asyncio
async def test_switched_off_on_the_settings_page_everything_kept_goes(client, base, folder, archive, _saved_settings):
    settings.page_cache_enabled = False
    await client.put("/api/config", json={"page_cache_enabled": True})
    await _scan(base, _snaps())
    assert len(_files(folder)) == 6
    assert (await client.put("/api/config", json={"page_cache_enabled": False})).status_code == 200
    await _until_swept()
    assert not folder.exists() and await _reasons() == 0
    await _scan(base, _snaps())
    assert len(archive.sent) == 12 and not folder.exists()


@pytest.mark.asyncio
async def test_a_visitor_can_neither_switch_it_on_nor_read_it(client, base, folder, archive, monkeypatch, _saved_settings):
    """An instance open to visitors has its Settings page switched off."""
    await _scan(base, _snaps())
    assert len(archive.sent) == 6 and len(_files(folder)) == 6
    monkeypatch.setattr(settings, "config_panel_enabled", False)
    # Left on in .env by mistake: ignored, and what was there goes.
    scan = await _scan(base, _snaps())
    assert len(archive.sent) == 12 and "pages_from_cache" not in scan["meta"]
    status = (await client.get("/api/service-status")).json()
    assert "page_cache" not in status["service"]
    await page_cache.sweep()
    assert not folder.exists()
    settings.page_cache_enabled = False
    for method, path in (("PUT", "/api/config"), ("POST", "/api/config/reset"), ("GET", "/api/config"),
                         ("GET", "/api/diagnostics")):
        assert (await client.request(method, path, json={"page_cache_enabled": True})).status_code == 404
    assert settings.page_cache_enabled is False


@pytest.mark.asyncio
async def test_no_scan_request_can_ask_for_it(client):
    refused = await client.post("/api/scan", json={"domain": DOMAIN, "config": {"page_cache_enabled": True}})
    assert refused.status_code == 422


@pytest.mark.asyncio
async def test_a_command_that_saves_nothing_keeps_nothing_and_deletes_nothing(base, folder, archive, tmp_path):
    """--no-save works in a scratch database, which knows none of the scans the
    pages are kept for."""
    await _scan(base, _snaps())
    await db.init_db(str(tmp_path / "scratch.db"))
    assert await page_cache.sweep() == 0 and len(_files(folder)) == 6
    scan = await _scan(base, _snaps(7))
    assert len(archive.sent) == 13 and "pages_from_cache" not in scan["meta"]
    assert len(_files(folder)) == 6 and not (tmp_path / "page-cache").exists()


# --- what is said of it ----------------------------------------------------------------------

@pytest.mark.asyncio
async def test_the_wait_announced_in_the_queue_does_not_count_on_it(base, archive):
    await _scan(base, _snaps())
    before = base.avg_scan_seconds
    await _scan(base, _snaps())
    assert base.avg_scan_seconds == before                   # the next scan may be another domain
    await _scan(base, _snaps(1, first=10))
    assert base.avg_scan_seconds < before                    # pages asked for: counted, as before


@pytest.mark.asyncio
async def test_the_progress_tells_the_pages_from_disk_apart(base, archive, monkeypatch):
    import routers.public as public
    await _scrape(base, _snaps(4))
    seen = []
    real = base.update_job

    async def _seen(job_id, **fields):
        await real(job_id, **fields)
        if "progress" in fields:
            job = await base.get_job(job_id)
            seen.append((fields["step"], public._live_to_payload(job).get("pages_from_cache")))
    monkeypatch.setattr(base, "update_job", _seen)
    await _scrape(base, _snaps(6))
    done = [(int(step.split()[2].split("/")[0]), kept) for step, kept in seen]
    assert [d for d, _k in done] == [1, 2, 3, 4, 5, 6] and done[-1] == (6, 4)
    assert all(kept <= d for d, kept in done)


@pytest.mark.asyncio
async def test_diagnostics_count_without_naming(client, base, archive):
    await _scan(base, _snaps())
    answer = await client.get("/api/diagnostics")
    found = answer.json()["page_cache"]
    assert found["files"] == 6 and 0 < found["bytes"] <= found["max_bytes"] == 500 * 1024 * 1024
    assert DOMAIN not in answer.text
    assert (await client.get("/api/service-status")).json()["service"]["page_cache"] is True
    settings.page_cache_enabled = False
    assert "page_cache" not in (await client.get("/api/diagnostics")).json()
    assert "page_cache" not in (await client.get("/api/service-status")).json()["service"]
    settings.page_cache_enabled = True


@pytest.mark.asyncio
async def test_nothing_logged_names_a_page_or_a_scan(base, folder, archive):
    from loguru import logger
    lines: list[str] = []
    sink = logger.add(lambda message: lines.append(str(message)), level="DEBUG", filter="services.page_cache")
    try:
        scan = await _scan(base, _snaps(2))
        for path, how in zip(_files(folder), ("cut short", "another page")):
            _damage(path, how)
        await _scan(base, _snaps(2))
    finally:
        logger.remove(sink)
    text = "".join(lines)
    assert text.count("removed") == 2 and DOMAIN not in text and scan["url_id"] not in text


def test_the_setting_says_what_is_kept_in_both_languages():
    app = (ROOT / "frontend" / "app.js").read_text(encoding="utf-8")
    for key in ("page_cache_enabled", "page_cache_max_mb"):
        assert json.dumps(runtime_config.TUNABLES[key].desc) in app or f"'{runtime_config.TUNABLES[key].desc}'" in app
    said = runtime_config.TUNABLES["page_cache_enabled"].desc
    assert "secrets" in said and "personal data" in said
    assert "secrets et des données personnelles" in app
    example = (ROOT / ".env.example").read_text(encoding="utf-8")
    assert "PAGE_CACHE_ENABLED=false" in example and "PAGE_CACHE_MAX_MB=500" in example


@needs_node
def test_the_time_left_is_that_of_the_pages_still_to_ask_for():
    """Three hundred pages come from the disk in two seconds, then one a
    second from archive.org. Counted together, the page promised the hundred
    left for the next instant."""
    polls = [(0, 0, 0), (1000, 150, 150), (2000, 300, 300), (4000, 302, 300), (6000, 304, 300), (8000, 306, 300)]
    body = """
const said = [];
for (const [at, done, kept] of %s) {
  page.run(`Date.now = () => ${1e12 + at}`);
  page.win.__job = {url_id: 'u', domain: 'a.example', status: 'running', step: `Scraping page ${done}/400`,
                    created_at: '2026-01-01T00:00:00Z', timings: {}, live_history: {captures: null, pages: 400}};
  if (kept !== null) page.win.__job.pages_from_cache = kept;
  page.run('renderPublicScan(__job)');
  said.push(page.el('public-scan-body').querySelector('.pub-run-live').querySelector('.pub-run-eta').textContent);
}
out = said;"""
    said = page(body % json.dumps(polls))
    assert said[:3] == ["estimating\u2026"] * 3
    # Two pages in four seconds, then a pace that settles on one a second.
    assert said[3:] == ["~3 min left \u00b7 30 pages a minute", "~2 min left \u00b7 42 pages a minute",
                        "~2 min left \u00b7 49 pages a minute"]
    # Without the cache, the pace is that of the pages, as before.
    plain = page(body % json.dumps([(0, 0, None), (2000, 2, None), (4000, 4, None)]))
    assert plain == ["estimating\u2026"] + ["~7 min left \u00b7 60 pages a minute"] * 2


@needs_node
def test_the_report_and_the_scope_page_say_it_only_when_there_is_something_to_say():
    meta = {"snapshots_analyzed": 9, "pages_scraped": 9, "connections_opened": 1, "archive": {"requests": {"replay": 2}}}
    body = "page.win.__m = %s; out = page.run('_r2ScanDetails(__m, \"\")');"
    assert "from this server&#39;s disk" not in page(body % json.dumps(meta)).replace("'", "&#39;")
    said = page(body % json.dumps({**meta, "pages_from_cache": 7}))
    assert "Pages read from this server" in said and "<dd>7</dd>" in said
    assert "sans les redemander" in page(body % json.dumps({**meta, "pages_from_cache": 7}), lang="fr")

    scope = """
page.run("scopeDomain = 'a.example'; _scopeCap = 3000; _lastSvc = %s");
page.win.__subs = [{subdomain: 'a.example', snapshot_count: 40, first: '2015-01', last: '2015-09'}];
page.win.__paths = [{path: '/', count: 40, snapshots: Array.from({length: 40}, (_, i) => ({timestamp: '20150' + (1 + i %% 9) + '01000000', url: 'http://a.example/p' + i}))}];
page.run("scopeSubdomains = __subs; _scopePathGroups = __paths; scopeCheckedSubs = new Set(['a.example'])");
page.el('scope-depth-rows').children = [2, 4, 5].map(() => page.win.document.createElement('tr'));
page.run('updateScopeEstimate()');
out = page.el('scope-estimate').innerHTML;"""
    off, on = page(scope % "{waiting: 0}"), page(scope % "{waiting: 0, page_cache: true}")
    assert "pages to read" in off and "earlier scan" not in off
    assert "Less time if an earlier scan left some of these pages" in on


def test_the_command_line_says_it_and_asks_for_nothing_twice(monkeypatch, tmp_path):
    from routers import scan as scan_module
    from tests.cli_harness import install, run, synthetic_plan
    synthetic, calls = install(monkeypatch, tmp_path)
    monkeypatch.setattr(scan_module, "scrape_snapshots", calls["real_scrape"])
    for name, value in (("scrape_delay_min", 0.0), ("scrape_delay_max", 0.0), ("archive_rate_burst", 50),
                        ("page_cache_enabled", True), ("config_panel_enabled", True)):
        monkeypatch.setattr(settings, name, value)
    archive_rate.reset()
    pages = synthetic_plan(synthetic)

    def plan(number, url):
        answer = pages(number, url)
        answer.headers = {**answer.headers, "Memento-Datetime": "x", "Transfer-Encoding": "chunked"}
        return answer
    archive = FakeArchive(plan, latency=0).install(monkeypatch, scraper)
    asked = ("acme-industries.example", "--cap", "15")
    try:
        code, out, err = run("preflight", *asked)
        assert code == 0 and "on this machine's disk" not in out.decode(), err
        code, _, err = run("scan", *asked)
        assert code == 0 and "machine's disk" not in err, err
        sent = len(archive.sent)
        read = len(_files(tmp_path / "page-cache"))
        assert sent == 15 and 0 < read <= 15
        code, out, _ = run("preflight", *asked)
        assert code == 0 and f"less, since {read} of these pages are on this machine's disk" in out.decode()
        assert json.loads(run("preflight", *asked, "--format", "json")[1])["scan"]["pages_in_cache"] == read
        # Saving nothing, it leaves the pages alone.
        code, _, err = run("scan", *asked, "--no-save")
        assert code == 0 and len(archive.sent) == 2 * sent and "machine's disk" not in err
        assert len(_files(tmp_path / "page-cache")) == read
        code, _, err = run("scan", *asked, "--force")
        assert code == 0 and f"{read} pages from this machine's disk" in err
        assert len(archive.sent) == 2 * sent + (15 - read)
    finally:
        identity.reset_state_for_tests()
        db._db_path = None
