"""The capture index is asked less often than the pages.

An index request is the heaviest this server makes, up to 37 500 rows walked
by archive.org, and it took a token like any page: three people going from one
new domain to the next sent 81 of them a minute. They now leave two at a time
and fifteen a minute at most, under the common governor.
"""
import asyncio
import random
from types import SimpleNamespace

import pytest

from routers import scan as scan_mod
from services import archive_lock, archive_rate, cdx, scraper
from tests.fake_archive import FakeArchive, FakeResponse, quiet_scraper, run_virtual, snapshots
from tests.test_cdx_slows_the_governor import IndexResponse

HEADER = ["timestamp", "original", "statuscode", "mimetype", "digest"]
ROW = ["20200101000000", "http://ex.com/", "200", "text/html", "D"]


def _run(monkeypatch, tmp_path, plan, script, latency=1.0):
    quiet_scraper(monkeypatch)
    monkeypatch.setattr(random, "uniform", lambda a, b: (a + b) / 2)
    monkeypatch.setattr(cdx, "_CACHE_DIR", tmp_path)
    archive = FakeArchive(plan, latency=latency).install(monkeypatch, cdx, scraper)

    async def main(loop):
        monkeypatch.setattr(cdx, "time", SimpleNamespace(monotonic=loop.time, time=loop.time))
        return await script(loop)
    return archive, run_virtual(monkeypatch, main)


def _index(archive):
    return [when for when, url in archive.sent if "/cdx/" in url]


def _busiest_minute(times):
    return max(sum(1 for t in times if start <= t < start + 60) for start in times)


def _plan(n, url):
    return IndexResponse(rows=[HEADER, ROW]) if "/cdx/" in url else FakeResponse()


async def _read_domains(loop, person, seconds):
    end, i, said = loop.time() + seconds, 0, []
    while loop.time() < end:
        i += 1
        try:
            await scan_mod._fetch_index(f"d{person}-{i}.example")
        except RuntimeError as exc:
            said.append(scan_mod.classify_failure(exc)[0])
        await asyncio.sleep(1)
    return said


def test_people_reading_domain_after_domain_share_a_slow_lane(monkeypatch, tmp_path):
    async def script(loop):
        return await asyncio.gather(*(_read_domains(loop, person, 300) for person in range(3)))
    archive, said = _run(monkeypatch, tmp_path, _plan, script)
    times = _index(archive)
    assert _busiest_minute(times) <= archive_rate.INDEX_PER_MINUTE
    assert archive.peak_in_flight <= archive_rate.INDEX_AT_ONCE
    # Nobody is turned away: they wait their turn.
    assert said == [[], [], []] and len(times) >= 60


def test_the_pages_of_a_scan_are_not_slowed_down_by_it(monkeypatch, tmp_path):
    async def script(loop):
        started = loop.time()
        reading = asyncio.ensure_future(_read_domains(loop, 1, 600))
        await scraper.scrape_snapshots(snapshots(200), "job")
        took = loop.time() - started
        reading.cancel()
        return took
    archive, took = _run(monkeypatch, tmp_path, _plan, script)
    # 200 pages and 15 index requests a minute out of 75 to 80.
    assert took < 200 / (75 - archive_rate.INDEX_PER_MINUTE) * 60 * 1.1


def test_a_turn_that_does_not_come_is_said_and_not_remembered(monkeypatch, tmp_path):
    async def script(loop):
        async def crowd(i):
            with pytest.raises(RuntimeError):
                for n in range(50):
                    await scan_mod._fetch_index(f"c{i}-{n}.example")
        crowds = [asyncio.ensure_future(crowd(i)) for i in range(8)]
        await asyncio.sleep(5)
        started = loop.time()
        try:
            await scan_mod._fetch_index("late.example")
            code = "answered"
        except RuntimeError as exc:
            code = scan_mod.classify_failure(exc)[0]
        took = loop.time() - started
        for task in crowds:
            task.cancel()
        return code, took
    archive, (code, took) = _run(monkeypatch, tmp_path, _plan, script, latency=30.0)
    assert code in ("answered", "archive_paused") and took <= 90
    assert not any(domain == "late.example" for domain, _ in cdx._unanswered)


def test_an_index_that_keeps_answering_429_is_asked_less_and_less(monkeypatch, tmp_path):
    """Somebody tries again every 20 s, for an hour, with another domain each
    time."""
    async def script(loop):
        await _read_domains(loop, 1, 1)
        for i in range(180):
            await asyncio.sleep(20)
            try:
                await scan_mod._fetch_index(f"again-{i}.example")
            except RuntimeError:
                pass
    archive, _ = _run(monkeypatch, tmp_path, lambda n, url: IndexResponse(429), script)
    times = _index(archive)
    gaps = [b - a for a, b in zip(times, times[1:])]
    assert len(times) <= 14
    assert all(b >= a * 0.9 for a, b in zip(gaps[:5], gaps[1:5]))
    assert gaps[-1] >= 480


@pytest.mark.asyncio
async def test_the_common_crawl_preview_takes_this_machines_turn(monkeypatch):
    """A command-line scan holds it: the preview says so instead of adding
    its requests to that scan's."""
    from config import settings
    from httpx import ASGITransport, AsyncClient
    from main import app
    monkeypatch.setattr(settings, "commoncrawl_enabled", True)
    asked = []

    async def _read(*a, **k):
        asked.append(1)
        return {"snapshots": [], "total_found": 0, "crawls": [], "host_rows": [], "partial": False,
                "stopped": None, "requests": 0}
    monkeypatch.setattr(scan_mod, "_fetch_cc_index", _read)
    held = {"busy": True}
    real_turn = archive_lock.archive_turn

    def _turn(**kw):
        if held["busy"]:
            raise archive_lock.ArchiveBusy("held")
        return real_turn(**kw)
    monkeypatch.setattr(archive_lock, "archive_turn", _turn)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        body = {"domain": "ex.com", "config": {"source": "commoncrawl"}}
        busy = await client.post("/api/scan/preflight", json=body)
        assert busy.status_code == 200 and asked == []
        assert busy.json()["sources"]["commoncrawl"]["error"] == "commoncrawl_unreachable"
        held["busy"] = False
        free = await client.post("/api/scan/preflight", json=body)
        assert free.status_code == 200 and asked == [1]
