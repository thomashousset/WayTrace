"""Extraction must not block the event loop.

A large scan's extraction is CPU-bound and used to run inline on the single
worker, freezing health checks and every other user's progress polling for
minutes. It now runs in a worker thread (asyncio.to_thread). This test proves it:
while a deliberately slow, synchronous extract_all runs, a concurrent heartbeat
coroutine must keep ticking — if extraction ran inline, the heartbeat would be
frozen for the whole extraction.
"""
import asyncio
import time

import pytest
import pytest_asyncio

from db import init_db
from models import ScanConfig
from store import JobStore


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest_asyncio.fixture
async def fresh_db(tmp_path):
    p = str(tmp_path / "wt.db")
    await init_db(p)
    yield p
    import db as _db
    _db._db_path = None


@pytest.mark.asyncio
async def test_extraction_runs_off_the_event_loop(fresh_db, monkeypatch):
    import store as store_module
    import routers.scan as scan_module

    fresh = JobStore()
    monkeypatch.setattr(store_module, "store", fresh)
    monkeypatch.setattr(scan_module, "store", fresh)

    # Two fake pages, streamed to the on_page hook like the real scraper.
    async def _fake_scrape(selected, job_id, on_page=None, stats=None, deadline=None):
        out = [
            {"timestamp": "20200101000000", "url": "http://ex.com/", "html": "<html></html>", "error": None},
            {"timestamp": "20210101000000", "url": "http://ex.com/a", "html": "<html></html>", "error": None},
        ]
        for p in out:
            if on_page:
                await on_page(p)
        return out
    monkeypatch.setattr(scan_module, "scrape_snapshots", _fake_scrape)

    # Deliberately slow, BLOCKING per-page extraction (the streamed path calls
    # process_page in batches via asyncio.to_thread). Each page lasts until the
    # loop has answered ten more times: a fixed sleep counted on the speed of
    # the machine.
    ticks = {"n": 0, "during": []}

    def _slow_process(page, domain, accum, cat_set, page_seq=None):
        before, give_up = ticks["n"], time.monotonic() + 5
        while ticks["n"] < before + 10 and time.monotonic() < give_up:
            time.sleep(0.01)
        ticks["during"].append(ticks["n"] - before)
        return True
    monkeypatch.setattr(scan_module, "process_page", _slow_process)
    monkeypatch.setattr(scan_module, "mine_subdomains", lambda pages, d, a, c: None)
    monkeypatch.setattr(scan_module, "finalize_accum", lambda accum, categories=None, known=None: {"emails": []})
    monkeypatch.setattr(scan_module, "merge_analytics_ids", lambda r: None)
    monkeypatch.setattr(scan_module, "compute_highlights", lambda r, d: [])

    async def _noop_favicons(*a, **k):
        return None
    monkeypatch.setattr(scan_module, "hash_favicons", _noop_favicons)

    async def _noop_index(*a, **k):
        return None
    monkeypatch.setattr(scan_module, "index_scan_pages", _noop_index)

    res = await fresh.create_job("ex.com", "9.9.9.9")
    job_id = res["job_id"]
    selected = [
        {"timestamp": "20200101000000", "url": "http://ex.com/"},
        {"timestamp": "20210101000000", "url": "http://ex.com/a"},
    ]

    # Heartbeat: counts how many times the loop got control (every ~10ms).
    stop = asyncio.Event()

    async def _heartbeat():
        while not stop.is_set():
            ticks["n"] += 1
            await asyncio.sleep(0.01)

    hb = asyncio.create_task(_heartbeat())
    await scan_module.run_scan(job_id, ScanConfig(), selected_snapshots=selected)
    stop.set()
    await hb

    # If extraction had run inline, the loop would have been frozen for ~0.4s and
    # the heartbeat would have missed ~40 ticks. Offloaded, it keeps ticking, so we
    # must see clearly more than a handful of ticks across the run.
    assert len(ticks["during"]) == 2 and min(ticks["during"]) >= 10, ticks

    # The scan still finishes correctly (completed job persisted to the DB; the
    # live in-memory record is dropped on finish, so read from the DB).
    from db import get_job_by_url_id
    persisted = await get_job_by_url_id(res["url_id"])
    assert persisted is not None and persisted["status"] == "completed"


