"""The offline capture tool (tools/capture) seeds a real instance and stays offline.

The tool photographs every screen of the interface for visual review. The
pictures themselves need a browser and are not part of the suite; what is
checked here is everything they rest on, without one:

- the synthetic archive is the same on every run and covers the states the
  catalogue needs;
- the sealed server starts, and the scans it seeds went through the real
  pipeline (a finished report, a failed scan, an expired one, a scan in
  progress, a queue), so the interface loads them through its real API;
- the scope step answers from the synthetic index;
- a page gets the capture driver only when it is asked for one, and is the
  file on disk otherwise;
- the network guard refuses anything but loopback, and everything the tool
  changed in the process is put back when it stops.

The targets of the guard checks can never answer: `.invalid` is a reserved
top-level domain (RFC 2606) and 192.0.2.0/24 is the documentation range
(RFC 5737).
"""
import socket
import sys
from pathlib import Path
from string import Formatter

import pytest

REPO = Path(__file__).resolve().parents[2]
TOOL = REPO / "tools" / "capture"


@pytest.fixture(scope="module")
def tool():
    sys.path.insert(0, str(TOOL))
    try:
        import offline
        import synthetic
        yield offline, synthetic
    finally:
        sys.path.remove(str(TOOL))


@pytest.fixture(scope="module")
def seeded(tool, tmp_path_factory):
    """The sealed server, walked through its four states once for the module.

    Scaled down so the module stays quick: the rich report reads 40 pages
    instead of all of them and the running scan stalls at page 30."""
    offline, _ = tool
    server = offline.CaptureServer(tmp_path_factory.mktemp("capture"), rich_cap=40,
                                   stall_at=30, quiet_seconds=0.3)
    seen = {}
    server.start()
    try:
        seen["fresh"] = server.request("GET", "/api/service-status")[1]["service"]
        server.advance("empty")
        seen["empty"] = server.request("GET", "/api/local-scans")[1]["scans"]
        server.advance("live")
        yield server, seen
    finally:
        server.stop()


# --- leaving no trace ---------------------------------------------------------
# First on purpose: the instance borrows the process-wide settings and job
# store, so only one can run at a time, and the module-wide one below starts
# with the first test that asks for it.

def test_stopping_puts_the_process_back(tool, tmp_path):
    offline, _ = tool
    import db
    import store as store_module
    from config import settings
    from routers import scan
    from services import cdx

    before = (socket.getaddrinfo, socket.socket.connect, settings.database_url, settings.max_active_per_ip,
              db._db_path, cdx.fetch_cdx_snapshots, scan.scrape_snapshots, store_module.generate_url_id,
              store_module.store._jobs)
    server = offline.CaptureServer(tmp_path)
    server.start()
    try:
        assert settings.database_url == str(tmp_path / "waytrace.db")
        assert cdx.fetch_cdx_snapshots is not before[5]
    finally:
        server.stop()
    after = (socket.getaddrinfo, socket.socket.connect, settings.database_url, settings.max_active_per_ip,
             db._db_path, cdx.fetch_cdx_snapshots, scan.scrape_snapshots, store_module.generate_url_id,
             store_module.store._jobs)
    assert all(a is b for a, b in zip(after, before))


# --- the synthetic archive ----------------------------------------------------

def test_the_synthetic_archive_is_the_same_on_every_call(tool):
    _, synthetic = tool
    first, second = synthetic.index(synthetic.DOMAIN), synthetic.index(synthetic.DOMAIN)
    assert first == second
    pages = [row for row in first if row["mimetype"] == "text/html" and row["status"] == "200"]
    assert len(pages) > 1000
    assert min(row["timestamp"] for row in first)[:4] == "2004"
    assert max(row["timestamp"] for row in pages)[:6] == "202506"
    capture = next(row for row in pages if row["url"].endswith("/contact"))
    one, two = (synthetic.page(capture["url"], capture["timestamp"]) for _ in range(2))
    assert one == two and "@" + synthetic.DOMAIN in one["html"]


def test_the_download_double_takes_a_second_round_of_the_same_content(tool, monkeypatch):
    """services/same_content.py asks for the next copy of a content not given
    with the count of the round before: the double refused the argument, and
    a scan of the synthetic site with chosen captures failed."""
    import asyncio

    from store import store
    offline, synthetic = tool
    steps = []

    async def update_job(_id, **fields):
        steps.append(fields.get("step"))
    monkeypatch.setattr(store, "update_job", update_job)
    _index, download, _icons = offline._make_doubles(10**9)
    asyncio.run(download([{"timestamp": "20200101000000", "url": f"https://www.{synthetic.DOMAIN}/contact"}],
                         "job", already=9))
    assert steps[-1] == "Scraping page 10/10"


