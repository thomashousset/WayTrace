"""archive.org can refuse this server with an answer, not only with a cut.

A 403 on a page counted as a healthy answer. Measured on the scripted
archive: 3000 pages met by 3000 of them were all asked for, 78 requests in the
minute that followed the first refusal, at a rate that never came down, and
nothing in the incident log. A block page answered with a 200 was worse: it
was read as the archived page.

What is not a refusal must not stop a scan either: a capture that replays the
403 its site once answered, and an address archive.org excludes for everyone.

Simulated on a clock the test owns (tests/fake_archive.py).
"""
import random
from collections import Counter

import pytest

from config import settings
from services import archive_events, archive_health, archive_rate, cdx, favicon_hash, refusals, scraper
from tests.fake_archive import FakeArchive, FakeResponse, quiet_scraper, run_virtual, snapshots

CAPTURE = {"Memento-Datetime": "Tue, 03 Mar 2009 10:00:00 GMT", "x-archive-orig-server": "Apache"}
EXCLUDED = {"X-Archive-Wayback-Runtime-Error": "AdministrativeAccessControlException: Blocked Site Error"}
NGINX_403 = b"<html><head><title>403 Forbidden</title></head><body><center><h1>403 Forbidden</h1></center></body></html>"
WALL = b"<html><title>Access denied</title><body>Your IP address has been temporarily blocked.</body></html>"


@pytest.fixture
def journal(monkeypatch):
    quiet_scraper(monkeypatch)
    monkeypatch.setattr(random, "uniform", lambda a, b: (a + b) / 2)
    seen = []

    async def _record(kind, **kw):
        assert kind in archive_events.KINDS
        seen.append({"kind": kind, **kw})
    monkeypatch.setattr(archive_events, "record", _record)
    return seen


def _scan(monkeypatch, plan, n=300):
    archive = FakeArchive(plan, latency=0.5).install(monkeypatch, scraper)
    out = {"archive": archive}

    async def main(loop):
        out["pages"] = await scraper.scrape_snapshots(snapshots(n), "job", deadline=loop.time() + 3300)
        out["took"] = loop.time() - 1000.0
        out["paused"] = archive_health.seconds_remaining()
        out["hard"] = archive_health.is_hard_block()
        out["rate"] = archive_rate.current_rate_per_minute()
    run_virtual(monkeypatch, main)
    out["errors"] = Counter(p.get("error") or "ok" for p in out["pages"])
    return out


@pytest.mark.parametrize("answer", [
    lambda: FakeResponse(403),
    lambda: FakeResponse(403, body=NGINX_403),
    lambda: FakeResponse(401),
    lambda: FakeResponse(451),
    lambda: FakeResponse(200, body=WALL),
    lambda: FakeResponse(403, {"Retry-After": "120"}, body=WALL),
], ids=["403", "403-page", "401", "451", "block-page-200", "block-page-403"])
def test_a_wall_of_refusals_stops_the_scan(monkeypatch, journal, answer):
    out = _scan(monkeypatch, lambda n, url: answer())
    first = out["archive"].answered[0][0]
    after = [w for w, _ in out["archive"].sent if w > first]
    # Three in a row settle it, and at most two requests were on their way.
    assert len(out["archive"].sent) <= 5 and len(after) <= 2
    assert out["errors"] == {"blocked": 300}
    assert out["hard"] and out["paused"] > 14 * 60 - 60
    assert out["rate"] < settings.archive_rate_per_minute
    assert out["took"] < 400
    kinds = [e["kind"] for e in journal]
    assert kinds.count("http_block") == 1 and set(kinds) <= {"http_block", "http_refused"}
    assert all(e["endpoint"] == "replay" and e["http_status"] for e in journal)


def test_a_wall_met_in_the_middle_of_a_healthy_scan_stops_it(monkeypatch, journal):
    out = _scan(monkeypatch, lambda n, url: FakeResponse() if n <= 40 else FakeResponse(403))
    assert len(out["archive"].sent) <= 45
    # What was downloaded before is kept.
    assert out["errors"]["ok"] == 40 and out["errors"]["blocked"] == 260
    assert out["hard"]


