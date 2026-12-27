"""A pause of archive.org's stops the queue, it does not empty it.

The worker started the next scan whatever archive.org had just answered. With
nothing to send, each one ended at once: six scans gone in a tenth of a second,
failed, or complete with 0 page of 40 when their index was in the cache, and
those empty reports were handed back for 14 days in place of a new scan.

A scan asked for during the pause is not refused either: it waits in the
queue, and the page that follows it says until when at the earliest. Before,
it was refused with a 503 and every page left open counted the pause down,
then asked again, all of them together.
"""
import asyncio
import json
import re
import time
from datetime import datetime, timedelta, timezone
from html import unescape

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

import db
import routers.scan as scan_module
import store as store_module
from config import settings
from models import ScanConfig
from services import archive_events, archive_health, archive_rate, cdx, scraper
from services.background_tasks import held_for, queue_worker_tick
from store import JobStore
from tests.fake_archive import FakeArchive, FakeResponse
from tests.node_page import FRONTEND, PAGE, needs_node, run_node

PAGES = [{"timestamp": f"20{10 + i}0101000000", "url": f"http://ex.com/{i}"} for i in range(4)]


async def _queue(*jobs):
    """A store whose one slot is free and whose queue holds `jobs`."""
    store = JobStore()
    first = await store.create_job("running.com", "1.1.1.1")
    made = [await store.create_job(domain, f"2.2.2.{i}", **kw) for i, (domain, kw) in enumerate(jobs)]
    await store.finish_job(first["job_id"])
    return store, [m["job_id"] for m in made]


async def _tick(store):
    async def run(job_id):
        return None
    return await queue_worker_tick(store, run)


def _hard_block():
    archive_health.record_hard_block()
    archive_health.record_hard_block()


def _soft_pause():
    for _ in range(archive_health._FAIL_THRESHOLD):
        archive_health.record_failure()


@pytest.mark.parametrize("pause", [_hard_block, _soft_pause, lambda: archive_rate.hold(600)],
                         ids=["block", "breaker", "retry-after"])
@pytest.mark.asyncio
async def test_the_queue_waits_as_long_as_archive_org_is_left_alone(pause):
    store, (a, b) = await _queue(("a.com", {}), ("b.com", {"selected_snapshots": PAGES}))
    pause()
    assert [await _tick(store) for _ in range(5)] == [None] * 5
    assert list(store.waiting) == [a, b]
    archive_health._open_until = 0.0
    archive_rate.reset()
    assert await _tick(store) == a


@pytest.mark.asyncio
async def test_what_asks_archive_org_nothing_does_not_wait():
    store, (wayback, crawl) = await _queue(
        ("a.com", {}), ("b.com", {"config": ScanConfig(source="commoncrawl")}))
    _hard_block()
    assert await _tick(store) == crawl
    assert list(store.waiting) == [wayback]


@pytest.mark.asyncio
async def test_only_the_scans_that_need_the_index_wait_for_the_index():
    store, (unread, chosen) = await _queue(("a.com", {}), ("b.com", {"selected_snapshots": PAGES}))
    for _ in range(archive_health._FAIL_THRESHOLD):
        archive_health.record_index_timeout()
    assert archive_health.index_is_open() and not archive_health.is_open()
    assert await _tick(store) == chosen
    assert list(store.waiting) == [unread]


# --- a scan asked for during the pause --------------------------------------

@pytest_asyncio.fixture
async def service(monkeypatch):
    """The application, its queue empty and the pipeline replaced by a
    record of the scans it is handed."""
    from main import app
    from store import store
    started = []

    async def _recorded(job_id, config=None, selected_snapshots=None):
        started.append(job_id)
    monkeypatch.setattr(scan_module, "run_scan", _recorded)
    monkeypatch.setattr(settings, "max_active_total", 1)
    monkeypatch.setattr(store, "avg_scan_seconds", 180.0)
    await store._reset_for_tests()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield client, store, started
    await store._reset_for_tests()


def _asked():
    archive_rate.hold(1800, "asked")


def _own():
    archive_rate.hold(1800)


@pytest.mark.parametrize("pause,by,lasts", [
    (_asked, "asked", 1800), (_own, "own", 1800), (_hard_block, "block", 120), (_soft_pause, "own", 180)],
    ids=["retry-after", "own-hold", "block", "breaker"])
