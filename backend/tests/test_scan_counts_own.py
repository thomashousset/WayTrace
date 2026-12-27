"""The details of a scan count its own requests to archive.org, and no others.

They were the difference between two readings of the process-wide tallies, so
a scan's details counted every request sent meanwhile: with accounts, another
account's look at the index of another domain, or of the same one, showed in
the scan of whoever was scanning at that moment, with the answers archive.org
gave it. The requests and incidents of a scan are now counted in its own
context (archive_events.count_for), which the tasks it starts inherit and the
requests of other callers do not.

The governor's cuts and pauses stay the server's: a pause holds every request,
the scan's with the others.

Offline: a fake archive, no socket.
"""
import asyncio
import json
import random
import re
import time

import aiohttp
import pytest
import pytest_asyncio
from aiohttp.client_reqrep import RequestInfo
from yarl import URL

import db
from config import settings
from models import ScanConfig
from services import archive_events, archive_rate, cdx, identity, scraper
from store import JobStore
from tests.fake_archive import FakeArchive, FakeResponse
from tests.node_page import needs_node, page

_URL = URL(cdx.CDX_URL)
_REQUEST_INFO = RequestInfo(url=_URL, method="GET", headers={}, real_url=_URL)
_HEADER = ["timestamp", "original", "statuscode", "mimetype", "digest"]
_PAGE = FakeResponse(body=b"<html><body>hello</body></html>")


class IndexResponse(FakeResponse):
    """An answer of the capture index: rows, or an error status."""

    def __init__(self, status=200, domain="own.example"):
        rows = [_HEADER] + [[f"20{10 + i}0101000000", f"http://{domain}/{i}", "200", "text/html", f"D{i}"]
                            for i in range(6)]
        self._raw = json.dumps(rows).encode()
        super().__init__(status, body=self._raw)

    def raise_for_status(self):
        if self.status >= 400:
            raise aiohttp.ClientResponseError(
                request_info=_REQUEST_INFO, history=(), status=self.status,
                message=f"HTTP {self.status}", headers=self.headers)

    async def read(self):
        return self._raw


def _index(url):
    return url.startswith(cdx.CDX_URL)


class _Held:
    """A request that leaves once `gate` is set."""

    def __init__(self, inner, gate, waiting):
        self._inner, self._gate, self._waiting = inner, gate, waiting

    async def __aenter__(self):
        self._waiting.append(1)
        await self._gate.wait()
        return await self._inner.__aenter__()

    async def __aexit__(self, *exc):
        return await self._inner.__aexit__(*exc)


class HeldIndex(FakeArchive):
    """The index answers once `gate` is set; the pages at once."""

    def __init__(self, plan):
        super().__init__(plan, latency=0)
        self.gate = asyncio.Event()
        self.waiting: list = []

    def get(self, url, **kwargs):
        request = super().get(url, **kwargs)
        return _Held(request, self.gate, self.waiting) if _index(url) else request


@pytest_asyncio.fixture
async def base(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "database_url", str(tmp_path / "wt.db"))
    monkeypatch.setattr(cdx, "_CACHE_DIR", tmp_path / "cdx")
    monkeypatch.setattr(settings, "url_inventory_max", 0)
    await db.init_db(settings.database_url)
    yield
    db._db_path = None


@pytest.fixture
def pipeline(monkeypatch):
    """The real run_scan, index client and scraper, on a fake archive.org.
    The favicons are where a test waits for what happens beside the scan."""
    import routers.scan as scan_module
    import store as store_module
    fresh = JobStore()
    monkeypatch.setattr(store_module, "store", fresh)
    monkeypatch.setattr(scan_module, "store", fresh)
    monkeypatch.setattr(scraper, "store", fresh)

    async def _agent():
        return "WayTrace-tests"
    monkeypatch.setattr(identity, "current_user_agent", _agent)
    beside = {"done": None}

    async def _favicons(*a, **k):
        if beside["done"] is not None:
            await beside["done"].wait()
        return 0
    monkeypatch.setattr(scan_module, "hash_favicons", _favicons)
    monkeypatch.setattr(settings, "scrape_delay_min", 0.0)
    monkeypatch.setattr(settings, "scrape_delay_max", 0.0)
    monkeypatch.setattr(settings, "archive_rate_per_minute", 100000)
    monkeypatch.setattr(settings, "archive_rate_max", 100000)
    monkeypatch.setattr(settings, "scrape_budget_seconds", 0)
    monkeypatch.setattr(random, "uniform", lambda a, b: 0.0)
    real_sleep = asyncio.sleep

    async def _short(seconds):          # back-offs and retries, without the wait
        await real_sleep(0)
    monkeypatch.setattr(scraper.asyncio, "sleep", _short)
    archive_rate.reset()
    return scan_module, fresh, beside


