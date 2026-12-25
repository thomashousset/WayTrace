"""The page search does not give back a URL password the report masks.

The password of a URL login (https://user:password@host/) is masked in every
finding (url_credentials, finalize_accum). The visible text of each page,
kept for the full-text search, was not: searching for the password found it,
and the snippet showed it.
"""
import random
import sqlite3

import pytest
import pytest_asyncio

import db
from config import settings
from models import ScanConfig
from services import scraper
from store import JobStore
from tests.fake_archive import FakeArchive, FakeResponse, quiet_scraper

_PAGE = (b"<html><body><p>Staging is at https://deploy:Zq8vLm2pXw@staging.example.com/app "
         b"for the team.</p><a href='https://ops:Hidden9Pass@ops.example.com/'>ops</a></body></html>")


@pytest_asyncio.fixture
async def base(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "database_url", str(tmp_path / "wt.db"))
    await db.init_db(settings.database_url)
    yield tmp_path / "wt.db"
    db._db_path = None


@pytest.mark.asyncio
async def test_the_page_index_keeps_the_url_password_masked(base, monkeypatch):
    import routers.scan as scan_module
    import store as store_module
    quiet_scraper(monkeypatch)
    fresh = JobStore()
    for module in (store_module, scan_module, scraper):
        monkeypatch.setattr(module, "store", fresh)

    async def _no_favicons(*a, **k):
        return 0
    monkeypatch.setattr(scan_module, "hash_favicons", _no_favicons)
    monkeypatch.setattr(settings, "scrape_delay_min", 0.0)
    monkeypatch.setattr(settings, "scrape_delay_max", 0.0)
    monkeypatch.setattr(random, "uniform", lambda a, b: 0.0)
    FakeArchive(lambda n, url: FakeResponse(200, {"Content-Type": "text/html"}, body=_PAGE),
                latency=0.0).install(monkeypatch, scraper)

    res = await fresh.create_job("example.com", "9.9.9.9")
    await scan_module.run_scan(res["job_id"], ScanConfig(), selected_snapshots=[
        {"timestamp": "20200101000000", "url": "http://example.com/"}])

    assert await db.search_scan_pages(res["url_id"], "Zq8vLm2pXw") == []
    hits = await db.search_scan_pages(res["url_id"], "staging")
    assert hits and "Zq8vLm2pXw" not in str(hits)
    con = sqlite3.connect(str(base))
    try:
        stored = " ".join(r[0] for r in con.execute("SELECT text FROM scan_pages_fts"))
    finally:
        con.close()
    assert "Zq8vLm2pXw" not in stored and "deploy:****@staging.example.com" in stored
