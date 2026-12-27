"""Of the pages a scan did not read, those the archive does not have are
counted apart (meta.pages_missing). The report took every page not read,
less those refused or abandoned, for "no longer available in the archive",
503s, timeouts and cut connections included: a capture that opens in the
Wayback Machine was written up as gone."""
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
async def test_only_a_404_or_an_exclusion_is_a_page_missing_from_the_archive(fresh_db, monkeypatch):
    import routers.scan as scan_module
    import store as store_module
    from db import get_job_by_url_id

    fresh = JobStore()
    monkeypatch.setattr(store_module, "store", fresh)
    monkeypatch.setattr(scan_module, "store", fresh)
    errors = [None, "http_404", "excluded", "http_503", "http_5xx", "conn", "client", "unreadable",
              "unreachable", "exhausted", "blocked", "abandoned"]

    async def _scrape(selected, job_id, on_page=None, stats=None, deadline=None):
        pages = [{**s, "html": None if error else "<html><body>Bonjour</body></html>", "error": error}
                 for s, error in zip(selected, errors)]
        for p in pages:
            await on_page(p)
        return pages
    monkeypatch.setattr(scan_module, "scrape_snapshots", _scrape)

    job = await fresh.create_job("missing.example", "9.9.9.9")
    selected = [{"timestamp": f"20{10 + i}0101000000", "url": f"http://missing.example/{i}"}
                for i in range(len(errors))]
    await scan_module.run_scan(job["job_id"], ScanConfig(), selected_snapshots=selected)
    meta = (await get_job_by_url_id(job["url_id"]))["meta"]
    assert meta["pages_failed"] == len(errors) - 1
    assert meta["pages_missing"] == 2
    assert (meta["pages_blocked"], meta["pages_abandoned"], meta["pages_unreachable"]) == (1, 1, 1)
