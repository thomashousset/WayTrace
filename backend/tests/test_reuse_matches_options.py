"""A scan kept for a domain answers a new request for it only when it looked
for what is asked, and the answer says when an earlier version read it.

The reuse compared the domain, the owner and the archive. A request for
phones over 2005-2008 got back a report of no page that had looked for
e-mail addresses only, and nothing in the answer said the options differed.
After an update, the report handed back still held what the update had
corrected, and nothing said so either."""
from datetime import datetime, timedelta, timezone

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

import db
from config import settings
from models import ScanConfig
from services.extractor.version import EXTRACTOR
from store import store

D = "options.example"


@pytest_asyncio.fixture
async def client(tmp_path, monkeypatch):
    await db.init_db(str(tmp_path / "wt.db"))
    await store._reset_for_tests()
    if hasattr(settings, "require_account_to_scan"):
        monkeypatch.setattr(settings, "require_account_to_scan", False)

    async def _not_run(job_id, config=None, selected_snapshots=None):
        return None
    monkeypatch.setattr("routers.scan.run_scan", _not_run)
    from main import app
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c
    await store._reset_for_tests()
    db._db_path = None


async def _kept(url_id, config, *, extractor=EXTRACTOR, age=0):
    at = datetime.now(timezone.utc) - timedelta(hours=age)
    await db.save_queued_job(
        url_id=url_id, job_id=url_id, domain=D, client_ip="1.1.1.1", created_at=at,
        expires_at=at + timedelta(days=14), user_id=None,
        config_json=config.model_dump_json() if config is not None else None,
        selected_snapshots_json=None, publish_on_complete=False, notify_email=None)
    await db.save_job(url_id=url_id, domain=D, client_ip="1.1.1.1", created_at=at,
                      expires_at=at + timedelta(days=14), completed_at=at, status="completed",
                      meta={"snapshots_analyzed": 0, "pages_scraped": 0, "extractor": extractor},
                      results={})


@pytest.mark.asyncio
async def test_a_request_with_options_gets_only_a_scan_made_with_them(client):
    await _kept("emailsonly", ScanConfig(categories=["emails"]))
    await _kept("plainscan", None, age=1)

    same = (await client.post("/api/scan", json={"domain": D, "config": {"categories": ["emails"]}})).json()
    assert same["reused"] is True and same["url_id"] == "emailsonly"
    # No option of its own: the latest scan answers, as before.
    plain = (await client.post("/api/scan", json={"domain": D})).json()
    assert plain["reused"] is True and plain["url_id"] == "emailsonly"

    await _kept("quickscan", ScanConfig(depth="quick"), age=2)
    quick = (await client.post("/api/scan", json={"domain": D, "config": {"depth": "quick"}})).json()
    assert quick["reused"] is True and quick["url_id"] == "quickscan"

    other = (await client.post("/api/scan", json={"domain": D, "config": {
        "categories": ["phones"], "date_from": "2005-01", "date_to": "2008-12"}})).json()
    assert other["reused"] is False and other["url_id"] not in ("emailsonly", "plainscan")


@pytest.mark.asyncio
async def test_a_report_read_by_an_earlier_version_says_so(client):
    await _kept("olderread", None, extractor=EXTRACTOR - 1)
    answer = (await client.post("/api/scan", json={"domain": D})).json()
    assert answer["reused"] is True and answer["older_reading"] is True

    await _kept("fresh", None)
    answer = (await client.post("/api/scan", json={"domain": D})).json()
    assert answer["url_id"] == "fresh" and answer["older_reading"] is False


@pytest.mark.asyncio
async def test_a_request_with_options_waits_only_for_a_scan_in_flight_made_with_them(client):
    """The same rule for a scan still running: a request for phones over
    2005-2008 was attached to one of the whole domain, which looks for
    neither."""
    phones = {"categories": ["phones"], "date_from": "2005-01", "date_to": "2008-12"}
    plain = (await client.post("/api/scan", json={"domain": D})).json()
    other = (await client.post("/api/scan", json={"domain": D, "config": phones})).json()
    assert other["reused"] is False and other["url_id"] != plain["url_id"]
    again = (await client.post("/api/scan", json={"domain": D, "config": phones})).json()
    assert again["live"] is True and again["url_id"] == other["url_id"]
    assert (await client.post("/api/scan", json={"domain": D})).json()["url_id"] == plain["url_id"]
