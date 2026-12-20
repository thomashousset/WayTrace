"""An index already read is reused instead of asked for again.

- A preflight was refused as soon as the breaker was open, before the cache
  was looked at: an index held on disk costs archive.org nothing.
- When neither index query gets an answer, an earlier answer for the same
  domain is served, marked as such: the archived past does not change.
- A domain with nothing archived was asked about again on every look.
- The page that continues a long index carried no limit and not the first
  page's collapse.
- Deleting the last scan of a domain left its cached index behind for good.
"""
import asyncio
import json
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from config import settings
from db import init_db, save_job
from routers import scan as scan_mod
from services import archive_events, archive_health, cdx, identity
from store import store

_HEADER = ["timestamp", "original", "statuscode", "mimetype", "digest"]


def _rows(n, start=0):
    return [[f"2020{(i % 12) + 1:02d}01000000", f"http://ex.com/p{start + i}", "200", "text/html", f"D{start + i}"]
            for i in range(n)]


def _index(snapshots=3):
    return {"snapshots": [{"timestamp": "20200101000000", "url": f"http://ex.com/p{i}",
                           "status": "200", "mimetype": "text/html", "digest": f"D{i}"}
                          for i in range(snapshots)], "total_found": snapshots}


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture(autouse=True)
def _clean(monkeypatch, tmp_path):
    monkeypatch.setattr(cdx, "_CACHE_DIR", tmp_path / "cdx-cache")
    monkeypatch.setattr(identity, "_instance_id", "abc123")

    async def _no_record(*a, **k):
        return None
    monkeypatch.setattr(archive_events, "record", _no_record)


@pytest_asyncio.fixture
async def client(tmp_path, monkeypatch):
    from main import app
    await store._reset_for_tests()
    await init_db(str(tmp_path / "wt.db"))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c
    await store._reset_for_tests()
    import db as _db
    _db._db_path = None


def _no_network(monkeypatch):
    """Any index request fails the test."""
    def _refuse(*a, **k):
        raise AssertionError("an index request was sent")
    monkeypatch.setattr(cdx.aiohttp, "ClientSession", _refuse)


def _answers(monkeypatch, *bodies):
    """A session whose successive index requests get `bodies` (lists of rows,
    or an exception to raise). Returns the list of params each one carried."""
    left = list(bodies)
    seen = []

    def _get(url, params=None, **kw):
        seen.append(dict(params or {}))
        body = left.pop(0)
        resp = AsyncMock()
        resp.status = 200
        resp.headers = {}
        resp.raise_for_status = MagicMock()
        if isinstance(body, BaseException):
            resp.__aenter__ = AsyncMock(side_effect=body)
        else:
            resp.read = AsyncMock(return_value=json.dumps(body).encode())
            resp.__aenter__ = AsyncMock(return_value=resp)
        resp.__aexit__ = AsyncMock(return_value=False)
        return resp

    session = AsyncMock()
    session.get = MagicMock(side_effect=_get)

    class _CS:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return session

        async def __aexit__(self, *a):
            return False

    monkeypatch.setattr(cdx.aiohttp, "ClientSession", _CS)
    return seen


# --- the cache before the breaker ---------------------------------------------

@pytest.mark.anyio
async def test_a_cached_index_is_served_while_scanning_is_paused(client, monkeypatch):
    cdx._save_cache_sync("ex.com", _index(3))
    for _ in range(archive_health._FAIL_THRESHOLD):
        archive_health.record_failure()
    assert archive_health.is_open()
    _no_network(monkeypatch)

    r = await client.post("/api/scan/preflight", json={"domain": "ex.com"})
    assert r.status_code == 200, r.text                     # was 503 archive_paused
    assert r.json()["html_snapshots"] == 3
    assert r.headers["x-index-source"] == "cache"
    # Without a cached index the answer is the pause, as before.
    r = await client.post("/api/scan/preflight", json={"domain": "other.example"})
    assert r.status_code == 503
    detail = r.json()["detail"]
    assert detail["error"] == "archive_paused" and detail["retry_after"] > 0