async def _until(condition):
    end = time.monotonic() + 20
    while time.monotonic() < end:
        if condition():
            return
        await asyncio.sleep(0)
    raise AssertionError("never happened")


@pytest.mark.asyncio
async def test_another_callers_index_requests_stay_out_of_this_scan(base, pipeline, monkeypatch):
    """The scan of chosen captures asks the index nothing. Another account
    reads the index of another domain meanwhile: four requests, three of them
    answered 503. The scan's details used to show them all."""
    scan_module, fresh, beside = pipeline
    started = asyncio.Event()
    beside["done"] = asyncio.Event()

    def answer(n, url):
        started.set()
        return _PAGE
    FakeArchive(answer, latency=0).install(monkeypatch, scraper)

    async def someone_else_looks_at_another_domain():
        await started.wait()
        archive_events.note_request("cdx", 4)
        for _ in range(3):
            await archive_events.record("http_503", endpoint="cdx", http_status=503,
                                        domain="other-account-target.example")
        beside["done"].set()

    res = await fresh.create_job("mine.example", "198.51.100.7")
    selected = [{"timestamp": f"20{10 + i}0101000000", "url": f"http://mine.example/{i}"} for i in range(8)]
    other = asyncio.create_task(someone_else_looks_at_another_domain())
    await scan_module.run_scan(res["job_id"], ScanConfig(), selected_snapshots=selected)
    await other
    meta = (await db.get_job_by_url_id(res["url_id"]))["meta"]
    assert meta["pages_scraped"] == 8
    assert "cdx" not in meta["archive"]["requests"]
    assert meta["archive"]["incidents"] == {}
    # They were sent while it ran, and the server counts them.
    assert archive_events.totals()["requests"]["cdx"] == 4
    assert archive_events.totals()["incidents"] == {"cdx/http_503": 3}


@pytest.mark.asyncio
async def test_a_scan_counts_its_own_index_and_not_the_others_meanwhile(base, pipeline, monkeypatch):
    """Its index is answered 503 three times, then read; while it downloads,
    another account reads the index of another domain, once answered 503."""
    scan_module, fresh, beside = pipeline
    beside["done"] = asyncio.Event()
    own = [IndexResponse(503)] * 3 + [IndexResponse()]
    theirs = [IndexResponse(503, "theirs.example"), IndexResponse(domain="theirs.example")]
    read = asyncio.Event()

    def answer(n, url):
        if not _index(url):
            read.set()
            return _PAGE
        return (theirs if read.is_set() else own).pop(0)
    FakeArchive(answer, latency=0).install(monkeypatch, scraper)

    async def someone_else():
        await read.wait()
        await scan_module._preflight_index("theirs.example")
        beside["done"].set()

    res = await fresh.create_job("own.example", "198.51.100.7")
    other = asyncio.create_task(someone_else())
    await scan_module.run_scan(res["job_id"], ScanConfig())
    await other
    meta = (await db.get_job_by_url_id(res["url_id"]))["meta"]
    assert meta["pages_scraped"] == 6
    assert meta["archive"]["requests"]["cdx"] == 4
    assert meta["archive"]["incidents"] == {"cdx/http_503": 3}
    assert archive_events.totals()["requests"]["cdx"] == 6
    assert archive_events.totals()["incidents"] == {"cdx/http_503": 4}