def test_a_block_page_no_text_gives_away_is_told_by_its_repetition(monkeypatch, journal):
    """Captures carry archive.org's headers. The same answer without them, for
    one address after another, is not the archive's."""
    page = b"<html><body>Please come back later.</body></html>"
    out = _scan(monkeypatch, lambda n, url: FakeResponse(headers=CAPTURE, body=b"<p>%d</p>" % n)
                if n <= 20 else FakeResponse(body=page))
    assert len(out["archive"].sent) <= 20 + 6
    assert out["hard"] and out["errors"]["blocked"] >= 270


def test_a_lone_403_slows_the_scan_down_and_does_not_end_it(monkeypatch, journal):
    out = _scan(monkeypatch, lambda n, url: FakeResponse(403) if n % 20 == 10 else FakeResponse(), n=200)
    assert out["errors"] == {"ok": 190, "blocked": 10}
    assert not out["hard"]
    # Not retried, and each one held everything back for a while.
    assert len(out["archive"].sent) == 200
    refused = [w for w, _, s in out["archive"].answered if s == 403]
    assert all(out["archive"].sent_between(w, w + 10) == [] for w in refused)
    assert [e["kind"] for e in journal] == ["http_refused"] * 10


@pytest.mark.parametrize("answer", [
    lambda: FakeResponse(403, EXCLUDED),
    lambda: FakeResponse(403, body=b"<p>This URL has been excluded from the Wayback Machine.</p>"),
    lambda: FakeResponse(403, CAPTURE, body=NGINX_403),
], ids=["excluded-header", "excluded-text", "archived-403"])
def test_an_excluded_address_or_an_archived_403_stops_nothing(monkeypatch, journal, answer):
    # Five in a row, then again later.
    out = _scan(monkeypatch, lambda n, url: answer() if 21 <= n <= 25 or n % 30 == 0 else FakeResponse(), n=200)
    assert out["errors"]["ok"] == 200 - 5 - 6 and out["errors"]["blocked"] == 0
    assert not out["hard"] and out["paused"] == 0
    assert journal == []


def test_a_site_archive_org_excludes_is_not_asked_page_by_page(monkeypatch, journal):
    out = _scan(monkeypatch, lambda n, url: FakeResponse(403, EXCLUDED))
    assert len(out["archive"].sent) <= 10 + settings.archive_global_concurrency
    assert out["errors"] == {"excluded": 300}
    # The address of this server is not in question: nothing is paused.
    assert not out["hard"] and out["paused"] == 0


def test_an_archived_page_that_talks_of_a_block_is_a_page(monkeypatch, journal):
    out = _scan(monkeypatch, lambda n, url: FakeResponse(headers=CAPTURE, body=WALL), n=30)
    assert out["errors"] == {"ok": 30} and journal == []


def test_an_unknown_error_everywhere_ends_the_scan(monkeypatch, journal):
    out = _scan(monkeypatch, lambda n, url: FakeResponse(400))
    assert len(out["archive"].sent) <= 10 + settings.archive_global_concurrency
    assert out["errors"]["abandoned"] >= 285


@pytest.mark.parametrize("answer", [lambda: FakeResponse(403), lambda: FakeResponse(200, body=WALL)],
                         ids=["403", "block-page-200"])
def test_one_refusal_ends_the_icons(monkeypatch, journal, answer):
    archive = FakeArchive(lambda n, url: answer()).install(monkeypatch, favicon_hash)
    icons = [{"url": f"/f{i}.ico", "source_url": "https://web.archive.org/web/20200101000000/x"}
             for i in range(16)]
    seen = {}

    async def main(loop):
        await favicon_hash.hash_favicons(icons, "ex.com")
        seen["hold"] = archive_rate.hold_remaining()
    run_virtual(monkeypatch, main)
    first = archive.answered[0][0]
    assert [w for w, _ in archive.sent if w > first] == []
    assert seen["hold"] > 0
    assert journal and all(e["endpoint"] == "favicon" for e in journal)


