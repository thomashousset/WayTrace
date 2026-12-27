"""A report says when the index it chose its pages from was read in part
(services/cdx.py, "partial"): the hosts missing from it are missing from
the report too, which said nothing of it."""
import pytest
import pytest_asyncio

from db import init_db
from models import ScanConfig
from store import JobStore


@pytest_asyncio.fixture
async def fresh_db(tmp_path):
    await init_db(str(tmp_path / "wt.db"))
    yield
    import db as _db
    _db._db_path = None


@pytest.mark.asyncio
@pytest.mark.parametrize("partial", ["interrupted", "limit", None])
async def test_the_meta_says_the_index_was_read_in_part(fresh_db, monkeypatch, partial):
    import routers.scan as scan_module
    import store as store_module
    from db import get_job_by_url_id

    fresh = JobStore()
    monkeypatch.setattr(store_module, "store", fresh)
    monkeypatch.setattr(scan_module, "store", fresh)
    rows = [{"timestamp": "20200101000000", "url": "http://part.example/", "status": "200",
             "mimetype": "text/html", "digest": "A"}]

    async def _index(_domain):
        return {"snapshots": rows, "total_found": 1, "files": [],
                **({"partial": partial} if partial else {})}
    monkeypatch.setattr(scan_module, "_fetch_index", _index)

    async def _scrape(selected, job_id, on_page=None, stats=None, deadline=None):
        pages = [{**s, "html": "<html><body>Bonjour</body></html>", "error": None} for s in selected]
        for p in pages:
            await on_page(p)
        return pages
    monkeypatch.setattr(scan_module, "scrape_snapshots", _scrape)

    job = await fresh.create_job("part.example", "9.9.9.9")
    await scan_module.run_scan(job["job_id"], ScanConfig())
    meta = (await get_job_by_url_id(job["url_id"]))["meta"]
    assert meta["pages_scraped"] == 1
    assert meta.get("index_partial") == partial
