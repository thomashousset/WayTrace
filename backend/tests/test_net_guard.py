"""SSRF guard: private-IP classification + archive-host redirect allowlist.

The scraper/favicon fetchers must follow archive.org's same-host nearest-capture
302s, so redirects can't just be disabled. guarded_wayback_get follows them
manually but ONLY to archive.org hosts, and GuardedResolver refuses hostnames
that resolve to private addresses. These tests pin both behaviours with a fake
session (no network).
"""
import asyncio

import aiohttp
import pytest
from aiohttp import web

from services import net_guard
from services.net_guard import (
    BlockedAddressError,
    guarded_wayback_get,
    is_archive_host,
    is_public_ip,
)
from tests.fake_archive import ChunkedBody


def test_is_public_ip_classifies_reserved_ranges():
    assert is_public_ip("8.8.8.8")
    assert is_public_ip("207.241.224.2")   # archive.org space
    for bad in ["169.254.169.254", "127.0.0.1", "10.1.2.3", "192.168.0.1",
                "172.16.0.1", "::1", "fd00::1", "0.0.0.0", "not-an-ip"]:
        assert not is_public_ip(bad), bad


def test_is_archive_host_allowlist():
    assert is_archive_host("https://web.archive.org/web/1id_/http://x/")
    assert is_archive_host("http://archive.org/")
    assert is_archive_host("https://analytics.archive.org/")
    for bad in ["http://169.254.169.254/latest/meta-data/",
                "http://web.archive.org.evil.com/",
                "http://archive.org.attacker.net/",
                "http://127.0.0.1/", "file:///etc/passwd"]:
        assert not is_archive_host(bad), bad


# --- fake aiohttp session that scripts a sequence of responses -------------

class _FakeResp:
    def __init__(self, status, headers=None, body=b"ok"):
        self.status = status
        self.headers = headers or {}
        self._body = body
        self.url = None
        # A redirect's body is read before the hop is followed.
        self.content = ChunkedBody(body)
    async def __aenter__(self):
        return self
    async def __aexit__(self, *a):
        return False
    async def read(self):
        return self._body


class _FakeSession:
    def __init__(self, script):
        # script: dict url -> _FakeResp (or list for sequential)
        self.script = script
        self.calls = []
    def get(self, url, **kwargs):
        self.calls.append(url)
        r = self.script[url]
        r.url = url
        return r


@pytest.mark.asyncio
async def test_follows_same_host_archive_redirect():
    start = "https://web.archive.org/web/20200101id_/http://x.com/"
    nearest = "https://web.archive.org/web/20191231id_/http://x.com/"
    sess = _FakeSession({
        start: _FakeResp(302, {"Location": nearest}),
        nearest: _FakeResp(200, {}, b"<html>page</html>"),
    })
    async with guarded_wayback_get(sess, start) as resp:
        assert resp.status == 200
        assert await resp.read() == b"<html>page</html>"
    assert sess.calls == [start, nearest]   # followed the one same-host hop


@pytest.mark.asyncio
async def test_refuses_cross_host_redirect_to_metadata():
    start = "https://web.archive.org/web/20200101id_/http://evil.com/"
    sess = _FakeSession({
        start: _FakeResp(302, {"Location": "http://169.254.169.254/latest/meta-data/"}),
    })
    with pytest.raises(BlockedAddressError):
        async with guarded_wayback_get(sess, start) as resp:
            pass
    assert sess.calls == [start]   # never issued the request to the metadata IP


@pytest.mark.asyncio
async def test_refuses_relative_redirect_that_escapes_to_other_host():
    # A protocol-relative Location that resolves off-archive must be refused.
    start = "https://web.archive.org/web/1id_/http://evil.com/"
    sess = _FakeSession({start: _FakeResp(302, {"Location": "//127.0.0.1/x"})})
    with pytest.raises(BlockedAddressError):
        async with guarded_wayback_get(sess, start) as resp:
            pass