@pytest.mark.asyncio
async def test_a_scan_asked_for_during_a_pause_waits_its_turn(service, pause, by, lasts):
    client, store, started = service
    pause()
    answer = await client.post("/api/scan", json={"domain": "ex.com"})
    assert answer.status_code == 200, answer.text
    queued = answer.json()
    assert queued["status"] == "queued" and queued["position"] >= 1
    # The slot is free, and stays so: nothing was started, nothing was sent.
    assert started == [] and store.active == []
    assert archive_events.totals()["requests"] == {}
    for path in (f"/api/s/{queued['url_id']}", f"/api/jobs/{queued['job_id']}"):
        held = (await client.get(path)).json()["held"]
        assert held["by"] == by and lasts - 5 <= held["seconds"] <= lasts, path
    assert await _tick(store) is None and started == []


@pytest.mark.asyncio
async def test_without_a_pause_a_scan_starts_and_says_nothing_of_one(service):
    client, store, started = service
    answer = (await client.post("/api/scan", json={"domain": "ex.com"})).json()
    assert answer["position"] == 0 and started == [answer["job_id"]]
    assert (await client.get(f"/api/s/{answer['url_id']}")).json()["held"] is None
    # A pause the scan sits through, shorter than the queue waits for.
    archive_rate.hold(3, "asked")
    other = (await client.post("/api/scan", json={"domain": "other.example"})).json()
    assert (await client.get(f"/api/s/{other['url_id']}")).json()["held"] is None


@pytest.mark.asyncio
async def test_a_scan_of_common_crawl_alone_is_not_held(service, monkeypatch):
    client, store, started = service
    monkeypatch.setattr(settings, "commoncrawl_enabled", True)
    _hard_block()
    answer = (await client.post("/api/scan", json={"domain": "ex.com", "config": {"source": "commoncrawl"}})).json()
    assert answer["position"] == 0 and started == [answer["job_id"]]


@pytest.mark.asyncio
async def test_launched_anyway_it_waits_until_the_index_may_be_asked_again(service, monkeypatch):
    """The scope page offers to launch although the index has just failed. The
    scan asked the same index at once and failed with the same answer."""
    client, store, started = service
    cdx._remember_unanswered("ex.com", "timestamp:6", "timeout", "no answer")
    answer = (await client.post("/api/scan", json={"domain": "ex.com"})).json()
    assert answer["position"] == 1 and started == []
    held = (await client.get(f"/api/s/{answer['url_id']}")).json()["held"]
    assert held["by"] == "own" and held["seconds"] == cdx._UNANSWERED_SECONDS["timeout"]
    # Its pages chosen, a scan does not ask the index.
    chosen = (await client.post("/api/scan", json={"domain": "ex.com", "selected_snapshots": PAGES[:1]})).json()
    assert (await client.get(f"/api/s/{chosen['url_id']}")).json()["held"] is None


@pytest.mark.asyncio
async def test_the_limits_hold_for_a_scan_kept_in_the_queue(service, monkeypatch):
    client, store, started = service
    monkeypatch.setattr(settings, "max_queue_total", 2)
    monkeypatch.setattr(settings, "max_active_per_ip", 10)
    _asked()
    for domain in ("a.example", "b.example"):
        assert (await client.post("/api/scan", json={"domain": domain})).status_code == 200
    full = await client.post("/api/scan", json={"domain": "c.example"})
    assert full.status_code == 503 and full.json()["detail"]["error"] == "service_full"
    assert len(store.waiting) == 2 and started == []


@pytest.mark.asyncio
async def test_a_queue_held_by_archive_org_is_no_crowd(service, monkeypatch):
    """Three scans kept through a pause, the slot free: every page said
    WayTrace was a victim of its own success. Three waiting for a slot
    still say so."""
    client, store, started = service
    monkeypatch.setattr(settings, "max_active_per_ip", 10)
    _asked()
    for domain in ("a.example", "b.example", "c.example"):
        assert (await client.post("/api/scan", json={"domain": domain})).status_code == 200
    held = (await client.get("/api/service-status")).json()["service"]
    assert (held["state"], held["active"], held["waiting"]) == ("ok", 0, 3)
    archive_rate.reset()
    assert (await client.get("/api/service-status")).json()["service"]["state"] == "busy"


