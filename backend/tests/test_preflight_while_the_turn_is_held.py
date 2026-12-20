"""The scope page works from the cache while a command-line scan has the turn.

A preflight took this machine's turn with archive.org before looking at the
cache: while another WayTrace process held it (a command-line scan, up to an
hour), it waited 10 s and answered 503 even for a domain whose index was in
the cache, which costs archive.org nothing. The lock is held here by a real
second process, on the files the server locks.
"""
import subprocess
import sys
import textwrap
import time

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

import db as dbmod
from config import settings
from services import archive_lock, cdx


@pytest_asyncio.fixture
async def held_turn(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "database_url", str(tmp_path / "wt.db"))
    await dbmod.init_db(settings.database_url)
    monkeypatch.setattr(cdx, "_CACHE_DIR", tmp_path / "cache")
    monkeypatch.setattr("routers.scan._PREFLIGHT_TURN_WAIT_SECONDS", 1.0)
    paths = [str(p) for p in archive_lock.lock_paths()]
    code = textwrap.dedent(f"""
        import fcntl, sys, time
        handles = [open(p, 'a+') for p in {paths!r}]
        for h in handles:
            fcntl.flock(h.fileno(), fcntl.LOCK_EX)
        print('locked', flush=True)
        sys.stdin.read()
    """)
    holder = subprocess.Popen([sys.executable, "-c", code], stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, text=True)
    assert holder.stdout.readline().strip() == "locked"
    yield
    holder.stdin.close()
    holder.wait(timeout=10)
    dbmod._db_path = None


def _keep(domain, age_seconds=0):
    cdx._save_cache_sync(domain, {"snapshots": [
        {"timestamp": "20200101000000", "url": f"http://{domain}/", "statuscode": "200",
         "mimetype": "text/html", "digest": "A"}], "total_found": 1})
    if age_seconds:
        import gzip
        import json
        path = cdx._cache_path(domain)
        with gzip.open(path, "rt", encoding="utf-8") as f:
            data = json.load(f)
        data["cached_at"] -= age_seconds
        with gzip.open(path, "wt", encoding="utf-8") as f:
            json.dump(data, f)


async def _preflight(domain):
    from main import app
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        started = time.monotonic()
        response = await client.post("/api/scan/preflight", json={"domain": domain})
        return response, time.monotonic() - started


@pytest.mark.asyncio
async def test_a_cached_index_is_served_at_once(held_turn, monkeypatch):
    sent = []

    async def no_request(*a, **k):
        sent.append(a)
        raise AssertionError("the index was asked for")
    monkeypatch.setattr(cdx, "_fetch_cdx_live", no_request)
    _keep("cached.example")
    response, took = await _preflight("cached.example")
    assert response.status_code == 200 and response.json()["html_snapshots"] == 1
    assert response.headers["X-Index-Source"] == "cache"
    assert sent == []


@pytest.mark.asyncio
async def test_an_earlier_answer_is_served_when_the_turn_stays_busy(held_turn):
    _keep("old.example", age_seconds=7 * 3600)
    response, _ = await _preflight("old.example")
    assert response.status_code == 200
    assert response.headers["X-Index-Source"] == "stale-cache"


@pytest.mark.asyncio
async def test_without_a_cached_index_it_still_says_the_turn_is_busy(held_turn):
    response, _ = await _preflight("unknown.example")
    assert response.status_code == 503
    assert response.json()["detail"]["error"] == "archive_busy_local"
