"""Offline stand-ins for archive.org, shared by the scraper tests.

Three pieces:

  * ChunkedBody, a response body that arrives in several reads, as a real
    aiohttp StreamReader delivers it. The doubles it replaces returned the
    whole body from one read(), which is exactly what hid the truncated pages.
  * VirtualTimeLoop, an event loop whose clock jumps to the next timer instead
    of waiting, so a twenty-second pause or a three-minute breaker cooldown is
    simulated exactly and takes no time.
  * FakeArchive, a session whose answers the test scripts and whose requests
    it timestamps.

Nothing here opens a socket.
"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

# Several test modules replace asyncio.sleep; a body read must still let the
# other tasks run, whatever they installed.
_yield_to_loop = asyncio.sleep


class ChunkedBody:
    """read(n) returns what is "buffered", at most n bytes and at most `piece`
    bytes, and b"" once the body is over. A reader that calls it once gets the
    first piece only."""

    def __init__(self, data: bytes = b"", piece: int = 7, fail_after: int | None = None,
                 error: BaseException | None = None):
        self._data = bytes(data)
        self._piece = piece
        self._pos = 0
        # With `error`, raise it once `fail_after` bytes have been returned.
        self._fail_after = fail_after
        self._error = error
        self.reads = 0

    @property
    def at_eof(self) -> bool:
        return self._pos >= len(self._data)

    async def read(self, n: int = -1) -> bytes:
        self.reads += 1
        await _yield_to_loop(0)
        if self._error is not None and self._pos >= (self._fail_after or 0):
            raise self._error
        size = self._piece if n is None or n < 0 else min(n, self._piece)
        if self._error is not None:
            size = min(size, (self._fail_after or 0) - self._pos)
        chunk = self._data[self._pos:self._pos + size]
        self._pos += len(chunk)
        return chunk


class VirtualTimeLoop(asyncio.SelectorEventLoop):
    """An event loop that never waits: when no callback is ready it moves its
    clock straight to the next timer. asyncio.sleep, wait_for and call_later
    all read loop.time(), so they work unchanged, in simulated seconds.

    Only for code that awaits timers and other tasks. A wait on a thread or on
    a socket would see the clock race ahead, so the tests using it keep both
    out (fake session, no database)."""

    def __init__(self, start: float = 1000.0):
        super().__init__()
        self._virtual_now = start

    def time(self) -> float:
        return self._virtual_now

    def call_later(self, delay, callback, *args, context=None):
        # A real clock always moves on. This one only moves to the next
        # timer, so a delay too small to change a float (the token bucket
        # asks for 1e-13 s when it is a rounding error short of a token)
        # would elapse without the clock advancing, for ever.
        return super().call_later(max(delay, 1e-6), callback, *args, context=context)

    def _run_once(self):
        if not self._ready and self._scheduled:
            when = self._scheduled[0]._when
            if when > self._virtual_now:
                self._virtual_now = when
        super()._run_once()


def run_virtual(monkeypatch, main):
    """Run `main(loop)` (a coroutine function) on a VirtualTimeLoop, with the
    clocks of the scraper, of the rate governor and of the circuit breaker all
    reading that loop's time. Returns what main returns."""
    from services import archive_health, archive_rate, scraper

    loop = VirtualTimeLoop()
    clock = SimpleNamespace(monotonic=loop.time, time=loop.time)
    for module in (scraper, archive_rate, archive_health):
        monkeypatch.setattr(module, "time", clock)

    # Work handed to a thread (asyncio.to_thread: the URL inventory of the
    # index, the cache files) runs inline instead. While a thread works the
    # loop has nothing ready and moves its clock to the next timer, so the
    # slower the machine, the further simulated time ran ahead of the code
    # under test: test_cdx_slows_the_governor saw the rate climb back
    # before it could read it, under load.
    async def _inline(fn, /, *args, **kwargs):
        return fn(*args, **kwargs)
    monkeypatch.setattr(asyncio, "to_thread", _inline)
    # State stamped with the real clock means nothing on this one.
    archive_rate.reset()
    try:
        return loop.run_until_complete(main(loop))
    finally:
        loop.close()


class FakeResponse:
    def __init__(self, status: int = 200, headers: dict | None = None,
                 body: bytes = b"<html><body>ok</body></html>", piece: int = 4096):
        self.status = status
        self.headers = headers or {}
        self.content = ChunkedBody(body, piece=piece)


class _FakeRequest:
    def __init__(self, archive: "FakeArchive", url: str):
        self._archive = archive
        self._url = url

    async def __aenter__(self):
        archive = self._archive
        archive.sent.append((asyncio.get_running_loop().time(), self._url))
        archive.in_flight += 1
        archive.peak_in_flight = max(archive.peak_in_flight, archive.in_flight)
        number = len(archive.sent)
        try:
            await asyncio.sleep(archive.latency)
            answer = archive.plan(number, self._url)
            if isinstance(answer, BaseException):
                raise answer
            archive.answered.append((asyncio.get_running_loop().time(), self._url, answer.status))
            return answer
        except BaseException:
            archive.in_flight -= 1
            raise

    async def __aexit__(self, *exc):
        self._archive.in_flight -= 1
        return False


class FakeArchive:
    """A session double. `plan(number, url)` returns the FakeResponse for the
    number-th request (from 1), or an exception to raise in its place.
    `sent` holds (time, url) for every request, in the order they left;
    `answered` holds (time, url, status) for every response."""

    def __init__(self, plan=None, latency: float = 0.05):
        self.plan = plan or (lambda number, url: FakeResponse())
        self.latency = latency
        self.sent: list[tuple[float, str]] = []
        self.answered: list[tuple[float, str, int]] = []
        self.in_flight = 0
        self.peak_in_flight = 0

    def get(self, url, **kwargs):
        return _FakeRequest(self, url)

    def sent_between(self, start: float, end: float) -> list[str]:
        return [url for when, url in self.sent if start < when < end]

    def install(self, monkeypatch, *modules):
        """Make aiohttp.ClientSession(...) in `modules` hand out this archive."""
        archive = self

        class _Session:
            def __init__(self, *a, **k):
                pass

            async def __aenter__(self):
                return archive

            async def __aexit__(self, *a):
                return False

        for module in modules:
            monkeypatch.setattr(module.aiohttp, "ClientSession", _Session)
        return self


def quiet_scraper(monkeypatch):
    """What every scraper simulation needs out of the way: the job store, the
    incident log and the User-Agent lookup all reach for the database."""
    from services import archive_events, identity, scraper

    class _Store:
        async def update_job(self, *a, **k):
            return None

    async def _no_record(*a, **k):
        return None

    async def _agent():
        return "WayTrace-tests"

    monkeypatch.setattr(scraper, "store", _Store())
    monkeypatch.setattr(archive_events, "record", _no_record)
    monkeypatch.setattr(identity, "current_user_agent", _agent)


def snapshots(n: int, host: str = "example.com") -> list[dict]:
    return [{"timestamp": f"{2000 + i % 25}0101000000", "url": f"http://{host}/p{i}"}
            for i in range(n)]
