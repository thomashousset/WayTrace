"""What the code counts as one request is one request on the wire.

aiohttp sends a GET again on its own when the connection drops before the
answer: at once, on a new connection, with no trace of it. archive.org drops
connections to slow a client down, so each drop was met with the same request
again 2 ms later, outside the rate governor. Counted by a local server: 4
page requests received for 2 sent, 2 index requests for 1.

The scripted archive of the other tests replaces the client and cannot show
this. Here the client is the real one, and a server on 127.0.0.1 counts.
"""
import asyncio
import re
from pathlib import Path

import pytest

from config import settings
from services import archive_events, archive_rate, cdx, commoncrawl, favicon_hash, net_guard, scraper
from tests.fake_archive import quiet_scraper, snapshots


class Server:
    """Notes every request line it receives, and answers with what `reply`
    returns for its path: bytes, or None to drop the connection."""

    def __init__(self, reply):
        self.reply = reply
        self.seen: list[tuple[float, str]] = []

    async def __aenter__(self):
        self._server = await asyncio.start_server(self._client, "127.0.0.1", 0)
        self.base = f"http://127.0.0.1:{self._server.sockets[0].getsockname()[1]}"
        return self

    async def __aexit__(self, *exc):
        self._server.close()

    async def _client(self, reader, writer):
        try:
            while line := await reader.readline():
                while (await reader.readline()) not in (b"\r\n", b""):
                    pass
                path = line.split()[1].decode()
                self.seen.append((asyncio.get_running_loop().time(), path))
                answer = self.reply(path)
                if answer is None:
                    writer.transport.abort()
                    return
                writer.write(answer)
                await writer.drain()
        except ConnectionError:
            pass
        finally:
            writer.close()

    @property
    def paths(self):
        return [path for _, path in self.seen]


def _http(status: str, body: bytes = b"", **headers) -> bytes:
    head = "".join(f"{k.replace('_', '-')}: {v}\r\n" for k, v in headers.items())
    return f"HTTP/1.1 {status}\r\nContent-Length: {len(body)}\r\n{head}\r\n".encode() + body


@pytest.fixture
def quick(monkeypatch):
    quiet_scraper(monkeypatch)
    monkeypatch.setattr(settings, "scrape_delay_min", 0.0)
    monkeypatch.setattr(settings, "scrape_delay_max", 0.0)
    # One try: a paced retry would come seconds later, and is not what is
    # looked at here.
    monkeypatch.setattr(settings, "scrape_max_retries", 0)


async def _scrape(monkeypatch, server, n=1):
    monkeypatch.setattr(scraper, "WAYBACK_URL", server.base + "/web/{timestamp}id_/{url}")
    stats = {}
    pages = await asyncio.wait_for(scraper.scrape_snapshots(snapshots(n), "job", stats=stats), 20)
    return pages, stats


@pytest.mark.asyncio
async def test_a_dropped_page_request_is_not_sent_again(monkeypatch, quick):
    async with Server(lambda path: None) as server:
        pages, stats = await _scrape(monkeypatch, server)
        await asyncio.sleep(0.05)
    assert [p["error"] for p in pages] == ["conn"]
    assert len(server.seen) == stats["requests"] == 1


@pytest.mark.asyncio
async def test_a_dropped_index_request_is_not_sent_again(monkeypatch, quick, tmp_path):
    monkeypatch.setattr(cdx, "_CACHE_DIR", tmp_path)
    async with Server(lambda path: None) as server:
        monkeypatch.setattr(cdx, "CDX_URL", server.base + "/cdx")
        with pytest.raises(RuntimeError):
            await cdx.fetch_cdx_snapshots("ex.com", retries=0, deadline_seconds=10, request_timeout=5)
        await asyncio.sleep(0.05)
    assert len(server.seen) == archive_events.totals()["requests"]["cdx"] == 1


@pytest.mark.asyncio
async def test_a_dropped_favicon_or_common_crawl_request_is_not_sent_again(monkeypatch, quick):
    async with Server(lambda path: None) as server:
        monkeypatch.setattr(favicon_hash, "_wayback_raw_url", lambda item, domain: server.base + item["url"])
        await favicon_hash.hash_favicons([{"url": "/f.ico"}], "ex.com")
        await asyncio.sleep(0.05)
        assert server.paths == ["/f.ico"]
        async with commoncrawl.session() as session:
            with pytest.raises(Exception):
                async with session.get(server.base + "/index"):
                    pass
        await asyncio.sleep(0.05)
    assert server.paths == ["/f.ico", "/index"]


@pytest.fixture
def local_redirects(monkeypatch):
    # The two checks that keep a redirect on archive.org, over https.
    monkeypatch.setattr(net_guard, "is_archive_host", lambda url: url.startswith("http://127.0.0.1:"))
    monkeypatch.setattr(net_guard, "_https_redirect_target", lambda url: url)


@pytest.mark.asyncio
async def test_every_hop_of_a_redirect_is_counted_and_waits_its_turn(monkeypatch, quick, local_redirects):
    monkeypatch.setattr(settings, "archive_rate_burst", 1)
    monkeypatch.setattr(settings, "archive_rate_per_minute", 80)     # one every 0.75 s
    archive_rate.reset()

    def reply(path):
        if path.startswith("/web/"):
            return _http("302 Found", b"moved", Location="/hop1")
        if path == "/hop1":
            return _http("302 Found", b"moved", Location="/hop2")
        return _http("200 OK", b"<html>the page</html>", Content_Type="text/html")
    async with Server(reply) as server:
        pages, stats = await _scrape(monkeypatch, server)
    assert pages[0]["html"] == "<html>the page</html>"
    assert len(server.seen) == stats["requests"] == 3
    times = [when for when, _ in server.seen]
    assert all(b - a > 0.7 for a, b in zip(times, times[1:]))


@pytest.mark.asyncio
async def test_a_hop_that_is_dropped_is_not_sent_again(monkeypatch, quick, local_redirects):
    async with Server(lambda path: _http("302 Found", Location="/hop")
                      if path != "/hop" else None) as server:
        pages, stats = await _scrape(monkeypatch, server)
        await asyncio.sleep(0.05)
        assert [p["error"] for p in pages] == ["conn"]
        assert server.paths.count("/hop") == 1
        assert len(server.seen) == stats["requests"] == 2
        # The icons count their redirects too.
        monkeypatch.setattr(favicon_hash, "_wayback_raw_url", lambda item, domain: server.base + item["url"])
        archive_rate.reset()
        await favicon_hash.hash_favicons([{"url": "/f.ico"}], "ex.com")
        await asyncio.sleep(0.05)
    assert len(server.seen) == 4
    assert archive_events.totals()["requests"]["favicon"] == 2


def test_no_client_session_is_opened_without_it():
    """A session added tomorrow has to be covered as well."""
    services = Path(net_guard.__file__).parent
    for path in services.glob("*.py"):
        source = path.read_text(encoding="utf-8")
        opened = len(re.findall(r"aiohttp\.ClientSession\(", source))
        covered = len(re.findall(r"(?<!def )no_silent_retry\(", source))
        assert covered >= opened, path.name
