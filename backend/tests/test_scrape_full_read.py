"""A page is read to the end of its body, and its connection is reused.

`resp.content.read(n)` returns what aiohttp has buffered, at most n bytes. The
scraper called it once: on a local server it kept 0.9 % to 7.3 % of a 1.7 MB
page, without an error or a counter, and since the body was left unread aiohttp
closed the connection instead of returning it to the pool, one TCP and TLS
handshake per page. The test doubles returned the whole body from that single
read, which is why nothing failed.

The first tests here use a body that arrives in pieces. The last ones run the
real scraper against a real aiohttp server on the loopback interface, the only
place where connection reuse can be observed.
"""
import asyncio

import aiohttp
import pytest
from aiohttp import web

from config import settings
from services import archive_health, archive_rate, scraper
from tests.fake_archive import ChunkedBody, FakeArchive, FakeResponse, quiet_scraper

SNAP = {"timestamp": "20200101000000", "url": "http://example.com/"}


@pytest.fixture(autouse=True)
def _fast(monkeypatch):
    quiet_scraper(monkeypatch)
    monkeypatch.setattr(settings, "scrape_delay_min", 0.0)
    monkeypatch.setattr(settings, "scrape_delay_max", 0.0)
    monkeypatch.setattr(settings, "scrape_budget_seconds", 0)
    monkeypatch.setattr(settings, "archive_rate_per_minute", 100000)
    monkeypatch.setattr(settings, "archive_rate_max", 100000)
    archive_rate.reset()


# --- read_body -------------------------------------------------------------

@pytest.mark.asyncio
async def test_one_read_returns_only_the_first_piece():
    # What the scraper did: this is the double telling the truth about it.
    body = b"x" * 5000
    content = ChunkedBody(body, piece=1460)
    assert len(await content.read(10 * 1024 * 1024 + 1)) == 1460


@pytest.mark.asyncio
async def test_read_body_reads_every_piece():
    body = bytes(range(256)) * 400
    content = ChunkedBody(body, piece=1460)
    data, capped, error = await scraper.read_body(content, 10 * 1024 * 1024)
    assert bytes(data) == body
    assert (capped, error) == (False, None)
    assert content.reads > 70 and content.at_eof


@pytest.mark.asyncio
async def test_read_body_stops_at_the_cap_and_says_so():
    content = ChunkedBody(b"y" * 50_000, piece=1000)
    data, capped, error = await scraper.read_body(content, 8_000)
    assert len(data) == 8_000 and capped is True and error is None
    # The rest is not downloaded.
    assert content.reads <= 10 and not content.at_eof


@pytest.mark.asyncio
async def test_a_body_exactly_at_the_cap_is_not_reported_as_cut():
    content = ChunkedBody(b"z" * 8_000, piece=1000)
    data, capped, error = await scraper.read_body(content, 8_000)
    assert len(data) == 8_000 and capped is False and error is None


@pytest.mark.asyncio
async def test_read_body_returns_what_came_before_a_broken_transfer():
    boom = aiohttp.ClientPayloadError("Response payload is not completed")
    content = ChunkedBody(b"a" * 9000, piece=1000, fail_after=3000, error=boom)
    data, capped, error = await scraper.read_body(content, 1_000_000)
    assert len(data) == 3000 and capped is False and error is boom


# --- the scraper, on a body in pieces ---------------------------------------

async def _scrape(monkeypatch, plan, snaps=None, **kwargs):
    archive = FakeArchive(plan, latency=0).install(monkeypatch, scraper)
    results = await scraper.scrape_snapshots(snaps or [SNAP], "job-read", **kwargs)
    return archive, results


@pytest.mark.asyncio
async def test_a_page_delivered_in_pieces_is_kept_whole(monkeypatch):
    page = ("<html><body>" + "<p>ligne de contenu</p>\n" * 20_000
            + "<footer>contact@example.com</footer></body></html>")
    _archive, results = await _scrape(
        monkeypatch, lambda n, url: FakeResponse(body=page.encode(), piece=1460))
    assert results[0]["html"] == page
    assert results[0]["html"].endswith("</footer></body></html>")
    assert "truncated" not in results[0]


@pytest.mark.asyncio
async def test_a_page_over_the_cap_is_cut_there_and_marked(monkeypatch):
    monkeypatch.setattr(scraper, "_MAX_HTML_BYTES", 10_000)
    response = FakeResponse(body=b"<html>" + b"x" * 60_000, piece=1460)
    _archive, results = await _scrape(monkeypatch, lambda n, url: response)
    assert len(results[0]["html"]) == 10_000
    assert results[0]["truncated"] == "size"
    assert not response.content.at_eof