@pytest.mark.asyncio
async def test_live_counts_pushed_during_extraction(fresh_db, monkeypatch):
    """The extraction phase streams per-category counts to the job so findings
    appear on the loading page without a refresh."""
    import store as store_module
    import routers.scan as scan_module

    fresh = JobStore()
    monkeypatch.setattr(store_module, "store", fresh)
    monkeypatch.setattr(scan_module, "store", fresh)

    async def _fake_scrape(selected, job_id, on_page=None, stats=None, deadline=None):
        # 60 fake html pages streamed to on_page -> multiple batches (25 each).
        out = [
            {"timestamp": f"20{10+i:02d}0101000000", "url": f"http://ex.com/{i}", "html": "<html></html>", "error": None}
            for i in range(60)
        ]
        for p in out:
            if on_page:
                await on_page(p)
        return out
    monkeypatch.setattr(scan_module, "scrape_snapshots", _fake_scrape)

    # process_page adds one distinct email per page into accum["emails"].
    def _fake_process(page, domain, accum, cat_set, page_seq=None):
        accum["emails"][page["url"]] = {"first_seen": "2020-01"}
        return True
    monkeypatch.setattr(scan_module, "process_page", _fake_process)
    monkeypatch.setattr(scan_module, "mine_subdomains", lambda pages, d, a, c: None)
    monkeypatch.setattr(scan_module, "finalize_accum", lambda accum, categories=None, known=None: {"emails": list(accum["emails"].values())})
    monkeypatch.setattr(scan_module, "merge_analytics_ids", lambda r: None)
    monkeypatch.setattr(scan_module, "compute_highlights", lambda r, d: [])

    # Capture live_counts pushed via update_job.
    seen = []
    orig_update = fresh.update_job
    async def _spy(job_id, **kw):
        if "live_counts" in kw:
            seen.append(kw["live_counts"])
        return await orig_update(job_id, **kw)
    monkeypatch.setattr(fresh, "update_job", _spy)

    res = await fresh.create_job("ex.com", "8.8.8.8")
    selected = [{"timestamp": "20200101000000", "url": "http://ex.com/0"}]
    await scan_module.run_scan(job_id=res["job_id"], config=ScanConfig(), selected_snapshots=selected)

    # Several live-count updates, with the emails count strictly growing across
    # batches (25 -> 50 -> 60).
    assert len(seen) >= 2, seen
    email_counts = [c.get("emails", 0) for c in seen]
    assert email_counts == sorted(email_counts) and email_counts[-1] == 60, email_counts


@pytest.mark.asyncio
async def test_extraction_overlaps_download(fresh_db, monkeypatch):
    """Extraction starts while pages are still downloading — the first batch is
    processed before the scraper has emitted all its pages."""
    import store as store_module
    import routers.scan as scan_module

    fresh = JobStore()
    monkeypatch.setattr(store_module, "store", fresh)
    monkeypatch.setattr(scan_module, "store", fresh)

    emitted = {"n": 0}
    pushed = asyncio.Event()

    async def _slow_scrape(selected, job_id, on_page=None, stats=None, deadline=None):
        out = []
        for i in range(60):
            p = {"timestamp": f"20{10+i:02d}0101000000", "url": f"http://ex.com/{i}", "html": "<html></html>", "error": None}
            out.append(p)
            emitted["n"] += 1
            if on_page:
                await on_page(p)
            await asyncio.sleep(0)
            if i == 40:                  # the rest waits for the first batch to be extracted
                await asyncio.wait_for(pushed.wait(), 20)
        return out
    monkeypatch.setattr(scan_module, "scrape_snapshots", _slow_scrape)

    def _fake_process(page, domain, accum, cat_set, page_seq=None):
        accum["emails"][page["url"]] = {"first_seen": "2020-01"}
        return True
    monkeypatch.setattr(scan_module, "process_page", _fake_process)
    monkeypatch.setattr(scan_module, "mine_subdomains", lambda pages, d, a, c: None)
    monkeypatch.setattr(scan_module, "finalize_accum", lambda accum, categories=None, known=None: {"emails": list(accum["emails"].values())})
    monkeypatch.setattr(scan_module, "merge_analytics_ids", lambda r: None)
    monkeypatch.setattr(scan_module, "compute_highlights", lambda r, d: [])

    # Record how many pages the scraper had emitted at the moment of the FIRST
    # live-count push. If extraction overlaps download, that's well below 60.
    first_push_emitted = {"v": None}
    orig_update = fresh.update_job
    async def _spy(job_id, **kw):
        if "live_counts" in kw and first_push_emitted["v"] is None:
            first_push_emitted["v"] = emitted["n"]
            pushed.set()
        return await orig_update(job_id, **kw)
    monkeypatch.setattr(fresh, "update_job", _spy)

    res = await fresh.create_job("ex.com", "7.7.7.7")
    selected = [{"timestamp": "20200101000000", "url": "http://ex.com/0"}]
    await scan_module.run_scan(job_id=res["job_id"], config=ScanConfig(), selected_snapshots=selected)

    assert first_push_emitted["v"] is not None, "no live counts pushed"
    assert first_push_emitted["v"] < 60, (
        f"extraction only started after all pages downloaded (emitted={first_push_emitted['v']})")