@pytest.mark.asyncio
async def test_a_scan_refused_during_a_pause_when_the_queue_does_not_keep_it(service, monkeypatch):
    """The behaviour before, one constant away."""
    client, store, started = service
    monkeypatch.setattr(scan_module, "_PAUSED_SCANS_WAIT_IN_QUEUE", False)
    _asked()
    answer = await client.post("/api/scan", json={"domain": "ex.com"})
    assert answer.status_code == 503 and answer.json()["detail"]["error"] == "archive_paused"
    assert store.waiting == type(store.waiting)() and started == []


_LAUNCH = """
const answer = %s; const posts = [];
const page = require(%s).load(%s, { fetch: async (u, o) => {
  if (o && o.method === 'POST') posts.push(String(u).replace(/.*[/]api/, ''));
  return { ok: answer.status < 400, status: answer.status, json: async () => answer.body };
} });
page.run("scopeDomain = 'ex.com'; scopeFallback = true; document.getElementById('view-scope').classList.add('active')");
await page.run('launchScopedScan()');
out.hash = page.win.location.hash; out.counting = page.run('_scopeWait !== null'); out.posts = posts;
for (const lang of ['en', 'fr']) {
  const shown = require(%s).load(%s, { drawn: true });
  shown.run(`LANG = '${lang}'`);
  shown.win.__job = %s;
  shown.run('renderPublicScan(__job)');
  const stands = shown.el('public-scan-body').querySelector('.pub-queue');
  out[lang] = { say: stands.querySelector('.pub-held-say').textContent, shown: !stands.querySelector('.pub-held').hidden,
                eta: stands.querySelector('.pub-state-eta').textContent,
                html: shown.sinks.filter(w => w.id === 'public-scan-body').map(w => w.html).join('') };
}
"""


@needs_node
@pytest.mark.asyncio
async def test_the_page_of_a_kept_scan_says_until_when_and_asks_nothing_again(service):
    """What the server answers during a pause, given to the page's own code:
    the scope page goes to the scan, with no countdown to launch it again,
    and the scan's page says the pause in one line, in either language."""
    client, store, started = service
    _asked()
    launched = await client.post("/api/scan", json={"domain": "ex.com"})
    shown = (await client.get(f"/api/s/{launched.json()['url_id']}")).json() if launched.status_code == 200 else {}
    app, page = json.dumps(str(FRONTEND / "app.js")), json.dumps(str(PAGE))
    answer = json.dumps({"status": launched.status_code, "body": launched.json()})
    out = run_node("(async () => { const out = {};\n" + _LAUNCH % (answer, page, app, page, app, json.dumps(shown))
                   + "\nprocess.stdout.write(JSON.stringify(out) + '\\n', () => process.exit(0)); })();")
    assert out["hash"] == "#/s/" + launched.json().get("url_id", "?")
    assert out["counting"] is False and out["posts"] == ["/scan"]
    assert out["en"]["shown"] and out["fr"]["shown"]
    # The wait announced is the pause: the slot is free, no scan is ahead.
    assert shown["eta_seconds"] == 0 and out["en"]["eta"] == "30 min"
    assert re.fullmatch(r"Resumes at \d\d:\d\d at the earliest \(pause asked for by archive\.org\)\. "
                        r"This scan will start on its own\.", out["en"]["say"])
    assert re.fullmatch(r"Reprise vers \d\d:\d\d au plus tôt \(pause demandée par archive\.org\)\. "
                        r"Ce scan partira seul\.", out["fr"]["say"])
    # A line of the facts of the queue, not a coloured box.
    for lang, said in (("en", "Waiting for archive.org"), ("fr", "En attente d'archive.org")):
        html = unescape(out[lang]["html"])
        assert re.search(r'<dl class="pub-facts">.*<div class="pub-held" hidden><dt>%s</dt>' % re.escape(said), html, re.S)
        assert "callout" not in html


# --- the worker and a scan kept in the queue ---------------------------------

@pytest.mark.asyncio
async def test_a_kept_scan_waits_for_the_pause_then_the_oldest_goes_first():
    store = JobStore()
    _asked()
    first = await store.create_job("a.example", "1.1.1.1", held=True)
    second = await store.create_job("b.example", "2.2.2.2", held=True)
    assert (first["position"], second["position"]) == (1, 2) and store.active == []
    assert [await _tick(store) for _ in range(3)] == [None] * 3
    assert held_for(await store.get_job(first["job_id"]))["by"] == "asked"
    archive_rate.reset()
    assert held_for(await store.get_job(first["job_id"])) is None
    assert await _tick(store) == first["job_id"]
    assert list(store.waiting) == [second["job_id"]]


