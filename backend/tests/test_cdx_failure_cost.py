"""What an index that does not answer costs, and what it no longer pauses.

Measured on v2.4.0 with an index that never answers (audit script e13): one
preflight sent 3 heavy requests, one of them with 4.9 s to answer, and took
100 s to fail. Each expiry of our own deadline was counted as a failure of
archive.org, so two slow preflights, or one and a click on "Try reading the
index again", opened the breaker that pauses every scan, for three minutes.

Now, on the same index: 2 requests, each with its full time, 75 s, and asking
again within a few minutes sends nothing. Our own expiries are counted apart
and pause the index alone.

Simulated on a clock the test owns (tests/fake_archive.py).
"""
import asyncio
from types import SimpleNamespace

import aiohttp
import pytest
from aiohttp.client_reqrep import RequestInfo
from yarl import URL

from config import settings
from routers import scan as scan_mod
from services import archive_health, archive_rate, cdx
from tests.fake_archive import quiet_scraper, run_virtual

_URL = URL(cdx.CDX_URL)
_REQUEST_INFO = RequestInfo(url=_URL, method="GET", headers={}, real_url=_URL)


class Index:
    """A capture index double. `answer(number, params)` says what the
    number-th request gets: "silent" (no answer before our timeout),
    "unreachable" (the connection is never made), an HTTP status, or a list
    of rows. `sent` keeps (when, timeout, collapse, limit) for each request."""

    def __init__(self, answer=lambda n, params: "silent", latency=1.0):
        self.answer = answer
        self.latency = latency
        self.sent: list[tuple[float, float, str, int]] = []

    def install(self, monkeypatch):
        index = self

        class _Session:
            def __init__(self, *a, **k):
                pass

            async def __aenter__(self):
                return index

            async def __aexit__(self, *a):
                return False

        monkeypatch.setattr(cdx.aiohttp, "ClientSession", _Session)
        return self

    def get(self, url, params=None, timeout=None, trace_request_ctx=None, **kw):
        return _Request(self, params or {}, timeout.total, trace_request_ctx)


class _Request:
    def __init__(self, index, params, timeout, reached):
        self.index, self.params, self.timeout, self.reached = index, params, timeout, reached
        self.status = 200
        self.headers = {}
        self._rows = []

    async def __aenter__(self):
        loop = asyncio.get_running_loop()
        index = self.index
        index.sent.append((loop.time(), self.timeout, self.params.get("collapse"),
                           self.params.get("limit")))
        what = index.answer(len(index.sent), self.params)
        if what == "unreachable":
            self.reached["connected"] = False
            await asyncio.sleep(self.timeout)
            raise asyncio.TimeoutError()
        self.reached["connected"] = True
        if what == "silent":
            await asyncio.sleep(self.timeout)
            raise asyncio.TimeoutError()
        await asyncio.sleep(index.latency)
        if isinstance(what, int):
            self.status = what
        else:
            self._rows = what
        return self

    async def __aexit__(self, *a):
        return False

    def raise_for_status(self):
        if self.status >= 400:
            raise aiohttp.ClientResponseError(
                request_info=_REQUEST_INFO, history=(), status=self.status,
                message=f"HTTP {self.status}")

    async def read(self):
        import json
        return json.dumps([["timestamp", "original", "statuscode", "mimetype", "digest"],
                           *self._rows]).encode()


_ROW = ["20200101000000", "http://ex.com/", "200", "text/html", "AAA"]


@pytest.fixture(autouse=True)
def _quiet(monkeypatch, tmp_path):
    quiet_scraper(monkeypatch)
    monkeypatch.setattr(cdx, "_CACHE_DIR", tmp_path)

    # The cache is read in a thread, and a thread lets a simulated clock run
    # ahead of it.
    async def _inline(fn, *a, **k):
        return fn(*a, **k)
    monkeypatch.setattr(asyncio, "to_thread", _inline)


def _run(monkeypatch, body):
    async def main(loop):
        monkeypatch.setattr(cdx, "time", SimpleNamespace(monotonic=loop.time, time=loop.time))
        monkeypatch.setattr(scan_mod, "time", SimpleNamespace(monotonic=loop.time, time=loop.time))
        started = loop.time()
        out = await body(loop)
        return out, loop.time() - started
    return run_virtual(monkeypatch, main)


