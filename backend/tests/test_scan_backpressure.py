"""The download waits for the extraction, and the scan ends inside its timeout.

Once pages are read whole, extracting one costs more than downloading it (5 to
8 ms per KB measured, against 0.75 s a page for the download). The queue
between the two was unbounded: a slow extraction let every downloaded page
pile up in memory, up to 10 MB each, and a scan whose extraction was still
running at the scan timeout was cancelled and saved as failed with nothing.

Now the pipeline stops accepting pages past a bound, the scraper sends no
request while a page is waiting to be accepted, and what is still not
extracted near the end of the scan is let go so that the rest is saved.
"""
import asyncio
import random
import threading
import time

import pytest
import pytest_asyncio

from config import settings
from db import get_job_by_url_id, init_db
from models import ScanConfig
from services import archive_rate, scraper
from store import JobStore
from tests.fake_archive import FakeArchive, FakeResponse, quiet_scraper, run_virtual, snapshots


@pytest_asyncio.fixture
async def fresh_db(tmp_path):
    await init_db(str(tmp_path / "wt.db"))
    yield
    import db as _db
    _db._db_path = None


@pytest.fixture
def pipeline(monkeypatch):
    """The real run_scan on a fresh job store, with the extraction replaced by
    whatever the test passes as process_page."""
    import routers.scan as scan_module
    import store as store_module
    fresh = JobStore()
    monkeypatch.setattr(store_module, "store", fresh)
    monkeypatch.setattr(scan_module, "store", fresh)
    monkeypatch.setattr(scan_module, "mine_subdomains", lambda pages, d, a, c: None)
    monkeypatch.setattr(scan_module, "merge_analytics_ids", lambda r: None)
    monkeypatch.setattr(scan_module, "compute_highlights", lambda r, d: [])
    monkeypatch.setattr(
        scan_module, "finalize_accum",
        lambda accum, categories=None, known=None: {"emails": [{"value": v} for v in accum["emails"]]})

    async def _no_favicons(*a, **k):
        return 0
    monkeypatch.setattr(scan_module, "hash_favicons", _no_favicons)

    async def run(selected, timeout=None):
        res = await fresh.create_job("ex.com", "9.9.9.9")
        await scan_module.run_scan(res["job_id"], ScanConfig(), selected_snapshots=selected)
        return await get_job_by_url_id(res["url_id"])
    run.module = scan_module
    run.store = fresh
    return run


def _selected(n):
    return [{"timestamp": f"20{10 + i % 15}0101000000", "url": f"http://ex.com/{i}"} for i in range(n)]


# --- the scraper holds its requests while a page waits to be taken ----------

def test_no_request_is_sent_while_the_caller_has_not_taken_a_page(monkeypatch):
    quiet_scraper(monkeypatch)
    monkeypatch.setattr(settings, "scrape_budget_seconds", 0)
    monkeypatch.setattr(random, "uniform", lambda a, b: (a + b) / 2)
    archive = FakeArchive().install(monkeypatch, scraper)

    async def main(loop):
        gate = asyncio.Event()
        taken = []

        async def on_page(page):
            await gate.wait()
            taken.append(page["url"])

        task = asyncio.ensure_future(
            scraper.scrape_snapshots(snapshots(200), "job-held", on_page=on_page))
        await asyncio.sleep(600)            # ten simulated minutes of a stuck caller
        held = len(archive.sent)
        gate.set()
        results = await task
        return held, taken, results

    held, taken, results = run_virtual(monkeypatch, main)
    # Only the pages that already had their slot when the first one came back.
    assert held <= settings.max_concurrent_scrapes
    assert len(archive.sent) == 200 and len(taken) == 200
    assert all(r["html"] is not None for r in results)


def test_a_caller_that_keeps_up_does_not_slow_the_scan(monkeypatch):
    quiet_scraper(monkeypatch)
    monkeypatch.setattr(settings, "scrape_budget_seconds", 0)
    monkeypatch.setattr(random, "uniform", lambda a, b: (a + b) / 2)

    def span(on_page):
        archive = FakeArchive().install(monkeypatch, scraper)

        async def main(loop):
            await scraper.scrape_snapshots(snapshots(60), "job-pace", on_page=on_page)
        run_virtual(monkeypatch, main)
        return archive.sent[-1][0] - archive.sent[0][0]

    async def on_page(page):
        return None
    assert span(on_page) == pytest.approx(span(None), abs=0.01)