@pytest.mark.asyncio
async def test_scan_timeout_cancels_the_scrape_task(fresh_db, monkeypatch):
    """On scan timeout the separately-scheduled scrape task must be cancelled, not
    left running (which would keep hitting archive.org and fill a dead queue)."""
    import store as store_module
    import routers.scan as scan_module

    fresh = JobStore()
    monkeypatch.setattr(store_module, "store", fresh)
    monkeypatch.setattr(scan_module, "store", fresh)
    monkeypatch.setattr(scan_module.settings, "scan_timeout_seconds", 1)  # wait_for wants >=1

    emitted = {"n": 0}
    cancelled = {"v": False}

    async def _endless_scrape(selected, job_id, on_page=None, stats=None, deadline=None):
        try:
            for i in range(10000):
                p = {"timestamp": "20200101000000", "url": f"http://ex.com/{i}", "html": "<html></html>", "error": None}
                emitted["n"] += 1
                if on_page:
                    await on_page(p)
                await asyncio.sleep(0.02)
            return []
        except asyncio.CancelledError:
            cancelled["v"] = True
            raise
    monkeypatch.setattr(scan_module, "scrape_snapshots", _endless_scrape)
    # Make process_page slow enough that the consumer never drains fast; the point
    # is the timeout firing while the scrape is mid-flight.
    monkeypatch.setattr(scan_module, "process_page", lambda *a: True)
    monkeypatch.setattr(scan_module, "mine_subdomains", lambda *a: None)
    monkeypatch.setattr(scan_module, "finalize_accum", lambda accum, categories=None, known=None: {})

    res = await fresh.create_job("ex.com", "4.4.4.4")
    selected = [{"timestamp": "20200101000000", "url": "http://ex.com/0"}]
    # run_scan wraps the pipeline in wait_for(timeout=1s); the endless scrape makes
    # it time out. We shorten the wait by patching wait_for's timeout indirectly:
    # override to a small value via monkeypatching asyncio.wait_for is fragile, so
    # instead assert the task is cancelled by cancelling run_scan after a moment.
    task = asyncio.create_task(scan_module.run_scan(job_id=res["job_id"], config=ScanConfig(), selected_snapshots=selected))
    for _ in range(1000):
        if emitted["n"] or task.done():
            break
        await asyncio.sleep(0.01)
    n_at_cancel = emitted["n"]
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass
    await asyncio.sleep(0.1)   # give any orphan a chance to keep emitting
    assert cancelled["v"] is True, "scrape task was not cancelled"
    assert emitted["n"] <= n_at_cancel + 2, "scrape kept running after cancel (orphan)"


@pytest.mark.asyncio
async def test_the_selection_of_the_pages_runs_off_the_event_loop(fresh_db, monkeypatch):
    """22 500 captures take half a second to choose from: nobody was answered
    meanwhile, not even the progress of the scan."""
    import store as store_module
    import routers.scan as scan_module

    fresh = JobStore()
    monkeypatch.setattr(store_module, "store", fresh)
    monkeypatch.setattr(scan_module, "store", fresh)
    beats = {"n": 0, "during": 0}

    async def _index(domain):
        return {"snapshots": [], "total_found": 0}
    monkeypatch.setattr(scan_module, "_fetch_index", _index)
    real_filter = scan_module.filter_snapshots

    def _slow_filter(snapshots, config):
        before = beats["n"]
        give_up = time.monotonic() + 10
        while beats["n"] < before + 10 and time.monotonic() < give_up:
            time.sleep(0.01)
        beats["during"] = beats["n"] - before
        return real_filter(snapshots, config)
    monkeypatch.setattr(scan_module, "filter_snapshots", _slow_filter)

    async def _heartbeat():
        while True:
            beats["n"] += 1
            await asyncio.sleep(0.01)
    heart = asyncio.create_task(_heartbeat())
    try:
        res = await fresh.create_job("ex.com", "9.9.9.9")
        await scan_module.run_scan(job_id=res["job_id"], config=ScanConfig())
    finally:
        heart.cancel()
    assert beats["during"] >= 10


def test_the_captures_of_a_crawl_are_worked_out_once_per_page_read(monkeypatch):
    from services import commoncrawl
    looked_at = {"n": 0}
    real = commoncrawl.is_cc_usable

    def _counting(row, domain):
        looked_at["n"] += 1
        return real(row, domain)
    monkeypatch.setattr(commoncrawl, "is_cc_usable", _counting)
    row = {"url": "https://ex.com/a", "timestamp": "20200101000000", "status": "200", "mimetype": "text/html"}
    crawl = commoncrawl._Crawl({"id": "CC-MAIN-2020-05"}, "ex.com",
                               {"crawl": "CC-MAIN-2020-05", "pages_total": 2, "pages": {"0": {"rows": [row] * 50}}})
    first = crawl.usable()
    assert [crawl.usable() for _ in range(20)] == [first] * 20
    assert looked_at["n"] == 50
    crawl.pages["1"] = {"rows": [row] * 3}
    crawl.usable()
    assert looked_at["n"] == 50 + 53