def test_the_synthetic_archive_holds_one_domain_per_state(tool):
    _, synthetic = tool
    with pytest.raises(synthetic.IndexRefused):
        synthetic.index(synthetic.REFUSED_DOMAIN)
    with pytest.raises(synthetic.IndexTimeout):
        synthetic.index(synthetic.TIMEOUT_DOMAIN)
    assert synthetic.index("nobody-declared-this.example") == []
    assert all(row["mimetype"] != "text/html" for row in synthetic.index(synthetic.NO_PAGE_DOMAIN))
    # An icon address gives image bytes, a page address does not.
    assert synthetic.icon(f"https://www.{synthetic.DOMAIN}/static/brand/favicon-32.png", "2020").startswith(b"\x89PNG")
    assert synthetic.icon(f"https://www.{synthetic.DOMAIN}/contact", "2020") is None


def test_each_screen_has_a_number_of_its_own(tool):
    """`--only 98` and the comparison with an earlier run go by it."""
    import capture
    numbers = [s.name.split("-", 1)[0] for s in capture.SCREENS]
    assert sorted(numbers) == sorted(set(numbers))


def test_browsing_by_hand_lists_every_screen_once_all_the_scans_exist(tool, monkeypatch, capsys):
    import capture
    import offline

    class Server:
        base_url = "http://127.0.0.1:1"
        ids: dict = {}

        def advance(self, state):
            assert state == offline.STATES[-1], "a later state holds scans the list names"
            self.ids = {name: name for screen in capture.SCREENS
                        for _, name, _, _ in Formatter().parse(screen.route) if name}

    def stop(_seconds):
        raise KeyboardInterrupt

    monkeypatch.setattr(capture.time, "sleep", stop)
    assert capture._serve(Server(), "en") == 0
    assert "155-report-imported" in capsys.readouterr().out


def test_an_id_that_is_not_one_does_not_stop_the_run(tool):
    """The hosted catalogue keeps the letters a screen sent among the ids, a
    list: quoting it stopped the run at the fifth screen."""
    import capture
    screen = capture.Screen("1-x", "/s/{report}")
    url = capture.page_url("http://127.0.0.1:1", screen, {"report": "a b", "mail": [{"to": "x"}]},
                           theme="dark", lang="en")
    assert url.endswith("#/s/a%20b")


def test_the_sample_site_shows_nothing_its_dates_rule_out(tool):
    """Twenty repositories named after the first word of a blog post; jQuery
    1.9.2 and 1.13.2, never published, and 1.7.2 two years early; WordPress
    4.7.2 in 2016, and each year a WordPress of later in the year; a token
    with the ghp_ prefix before GitHub gave it one."""
    import re
    _, synthetic = tool
    released = {"1.3.2": "2009-02", "1.4.4": "2010-11", "1.7.1": "2011-11", "1.8.3": "2012-11",
                "1.10.2": "2013-07", "1.11.1": "2014-05", "1.11.3": "2015-04"}
    wordpress = {"2.9": "2009-12", "3.0.4": "2010-12", "3.3": "2011-12", "3.5": "2012-12",
                 "3.8": "2013-12", "4.1": "2014-12", "4.4": "2015-12"}
    repos, seen = set(), 0
    for row in synthetic.index(synthetic.DOMAIN):
        page = synthetic.page(row["url"], row["timestamp"])
        html, month = page.get("html") or "", f"{row['timestamp'][:4]}-{row['timestamp'][4:6]}"
        repos |= set(re.findall(r"github\.com/acme-industries/([\w.-]+)", html))
        for version in re.findall(r"jquery\.js\?ver=([\d.]+)", html):
            seen += 1
            assert version in released and released[version] < month, (version, month)
        for version in re.findall(r'content="WordPress ([\d.]+)"', html):
            seen += 1
            assert version in wordpress and wordpress[version] < month, (version, month)
        if synthetic.KEYS["github"] in html:
            assert month >= "2021-04", month
    assert seen and repos <= {"acme-sdk-python", "acme-sdk-js", "terraform-provider-acme", "api-docs"}, repos


def test_every_fake_secret_is_visibly_one(tool):
    _, synthetic = tool
    for name, value in synthetic.KEYS.items():
        assert "fake" in value.lower() or "0123456789abcdef" in value, name
        # The extractors drop a vendor's documentation sample; these must not look like one.
        assert "EXAMPLE" not in value


# --- the sealed server --------------------------------------------------------

def test_the_server_starts_on_a_fresh_instance(seeded):
    server, seen = seeded
    assert seen["fresh"]["config_panel"] is True
    assert seen["fresh"]["setup_completed"] is False       # the wizard has something to show
    assert seen["empty"] == []                             # and the history starts empty
    assert server.request("GET", "/api/service-status")[1]["service"]["setup_completed"] is True
    assert server.base_url.startswith("http://127.0.0.1:")