@pytest.mark.asyncio
async def test_a_scan_does_not_start_before_its_time():
    store = JobStore()
    job = await store.create_job("a.example", "1.1.1.1", held=True, not_before=time.monotonic() + 60)
    assert await _tick(store) is None
    assert 55 <= held_for(await store.get_job(job["job_id"]))["seconds"] <= 60
    (await store.get_job(job["job_id"]))["not_before"] = time.monotonic() - 1
    assert await _tick(store) == job["job_id"]


@pytest.mark.parametrize("index_paused", [False, True], ids=["index-free", "index-paused"])
@pytest.mark.asyncio
async def test_after_a_block_one_scan_finds_out_before_the_next(monkeypatch, index_paused):
    """With two slots, the end of a block started two scans together towards
    an address that may still be refused; their pages chosen, they did so
    still once the index was paused as well."""
    monkeypatch.setattr(settings, "max_active_total", 2)
    store = JobStore()
    _hard_block()
    chosen = {"selected_snapshots": PAGES} if index_paused else {}
    jobs = [await store.create_job(d, f"3.3.3.{i}", held=True, **chosen)
            for i, d in enumerate(("a.example", "b.example"))]
    assert await _tick(store) is None
    archive_health._open_until = 0.0              # the pause is over, nothing answered yet
    assert await _tick(store) == jobs[0]["job_id"]
    if index_paused:
        for _ in range(archive_health._FAIL_THRESHOLD):
            archive_health.record_index_timeout()
        assert archive_health.index_is_open() and archive_health.block_unproven()
    assert await _tick(store) is None
    archive_health.record_success()
    assert await _tick(store) == jobs[1]["job_id"]


@pytest.mark.asyncio
async def test_after_a_block_a_new_scan_does_not_take_a_free_slot_either(service, monkeypatch):
    client, store, started = service
    monkeypatch.setattr(settings, "max_active_total", 2)
    monkeypatch.setattr(settings, "max_active_per_ip", 10)
    _hard_block()
    archive_health._open_until = 0.0              # the pause is over, nothing answered yet
    first = (await client.post("/api/scan", json={"domain": "a.example"})).json()
    assert await _tick(store) == first["job_id"]
    second = (await client.post("/api/scan", json={"domain": "b.example"})).json()
    assert second["position"] == 1 and await _tick(store) is None
    # Nothing holds it but the scan finding out: its page has no pause to say.
    assert (await client.get(f"/api/s/{second['url_id']}")).json()["held"] is None
    archive_health.record_success()
    assert await _tick(store) == second["job_id"]


# --- the reports a refusal leaves --------------------------------------------

@pytest_asyncio.fixture
async def base(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "database_url", str(tmp_path / "wt.db"))
    monkeypatch.setattr(cdx, "_CACHE_DIR", tmp_path / "cdx")
    monkeypatch.setattr(settings, "scrape_delay_min", 0.0)
    monkeypatch.setattr(settings, "scrape_delay_max", 0.0)
    await db.init_db(settings.database_url)
    yield
    db._db_path = None


@pytest.mark.asyncio
async def test_a_queue_met_by_a_wall_keeps_its_scans(base, monkeypatch):
    """The real pipeline: the first scan meets the refusals, the second is
    still waiting afterwards, and the first one's report is not reused."""
    fresh = JobStore()
    for module in (store_module, scan_module, scraper):
        monkeypatch.setattr(module, "store", fresh)
    archive = FakeArchive(lambda n, url: FakeResponse(403), latency=0.0).install(monkeypatch, scraper)
    monkeypatch.setattr("services.refusals._PAUSE_SECONDS", 0.0)
    many = [{"timestamp": f"20{10 + i % 10}0101000000", "url": f"http://ex.com/{i}"} for i in range(40)]
    first = await fresh.create_job("ex.com", "1.1.1.1", config=ScanConfig(), selected_snapshots=many)
    second = await fresh.create_job("other.com", "2.2.2.2", config=ScanConfig(), selected_snapshots=PAGES)

    await asyncio.wait_for(scan_module.run_scan(first["job_id"]), 20)
    assert len(archive.sent) <= 6
    assert await queue_worker_tick(fresh, scan_module.run_scan) is None
    assert list(fresh.waiting) == [second["job_id"]]
    kinds = await archive_events.counts(hours=1)
    assert kinds[("replay", "http_block")] == 1

    row = await db.get_job_by_url_id(first["url_id"])
    assert row["status"] == "completed" and row["meta"]["pages_blocked"] == 40
    assert await db.find_recent_scan_for_domain("ex.com", None) is None