@pytest.mark.asyncio
async def test_non_redirect_response_passes_through():
    start = "https://web.archive.org/web/1id_/http://x.com/"
    sess = _FakeSession({start: _FakeResp(200, {}, b"body")})
    async with guarded_wayback_get(sess, start) as resp:
        assert resp.status == 200
    assert sess.calls == [start]


# --- a redirect may not leave TLS, or pick its port ----------------------------
# The host allowlist let both through: http://web.archive.org/... was followed
# in clear, where the page can be rewritten on the way before being analysed
# as the domain's own, and https://web.archive.org:22/ was an allowed host.

@pytest.mark.asyncio
async def test_a_plain_http_hop_is_upgraded_not_followed_in_clear():
    start = "https://web.archive.org/web/20200101id_/http://x.com/"
    in_clear = "http://web.archive.org/web/20191231id_/http://x.com/?a=1"
    upgraded = "https://web.archive.org/web/20191231id_/http://x.com/?a=1"
    sess = _FakeSession({
        start: _FakeResp(302, {"Location": in_clear}),
        upgraded: _FakeResp(200, {}, b"<html>page</html>"),
    })
    async with guarded_wayback_get(sess, start) as resp:
        assert resp.status == 200
    # Same number of requests as before, none of them over plain HTTP.
    assert sess.calls == [start, upgraded]


@pytest.mark.asyncio
@pytest.mark.parametrize("location", [
    "https://web.archive.org:22/",
    "http://web.archive.org:8080/web/1/http://x.com/",
    "ftp://web.archive.org/web/1/http://x.com/",
    "https://user:pw@web.archive.org/web/1/http://x.com/",
    "https://web.archive.org:notaport/",
])
async def test_refuses_a_redirect_to_another_port_or_scheme(location):
    start = "https://web.archive.org/web/1id_/http://x.com/"
    sess = _FakeSession({start: _FakeResp(302, {"Location": location})})
    with pytest.raises(BlockedAddressError):
        async with guarded_wayback_get(sess, start) as resp:
            pass
    assert sess.calls == [start]


@pytest.mark.asyncio
async def test_the_default_port_written_out_is_still_archive_org():
    start = "https://web.archive.org/web/1id_/http://x.com/"
    explicit = "https://web.archive.org:443/web/2id_/http://x.com/"
    sess = _FakeSession({start: _FakeResp(302, {"Location": explicit}),
                         explicit: _FakeResp(200, {}, b"ok")})
    async with guarded_wayback_get(sess, start) as resp:
        assert resp.status == 200


# --- a redirect gives its connection back --------------------------------------
# aiohttp returns a connection to the pool only once the whole response has
# arrived. A redirect was left as soon as its Location had been read, so when
# its body was still on the way the connection was closed and the next hop
# opened another one. Only a real server shows it: loopback stands in for
# archive.org here.

class _RedirectingArchive:
    """Answers /web/moved with a 302 whose body arrives after its headers, and
    /web/final with a page. Counts the client connections it saw."""

    def __init__(self, redirect_body: bytes):
        self.redirect_body = redirect_body
        self.peers: list = []
        self.cut = False          # the client hung up before the body was sent

    async def handle(self, request):
        self.peers.append(request.transport.get_extra_info("peername"))
        if request.match_info["tail"] != "moved":
            return web.Response(text="<html>the capture</html>", content_type="text/html")
        response = web.StreamResponse(status=302, headers={
            "Location": f"http://127.0.0.1:{self.port}/web/final",
            "Content-Length": str(len(self.redirect_body))})
        await response.prepare(request)
        try:
            # The first bytes leave with the headers, the rest a moment later.
            await response.write(self.redirect_body[:16])
            await asyncio.sleep(0.1)
            for start in range(16, len(self.redirect_body), 65_536):
                await response.write(self.redirect_body[start:start + 65_536])
            await response.write_eof()
        except (ConnectionError, aiohttp.ClientError):
            self.cut = True
        return response

    async def __aenter__(self):
        app = web.Application()
        app.add_routes([web.get("/web/{tail:.*}", self.handle)])
        self._runner = web.AppRunner(app)
        await self._runner.setup()
        site = web.TCPSite(self._runner, "127.0.0.1", 0)
        await site.start()
        self.port = site._server.sockets[0].getsockname()[1]
        return self

    async def __aexit__(self, *exc):
        await self._runner.cleanup()


