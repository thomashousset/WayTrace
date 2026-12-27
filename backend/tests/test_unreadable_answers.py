"""An answer the client cannot read is not a cut connection.

A header line past 8190 bytes (the archived site's Content-Security-Policy,
a Link header that repeats a long address), more headers than aiohttp takes,
or a body whose Content-Encoding is false: the page was asked four times,
the same way, lost, fed the breaker and the pauses, and the report wrote
"conn_reset" where the limit was this client's. The real client, and a
server on 127.0.0.1 that counts.
"""
import asyncio

import pytest

from config import settings
from services import archive_events, archive_health, scraper
from tests.fake_archive import quiet_scraper
from tests.test_one_request_one_send import Server, _http, _scrape

PAGE = b"<html><body>Write to jane@unreadable.example</body></html>"


@pytest.fixture
def incidents(monkeypatch):
    quiet_scraper(monkeypatch)
    monkeypatch.setattr(settings, "scrape_delay_min", 0.0)
    monkeypatch.setattr(settings, "scrape_delay_max", 0.0)
    monkeypatch.setattr(settings, "scrape_max_retries", 1)
    seen = []

    async def _record(kind, **_k):
        seen.append(kind)
    monkeypatch.setattr(archive_events, "record", _record)
    return seen


@pytest.mark.asyncio
async def test_a_long_header_line_is_read(monkeypatch, incidents):
    policy = "default-src 'self' " + "https://cdn.unreadable.example/a " * 280   # about 9000 bytes
    async with Server(lambda path: _http("200 OK", PAGE, Content_Type="text/html",
                                         X_Archive_Orig_Content_Security_Policy=policy)) as server:
        pages, _ = await _scrape(monkeypatch, server)
    assert pages[0]["html"] and "jane@unreadable.example" in pages[0]["html"]
    assert len(server.seen) == 1 and incidents == []


@pytest.mark.asyncio
@pytest.mark.parametrize("headers", [
    {f"X_Archive_Orig_H{i}": "v" for i in range(130)},          # more than aiohttp takes
    {"Content_Encoding": "gzip"},                                 # a plain body said to be gzip
], ids=["too-many-headers", "false-encoding"])
async def test_an_answer_that_cannot_be_read_is_asked_once_and_is_no_cut(monkeypatch, incidents, headers):
    async with Server(lambda path: _http("200 OK", PAGE, Content_Type="text/html", **headers)) as server:
        pages, _ = await _scrape(monkeypatch, server)
        await asyncio.sleep(0.05)
    assert [p["error"] for p in pages] == ["unreadable"]
    assert len(server.seen) == 1
    assert incidents == ["unreadable"]
    assert not archive_health.is_open() and archive_health._fails == []
