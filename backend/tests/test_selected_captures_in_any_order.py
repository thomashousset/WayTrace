"""Captures handed to a scan by the API come in any order: docs/API.md asks
for none. The period of the report was read off the first and the last as
received, and four captures sent 2019, 2004, 2024, 2011 made a report "from
2019 to 2011"."""
import pytest
import pytest_asyncio

from db import init_db
from models import ScanConfig
from store import JobStore


@pytest_asyncio.fixture
async def fresh_db(tmp_path):
    p = str(tmp_path / "wt.db")
    await init_db(p)
    yield p
    import db as _db
    _db._db_path = None


@pytest.mark.asyncio
async def test_the_period_runs_from_the_oldest_capture_to_the_newest(fresh_db, monkeypatch):
    import store as store_module
    import routers.scan as scan_module
    from db import get_job_by_url_id

    fresh = JobStore()
    monkeypatch.setattr(store_module, "store", fresh)
    monkeypatch.setattr(scan_module, "store", fresh)

    async def _fake_scrape(selected, job_id, on_page=None, stats=None, deadline=None):
        pages = [{**s, "html": "<html><body>Bonjour</body></html>", "error": None} for s in selected]
        for p in pages:
            if on_page:
                await on_page(p)
        return pages
    monkeypatch.setattr(scan_module, "scrape_snapshots", _fake_scrape)

    res = await fresh.create_job("order.example", "9.9.9.9")
    selected = [{"timestamp": f"{year}0601000000", "url": f"http://order.example/{year}"}
                for year in (2019, 2004, 2024, 2011)]
    await scan_module.run_scan(res["job_id"], ScanConfig(), selected_snapshots=selected)

    meta = (await get_job_by_url_id(res["url_id"]))["meta"]
    assert (meta["date_first_seen"], meta["date_last_seen"]) == ("2004-06", "2024-06")