@pytest.fixture
def loopback_is_the_archive(monkeypatch):
    monkeypatch.setattr(net_guard, "_ARCHIVE_HOSTS", ("127.0.0.1",))
    # The stand-in listens in clear on a port of its own; the HTTPS and port
    # rule has its tests above.
    monkeypatch.setattr(net_guard, "_https_redirect_target", lambda url: url)


async def _fetch_moved(server) -> bytes:
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20)) as session:
        async with guarded_wayback_get(
                session, f"http://127.0.0.1:{server.port}/web/moved") as resp:
            assert resp.status == 200
            return await resp.read()


@pytest.mark.asyncio
async def test_the_hop_after_a_redirect_travels_on_the_same_connection(loopback_is_the_archive):
    async with _RedirectingArchive(b"<html>302 Found</html>" * 40) as server:
        assert await _fetch_moved(server) == b"<html>the capture</html>"
    assert len(server.peers) == 2
    # Before: two connections, the first one closed with its body half sent.
    assert len(set(server.peers)) == 1
    assert server.cut is False


@pytest.mark.asyncio
async def test_a_redirect_with_a_long_body_is_not_downloaded(loopback_is_the_archive):
    # 48 MB: far more than the socket buffers of both ends can absorb, so the
    # server can only get through it if the client reads it.
    body = b"x" * (48 * 1024 * 1024)
    async with _RedirectingArchive(body) as server:
        assert await _fetch_moved(server) == b"<html>the capture</html>"
        # The hop was followed, on a new connection, and the body left unsent.
        assert len(set(server.peers)) == 2
        for _ in range(100):
            if server.cut:
                break
            await asyncio.sleep(0.02)
    assert server.cut is True


@pytest.mark.asyncio
async def test_a_redirect_body_exactly_at_the_cap_is_read_whole(loopback_is_the_archive):
    async with _RedirectingArchive(b"y" * net_guard._REDIRECT_BODY_MAX_BYTES) as server:
        assert await _fetch_moved(server) == b"<html>the capture</html>"
    assert len(set(server.peers)) == 1


@pytest.mark.asyncio
async def test_a_redirect_body_that_breaks_does_not_break_the_chain():
    # The Location was read: the hop is followed whatever happens to the body.
    start = "https://web.archive.org/web/20200101id_/http://x.com/"
    nearest = "https://web.archive.org/web/20191231id_/http://x.com/"
    broken = _FakeResp(302, {"Location": nearest})
    broken.content = ChunkedBody(b"half a bo", fail_after=4,
                                 error=aiohttp.ClientPayloadError("cut"))
    broken.closed = 0

    def _close():
        broken.closed += 1
    broken.close = _close
    sess = _FakeSession({start: broken, nearest: _FakeResp(200, {}, b"<html>page</html>")})
    async with guarded_wayback_get(sess, start) as resp:
        assert resp.status == 200
    assert sess.calls == [start, nearest]
    assert broken.closed == 1


@pytest.mark.asyncio
async def test_a_refused_redirect_is_not_read():
    start = "https://web.archive.org/web/20200101id_/http://evil.com/"
    refused = _FakeResp(302, {"Location": "http://169.254.169.254/latest/meta-data/"},
                        body=b"a body nobody asked for")
    sess = _FakeSession({start: refused})
    with pytest.raises(BlockedAddressError):
        async with guarded_wayback_get(sess, start):
            pass
    assert refused.content.reads == 0