# --- the pipeline stops accepting pages past its bound ----------------------

@pytest.mark.asyncio
async def test_the_backlog_of_unextracted_html_is_bounded(fresh_db, pipeline, monkeypatch):
    scan_module = pipeline.module
    monkeypatch.setattr(scan_module, "_MAX_PENDING_HTML_CHARS", 50_000)
    monkeypatch.setattr(scan_module, "_BATCH_MAX_HTML_CHARS", 20_000)
    page_chars = 10_000
    counts = {"emitted": 0, "extracted": 0, "peak": 0}

    async def _fast_scrape(selected, job_id, on_page=None, stats=None, deadline=None):
        out = []
        for snap in selected:
            page = {**snap, "html": "x" * page_chars, "error": None}
            await on_page(page)             # does not return while the backlog is full
            counts["emitted"] += 1
            counts["peak"] = max(counts["peak"],
                                 (counts["emitted"] - counts["extracted"]) * page_chars)
            out.append(page)
        return out
    monkeypatch.setattr(scan_module, "scrape_snapshots", _fast_scrape)

    def _slow_extraction(page, domain, accum, cat_set, page_seq=None):
        time.sleep(0.004)
        accum["emails"][page["url"]] = {}
        counts["extracted"] += 1
        return True
    monkeypatch.setattr(scan_module, "process_page", _slow_extraction)

    job = await pipeline(_selected(80))
    assert job["status"] == "completed"
    assert job["meta"]["pages_scraped"] == 80 and len(job["results"]["emails"]) == 80
    # 800 000 characters went through; never more than the bound, plus the one
    # page that crossed it, waited at once. Before: all of them.
    assert counts["peak"] <= 50_000 + page_chars


@pytest.mark.asyncio
async def test_the_download_waits_when_the_extraction_is_stuck(fresh_db, pipeline, monkeypatch):
    # The real scraper and the real pipeline together, on a fake archive.org.
    scan_module = pipeline.module
    quiet_scraper(monkeypatch)
    monkeypatch.setattr(scraper, "store", pipeline.store)
    monkeypatch.setattr(settings, "scrape_delay_min", 0.0)
    monkeypatch.setattr(settings, "scrape_delay_max", 0.0)
    monkeypatch.setattr(settings, "archive_rate_per_minute", 100000)
    monkeypatch.setattr(settings, "archive_rate_max", 100000)
    archive_rate.reset()
    monkeypatch.setattr(scan_module, "_MAX_PENDING_HTML_CHARS", 40_000)
    monkeypatch.setattr(scan_module, "_BATCH_MAX_HTML_CHARS", 10_000)
    body = b"<html><body>" + b"p" * 4_976 + b"</body></html>"       # 5 000 characters
    archive = FakeArchive(lambda n, url: FakeResponse(body=body), latency=0).install(
        monkeypatch, scraper)

    stuck = threading.Event()

    def _extraction(page, domain, accum, cat_set, page_seq=None):
        stuck.wait(10)
        accum["emails"][page["url"]] = {}
        return True
    monkeypatch.setattr(scan_module, "process_page", _extraction)

    scan = asyncio.ensure_future(pipeline(_selected(120)))
    await asyncio.sleep(0.5)
    held = len(archive.sent)
    stuck.set()
    job = await asyncio.wait_for(scan, timeout=20)

    # 120 pages asked for, and the download stopped on its own after the
    # bound (8 pages), the page that crossed it and the few already on their way.
    assert held <= 8 + 1 + settings.max_concurrent_scrapes
    assert len(archive.sent) == 120
    assert job["status"] == "completed" and job["meta"]["pages_scraped"] == 120
    assert job["meta"]["pages_unextracted"] == 0 and job["meta"]["truncated"] is False


# --- the extraction deadline -------------------------------------------------

