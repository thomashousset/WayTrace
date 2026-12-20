"""A pause or an open breaker stops every page, the queued ones included.

All page tasks are created up front and queue for a slot. Each one used to
look at the pause and at the breaker once, before queueing, so whatever was
decided afterwards only held back the page that received the answer. Measured
on v2.4.0 with a fake archive.org, 300 pages queued, governor at 75/min:
25 requests in the 20 seconds after a 429 with Retry-After: 20, and 37 in the
30 seconds after the breaker opened on a run of 503.

Same simulations here, on a clock the test owns (see fake_archive): once the
pause is decided, no request leaves before its end.
"""
import asyncio
import random

import pytest

from config import settings
from services import archive_health, archive_rate, scraper
from tests.fake_archive import (
    FakeArchive, FakeResponse, quiet_scraper, run_virtual, snapshots,
)


@pytest.fixture(autouse=True)
def _defaults(monkeypatch):
    quiet_scraper(monkeypatch)
    monkeypatch.setattr(settings, "scrape_budget_seconds", 0)
    # The delays and the back-off jitter are drawn at random: always their
    # middle value here, so that a run is the same every time.
    monkeypatch.setattr(random, "uniform", lambda a, b: (a + b) / 2)


def _run(monkeypatch, archive, n_pages, **kwargs):
    archive.install(monkeypatch, scraper)

    async def main(loop):
        return await scraper.scrape_snapshots(snapshots(n_pages), "job-sim", **kwargs)
    return run_virtual(monkeypatch, main)


def _first(archive, status):
    return next(when for when, _url, code in archive.answered if code == status)


def test_no_request_leaves_during_a_retry_after_pause(monkeypatch):
    # The 6th request is answered 429 with Retry-After: 20, the rest 200.
    archive = FakeArchive(lambda n, url: FakeResponse(429, {"Retry-After": "20"})
                          if n == 6 else FakeResponse())
    results = _run(monkeypatch, archive, 300)

    decided = _first(archive, 429)
    assert archive.sent_between(decided, decided + 20) == []
    # The scan then goes on and every page is downloaded, the 429 one too.
    assert all(r["html"] is not None for r in results)
    assert len(archive.sent) == 301


def test_no_request_leaves_while_the_breaker_is_open(monkeypatch):
    # From the 6th request on archive.org answers 503 for a minute, then
    # recovers. Five failures open the breaker for its cooldown.
    opened = {}

    def plan(n, url):
        now = asyncio.get_running_loop().time()
        opened.setdefault("start", now)
        if n >= 6 and now < opened["start"] + 60:
            return FakeResponse(503)
        return FakeResponse()

    archive = FakeArchive(plan)
    trips = []
    real_record = archive_health.record_failure

    def _record():
        was_open = archive_health.is_open()
        real_record()
        if archive_health.is_open() and not was_open:
            trips.append(archive_health.time.time())
    monkeypatch.setattr(archive_health, "record_failure", _record)

    results = _run(monkeypatch, archive, 300)

    assert trips, "the breaker never opened"
    for trip in trips:
        assert archive.sent_between(trip, trip + archive_health._COOLDOWN) == []
    # Before: all 300 pages were tried against the failing service. Now a
    # handful per cooldown, and the scan finishes once it answers again.
    during_outage = [u for when, u in archive.sent if when < opened["start"] + 60]
    assert len(during_outage) <= 5 + settings.archive_global_concurrency + 5
    assert sum(1 for r in results if r["html"] is not None) == 300


def test_a_second_429_during_the_pause_extends_it(monkeypatch):
    # Three requests are in flight together: the first is answered 429 with a
    # short pause, another one with a long pause a moment later.
    def plan(n, url):
        if n == 1:
            return FakeResponse(429, {"Retry-After": "5"})
        if n == 2:
            return FakeResponse(429, {"Retry-After": "40"})
        return FakeResponse()

    archive = FakeArchive(plan)
    _run(monkeypatch, archive, 40)
    decided = max(when for when, _u, code in archive.answered if code == 429)
    assert archive.sent_between(decided, decided + 40) == []


def test_a_429_lowers_the_rate_like_a_refusal(monkeypatch):
    archive = FakeArchive(lambda n, url: FakeResponse(429, {"Retry-After": "3"})
                          if n == 2 else FakeResponse())
    rates = {}

    def plan(n, url, _plan=archive.plan):
        rates[n] = archive_rate.current_rate_per_minute()
        return _plan(n, url)
    archive.plan = plan
    _run(monkeypatch, archive, 12)
    assert rates[1] == 75.0
    # Halved by the 429, and not back up within the same scan.
    assert max(rates[n] for n in rates if n > 3) == 37.5