async def _index_or_error(domain):
    try:
        return await scan_mod._fetch_index(domain)
    except RuntimeError as exc:
        return exc


# --- the cost of one failure -------------------------------------------------

def test_an_index_that_never_answers_costs_two_requests_and_75_seconds(monkeypatch):
    index = Index().install(monkeypatch)
    error, took = _run(monkeypatch, lambda loop: _index_or_error("slow.example"))

    assert scan_mod.classify_failure(error)[0] == "cdx_timeout"
    # Before: 0 s (45 s to answer), 50 s (4.9 s to answer), 65 s (30 s).
    assert [(collapse, timeout) for _w, timeout, collapse, _l in index.sent] == [
        ("timestamp:6", 45), ("urlkey", 30)]
    assert took == pytest.approx(75, abs=0.5)            # was 100
    # Our own deadline: nothing is paused, and no scan is refused.
    assert not archive_health.is_open()
    assert not archive_health.index_is_open()


def test_no_request_leaves_with_less_than_half_its_time(monkeypatch):
    # First answer after 30 s: a 503. The retry would start at 35 s with 20 s
    # left of 55, under half of the 45 s one attempt is meant to have.
    index = Index(lambda n, params: 503 if n == 1 else "silent", latency=30).install(monkeypatch)

    async def body(loop):
        with pytest.raises(RuntimeError):
            await cdx.fetch_cdx_snapshots(
                "slow.example", use_cache=False, retries=2,
                deadline_seconds=55, request_timeout=45)

    _out, took = _run(monkeypatch, body)
    assert len(index.sent) == 1
    assert took == pytest.approx(30, abs=0.5)            # and no wait for a retry not sent


def test_a_retry_with_enough_time_is_still_sent(monkeypatch):
    index = Index(lambda n, params: 503 if n == 1 else [_ROW], latency=2).install(monkeypatch)

    async def body(loop):
        return await cdx.fetch_cdx_snapshots(
            "ex.com", use_cache=False, retries=2, deadline_seconds=55, request_timeout=45)

    out, _took = _run(monkeypatch, body)
    assert out["total_found"] == 1
    assert [round(when - index.sent[0][0]) for when, *_ in index.sent] == [0, 7]   # 2 s + 5 s


def test_errors_they_answer_are_retried_as_before_without_a_last_wait(monkeypatch):
    # 503 on every request: 3 requests then 2, as before. What is gone is the
    # wait after the last one of each query (20 s, then 10 s).
    index = Index(lambda n, params: 503, latency=1).install(monkeypatch)
    error, took = _run(monkeypatch, lambda loop: _index_or_error("down.example"))

    assert scan_mod.classify_failure(error)[0] == "cdx_error"
    assert [collapse for _w, _t, collapse, _l in index.sent] == ["timestamp:6"] * 3 + ["urlkey"] * 2
    assert took == pytest.approx(3 * 1 + 5 + 10 + 2 * 1 + 5, abs=0.5)
    # These are archive.org's own errors: five of them still pause everything.
    assert archive_health.is_open()


def test_a_429_on_the_last_try_is_not_slept_through(monkeypatch):
    index = Index(lambda n, params: 429, latency=1).install(monkeypatch)

    async def body(loop):
        with pytest.raises(RuntimeError):
            await cdx.fetch_cdx_snapshots(
                "ex.com", use_cache=False, retries=0, deadline_seconds=55, request_timeout=45)
        return archive_rate.hold_remaining()

    held, took = _run(monkeypatch, body)
    assert len(index.sent) == 1
    assert took == pytest.approx(1, abs=0.5)             # was 31: the wait, then the failure
    assert held == pytest.approx(30, abs=0.5)            # the pause still holds for everyone


# --- asking again ------------------------------------------------------------