def test_the_finished_report_came_out_of_the_real_pipeline(seeded):
    server, _ = seeded
    status, job = server.request("GET", f"/api/s/{server.ids['report']}")
    assert status == 200 and job["status"] == "completed"
    assert job["domain"] == "acme-industries.example"
    meta = job["meta"]
    # Coverage, as the pipeline records it: pages read out of pages archived.
    assert meta["total_snapshots_found"] > meta["snapshots_analyzed"] >= meta["pages_scraped"] > 0
    assert meta["date_first_seen"] < meta["date_last_seen"]
    results = job["results"]
    filled = [name for name, items in results.items() if name != "highlights" and items]
    assert len(filled) >= 10
    assert meta["total_findings"] == sum(len(results[name]) for name in filled)
    assert results["highlights"], "the server computes highlights for a report with findings"
    # The favicons are the copies the scan kept, served by the instance; one
    # of them has none (an SVG), for the pictures of the placeholder.
    favicons = results["favicons"]
    kept = [f for f in favicons if isinstance(f.get("image"), int)]
    assert kept and len(kept) < len(favicons)
    status, _body = server.request("GET", f"/api/s/{server.ids['report']}/favicons/{kept[0]['image']}")
    assert status == 200


def test_the_finished_report_has_a_url_inventory_worth_showing(seeded):
    server, _ = seeded
    status, job = server.request("GET", f"/api/s/{server.ids['report']}")
    urls = job["meta"]["urls"]
    assert urls["available"] is True and urls["addresses"] > 300
    # Every state and the files the inventory screens are for.
    assert all(urls["by_state"][state] > 0 for state in ("live", "removed", "gone_quiet", "never_ok"))
    assert urls["sensitive"] >= 5 and urls["by_kind"]["document"] > 0 and urls["downloaded"] > 0
    assert any(year["removed"] for year in urls["years"])
    status, listing = server.request("GET", f"/api/s/{server.ids['report']}/urls?state=removed&limit=50")
    assert status == 200 and listing["total"] == urls["by_state"]["removed"]
    removed = {item["path"]: item for item in listing["items"]}
    assert removed["/newsletter"]["removed_by"] == "redirect"
    assert removed["/.git/config"]["sensitive"] == "vcs"
    # The old http:// links of a page still there redirect: not a removal.
    status, contact = server.request("GET", f"/api/s/{server.ids['report']}/urls?q=acme-industries.example/contact")
    assert {item["state"] for item in contact["items"] if item["path"] == "/contact"} == {"live"}
    status, nopage = server.request("GET", f"/api/s/{server.ids['nopage']}")
    assert nopage["meta"]["urls"]["by_kind"]["document"] == 1


def test_the_other_finished_scans_cover_the_empty_and_failed_states(seeded):
    server, _ = seeded

    def scan(name):
        return server.request("GET", f"/api/s/{server.ids[name]}")

    status, sparse = scan("sparse")
    assert status == 200 and 0 < sparse["meta"]["total_findings"] < 20
    status, nopage = scan("nopage")
    assert status == 200 and nopage["status"] == "completed" and nopage["meta"]["pages_scraped"] == 0
    assert scan("failed")[1]["meta"]["error"] == "cdx_timeout"
    assert scan("refused")[1]["meta"]["error"] == "cdx_refused"
    assert scan("expired")[0] == 410
    assert scan("missing")[0] == 404


def test_a_second_scan_of_the_domain_can_be_compared(seeded):
    # The comparison screens set the rich report against a later, lighter
    # scan of the same domain, and the inventory tab has a scan without one.
    server, _ = seeded
    status, listing = server.request("GET", f"/api/s/{server.ids['report']}/comparable")
    assert status == 200 and server.ids["report2"] in [s["url_id"] for s in listing["scans"]]
    status, both = server.request("GET", f"/api/s/{server.ids['report']}/compare?with={server.ids['report2']}")
    assert status == 200 and both["before"]["url_id"] == server.ids["report"]
    status, none = server.request("GET", f"/api/s/{server.ids['nourls']}")
    assert status == 200 and none["meta"]["urls"] == {"available": False, "reason": "no_index"}


def test_an_instance_with_common_crawl_on_scans_both_archives(seeded):
    # Read from the synthetic Common Crawl through the backend's own record
    # reader; the switch is off again for the screens that follow.
    server, _ = seeded
    status, merged = server.request("GET", f"/api/s/{server.ids['merged']}")
    assert status == 200 and merged["status"] == "completed"
    assert set(merged["meta"]["sources"]) == {"wayback", "commoncrawl"}
    assert merged["meta"]["commoncrawl"]["pages_scraped"] > 0
    assert any("commoncrawl" in (item.get("sources") or {})
               for items in merged["results"].values() if isinstance(items, list)
               for item in items if isinstance(item, dict))
    status, svc = server.request("GET", "/api/service-status")
    assert svc["service"]["sources"] == ["wayback"]