@pytest.mark.asyncio
async def test_a_transfer_cut_midway_keeps_the_page_and_is_not_asked_again(monkeypatch):
    # Reading one piece never saw this. Asking again would be requests the
    # scan did not send before, so what came is kept, marked, and the cut
    # counts as the throttle signal it is.
    failures = []
    monkeypatch.setattr(archive_health, "record_failure", lambda: failures.append(1))

    def plan(n, url):
        response = FakeResponse()
        response.content = ChunkedBody(
            b"<html><body>" + b"m" * 9000, piece=1000, fail_after=4000,
            error=aiohttp.ClientPayloadError("Response payload is not completed"))
        return response

    archive, results = await _scrape(monkeypatch, plan)
    assert len(archive.sent) == 1
    assert len(results[0]["html"]) == 4000
    assert results[0]["truncated"] == "transfer"
    assert failures == [1]
    assert archive_rate.hold_remaining() > 0


@pytest.mark.asyncio
async def test_a_slow_body_cut_by_our_own_timeout_is_kept_without_alarm(monkeypatch):
    # A large page still arriving at the request timeout: with one read it was
    # kept (its first piece). Failing it now would add three retries of the
    # same sixty seconds, and it is not archive.org pushing back.
    failures = []
    monkeypatch.setattr(archive_health, "record_failure", lambda: failures.append(1))

    def plan(n, url):
        response = FakeResponse()
        response.content = ChunkedBody(b"<html>" + b"s" * 9000, piece=1000,
                                       fail_after=6000, error=asyncio.TimeoutError())
        return response

    archive, results = await _scrape(monkeypatch, plan)
    assert len(archive.sent) == 1
    assert len(results[0]["html"]) == 6000 and results[0]["truncated"] == "transfer"
    assert failures == []
    assert archive_rate.hold_remaining() == 0
    # Not a clean answer either: it does not push the rate up.
    assert archive_rate.current_rate_per_minute() == 100000


@pytest.mark.asyncio
async def test_a_transfer_that_fails_before_any_byte_is_retried_as_before(monkeypatch):
    monkeypatch.setattr(settings, "scrape_max_retries", 1)
    real_sleep = asyncio.sleep

    async def no_wait(_s=0):
        await real_sleep(0)
    monkeypatch.setattr(asyncio, "sleep", no_wait)
    monkeypatch.setattr(archive_rate, "hold", lambda seconds, reason="own": None)

    def plan(n, url):
        if n == 1:
            response = FakeResponse()
            response.content = ChunkedBody(b"", error=aiohttp.ServerDisconnectedError())
            return response
        return FakeResponse(body=b"<html>second try</html>")

    archive, results = await _scrape(monkeypatch, plan)
    assert len(archive.sent) == 2
    assert results[0]["html"] == "<html>second try</html>"


# --- the real thing: an aiohttp server on the loopback interface ------------

BIG_PAGE = (b"<html><body>" + b"<p>ligne de contenu archivee 0123456789</p>\n" * 28_000
            + b"<footer>fin de page</footer></body></html>")     # about 1.2 MB


class _LocalArchive:
    """A stand-in for web.archive.org, bound to 127.0.0.1 on a free port."""

    def __init__(self):
        self.requests = 0
        self.peers = set()        # one (address, port) per client connection
        self.aborted = 0

    async def handle(self, request: web.Request) -> web.StreamResponse:
        self.requests += 1
        self.peers.add(request.transport.get_extra_info("peername"))
        path = request.match_info["tail"]
        if "missing" in path:
            return web.Response(status=404, text="<html>Wayback has no capture</html>" * 20)
        if "moved" in path:
            raise web.HTTPFound(f"http://127.0.0.1:{self.port}/web/20200101000000id_/http://example.com/page")
        if "stalls" in path:
            # Half a page, then nothing: the client gives up before the rest.
            response = web.StreamResponse(headers={"Content-Type": "text/html"})
            await response.prepare(request)
            await response.write(b"<html><body>" + b"h" * 49_988)
            await self._closing.wait()
            return response
        if "cut" in path:
            # Announce 400 000 bytes, send 100 000, drop the connection.
            response = web.StreamResponse(headers={"Content-Type": "text/html",
                                                   "Content-Length": "400000"})
            await response.prepare(request)
            await response.write(b"c" * 100_000)
            await asyncio.sleep(0.05)
            request.transport.close()
            return response
        response = web.StreamResponse(headers={"Content-Type": "text/html"})
        await response.prepare(request)
        try:
            # Chunked transfer, sixteen kilobytes at a time, as a busy server does.
            for start in range(0, len(BIG_PAGE), 16_384):
                await response.write(BIG_PAGE[start:start + 16_384])
                await asyncio.sleep(0.0005)
            await response.write_eof()
        except (ConnectionError, asyncio.CancelledError):
            self.aborted += 1
            raise
        return response

    async def __aenter__(self):
        self._closing = asyncio.Event()
        app = web.Application()
        app.add_routes([web.get("/web/{tail:.*}", self.handle)])
        self._runner = web.AppRunner(app)
        await self._runner.setup()
        site = web.TCPSite(self._runner, "127.0.0.1", 0)
        await site.start()
        self.port = site._server.sockets[0].getsockname()[1]
        return self

    async def __aexit__(self, *exc):
        self._closing.set()
        await self._runner.cleanup()