@pytest.mark.asyncio
async def test_an_index_read_shared_with_another_account_counts_whole_in_the_scan(base, pipeline, monkeypatch):
    """Another account's scope page is reading the index of the domain when
    the scan starts: the scan waits for that read instead of sending its own
    (cdx._inflight). Its details show what the read cost, as if it had sent
    it: none of it, beside the time the index took, said that somebody else
    was reading the same index at that moment."""
    scan_module, fresh, _beside = pipeline
    answers = [IndexResponse(503), IndexResponse()]
    archive = HeldIndex(lambda n, url: answers.pop(0) if _index(url) else _PAGE).install(monkeypatch, scraper)

    preflight = asyncio.create_task(scan_module._preflight_index("own.example"))
    await _until(lambda: archive.waiting)
    res = await fresh.create_job("own.example", "198.51.100.7")
    scan = asyncio.create_task(scan_module.run_scan(res["job_id"], ScanConfig()))
    await _until(lambda: any(flight[1] == 2 for flight in cdx._inflight.values()))
    archive.gate.set()
    await scan
    assert (await preflight)["total_found"] == 6
    meta = (await db.get_job_by_url_id(res["url_id"]))["meta"]
    assert meta["pages_scraped"] == 6
    # What a scan reading the index alone, answered 503 then 200, shows.
    assert meta["archive"]["requests"]["cdx"] == 2
    assert meta["archive"]["incidents"] == {"cdx/http_503": 1}
    # Sent once.
    assert archive_events.totals()["requests"]["cdx"] == 2


@pytest.mark.asyncio
async def test_the_pauses_are_the_servers(base, pipeline, monkeypatch):
    """A pause holds every request, so it is in the details of each scan that
    ran during it, whoever's answer asked for it."""
    scan_module, fresh, beside = pipeline
    started = asyncio.Event()
    beside["done"] = asyncio.Event()
    monkeypatch.setattr(archive_rate, "hold", lambda seconds, _real=archive_rate.hold: _real(0.01))

    def answer(n, url):
        started.set()
        return _PAGE
    FakeArchive(answer, latency=0).install(monkeypatch, scraper)

    async def a_refusal_elsewhere():
        await started.wait()
        archive_rate.report_refusal()
        archive_rate.hold(20)
        beside["done"].set()

    res = await fresh.create_job("mine.example", "198.51.100.7")
    selected = [{"timestamp": f"20{10 + i}0101000000", "url": f"http://mine.example/{i}"} for i in range(4)]
    other = asyncio.create_task(a_refusal_elsewhere())
    await scan_module.run_scan(res["job_id"], ScanConfig(), selected_snapshots=selected)
    await other
    cost = (await db.get_job_by_url_id(res["url_id"]))["meta"]["archive"]
    assert cost["refusals"] == 1 and cost["pauses"] == 1


@pytest.mark.asyncio
async def test_nothing_is_counted_for_a_scan_once_it_is_over(base, pipeline, monkeypatch):
    """The scan ran in this very task: what the task asks afterwards is
    nobody's scan."""
    scan_module, fresh, _beside = pipeline
    FakeArchive(lambda n, url: _PAGE, latency=0).install(monkeypatch, scraper)
    res = await fresh.create_job("mine.example", "198.51.100.7")
    probe = {}
    real = scan_module._ScanProbe

    def _kept():
        probe["it"] = real()
        return probe["it"]
    monkeypatch.setattr(scan_module, "_ScanProbe", _kept)
    await scan_module.run_scan(res["job_id"], ScanConfig(), selected_snapshots=[
        {"timestamp": "20100101000000", "url": "http://mine.example/"}])
    archive_events.note_request("cdx", 5)
    await archive_events.record("timeout", endpoint="cdx")
    assert probe["it"].tally == archive_events.new_tally()


# --- what the details say -------------------------------------------------------

@needs_node
@pytest.mark.parametrize("lang, own, server", [
    ("en", "Requests to archive.org", ("Refusals met by the server during this scan",
                                       "Pauses of all the server&#39;s requests during this scan")),
    ("fr", "Requêtes à archive.org", ("Refus reçus par le serveur pendant ce scan",
                                      "Pauses de toutes les requêtes du serveur pendant ce scan")),
])
def test_the_details_say_whose_figures_they_are(lang, own, server):
    meta = {"pages_scraped": 9, "archive": {
        "requests": {"cdx": 4, "replay": 9}, "incidents": {"cdx/http_503": 3},
        "refusals": 1, "pauses": 2, "paused_seconds": 40}}
    said = page("page.win.__m = %s; out = page.run('_r2ScanDetails(__m, \"\")');" % json.dumps(meta),
                lang=lang).replace("'", "&#39;")
    rows = re.findall(r"<dt>(.*?)</dt><dd>(.*?)</dd>", said)
    labels = [label for label, _ in rows]
    assert labels[0] == own and dict(rows)[own].startswith("13")
    assert labels[1] == "Incidents" and labels[2:4] == list(server)
    # Not the note that said the figures of a scan held the others' too.
    assert "<p class=\"meta\">" not in said