@pytest.mark.asyncio
async def test_a_web_page_in_place_of_the_index_is_a_refusal(monkeypatch, journal):
    class _Session:
        calls = 0

        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        def get(self, *a, **k):
            _Session.calls += 1
            return _Answer()

    class _Answer:
        status, headers = 200, {}

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        def raise_for_status(self):
            return None

        async def read(self):
            return WALL

    from routers import scan as scan_mod
    monkeypatch.setattr(cdx.aiohttp, "ClientSession", _Session)
    with pytest.raises(cdx.CdxBlocked) as exc:
        await scan_mod._fetch_index("ex.com")
    # No fallback query, no second try a moment later, and the pages wait.
    assert _Session.calls == 1
    with pytest.raises(cdx.CdxBlocked):
        await scan_mod._fetch_index("ex.com")
    assert _Session.calls == 1
    assert scan_mod.classify_failure(exc.value)[0] == "archive_paused"
    assert [e["kind"] for e in journal] == ["http_refused"] and journal[0]["endpoint"] == "cdx"
    assert archive_rate.hold_remaining() > 0


def test_a_404_or_a_page_in_between_ends_the_run():
    for good in (archive_health.record_response, archive_health.record_success):
        for i in range(archive_health._REFUSED_ANSWERS_THRESHOLD - 1):
            assert archive_health.record_refused_answer(f"http://ex.com/{i}") is False
        good()
    assert archive_health.record_refused_answer("http://ex.com/x") is False
    # The same address again weighs less: it may be the address.
    for _ in range(archive_health._REFUSED_ANSWERS_ANY - 2):
        assert archive_health.record_refused_answer("http://ex.com/x") is False
    assert not archive_health.is_hard_block()
    assert archive_health.record_refused_answer("http://ex.com/x") is True


def test_a_site_of_one_page_meets_the_wall_too(monkeypatch, journal):
    """A hundred captures of the home page: one address, and as many 403."""
    archive = FakeArchive(lambda n, url: FakeResponse(403), latency=0.5).install(monkeypatch, scraper)
    captures = [{"timestamp": f"20{i // 12 + 10}{i % 12 + 1:02d}01000000", "url": "http://ex.com/"} for i in range(100)]

    async def main(loop):
        return await scraper.scrape_snapshots(captures, "job", deadline=loop.time() + 3300)
    pages = run_virtual(monkeypatch, main)
    assert len(archive.sent) <= archive_health._REFUSED_ANSWERS_ANY + 2
    assert all(p["error"] == "blocked" for p in pages)


def test_a_second_run_of_refusals_pauses_twice_as_long(monkeypatch):
    clock = {"now": 5000.0}
    monkeypatch.setattr(archive_health.time, "time", lambda: clock["now"])
    pauses = []
    for _ in range(3):
        for i in range(archive_health._REFUSED_ANSWERS_THRESHOLD):
            archive_health.record_refused_answer(f"http://ex.com/{i}")
        pauses.append(archive_health.seconds_remaining())
        clock["now"] += pauses[-1] + 5
    assert pauses == [900, 1800, 1800]


@pytest.mark.parametrize("status,headers,body,verdict", [
    (403, {}, b"", refusals.REFUSED),
    (403, {"MEMENTO-DATETIME": "x"}, b"", refusals.CAPTURE),
    (403, EXCLUDED, b"", refusals.EXCLUDED),
    (451, {}, b"Unavailable For Legal Reasons", refusals.REFUSED),
    (400, {}, b"Bad request", refusals.OTHER),
    (418, {}, b"Too many requests from your network", refusals.REFUSED),
])
def test_what_an_error_means(status, headers, body, verdict):
    assert refusals.read_error(status, headers, body) == verdict
