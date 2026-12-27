"""The counts a running scan shows are the report's.

They were the lengths of the raw accumulator: the audience ids that the
report folds into the trackers were counted twice, and the social links it
takes out of the outgoing ones were counted there too. The screen announced
more values than the report then had, and a category shown during the scan
was gone at its end."""
import pytest
import pytest_asyncio

from db import init_db
from models import ScanConfig
from store import JobStore

PAGE = ("<html><head><script>gtag('config', 'G-LIVE123456');</script></head><body>"
        "<a href='https://twitter.com/livecounts'>Twitter</a> "
        "<a href='https://www.reddit.com/user/livecounts'>Reddit</a> "
        "<a href='https://elsewhere.example/a'>a partner</a></body></html>")
WATCHED = ("analytics_trackers", "analytics_ids", "outgoing_links", "social_profiles")


@pytest_asyncio.fixture
async def fresh_db(tmp_path):
    await init_db(str(tmp_path / "wt.db"))
    yield
    import db as _db
    _db._db_path = None


# A scan limited to some categories: the report empties the others, after
# the social links have left the outgoing ones and before the audience ids
# are folded into the trackers.
LIMITED = [None, ["outgoing_links"], ["outgoing_links", "analytics_ids"]]


@pytest.mark.asyncio
@pytest.mark.parametrize("categories", LIMITED)
async def test_the_last_count_of_a_running_scan_is_that_of_its_report(fresh_db, monkeypatch, categories):
    import routers.scan as scan_module
    import store as store_module
    from db import get_job_by_url_id

    fresh = JobStore()
    monkeypatch.setattr(store_module, "store", fresh)
    monkeypatch.setattr(scan_module, "store", fresh)
    published = []
    update = fresh.update_job

    async def _update(job_id, **fields):
        if fields.get("live_counts") is not None:
            published.append(fields["live_counts"])
        await update(job_id, **fields)
    monkeypatch.setattr(fresh, "update_job", _update)

    async def _scrape(selected, job_id, on_page=None, stats=None, deadline=None):
        pages = [{**s, "html": PAGE, "error": None} for s in selected]
        for p in pages:
            await on_page(p)
        return pages
    monkeypatch.setattr(scan_module, "scrape_snapshots", _scrape)

    job = await fresh.create_job("live-counts.example", "9.9.9.9")
    selected = [{"timestamp": f"20{10 + i}0101000000", "url": f"http://live-counts.example/{i}"} for i in range(3)]
    await scan_module.run_scan(job["job_id"], ScanConfig(categories=categories), selected_snapshots=selected)
    results = (await get_job_by_url_id(job["url_id"]))["results"]
    report = {c: len(results.get(c) or []) for c in WATCHED if results.get(c)}
    if categories is None:
        assert report.get("analytics_trackers") and report.get("social_profiles") == 2
    assert {c: n for c, n in published[-1].items() if c in WATCHED} == report


@pytest.mark.parametrize("categories", LIMITED)
def test_the_drawing_of_a_running_scan_holds_the_values_of_its_report(categories):
    from services import strata
    from services.extractor.finalize import finalize_accum, merge_analytics_ids, new_accum, process_page
    accum = new_accum()
    for i in range(3):
        process_page({"timestamp": f"20{10 + i}0101000000", "url": f"http://live-counts.example/{i}",
                      "html": PAGE, "error": None}, "live-counts.example", accum,
                     None if categories is None else set(categories))
    drawn = sum(n for *_, n in strata.live(accum, categories=categories)["rows"])
    results = finalize_accum(accum, categories)
    merge_analytics_ids(results)
    assert drawn == sum(n for *_, n in strata.stored(results)["rows"])