def test_extract_deadline_leaves_room_to_finalize(monkeypatch):
    from routers.scan import _extract_deadline, _scrape_deadline
    monkeypatch.setattr(settings, "scan_timeout_seconds", 3600)
    start = time.time() - 100
    left = _extract_deadline(start) - time.monotonic()
    assert 3600 - 100 - 60 - 2 < left <= 3600 - 100 - 60
    # After the download stops, before the scan must end.
    assert _scrape_deadline(start) < _extract_deadline(start) < time.monotonic() + 3500
    monkeypatch.setattr(settings, "scan_timeout_seconds", 60)
    left = _extract_deadline(time.time()) - time.monotonic()
    assert 56 < left <= 57           # 5 % on a short timeout


@pytest.mark.asyncio
async def test_a_scan_out_of_time_to_extract_is_saved_partial_not_lost(fresh_db, pipeline, monkeypatch):
    scan_module = pipeline.module
    monkeypatch.setattr(scan_module, "_extract_deadline", lambda start: time.monotonic() + 1.0)

    async def _scrape(selected, job_id, on_page=None, stats=None, deadline=None):
        out = [{**snap, "html": "<html>" + "y" * 500 + "</html>", "error": None} for snap in selected]
        for page in out:
            await on_page(page)
        return out
    monkeypatch.setattr(scan_module, "scrape_snapshots", _scrape)

    def _slow_extraction(page, domain, accum, cat_set, page_seq=None):
        time.sleep(0.2)
        accum["emails"][page["url"]] = {}
        return True
    monkeypatch.setattr(scan_module, "process_page", _slow_extraction)

    started = time.monotonic()
    job = await pipeline(_selected(60))
    elapsed = time.monotonic() - started

    # 60 pages at 200 ms would take 12 s: the scan stops extracting at 1 s.
    # The two behaviours are far apart, so a slow machine cannot mix them
    # up; how many pages fit in the second is not what is tested (a machine
    # stalled for that second extracts none).
    assert elapsed < 6
    assert job["status"] == "completed"
    meta = job["meta"]
    extracted = len(job["results"]["emails"])
    assert extracted < 60
    assert meta["pages_scraped"] == 60
    assert meta["pages_unextracted"] == 60 - extracted
    assert meta["truncated"] is True and meta["truncation_reason"] == "extract_budget"


@pytest.mark.asyncio
async def test_a_page_too_large_for_the_time_left_is_not_started(fresh_db, pipeline, monkeypatch):
    # A thread cannot be stopped. One very large page started just before the
    # deadline would run past it, and past the scan timeout with it.
    scan_module = pipeline.module
    monkeypatch.setattr(scan_module, "_extract_deadline", lambda start: time.monotonic() + 15.0)
    seen = []

    async def _scrape(selected, job_id, on_page=None, stats=None, deadline=None):
        out = [{**selected[0], "html": "s" * 1_000, "error": None},
               {**selected[1], "html": "L" * 1_500_000, "error": None},
               {**selected[2], "html": "s" * 1_000, "error": None}]
        for page in out:
            await on_page(page)
        return out
    monkeypatch.setattr(scan_module, "scrape_snapshots", _scrape)

    def _extraction(page, domain, accum, cat_set, page_seq=None):
        seen.append(len(page["html"]))
        time.sleep(len(page["html"]) * 20e-6)        # 20 ms per thousand characters
        accum["emails"][page["url"]] = {}
        return True
    monkeypatch.setattr(scan_module, "process_page", _extraction)

    started = time.monotonic()
    job = await pipeline(_selected(3))
    # The large page would have taken 30 s, past the deadline 15 s away. It
    # was skipped, the small ones read, and nothing waited for the deadline
    # (bounds far apart, for a slow machine).
    assert seen == [1_000, 1_000]
    assert time.monotonic() - started < 10
    assert job["meta"]["pages_unextracted"] == 1
    assert job["meta"]["truncation_reason"] == "extract_budget"