def _point_at(monkeypatch, server):
    monkeypatch.setattr(
        scraper, "WAYBACK_URL",
        f"http://127.0.0.1:{server.port}" + "/web/{timestamp}id_/{url}")


@pytest.mark.asyncio
async def test_pages_over_a_megabyte_are_read_whole_on_reused_connections(monkeypatch):
    assert len(BIG_PAGE) > 1024 * 1024
    snaps = [{"timestamp": f"20{10 + i}0101000000", "url": f"http://example.com/page{i}"}
             for i in range(12)]
    stats: dict = {}
    async with _LocalArchive() as server:
        _point_at(monkeypatch, server)
        results = await scraper.scrape_snapshots(snaps, "job-local", stats=stats)

    assert [len(r["html"]) for r in results] == [len(BIG_PAGE)] * 12
    assert all(r["html"].endswith("<footer>fin de page</footer></body></html>") for r in results)
    assert server.requests == 12 and server.aborted == 0
    # Twelve requests on at most as many connections as run at once. Before:
    # twelve connections, each closed with its page half sent.
    assert len(server.peers) <= settings.archive_global_concurrency
    assert stats["requests"] == 12
    assert stats["connections"] == len(server.peers)


@pytest.mark.asyncio
async def test_one_connection_serves_a_whole_scan_when_pages_go_one_at_a_time(monkeypatch):
    monkeypatch.setattr(settings, "max_concurrent_scrapes", 1)
    snaps = [{"timestamp": "20200101000000", "url": f"http://example.com/page{i}"}
             for i in range(6)]
    snaps.insert(3, {"timestamp": "20200101000000", "url": "http://example.com/missing"})
    stats: dict = {}
    async with _LocalArchive() as server:
        _point_at(monkeypatch, server)
        results = await scraper.scrape_snapshots(snaps, "job-one-conn", stats=stats)

    assert sum(1 for r in results if r["html"] is not None) == 6
    assert results[3]["error"] == "http_404"
    # The 404 in the middle did not cost the connection either: its short
    # body is read and dropped.
    assert len(server.peers) == 1 and stats["connections"] == 1
    assert stats["requests"] == 7


@pytest.mark.asyncio
async def test_a_real_connection_dropped_midway_keeps_what_arrived(monkeypatch):
    async with _LocalArchive() as server:
        _point_at(monkeypatch, server)
        results = await scraper.scrape_snapshots(
            [{"timestamp": "20200101000000", "url": "http://example.com/cut"}], "job-cut")

    assert server.requests == 1
    assert results[0]["truncated"] == "transfer"
    assert results[0]["html"] == "c" * 100_000


@pytest.mark.asyncio
async def test_a_body_still_arriving_at_the_timeout_keeps_what_arrived(monkeypatch):
    # The real client-side timeout, falling in the middle of a body.
    monkeypatch.setattr(settings, "archive_request_timeout", 1)
    failures = []
    monkeypatch.setattr(archive_health, "record_failure", lambda: failures.append(1))
    async with _LocalArchive() as server:
        _point_at(monkeypatch, server)
        results = await scraper.scrape_snapshots(
            [{"timestamp": "20200101000000", "url": "http://example.com/stalls"}], "job-stall")

    assert server.requests == 1                 # not asked for again
    assert results[0]["html"] == "<html><body>" + "h" * 49_988
    assert results[0]["truncated"] == "transfer"
    assert failures == []


@pytest.mark.asyncio
async def test_a_real_redirect_is_followed_and_both_requests_are_counted(monkeypatch):
    from services import net_guard
    # Loopback stands in for archive.org here, for the redirect allow-list too.
    monkeypatch.setattr(net_guard, "_ARCHIVE_HOSTS", ("127.0.0.1",))
    # The stand-in listens in clear on a port of its own, which the guard
    # refuses for the real archive (HTTPS, default port). That rule has its own
    # tests; this one is about following the hop and counting it.
    monkeypatch.setattr(net_guard, "_https_redirect_target", lambda url: url)
    tokens = []
    real_acquire = archive_rate.acquire

    async def _acquire(*args):
        tokens.append(1)
        await real_acquire(*args)
    monkeypatch.setattr(archive_rate, "acquire", _acquire)
    stats: dict = {}
    async with _LocalArchive() as server:
        _point_at(monkeypatch, server)
        results = await scraper.scrape_snapshots(
            [{"timestamp": "20200101000000", "url": "http://example.com/moved"}],
            "job-redirect", stats=stats)

    assert len(results[0]["html"]) == len(BIG_PAGE)
    assert server.requests == 2 and stats["requests"] == 2
    # One rate token for each of the two requests.
    assert len(tokens) == 2