def test_a_503_with_retry_after_pauses_everything_even_on_its_last_try(monkeypatch):
    monkeypatch.setattr(settings, "scrape_max_retries", 0)
    archive = FakeArchive(lambda n, url: FakeResponse(503, {"Retry-After": "30"})
                          if n == 3 else FakeResponse())
    results = _run(monkeypatch, archive, 30)
    decided = _first(archive, 503)
    assert archive.sent_between(decided, decided + 30) == []
    assert [r["error"] for r in results if r["html"] is None] == ["http_503"]


def test_the_scan_does_not_come_back_from_a_pause_in_a_burst(monkeypatch):
    # The bucket holds six tokens. It used to refill during the pause, and six
    # requests left together when it ended.
    archive = FakeArchive(lambda n, url: FakeResponse(429, {"Retry-After": "20"})
                          if n == 10 else FakeResponse())
    _run(monkeypatch, archive, 60)
    decided = _first(archive, 429)
    after = [when for when, _u in archive.sent if when > decided][:6]
    interval = 60.0 / 37.5          # the rate after the 429
    gaps = [b - a for a, b in zip(after, after[1:])]
    assert min(gaps) >= interval * 0.99, gaps


def test_a_429_on_the_last_try_does_not_keep_the_page_waiting(monkeypatch):
    monkeypatch.setattr(settings, "scrape_max_retries", 0)
    archive = FakeArchive(lambda n, url: FakeResponse(429, {"Retry-After": "600"}))
    archive.install(monkeypatch, scraper)

    async def main(loop):
        start = loop.time()
        results = await scraper.scrape_snapshots(snapshots(1), "job-last-429")
        return results, loop.time() - start

    results, elapsed = run_virtual(monkeypatch, main)
    assert results[0]["error"] == "exhausted"
    # It used to sleep the ten minutes before reporting the page as failed.
    assert elapsed < 10
    # The pause itself stands, for whatever comes next in the process.
    assert len(archive.sent) == 1


def test_another_scan_waits_out_the_pause_too(monkeypatch):
    # The pause used to belong to the scan that received the 429. It is now
    # kept by the rate governor every archive.org request goes through.
    archive = FakeArchive(lambda n, url: FakeResponse(429, {"Retry-After": "25"})
                          if n == 4 else FakeResponse())
    archive.install(monkeypatch, scraper)

    async def main(loop):
        await asyncio.gather(
            scraper.scrape_snapshots(snapshots(20, "one.example"), "job-a"),
            scraper.scrape_snapshots(snapshots(20, "two.example"), "job-b"),
        )

    run_virtual(monkeypatch, main)
    decided = _first(archive, 429)
    assert archive.sent_between(decided, decided + 25) == []
    assert {u.split("/")[-2] for _w, u in archive.sent} == {"one.example", "two.example"}


def test_a_redirect_hop_takes_its_own_token_and_waits_out_a_pause(monkeypatch):
    # Two requests leave together. One is answered with a redirect, whose
    # second hop then waits for a token; the other with a 429, Retry-After: 15.
    asked = set()

    def plan(n, url):
        if "p0" in url and "/hop" not in url:
            return FakeResponse(302, {"Location": url + "/hop"}, body=b"")
        if "p1" in url and url not in asked:
            asked.add(url)
            return FakeResponse(429, {"Retry-After": "15"})
        return FakeResponse()

    archive = FakeArchive(plan)
    monkeypatch.setattr(settings, "archive_rate_burst", 2)
    monkeypatch.setattr(settings, "scrape_delay_min", 0.0)
    monkeypatch.setattr(settings, "scrape_delay_max", 0.0)
    results = _run(monkeypatch, archive, 2)
    decided = _first(archive, 429)
    assert archive.sent_between(decided, decided + 15) == []
    hops = [when for when, u in archive.sent if u.endswith("/hop")]
    assert len(hops) == 1 and hops[0] >= decided + 15
    assert all(r["html"] is not None for r in results)


def test_redirect_hops_are_paced_by_the_governor(monkeypatch):
    # Every page redirects once: twice as many requests, and the same rate.
    def plan(n, url):
        if "/hop" not in url:
            return FakeResponse(302, {"Location": url + "/hop"}, body=b"")
        return FakeResponse()

    archive = FakeArchive(plan, latency=0.01)
    monkeypatch.setattr(settings, "scrape_delay_min", 0.0)
    monkeypatch.setattr(settings, "scrape_delay_max", 0.0)
    _run(monkeypatch, archive, 30)
    assert len(archive.sent) == 60
    span = archive.sent[-1][0] - archive.sent[0][0]
    # 60 requests at 75 a minute, less the burst of 6: about 43 s. Before, the
    # 30 second hops took no token and the whole scan fitted in 19 s.
    assert span >= (60 - settings.archive_rate_burst - 1) * 60 / 80