@pytest.mark.asyncio
async def test_cancelling_a_scan_stops_the_extraction_after_the_current_page(fresh_db, pipeline, monkeypatch):
    scan_module = pipeline.module
    extracted = []

    async def _scrape(selected, job_id, on_page=None, stats=None, deadline=None):
        out = [{**snap, "html": "<html></html>", "error": None} for snap in selected]
        for page in out:
            await on_page(page)
        await asyncio.sleep(3600)
        return out
    monkeypatch.setattr(scan_module, "scrape_snapshots", _scrape)

    def _extraction(page, domain, accum, cat_set, page_seq=None):
        time.sleep(0.2)
        extracted.append(page["url"])
        return True
    monkeypatch.setattr(scan_module, "process_page", _extraction)

    scan = asyncio.ensure_future(pipeline(_selected(25)))
    # Cancelled once the extraction is under way, not after a fixed delay.
    for _ in range(3000):
        if extracted:
            break
        await asyncio.sleep(0.01)
    scan.cancel()
    with pytest.raises(asyncio.CancelledError):
        await scan
    await asyncio.sleep(1.5)
    # The batch of 25 used to run to its end, 5 s here, after the cancel:
    # 8 pages or more by now. Stopped, it ends after the current page.
    assert len(extracted) <= 5


# --- favicon hashing cannot carry the scan past its timeout -----------------

@pytest.mark.asyncio
async def test_favicon_hashing_is_bounded_in_time(fresh_db, pipeline, monkeypatch):
    scan_module = pipeline.module
    monkeypatch.setattr(scan_module, "_FAVICON_MAX_SECONDS", 0.2)

    async def _scrape(selected, job_id, on_page=None, stats=None, deadline=None):
        out = [{**snap, "html": "<html></html>", "error": None} for snap in selected]
        for page in out:
            await on_page(page)
        return out
    monkeypatch.setattr(scan_module, "scrape_snapshots", _scrape)
    monkeypatch.setattr(scan_module, "process_page", lambda *a: True)

    async def _waits_for_a_token_that_does_not_come(*a, **k):
        await asyncio.sleep(3600)
    monkeypatch.setattr(scan_module, "hash_favicons", _waits_for_a_token_that_does_not_come)

    started = time.monotonic()
    job = await pipeline(_selected(2))
    assert time.monotonic() - started < 3
    assert job["status"] == "completed"


@pytest.mark.asyncio
async def test_favicon_hashing_is_skipped_when_the_scan_is_about_to_end(fresh_db, pipeline, monkeypatch):
    scan_module = pipeline.module
    monkeypatch.setattr(settings, "scan_timeout_seconds", 20)       # under the 30 s kept free
    called = []

    async def _scrape(selected, job_id, on_page=None, stats=None, deadline=None):
        return []
    monkeypatch.setattr(scan_module, "scrape_snapshots", _scrape)

    async def _favicons(*a, **k):
        called.append(1)
    monkeypatch.setattr(scan_module, "hash_favicons", _favicons)

    job = await pipeline(_selected(1))
    assert job["status"] == "completed" and called == []


# --- what the report records -------------------------------------------------

@pytest.mark.asyncio
async def test_the_report_counts_truncated_pages_and_what_the_scan_sent(fresh_db, pipeline, monkeypatch):
    scan_module = pipeline.module

    async def _scrape(selected, job_id, on_page=None, stats=None, deadline=None):
        stats.update({"budget_exhausted": False, "dropped": 0, "requested": 3,
                      "requests": 5, "connections": 2})
        out = [{**selected[0], "html": "<html></html>", "error": None},
               {**selected[1], "html": "<html>", "error": None, "truncated": "size"},
               {**selected[2], "html": "<ht", "error": None, "truncated": "transfer"}]
        for page in out:
            await on_page(page)
        return out
    monkeypatch.setattr(scan_module, "scrape_snapshots", _scrape)
    monkeypatch.setattr(scan_module, "process_page", lambda *a: True)

    meta = (await pipeline(_selected(3)))["meta"]
    assert meta["pages_truncated"] == 2
    assert meta["requests_sent"] == 5 and meta["connections_opened"] == 2
    assert meta["pages_unextracted"] == 0 and meta["truncated"] is False