def test_asking_again_right_away_sends_nothing(monkeypatch):
    index = Index().install(monkeypatch)

    async def body(loop):
        first = await _index_or_error("slow.example")
        await asyncio.sleep(10)
        again = await _index_or_error("slow.example")
        return first, again

    (first, again), took = _run(monkeypatch, body)
    assert len(index.sent) == 2                          # was 5, and the breaker open
    assert took == pytest.approx(85, abs=0.5)
    # The same thing is said to the person, at once.
    assert scan_mod.classify_failure(again)[0] == "cdx_timeout"
    assert not archive_health.is_open()


def test_an_index_that_cannot_be_read_is_not_asked_again_at_once_either(monkeypatch):
    """An answer that is no index was the one failure not remembered: each
    look at the domain sent the two heavy requests again."""
    index = Index(lambda n, params: []).install(monkeypatch)

    async def _garbage(self):
        return b"\x00 not an index"
    monkeypatch.setattr(_Request, "read", _garbage)

    async def body(loop):
        first = await _index_or_error("broken.example")
        again = [await _index_or_error("broken.example") for _ in range(3)]
        return [first, *again]

    failures, _took = _run(monkeypatch, body)
    assert len(index.sent) == 2                          # was 8
    assert [scan_mod.classify_failure(f)[0] for f in failures] == ["cdx_malformed"] * 4


def test_the_index_is_asked_again_once_the_few_minutes_have_passed(monkeypatch):
    index = Index().install(monkeypatch)

    async def body(loop):
        await _index_or_error("slow.example")
        await asyncio.sleep(cdx._UNANSWERED_SECONDS["timeout"] + 1)
        await _index_or_error("slow.example")

    _run(monkeypatch, body)
    assert len(index.sent) == 4


def test_two_readers_of_one_domain_share_one_request(monkeypatch):
    index = Index(lambda n, params: [_ROW], latency=20).install(monkeypatch)

    async def body(loop):
        async def later():
            await asyncio.sleep(5)
            return await scan_mod._fetch_index("ex.com")
        return await asyncio.gather(scan_mod._fetch_index("ex.com"), later())

    (one, two), _took = _run(monkeypatch, body)
    assert len(index.sent) == 1                          # was one each
    assert one["total_found"] == two["total_found"] == 1


def test_a_reader_who_leaves_does_not_take_the_answer_from_the_other(monkeypatch):
    index = Index(lambda n, params: [_ROW], latency=20).install(monkeypatch)

    async def body(loop):
        leaving = asyncio.ensure_future(cdx.fetch_cdx_snapshots("ex.com", use_cache=False))
        staying = asyncio.ensure_future(cdx.fetch_cdx_snapshots("ex.com", use_cache=False))
        await asyncio.sleep(5)
        leaving.cancel()
        return await staying

    out, _took = _run(monkeypatch, body)
    assert out["total_found"] == 1 and len(index.sent) == 1


def test_when_nobody_waits_any_more_the_request_is_dropped(monkeypatch):
    index = Index(lambda n, params: "silent").install(monkeypatch)

    async def body(loop):
        only = asyncio.ensure_future(cdx.fetch_cdx_snapshots(
            "ex.com", use_cache=False, retries=2, deadline_seconds=55, request_timeout=45))
        await asyncio.sleep(5)
        only.cancel()
        await asyncio.gather(only, return_exceptions=True)
        await asyncio.sleep(300)
        return dict(cdx._inflight)

    left, _took = _run(monkeypatch, body)
    assert len(index.sent) == 1 and left == {}


# --- what our own deadline pauses, and what it does not ----------------------

def test_two_slow_domains_at_once_no_longer_pause_every_scan(monkeypatch):
    index = Index().install(monkeypatch)

    async def body(loop):
        return await asyncio.gather(_index_or_error("slow-one.example"),
                                    _index_or_error("slow-two.example"))

    _run(monkeypatch, body)
    assert len(index.sent) == 4                          # was 6
    # Before: six expiries, the breaker open for 179 s, every scan refused.
    assert not archive_health.is_open()
    assert archive_health.status()["state"] == "slow"    # still said, as slowness


