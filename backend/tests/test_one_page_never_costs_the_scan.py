"""Whatever one page does to the extraction, the scan keeps the others.

A page the extraction did not come back from held the scan until its time
limit, and the scan was then saved as failed: every page it had read was lost,
after thousands of requests to archive.org. Real run_scan and pipeline; the
download is faked, and so is the extraction of the pages that misbehave.
"""
import asyncio
import base64
import json
import threading
import time

import pytest
import pytest_asyncio

import routers.scan as scan_module
import store as store_module
from config import settings
from db import get_job_by_url_id, init_db
from models import ScanConfig
from services.extractor import process_page as real_process_page
from store import JobStore


@pytest_asyncio.fixture
async def scan(tmp_path, monkeypatch):
    """scan(process, pages, timeout) -> the saved row, with `process(page)`
    called before the real extraction of each page."""
    await init_db(str(tmp_path / "wt.db"))
    fresh = JobStore()
    monkeypatch.setattr(store_module, "store", fresh)
    monkeypatch.setattr(scan_module, "store", fresh)
    monkeypatch.setattr(scan_module, "_STALL_POLL_SECONDS", 0.05)

    async def _no_favicons(*a, **k):
        return 0
    monkeypatch.setattr(scan_module, "hash_favicons", _no_favicons)

    async def _run(process, n=60, timeout=30, pace=0.0, cancel_after=None):
        monkeypatch.setattr(settings, "scan_timeout_seconds", timeout)

        async def _download(selected, job_id, on_page=None, stats=None, deadline=None):
            pages = []
            for i, snap in enumerate(selected):
                page = {**snap, "html": f"<html><body>Write to p{i}@ex.com</body></html>",
                        "response_headers": {}}
                pages.append(page)
                await on_page(page)
                await asyncio.sleep(pace)
            return pages
        monkeypatch.setattr(scan_module, "scrape_snapshots", _download)

        def _process(page, *args):
            process(page)
            return real_process_page(page, *args)
        monkeypatch.setattr(scan_module, "process_page", _process)
        selected = [{"timestamp": f"20{10 + i % 10}0101000000", "url": f"http://ex.com/{i}"} for i in range(n)]
        job = await fresh.create_job("ex.com", "5.5.5.5", config=ScanConfig(), selected_snapshots=selected)
        running = asyncio.ensure_future(scan_module.run_scan(job["job_id"]))
        if cancel_after is not None:
            await asyncio.sleep(cancel_after)
            await fresh.cancel_job(job["job_id"])
        await asyncio.wait({running}, timeout=25)
        assert running.done(), "the scan did not end"
        assert fresh.active == type(fresh.active)()
        return await get_job_by_url_id(job["url_id"])
    yield _run
    import db as _db
    _db._db_path = None


def _emails(row):
    return {e["value"] for e in row["results"]["emails"]}


def _all_but(*missing, n=60):
    return {f"p{i}@ex.com" for i in range(n) if i not in missing}


def _is(page, *numbers):
    return int(page["url"].rsplit("/", 1)[1]) in numbers


@pytest.mark.asyncio
async def test_a_page_that_never_comes_back_is_left_behind(scan, monkeypatch):
    monkeypatch.setattr(scan_module, "_PAGE_STALL_SECONDS", 0.3)
    released = threading.Event()
    try:
        row = await scan(lambda page: released.wait(20) if _is(page, 7) else None)
        assert row["status"] == "completed"
        assert _emails(row) == _all_but(7)
        meta = row["meta"]
        assert meta["pages_scraped"] == 60 and meta["pages_unextracted"] == 1
        assert meta["truncated"] is True and meta["truncation_reason"] == "extract_budget"
        assert meta["scan_duration_seconds"] < 10
    finally:
        released.set()
    # The thread left behind wakes up: what it finds goes nowhere.
    before = json.dumps(row["results"], sort_keys=True)
    await asyncio.sleep(0.2)
    assert json.dumps((await get_job_by_url_id(row["url_id"]))["results"], sort_keys=True) == before


@pytest.mark.asyncio
async def test_a_page_the_extraction_raises_on_costs_that_page(scan):
    def process(page):
        if _is(page, 7):
            raise RuntimeError("no extractor expected this")
    row = await scan(process)
    assert row["status"] == "completed" and _emails(row) == _all_but(7)
    assert row["meta"]["pages_unextracted"] == 1 and row["meta"]["pages_scraped"] == 60


@pytest.mark.asyncio
async def test_a_token_nested_too_deep_costs_nothing(scan):
    """27 KB of "[" in the claims of a token: reading them raised, and the
    scan was saved as failed, with none of its other pages."""
    def part(text):
        return base64.urlsafe_b64encode(text.encode()).rstrip(b"=").decode()
    token = ".".join((part('{"alg":"HS256"}'), part('{"sub":' + "[" * 20_000 + "]" * 20_000 + "}"), "c2lnbmF0dXJl" * 4))

    def process(page):
        if _is(page, 7):
            page["html"] += f"<p>{token}</p>"
    row = await scan(process)
    assert row["status"] == "completed" and _emails(row) == _all_but()
    assert row["meta"]["pages_unextracted"] == 0


@pytest.mark.asyncio
async def test_a_site_made_of_such_pages_ends_too(scan, monkeypatch):
    monkeypatch.setattr(scan_module, "_PAGE_STALL_SECONDS", 0.2)
    released = threading.Event()
    held = []

    def process(page):
        if not _is(page, 0, 1, 2):
            held.append(page["url"])
            released.wait(20)
    try:
        row = await scan(process)
    finally:
        released.set()
    # A thread each, and no more than three of them.
    assert len(held) == scan_module._MAX_PAGES_LEFT_BEHIND
    assert row["status"] == "completed" and _emails(row) == {"p0@ex.com", "p1@ex.com", "p2@ex.com"}
    assert row["meta"]["pages_unextracted"] == 57


@pytest.mark.asyncio
async def test_a_page_that_holds_the_scan_to_its_deadline_costs_only_the_rest(scan):
    released = threading.Event()
    try:
        # 120 s of patience, far past the limit of the scan: the deadline of
        # the extraction decides.
        row = await scan(lambda page: released.wait(20) if _is(page, 30) else None, timeout=3)
    finally:
        released.set()
    assert row["status"] == "completed"
    assert _emails(row) >= {f"p{i}@ex.com" for i in range(25)}
    assert row["meta"]["scan_duration_seconds"] < 6


@pytest.mark.asyncio
async def test_a_call_that_freezes_the_whole_server_past_the_time_limit(scan):
    """One call that keeps the interpreter lock stops the event loop with
    everything else: no deadline is looked at until it returns, and the first
    thing the loop then does is to end the scan."""
    loop = asyncio.get_running_loop()
    frozen = threading.Event()

    def process(page):
        if _is(page, 40):
            loop.call_soon_threadsafe(time.sleep, 3.0)
            frozen.wait(3.5)
    row = await scan(process, timeout=2, pace=0.005)
    assert row["status"] == "completed", row["meta"]
    assert _emails(row) >= {f"p{i}@ex.com" for i in range(25)}
    assert row["meta"]["truncated"] is True


@pytest.mark.asyncio
async def test_a_scan_deleted_while_it_reads_is_still_deleted(scan):
    row = await scan(lambda page: time.sleep(0.02), n=200, cancel_after=0.5)
    assert row is None


@pytest.mark.asyncio
async def test_an_ordinary_scan_reads_everything(scan):
    row = await scan(lambda page: None)
    assert _emails(row) == _all_but()
    assert row["meta"]["pages_unextracted"] == 0 and row["meta"]["truncated"] is False