def test_a_scan_is_in_progress_and_two_wait(seeded):
    server, _ = seeded
    status, running = server.request("GET", f"/api/s/{server.ids['running']}")
    assert status == 200 and running["status"] == "running"
    assert running["step"] == "Scraping page 30/400"
    assert running["live_counts"] and sum(running["live_counts"].values()) > 0
    status, queued = server.request("GET", f"/api/s/{server.ids['queued']}")
    assert status == 200 and queued["status"] == "queued"
    assert (queued["position"], queued["total_in_queue"]) == (2, 2)
    statuses = {row["status"] for row in server.request("GET", "/api/local-scans")[1]["scans"]}
    assert statuses == {"completed", "failed", "running", "queued"}


def test_the_scope_step_answers_from_the_synthetic_index(seeded, tool):
    server, _ = seeded
    _, synthetic = tool
    status, preflight = server.request("POST", "/api/scan/preflight", {"domain": synthetic.DOMAIN})
    assert status == 200
    assert preflight["date_range"] == {"first": "2004-03", "last": "2025-06"}
    assert preflight["html_snapshots"] > 1000 and preflight["unique_paths"] > 50
    hosts = {group["subdomain"] for group in preflight["subdomain_groups"]}
    assert {"www." + synthetic.DOMAIN, "blog." + synthetic.DOMAIN, "staging." + synthetic.DOMAIN} <= hosts
    status, refused = server.request("POST", "/api/scan/preflight", {"domain": synthetic.REFUSED_DOMAIN})
    assert status == 502 and refused["detail"]["error"] == "cdx_refused"
    status, slow = server.request("POST", "/api/scan/preflight", {"domain": synthetic.TIMEOUT_DOMAIN})
    assert status == 502 and slow["detail"]["error"] == "cdx_timeout"
    status, unknown = server.request("POST", "/api/scan/preflight", {"domain": "never-archived.example"})
    assert status == 200 and unknown["subdomain_groups"] == []


# --- preparing a page for a picture -------------------------------------------

def test_a_page_gets_the_driver_only_when_asked(seeded):
    server, _ = seeded
    on_disk = (REPO / "frontend" / "index.html").read_text(encoding="utf-8")
    status, plain = server.request("GET", "/")
    assert status == 200 and plain == on_disk          # the application's page, untouched
    status, prepared = server.request("GET", "/?capture-theme=light&capture-lang=fr")
    assert status == 200
    tag = '<script src="/__capture__/driver.js"></script>'
    assert prepared.count(tag) == 1
    assert prepared.replace(tag, "") == on_disk         # one tag added, nothing else
    # It runs before the script that reads the stored theme.
    assert prepared.index(tag) < prepared.index("localStorage.getItem('wt_theme')")
    status, driver = server.request("GET", "/__capture__/driver.js")
    assert status == 200 and "capture-hold" in driver


def test_load_is_held_until_the_page_reports_ready(seeded):
    server, _ = seeded
    report = {"id": "shot-under-test", "problems": [], "pageHeight": 1234}
    assert server.request("POST", "/__capture__/release", report)[0] == 200
    # Already released: the held image answers at once instead of waiting.
    status, _body = server.request("GET", "/__capture__/hold?id=shot-under-test", timeout=5)
    assert status == 200
    assert server.take_report("shot-under-test") == report
    assert server.take_report("shot-under-test") is None


def test_the_capture_server_keeps_no_copy_of_the_archive(seeded):
    # The report loads no image from the archive any more: the copy of it
    # the capture server used to answer under /__capture__/ is gone.
    server, _ = seeded
    mirror = "/__capture__/web.archive.org/web/20200101000000im_/https://www.acme-industries.example"
    assert server.request("GET", mirror + "/static/brand/favicon-32.png")[0] == 404


# --- nothing leaves -----------------------------------------------------------

def test_the_guard_refuses_an_outbound_connection(seeded, tool, network_guard):
    server, _ = seeded
    offline, _ = tool
    before = len(server.guard.blocked)
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        with pytest.raises(offline.OutboundBlocked, match=r"connect to 192\.0\.2\.1:443"):
            sock.connect(("192.0.2.1", 443))
    with pytest.raises(offline.OutboundBlocked, match=r"resolve guard-probe\.invalid"):
        socket.getaddrinfo("guard-probe.invalid", 443)
    assert server.guard.blocked[before:] == ["connect to 192.0.2.1:443", "resolve guard-probe.invalid:443"]
    # Refused by the tool's guard before the suite's own one saw anything.
    assert network_guard == []


def test_seeding_never_reached_for_the_network(seeded):
    server, _ = seeded
    seeding = [attempt for attempt in server.guard.blocked
               if "192.0.2.1" not in attempt and "guard-probe.invalid" not in attempt]
    assert seeding == []