def test_a_run_of_unanswered_index_requests_pauses_the_index_alone(monkeypatch):
    index = Index().install(monkeypatch)

    async def body(loop):
        for n in range(3):
            await _index_or_error(f"slow-{n}.example")
        sent = len(index.sent)
        after = await _index_or_error("another.example")
        return sent, after

    (sent, after), _took = _run(monkeypatch, body)
    # Five expiries inside five minutes: the count that used to pause
    # everything. The index is left alone for three minutes, and only it.
    assert sent == 5 and len(index.sent) == 5
    assert archive_health.index_is_open() and not archive_health.is_open()
    assert scan_mod.classify_failure(after)[0] == "archive_paused"
    snapshot = archive_health.snapshot()
    assert snapshot["index_paused"] and snapshot["index_timeouts_total"] == 5


def test_an_answer_from_the_index_ends_its_run_of_expiries(monkeypatch):
    index = Index(lambda n, params: "silent" if n <= 4 else [_ROW]).install(monkeypatch)

    async def body(loop):
        await _index_or_error("slow-1.example")
        await _index_or_error("slow-2.example")
        ok = await scan_mod._fetch_index("ex.com")
        await _index_or_error("slow-3.example")
        return ok

    ok, _took = _run(monkeypatch, body)
    assert ok["total_found"] == 1
    assert not archive_health.index_is_open()


def test_a_deadline_that_falls_before_any_connection_still_feeds_the_breaker(monkeypatch):
    # An address archive.org drops without answering looks like this: the
    # connection is never made. That is not "the index is slow".
    index = Index(lambda n, params: "unreachable").install(monkeypatch)

    async def body(loop):
        await asyncio.gather(*(_index_or_error(f"gone-{n}.example") for n in range(2)))
        await _index_or_error("gone-2.example")

    _run(monkeypatch, body)
    assert len(index.sent) == 5          # two at once and their fallbacks, then a third
    assert archive_health.is_open()


def test_the_same_run_on_an_index_that_was_reached_pauses_the_index_only(monkeypatch):
    index = Index(lambda n, params: "silent").install(monkeypatch)

    async def body(loop):
        await asyncio.gather(*(_index_or_error(f"slow-{n}.example") for n in range(2)))
        await _index_or_error("slow-2.example")

    _run(monkeypatch, body)
    assert len(index.sent) == 5
    assert archive_health.index_is_open() and not archive_health.is_open()


@pytest.mark.parametrize("exc, connected, ours", [
    (asyncio.TimeoutError(), True, True),
    (asyncio.TimeoutError(), None, True),        # a session that reports nothing
    (asyncio.TimeoutError(), False, False),
    (aiohttp.ServerDisconnectedError(), True, False),
    (aiohttp.ClientResponseError(request_info=_REQUEST_INFO, history=(), status=503), True, False),
])
def test_what_counts_as_our_own_deadline(exc, connected, ours):
    assert cdx._is_own_timeout(exc, connected) is ours


# --- the pause of the index, seen from the API -------------------------------

@pytest.mark.asyncio
async def test_a_paused_index_refuses_the_preflight_but_not_a_scan_with_its_pages(monkeypatch):
    from httpx import ASGITransport, AsyncClient
    from main import app
    from store import store

    await store._reset_for_tests()
    for _ in range(archive_health._FAIL_THRESHOLD):
        archive_health.record_index_timeout()
    assert archive_health.index_is_open() and not archive_health.is_open()
    dispatched = []

    async def _recorded(job_id, config=None, selected_snapshots=None):
        dispatched.append(job_id)
    monkeypatch.setattr(scan_mod, "run_scan", _recorded)
    monkeypatch.setattr(settings, "max_active_per_ip", 50)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        pre = await client.post("/api/scan/preflight", json={"domain": "ex.com"})
        scan = await client.post("/api/scan", json={"domain": "ex.com", "selected_snapshots": [
            {"timestamp": "20200101000000", "url": "http://ex.com/"}]})
        await asyncio.sleep(0)
    await store._reset_for_tests()

    assert pre.status_code == 503
    detail = pre.json()["detail"]
    assert detail["error"] == "archive_paused" and 0 < detail["retry_after"] <= 180
    # The pages are not concerned: the scan is accepted.
    assert scan.status_code == 200 and len(dispatched) == 1