def test_the_request_delay_now_slows_the_scan(monkeypatch):
    # SCRAPE_DELAY_MIN/MAX were slept after the slot was released, by a task
    # with nothing left to send: the rate was the same at 0 s and at 3 s.
    def duration(delay):
        monkeypatch.setattr(settings, "scrape_delay_min", delay)
        monkeypatch.setattr(settings, "scrape_delay_max", delay)
        monkeypatch.setattr(settings, "archive_rate_per_minute", 100000)
        monkeypatch.setattr(settings, "archive_rate_max", 100000)
        archive = FakeArchive(latency=0.5)
        _run(monkeypatch, archive, 60)
        return archive.sent[-1][0] - archive.sent[0][0], archive.peak_in_flight

    fast, peak = duration(0.0)
    slow, _ = duration(1.0)
    assert peak <= settings.archive_global_concurrency
    # Three connections, each one request every 0.5 s, then every 1.5 s.
    assert fast == pytest.approx(19 * 0.5, abs=1.0)
    assert slow == pytest.approx(19 * 1.5, abs=1.5)


def test_the_default_delay_never_makes_a_scan_faster_than_the_governor(monkeypatch):
    archive = FakeArchive(latency=0.3)
    _run(monkeypatch, archive, 100)
    span = archive.sent[-1][0] - archive.sent[0][0]
    assert (len(archive.sent) - settings.archive_rate_burst) / span * 60 <= settings.archive_rate_max


def test_a_redirect_to_another_host_is_not_tried_again(monkeypatch):
    archive = FakeArchive(lambda n, url: FakeResponse(
        302, {"Location": "http://169.254.169.254/latest/"}, body=b""))
    results = _run(monkeypatch, archive, 1)
    assert results[0]["html"] is None and results[0]["error"] == "client"
    # Four tries before, for an answer that cannot change.
    assert len(archive.sent) == 1


def test_a_snapshot_url_that_climbs_out_of_its_site_is_not_requested(monkeypatch):
    archive = FakeArchive()
    archive.install(monkeypatch, scraper)
    snaps = [
        {"timestamp": "20200101000000",
         "url": "http://example.com/../../../../../save/https://attacker.example/x"},
        {"timestamp": "20200101000000", "url": "http://example.com/a/%2e%2e/%2e%2e/%2E%2E/save/x"},
        {"timestamp": "20200101000000", "url": "http://example.com/css/../index.html"},
    ]

    async def main(loop):
        return await scraper.scrape_snapshots(snaps, "job-bad-url")

    results = run_virtual(monkeypatch, main)
    assert [r.get("error") for r in results] == ["bad_url", "bad_url", None]
    assert len(archive.sent) == 1 and archive.sent[0][1].endswith("/css/../index.html")


def test_a_redirect_hop_waits_for_the_breaker_and_is_not_started_over(monkeypatch):
    # The breaker opens between the two hops of a chain. The second hop is
    # sent once it has closed, and the first is not asked for again.
    calls = []

    class _Session:
        def get(self, url, **kwargs):
            calls.append(url)
            return _Entered()

    class _Entered:
        async def __aenter__(self):
            return "response"

        async def __aexit__(self, *exc):
            return False

    async def main(loop):
        paced = scraper.PacedRedirects(_Session())
        async with paced.get("http://archive.test/first") as first:
            assert first == "response"
        with archive_health._lock:
            archive_health._open_until = archive_health.time.time() + 45
        start = loop.time()
        async with paced.get("http://archive.test/second"):
            return loop.time() - start

    waited = run_virtual(monkeypatch, main)
    assert waited >= 45
    assert calls == ["http://archive.test/first", "http://archive.test/second"]


def test_a_redirect_hop_is_dropped_when_the_server_is_being_refused(monkeypatch):
    calls = []

    class _Session:
        def get(self, url, **kwargs):
            calls.append(url)
            raise AssertionError("no request while hard-blocked")

    async def main(loop):
        paced = scraper.PacedRedirects(_Session())
        paced._hops = 1                       # as if the first hop had been sent
        with archive_health._lock:
            archive_health._open_until = archive_health.time.time() + 600
            archive_health._tripped_hard = True
        with pytest.raises(scraper.RequestHeld):
            async with paced.get("http://archive.test/second"):
                pass

    run_virtual(monkeypatch, main)
    assert calls == []