@pytest.mark.asyncio
async def test_a_kept_scan_starts_alone_after_the_pause_and_asks_no_more(base, monkeypatch):
    """The real pipeline: a scan kept through a pause sends, once started, the
    requests a scan asked for after the pause sends, and none before."""
    fresh = JobStore()
    for module in (store_module, scan_module, scraper):
        monkeypatch.setattr(module, "store", fresh)
    archive = FakeArchive(lambda n, url: FakeResponse(), latency=0.0).install(monkeypatch, scraper)
    plain = await fresh.create_job("plain.example", "1.1.1.1", config=ScanConfig(), selected_snapshots=PAGES)
    await asyncio.wait_for(scan_module.run_scan(plain["job_id"]), 20)
    one_scan = len(archive.sent)

    _asked()
    kept = await fresh.create_job("kept.example", "1.1.1.1", config=ScanConfig(), selected_snapshots=PAGES, held=True)
    assert await queue_worker_tick(fresh, scan_module.run_scan) is None
    assert len(archive.sent) == one_scan
    archive_rate.reset()                      # the pause is over: nobody asks again
    assert await queue_worker_tick(fresh, scan_module.run_scan) == kept["job_id"]
    for _ in range(200):
        if (await db.get_job_by_url_id(kept["url_id"]) or {}).get("status") == "completed":
            break
        await asyncio.sleep(0.05)
    assert (await db.get_job_by_url_id(kept["url_id"]))["status"] == "completed"
    assert one_scan > 0 and len(archive.sent) == 2 * one_scan


@pytest.mark.parametrize("meta,reused", [
    ({"snapshots_analyzed": 40, "pages_scraped": 0, "pages_blocked": 40}, False),
    ({"snapshots_analyzed": 40, "pages_scraped": 0, "pages_abandoned": 40}, False),
    ({"snapshots_analyzed": 3000, "pages_scraped": 12, "pages_blocked": 2988}, False),
    # Abandoned after the connection was cut again and again, a few pages read.
    ({"snapshots_analyzed": 90, "pages_scraped": 8, "pages_abandoned": 82}, False),
    # Or after this machine lost its DNS or its network.
    ({"snapshots_analyzed": 90, "pages_scraped": 8, "pages_unreachable": 82}, False),
    ({"snapshots_analyzed": 3000, "pages_scraped": 1200, "pages_blocked": 1800}, True),
    ({"snapshots_analyzed": 40, "pages_scraped": 35, "pages_blocked": 5}, True),
    ({"snapshots_analyzed": 40, "pages_scraped": 1, "pages_failed": 39}, True),
    # Nothing archived: that is the answer, and it is kept.
    ({"snapshots_analyzed": 0, "pages_scraped": 0}, True),
    ({"domain": "ex.com"}, True),
    (None, True),
], ids=["blocked", "abandoned", "nearly-all-blocked", "nearly-all-abandoned", "nearly-all-unreachable", "blocked-late", "a-few-blocked", "gaps", "nothing-archived", "old", "none"])
@pytest.mark.asyncio
async def test_an_empty_report_is_not_handed_back(base, meta, reused):
    now = datetime.now(timezone.utc)

    async def save(url_id, at, meta):
        await db.save_job(url_id=url_id, domain="ex.com", client_ip="1.1.1.1", created_at=at,
                          expires_at=now + timedelta(days=14), completed_at=at, status="completed",
                          meta=meta, results={})
    good = {"snapshots_analyzed": 40, "pages_scraped": 40, "pages_blocked": 0}
    await save("older", now - timedelta(days=2), good)
    await save("newer", now, meta)
    found = await db.find_recent_scan_for_domain("ex.com", None)
    # The earlier, full report is still there to be handed back.
    assert found["url_id"] == ("newer" if reused else "older")
