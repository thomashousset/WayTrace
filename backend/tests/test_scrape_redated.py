"""A capture archive.org replaces by another is dated by the one it served.

Asked for a capture it cannot give, archive.org answers with a redirect to the
nearest one. The scraper followed it and kept the date it had asked for: a
value that only exists in the 2022 capture was "first seen" in 2012. Nothing
more is requested for this: the address that answered is known.
"""
import pytest

from config import settings
from services import archive_rate, scraper
from services.extractor.finalize import extract_all
from tests.fake_archive import FakeArchive, FakeResponse, quiet_scraper

URL = "https://www.acme-atelier.fr/contact"
ASKED = {"timestamp": "20120101120000", "url": URL}


@pytest.fixture(autouse=True)
def _fast(monkeypatch):
    quiet_scraper(monkeypatch)
    for key in ("scrape_delay_min", "scrape_delay_max"):
        monkeypatch.setattr(settings, key, 0.0)
    monkeypatch.setattr(settings, "scrape_budget_seconds", 0)
    for key in ("archive_rate_per_minute", "archive_rate_max"):
        monkeypatch.setattr(settings, key, 100000)
    archive_rate.reset()


async def _scrape(monkeypatch, location: str | None):
    def plan(number, url):
        if location and "/20120101120000id_/" in url:
            return FakeResponse(302, {"Location": location}, b"")
        return FakeResponse(200, {"Content-Type": "text/html"}, b"<p>jane.doe@acme-atelier.fr</p>")
    archive = FakeArchive(plan, latency=0).install(monkeypatch, scraper)
    stats: dict = {}
    pages = await scraper.scrape_snapshots([ASKED], "job", stats=stats)
    return pages[0], stats, archive


@pytest.mark.asyncio
async def test_the_page_takes_the_date_of_the_capture_received(monkeypatch):
    page, stats, archive = await _scrape(monkeypatch, f"https://web.archive.org/web/20220101120000id_/{URL}")
    assert (page["timestamp"], page["url"]) == ("20220101120000", URL)
    assert stats["redated"] == 1 and len(archive.sent) == 2      # the redirect, as before
    email, = extract_all([page], "acme-atelier.fr", categories=["emails"])["emails"]
    assert email["first_seen"] == email["last_seen"] == "2022-01"
    assert "/web/20220101120000/" in email["source_url"]


@pytest.mark.asyncio
@pytest.mark.parametrize("location", [
    None,
    # The same capture under another spelling of its address.
    f"https://web.archive.org/web/20120101120000id_/{URL}/",
    # Not the address of a capture: the page keeps the date it was asked at.
    "https://web.archive.org/elsewhere",
])
async def test_a_page_keeps_its_date_otherwise(monkeypatch, location):
    page, stats, _ = await _scrape(monkeypatch, location)
    assert (page["timestamp"], page["url"], stats["redated"]) == (ASKED["timestamp"], URL, 0)