@pytest.mark.anyio
async def test_the_preflight_says_how_old_its_list_is(client, monkeypatch):
    seen = _answers(monkeypatch, [_HEADER, *_rows(2)])
    live = await client.post("/api/scan/preflight", json={"domain": "ex.com"})
    again = await client.post("/api/scan/preflight", json={"domain": "ex.com"})
    assert len(seen) == 1                                   # the second one is the cache
    assert live.headers["x-index-source"] == "live" and live.headers["x-index-age"] == "0"
    assert again.headers["x-index-source"] == "cache"
    assert 0 <= int(again.headers["x-index-age"]) < 60
    assert live.json() == again.json()


# --- an earlier answer when there is no new one --------------------------------

@pytest.mark.asyncio
async def test_an_earlier_answer_stands_in_for_an_index_that_does_not_answer(monkeypatch):
    cdx._save_cache_sync("ex.com", _index(4))
    clock = time.time()
    monkeypatch.setattr(cdx.time, "time", lambda: clock + 2 * 86400)      # two days later

    async def _down(domain, **kw):
        raise RuntimeError("CDX API unreachable after 1 attempts: TimeoutError")
    monkeypatch.setattr(scan_mod, "fetch_cdx_snapshots", _down)

    held = await scan_mod._fetch_index("ex.com")
    assert held["total_found"] == 4 and held["stale"] is True
    # Nothing on disk for the domain: the failure is reported as before.
    with pytest.raises(RuntimeError, match="TimeoutError"):
        await scan_mod._fetch_index("unknown.example")


@pytest.mark.asyncio
async def test_a_refusal_is_not_papered_over_with_an_earlier_answer(monkeypatch):
    cdx._save_cache_sync("x.com", _index(4))
    clock = time.time()
    monkeypatch.setattr(cdx.time, "time", lambda: clock + 2 * 86400)

    async def _refuse(domain, **kw):
        raise cdx.CdxRefused("archive.org refuses the capture index for x.com (HTTP 403)")
    monkeypatch.setattr(scan_mod, "fetch_cdx_snapshots", _refuse)
    with pytest.raises(cdx.CdxRefused):
        await scan_mod._fetch_index("x.com")


@pytest.mark.anyio
async def test_a_stale_list_is_announced_as_stale(client, monkeypatch):
    cdx._save_cache_sync("ex.com", _index(2))
    clock = time.time()
    monkeypatch.setattr(cdx.time, "time", lambda: clock + 86400)
    monkeypatch.setattr(scan_mod.time, "time", lambda: clock + 86400)

    async def _down(domain, **kw):
        raise RuntimeError("CDX API unreachable after 1 attempts: TimeoutError")
    monkeypatch.setattr(scan_mod, "fetch_cdx_snapshots", _down)
    r = await client.post("/api/scan/preflight", json={"domain": "ex.com"})
    assert r.status_code == 200
    assert r.headers["x-index-source"] == "stale-cache"
    assert int(r.headers["x-index-age"]) == pytest.approx(86400, abs=5)


# --- both query shapes are kept, each under its own name -----------------------

@pytest.mark.asyncio
async def test_the_fallback_answer_is_kept_and_does_not_replace_the_usual_one(monkeypatch):
    monkeypatch.setattr(settings, "archive_retry_count", 0)       # one request per query
    seen = _answers(monkeypatch, asyncio.TimeoutError(), [_HEADER, *_rows(2)])

    first = await scan_mod._fetch_index("ex.com")
    assert [p["collapse"] for p in seen] == ["timestamp:6", "urlkey"]
    assert first["total_found"] == 2
    # Asked again: the usual query is not sent again so soon after it failed,
    # and the fallback answer comes from the disk. It used to cost the same
    # requests every time when the preflight asked.
    again = await scan_mod._fetch_index("ex.com")
    assert len(seen) == 2 and again["total_found"] == 2
    assert cdx._cache_path("ex.com", "urlkey").exists()
    assert not cdx._cache_path("ex.com").exists()


