"""The accounts of Google+, Viadeo, Xing, Flickr, GitLab, Bitbucket, npm, Docker
Hub and Bluesky tie two scans (services/value_keys.py, _social): from the page
to the report, through the extractor and the index."""
from datetime import datetime, timedelta, timezone

import pytest
import pytest_asyncio

import db
from config import settings
from services import value_index, value_keys
from services.extractor import extract_all


@pytest_asyncio.fixture
async def base(tmp_path, monkeypatch):
    path = str(tmp_path / "wt.db")
    monkeypatch.setattr(settings, "database_url", path)
    await db.init_db(path)
    yield path
    db._db_path = None


async def scan(url_id: str, domain: str, html: str) -> dict:
    """A scan of one page of *domain*, indexed."""
    results = extract_all([{"url": f"https://www.{domain}/", "timestamp": "20140601000000", "html": html}], domain)
    now = datetime.now(timezone.utc)
    await db.save_job(url_id=url_id, domain=domain, client_ip="192.0.2.1", created_at=now, completed_at=now,
                      expires_at=now + timedelta(days=7), status="completed", meta={}, results=results, user_id=None)
    await value_index.index_scan(url_id, results, {})
    return results


async def tied(*links: str, html: str = "") -> list[str]:
    """The categories of the values a scan of one site that links *links* (or
    shows *html*) has in common with a scan of another site that does too."""
    html = html or "".join(f'<a href="{u}">x</a>' for u in links)
    await scan("one", "acme-industries.example", html)
    await scan("two", "acme-shop.example", html)
    found = await value_index.elsewhere("one", "acme-industries.example", None)
    return [v["category"] for v in found["values"]]


@pytest.mark.asyncio
async def test_two_sites_that_link_one_google_plus_page_are_tied(base):
    assert await tied("https://plus.google.com/112345678901234567890/posts") == ["social_profiles"]


@pytest.mark.asyncio
async def test_two_sites_with_the_google_plus_share_button_are_not(base):
    assert await tied("https://plus.google.com/share?url=https://www.acme-industries.example/") == []


@pytest.mark.asyncio
async def test_two_sites_that_link_one_flickr_account_are_tied(base):
    assert await tied("https://www.flickr.com/photos/12345678@N02/") == ["social_profiles"]


@pytest.mark.asyncio
async def test_two_blogs_that_credit_one_photographer_are_not(base):
    credit = ('<p>"<a href="https://www.flickr.com/photos/87654321@N05/5432109876">Sunset</a>" by '
              '<a href="https://www.flickr.com/photos/87654321@N05">J. Martin</a> is licensed under '
              '<a href="https://creativecommons.org/licenses/by/2.0/">CC BY 2.0</a>.</p>')
    assert await tied(html=credit) == []


@pytest.mark.parametrize("item,key", [
    ({"platform": "google_plus", "handle": "112345678901234567890"}, "google:112345678901234567890"),
    ({"platform": "google_maps", "handle": "112345678901234567890"}, "google:112345678901234567890"),
    ({"platform": "flickr", "handle": "12345678@N02"}, "flickr:12345678@n02"),
    ({"platform": "gitlab", "handle": "Acme-Industries"}, "gitlab:acme-industries"),
    ({"platform": "bitbucket", "handle": "acmeindustries"}, "bitbucket:acmeindustries"),
    ({"platform": "npm", "handle": "acmeindustries"}, "npm:acmeindustries"),
    ({"platform": "docker", "handle": "acmeindustries"}, "docker:acmeindustries"),
    ({"platform": "bluesky", "handle": "Acme.bsky.social"}, "bluesky:acme.bsky.social"),
    ({"platform": "viadeo", "handle": "acme-industries"}, "viadeo:acme-industries"),
    ({"platform": "xing", "handle": "acmeindustriesgmbh"}, "xing:acmeindustriesgmbh"),
])
def test_each_network_gives_one_account_key(item, key):
    assert {(e.kind, e.norm) for e in value_keys.entries({"social_profiles": [item]})} == {("account", key)}
