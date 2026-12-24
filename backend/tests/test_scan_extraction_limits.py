"""A scan records what its extractor had to cut, and the page-text index
survives the page that used to stall it.

The extractor bounds what one page may cost (text length, time, values per
category) and marks the page it cut. Nothing carried that mark out of the
pipeline, so a report read as complete when part of a page had been skipped.
"""
import time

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


async def _run(monkeypatch, pages):
    import store as store_module
    import routers.scan as scan_module
    from db import get_job_by_url_id

    fresh = JobStore()
    monkeypatch.setattr(store_module, "store", fresh)
    monkeypatch.setattr(scan_module, "store", fresh)

    async def _fake_scrape(selected, job_id, on_page=None, stats=None, deadline=None):
        for p in pages:
            if on_page:
                await on_page(p)
        return pages
    monkeypatch.setattr(scan_module, "scrape_snapshots", _fake_scrape)

    res = await fresh.create_job("ex.com", "9.9.9.9")
    selected = [{"timestamp": p["timestamp"], "url": p["url"]} for p in pages]
    await scan_module.run_scan(res["job_id"], ScanConfig(), selected_snapshots=selected)
    return (await get_job_by_url_id(res["url_id"]))["meta"]


def _page(year, html):
    return {"timestamp": f"{year}0101000000", "url": f"http://ex.com/{year}",
            "html": html, "error": None}


@pytest.mark.asyncio
async def test_an_ordinary_scan_reports_nothing_cut(fresh_db, monkeypatch):
    meta = await _run(monkeypatch, [_page(2010, "<html><body>a@ex.com</body></html>")])
    assert meta["extraction"] == {
        "pages_truncated": 0, "pages_partial": 0, "pages_capped": 0,
        "skipped_categories": {}, "dropped_values": {},
        "shortened": {}, "variants_left_out": {}, "favicons_not_hashed": 0,
    }


@pytest.mark.asyncio
async def test_a_page_over_the_text_limit_is_counted(fresh_db, monkeypatch):
    from services.extractor import guards
    monkeypatch.setattr(guards, "MAX_REGEX_TEXT_CHARS", 2000)
    big = "<html><body>" + "<p>ordinary words of a long page</p>" * 400 + "</body></html>"
    meta = await _run(monkeypatch, [_page(2010, "<html><body>short</body></html>"),
                                    _page(2011, big)])
    assert meta["extraction"]["pages_truncated"] == 1


def test_the_text_index_survives_a_tag_left_open():
    from services.page_lines import with_breaks
    # One unterminated tag swallows the rest of the page as its attributes;
    # removing it attribute by attribute took half a minute at 2 MB.
    hostile = "<html><body><p>kept words</p>" + '<script src="/_static/' * 20000
    started = time.perf_counter()
    text = with_breaks(hostile)
    assert time.perf_counter() - started < 5
    assert "kept words" in text


def test_the_text_index_still_drops_scripts_and_styles():
    from services.page_lines import with_breaks
    html = ("<html><body><p>visible copy</p><script>var hidden = 1;</script>"
            "<style>.x{color:red}</style><noscript>fallback</noscript></body></html>")
    text = with_breaks(html)
    assert "visible copy" in text
    assert "hidden" not in text and "color" not in text and "fallback" not in text
