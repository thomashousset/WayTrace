"""A scrape cut short by its budget keeps pages from the whole period.

The selected snapshots arrive sorted by date and the downloads used to start in
that order, so when the budget ran out the pages still waiting were always the
most recent ones. A report then stopped years before the archive did (captures
from 2001 to 2026, findings up to 2008) while its header showed the full range.
The downloads now start in an order where every prefix is spread over the whole
selection, and the pages still come back in date order.
"""
import asyncio
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest

from config import settings
from services import scraper
from tests.fake_archive import ChunkedBody, quiet_scraper, run_virtual


@pytest.fixture
def anyio_backend():
    return "asyncio"


def _max_gap(picked: list[int], n: int) -> int:
    edges = [-1] + sorted(picked) + [n]
    return max(b - a for a, b in zip(edges, edges[1:]))


@pytest.mark.parametrize("n", list(range(0, 70)) + [127, 128, 129, 1000, 2047, 3000])
def test_spread_order_is_a_permutation(n):
    order = scraper._spread_order(n)
    assert sorted(order) == list(range(n))


@pytest.mark.parametrize("n", [10, 97, 500, 2048, 3000])
def test_every_prefix_covers_the_whole_range(n):
    order = scraper._spread_order(n)
    for k in range(1, n + 1):
        # A prefix of k pages leaves no hole wider than a few times n / k.
        assert _max_gap(order[:k], n) <= 4 * n / k + 1, (n, k)


def test_spread_order_starts_at_both_ends_of_the_period():
    order = scraper._spread_order(3000)
    first_tenth = order[:300]
    assert min(first_tenth) < 30
    assert max(first_tenth) > 2900


class _FakeContent(ChunkedBody):
    """The page body, delivered in several reads as a connection does."""
    body = b"<html></html>"

    def __init__(self):
        super().__init__(self.body, piece=5)


class _FakeResp:
    def __init__(self, url):
        self.status = 200
        self.headers = {}
        self.content = _FakeContent()

    async def __aenter__(self):
        await asyncio.sleep(0.02)
        return self

    async def __aexit__(self, *a):
        return False


class _FakeSession:
    def __init__(self, *a, **k):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    def get(self, url, *a, **k):
        return _FakeResp(url)


@pytest.fixture(autouse=True)
def _fast_and_fake(monkeypatch):
    monkeypatch.setattr(settings, "scrape_delay_min", 0.0)
    monkeypatch.setattr(settings, "scrape_delay_max", 0.0)
    monkeypatch.setattr(settings, "scrape_max_retries", 0)
    monkeypatch.setattr(settings, "scrape_budget_seconds", 0)
    monkeypatch.setattr(settings, "max_concurrent_scrapes", 1)
    monkeypatch.setattr(scraper.aiohttp, "ClientSession", _FakeSession)
    from services import archive_rate as _ar, archive_health as _ah
    monkeypatch.setattr(settings, "archive_rate_per_minute", 100000)
    monkeypatch.setattr(settings, "archive_rate_max", 100000)
    _ar.reset()
    with _ah._lock:
        _ah._fails.clear(); _ah._hard_fails.clear()
        _ah._open_until = 0.0; _ah._tripped_hard = False


def test_a_cut_scrape_keeps_the_last_years(monkeypatch):
    # One page a year from 2000 to 2039, one download at a time, and a deadline
    # that lets roughly a third of them through. On the virtual clock of
    # fake_archive: a real 0.3 s let fewer pages through on a slow machine.
    snaps = [{"url": f"http://x.test/{y}", "timestamp": f"{y}0101000000"}
             for y in range(2000, 2040)]
    stats: dict = {}
    quiet_scraper(monkeypatch)

    async def main(loop):
        return await scraper.scrape_snapshots(
            snaps, "job-spread", stats=stats, deadline=loop.time() + 0.3)
    results = run_virtual(monkeypatch, main)
    years = [int(r["timestamp"][:4]) for r in results if r.get("html")]
    assert stats["budget_exhausted"] and 0 < len(years) < 40
    # Before: 2000 to about 2013, and nothing after.
    assert min(years) <= 2005
    assert max(years) >= 2034
    # The pages still come back in date order.
    assert years == sorted(years)
