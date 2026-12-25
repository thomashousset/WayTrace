"""The favicons follow archive.org's pauses as the pages and the index do.

Up to sixteen icons are fetched at the end of every scan. On a 429 or a 503
asking for a pause, their path recorded a soft failure and nothing else: no
pause, no rate cut, so the icons left went on through the time archive.org
had asked for (10 of 15 inside a Retry-After of 120 s), and a refused
connection was a soft failure. None of their requests or incidents reached
the scan's summary or the incident log the other processes read.

Simulated on a clock the test owns (tests/fake_archive.py).
"""
import random

import aiohttp
import pytest
from aiohttp.client_reqrep import ConnectionKey

from config import settings
from services import archive_events, archive_health, archive_rate, favicon_hash
from tests.fake_archive import FakeArchive, FakeResponse, quiet_scraper, run_virtual

_CK = ConnectionKey(host="web.archive.org", port=443, is_ssl=True, ssl=None,
                    proxy=None, proxy_auth=None, proxy_headers_hash=None)


@pytest.fixture
def journal(monkeypatch):
    quiet_scraper(monkeypatch)
    monkeypatch.setattr(random, "uniform", lambda a, b: (a + b) / 2)
    seen = []

    async def _record(kind, **kw):
        seen.append({"kind": kind, **kw})
    monkeypatch.setattr(archive_events, "record", _record)
    return seen


def _icons(n=16):
    return [{"url": f"/f{i}.ico", "source_url": "https://web.archive.org/web/20200101000000/x",
             "first_seen": "2020-01"} for i in range(n)]


def _run(monkeypatch, plan):
    archive = FakeArchive(plan).install(monkeypatch, favicon_hash)
    seen = {}

    async def main(loop):
        seen["hashed"] = await favicon_hash.hash_favicons(_icons(), "ex.com")
        seen["hold"] = archive_rate.hold_remaining()
        seen["rate"] = archive_rate.current_rate_per_minute()
    run_virtual(monkeypatch, main)
    return archive, seen


@pytest.mark.parametrize("status,retry_after,pause", [(429, "120", 120), (429, None, 30), (503, "90", 90)])
def test_a_request_to_slow_down_stops_the_icons_and_pauses_everything(
        monkeypatch, journal, status, retry_after, pause):
    def plan(n, url):
        if n == 1:
            return FakeResponse(status, {"Retry-After": retry_after} if retry_after else {})
        return FakeResponse(200, body=b"x" * 64)
    archive, seen = _run(monkeypatch, plan)
    asked_at = next(w for w, u, s in archive.answered if s == status)
    # Nothing left after the answer: the requests already in flight were
    # sent with it, not after it.
    assert [w for w, u in archive.sent if w > asked_at] == []
    assert seen["rate"] == settings.archive_rate_per_minute / 2
    assert 0 < seen["hold"] <= pause
    assert [e["kind"] for e in journal] == [f"http_{status}"]
    assert journal[0]["endpoint"] == "favicon"
    assert archive_events.totals()["requests"]["favicon"] == len(archive.sent)


def test_a_503_without_retry_after_pauses_nothing(monkeypatch, journal):
    def plan(n, url):
        return FakeResponse(503) if n == 1 else FakeResponse(200, body=b"x" * 64)
    archive, seen = _run(monkeypatch, plan)
    assert len(archive.sent) == 16 and seen["hashed"] == 15
    assert seen["hold"] == 0 and seen["rate"] == settings.archive_rate_per_minute


def test_a_refused_connection_is_a_block(monkeypatch, journal):
    def plan(n, url):
        if n == 1:
            return aiohttp.ClientConnectorError(
                connection_key=_CK, os_error=ConnectionRefusedError(111, "Connection refused"))
        return FakeResponse(200, body=b"x" * 64)
    archive, seen = _run(monkeypatch, plan)
    refused_at = archive.sent[0][0]
    assert [w for w, u in archive.sent if w > refused_at + 0.05] == []
    assert len(archive_health._hard_fails) == 1
    assert seen["rate"] == settings.archive_rate_per_minute / 2
    assert [e["kind"] for e in journal] == ["conn_refused"]