@pytest.mark.asyncio
async def test_a_domain_with_nothing_archived_is_not_asked_about_twice(monkeypatch):
    seen = _answers(monkeypatch, [])
    one = await cdx.fetch_cdx_snapshots("none.example", retries=0)
    two = await cdx.fetch_cdx_snapshots("none.example", retries=0)
    assert one["total_found"] == two["total_found"] == 0
    assert len(seen) == 1


# --- the page that continues a long index --------------------------------------

@pytest.mark.asyncio
async def test_the_next_page_of_an_index_carries_a_limit_and_the_same_collapse(monkeypatch):
    key = ["a-resume-key-long-enough-to-be-one"]
    unusable = [["20200101000000", f"http://ex.com/img{i}.png", "200", "image/png", "X"] for i in range(6)]
    seen = _answers(monkeypatch,
                    [_HEADER, *_rows(2), *unusable, key],        # 2 usable of 8, more to come
                    [_HEADER, *_rows(3, start=2)])
    out = await cdx.fetch_cdx_snapshots(
        "ex.com", use_cache=False, retries=0, max_snapshots=10, server_limit=25,
        collapse="urlkey")
    assert out["total_found"] == 5
    first, second = seen
    assert first["collapse"] == second["collapse"] == "urlkey"   # was timestamp:6 on the second
    assert second["resumeKey"] == key[0]
    # 8 captures still wanted, times the dilution factor: was no limit at all.
    assert second["limit"] == int(8 * cdx.CDX_DILUTION_FACTOR) == 20


@pytest.mark.asyncio
async def test_the_next_page_never_asks_for_more_than_the_first(monkeypatch):
    key = ["a-resume-key-long-enough-to-be-one"]
    seen = _answers(monkeypatch, [_HEADER, *_rows(1), key], [_HEADER, *_rows(1, start=1)])
    await cdx.fetch_cdx_snapshots(
        "ex.com", use_cache=False, retries=0, max_snapshots=50_000, server_limit=37_500)
    assert seen[1]["limit"] == 37_500


# --- the cache follows the scans out -------------------------------------------

@pytest.mark.anyio
async def test_deleting_the_last_scan_of_a_domain_deletes_its_cached_index(client):
    now = datetime.now(timezone.utc)
    for url_id in ("scan-one", "scan-two"):
        await save_job(url_id=url_id, domain="ex.com", client_ip="1.1.1.1", created_at=now,
                       expires_at=now + timedelta(days=7), status="completed", meta={}, results={})
    cdx._save_cache_sync("ex.com", _index(2))
    cdx._save_cache_sync("ex.com", _index(1), "urlkey")
    cdx._save_cache_sync("kept.example", _index(1))

    assert (await client.delete("/api/s/scan-one")).status_code == 200
    assert cdx._cache_path("ex.com").exists()               # another scan of it remains
    assert (await client.delete("/api/s/scan-two")).status_code == 200
    assert not cdx._cache_path("ex.com").exists()
    assert not cdx._cache_path("ex.com", "urlkey").exists()
    assert cdx._cache_path("kept.example").exists()


@pytest.mark.asyncio
async def test_the_hourly_cleanup_purges_the_cached_indexes(tmp_path, monkeypatch):
    from services import background_tasks
    await init_db(str(tmp_path / "wt.db"))
    monkeypatch.setattr(settings, "scan_retention_days", 14)
    cdx._save_cache_sync("old.example", _index(1))
    cdx._save_cache_sync("recent.example", _index(1))
    old = time.time() - 20 * 86400
    os.utime(cdx._cache_path("old.example"), (old, old))

    task = asyncio.ensure_future(background_tasks.cleanup_loop())
    for _ in range(200):
        if not cdx._cache_path("old.example").exists():
            break
        await asyncio.sleep(0.01)
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    import db as _db
    _db._db_path = None
    assert not cdx._cache_path("old.example").exists()
    assert cdx._cache_path("recent.example").exists()
