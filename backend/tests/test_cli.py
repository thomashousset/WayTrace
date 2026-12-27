"""The command line (backend/waytrace.py), end to end, on the synthetic archive.

Every scan here runs the server's pipeline for real: the job store, run_scan,
the selection, the extraction, the save. Only the three functions that reach
archive.org are the synthetic archive's doubles (tests/cli_harness.py), or,
where the download itself matters, the real scraper talks to a fake HTTP
session. The network guard of conftest.py fails a test that tries to leave.
"""
import asyncio
import sys
from pathlib import Path
import json
import re
import signal
import sqlite3
import time
from datetime import datetime, timedelta, timezone

import pytest

from tests.cli_harness import child, install, run, synthetic_plan

ACME = "acme-industries.example"


@pytest.fixture
def archive(monkeypatch, tmp_path):
    synthetic, calls = install(monkeypatch, tmp_path)
    yield synthetic, calls, tmp_path
    from services import runtime_config
    runtime_config.reset_state_for_tests()


def _lines(data: bytes) -> list[dict]:
    text = data.decode("utf-8")
    assert text.endswith("\n")
    return [json.loads(line) for line in text.splitlines()]


def _rows(db_path, sql, *params):
    con = sqlite3.connect(str(db_path))
    try:
        return con.execute(sql, params).fetchall()
    finally:
        con.close()


# --- scan --------------------------------------------------------------------

def test_scan_writes_json_lines_on_stdout_and_progress_on_stderr(archive):
    _, _, tmp = archive
    code, out, err = run("scan", ACME, "--cap", "40")
    assert code == 0, err
    records = _lines(out)
    head, findings = records[0], records[1:]
    assert head["record"] == "scan" and head["schema_version"] == 1
    assert head["domain"] == ACME and head["status"] == "completed"
    assert head["snapshots_selected"] == 40 and head["findings"] == len(findings) > 50
    assert all(r["record"] == "finding" and r["domain"] == ACME for r in findings)
    assert {"emails", "subdomains", "api_keys"} <= {r["category"] for r in findings}
    # Progress and data never mix: no record on stderr, no progress on stdout.
    assert "Done in" in err and '"record"' not in err
    assert b"[0:" not in out and b"Done in" not in out
    saved = _rows(tmp / "waytrace.db", "SELECT url_id, status FROM jobs")
    assert saved == [(head["url_id"], "completed")]


@pytest.mark.parametrize("name,check", [
    ("report.json", lambda data: json.loads(data)["tool"] == "WayTrace"),
    ("report.jsonl", lambda data: json.loads(data.splitlines()[0])["record"] == "scan"),
    ("report.csv", lambda data: data.startswith(b"category,value,first_seen,last_seen,occurrences,source")),
    ("report.html", lambda data: b"__WAYTRACE_PRELOAD__" in data and data.lstrip()[:15].lower().startswith(b"<!doctype")),
])
def test_the_format_follows_the_file_name(archive, name, check):
    _, _, tmp = archive
    target = tmp / name
    code, out, err = run("scan", ACME, "--cap", "20", "-o", target)
    assert code == 0, err
    assert out == b""
    assert check(target.read_bytes())
    assert not list(tmp.glob(f".{name}.*.part")), "the partial file was left behind"


def test_a_recent_scan_is_reused_unless_forced(archive):
    _, calls, _ = archive
    code, first, _ = run("scan", ACME, "--cap", "20", "-f", "json")
    assert code == 0
    sent = calls["index"]
    code, again, err = run("scan", ACME, "--cap", "20", "-f", "json")
    assert code == 0 and "Reusing the scan" in err and "--force" in err
    assert "other options" not in err
    assert calls["index"] == sent, "a reused scan asked archive.org for the index again"
    assert json.loads(again)["url_id"] == json.loads(first)["url_id"]
    code, forced, _ = run("scan", ACME, "--cap", "20", "-f", "json", "--force")
    assert code == 0 and calls["index"] == sent + 1
    assert json.loads(forced)["url_id"] != json.loads(first)["url_id"]
    # Asked with other options: still handed back, as the server does, and said so.
    code, other, err = run("scan", ACME, "--depth", "full", "-f", "json")
    assert code == 0 and calls["index"] == sent + 1
    assert json.loads(other)["url_id"] == json.loads(forced)["url_id"]
    assert "other options than these" in err and "--force" in err


def test_no_save_writes_nothing_to_the_database_and_keeps_the_instance_id(archive, monkeypatch):
    _, _, tmp = archive
    import db
    from routers import scan
    from services import identity
    whole, agents = scan.scrape_snapshots, []

    async def download(*args, **kwargs):
        # What the real scraper puts in its User-Agent header.
        agents.append(await identity.current_user_agent())
        return await whole(*args, **kwargs)
    monkeypatch.setattr(scan, "scrape_snapshots", download)

    async def seed():
        await db.init_db(str(tmp / "waytrace.db"))
        await db.set_app_state("instance_id", "abcd1234")
    asyncio.run(seed())
    before = _rows(tmp / "waytrace.db", "SELECT COUNT(*) FROM jobs")
    identity.reset_state_for_tests()
    code, out, err = run("scan", ACME, "--cap", "20", "--no-save", "-f", "json")
    assert code == 0, err
    report = json.loads(out)
    assert report["url_id"] is None and report["results"]["emails"]
    assert _rows(tmp / "waytrace.db", "SELECT COUNT(*) FROM jobs") == before == [(0,)]
    assert _rows(tmp / "waytrace.db", "SELECT COUNT(*) FROM archive_events") == [(0,)]
    # archive.org sees the instance it knows, not a new one.
    assert agents and "id:abcd1234" in agents[0]


def test_no_save_on_a_machine_without_a_database_creates_none(archive):
    _, _, tmp = archive
    code, out, _ = run("scan", ACME, "--cap", "10", "--no-save")
    assert code == 0 and _lines(out)[0]["url_id"] is None
    assert not (tmp / "waytrace.db").exists()


@pytest.mark.parametrize("domain,status,words", [
    ("walled-garden.example", 4, "refuses access"),
    ("slow-index.example", 5, "did not answer"),
])
def test_exit_status_when_archive_org_refuses_or_does_not_answer(archive, domain, status, words):
    code, out, err = run("scan", domain)
    assert code == status
    assert out == b""
    assert words in err


@pytest.mark.parametrize("argv,words", [
    (["scan", "not a domain"], "Invalid domain"),
    (["scan", "192.0.2.1"], "IP addresses"),
    (["scan", ACME, "--from", "2020/01"], "YYYY-MM"),
    (["scan", ACME, "--from", "2021-01", "--to", "2020-01"], "error: the date range ends before it starts"),
    (["scan", ACME, "--category", "emails", "--category", "nope"], "unknown categories: nope"),
    (["scan", ACME, "--include-subdomain", "shop.elsewhere.example"], "not acme-industries.example"),
    (["scan", ACME, "-o", "/nonexistent-dir/report.jsonl"], "does not exist"),
    (["scan", ACME, "--cap", "0"], "cap"),
])
def test_invalid_input_exits_2_before_anything_is_asked(archive, argv, words):
    _, calls, tmp = archive
    code, out, err = run(*argv)
    assert code == 2, err
    assert words in err
    assert out == b"" and calls["index"] == 0
    assert not (tmp / "waytrace.db").exists() or not _rows(tmp / "waytrace.db", "SELECT * FROM jobs")


def test_a_scan_that_would_search_no_category_is_refused(archive, monkeypatch):
    """The whole scan ran and said "0 findings", where nothing was looked for."""
    _, calls, tmp = archive
    from config import settings
    monkeypatch.setattr(settings, "personal_data_categories", False)
    code, out, err = run("scan", ACME, "--cap", "20", "--category", "usernames")
    assert code == 2, err
    assert "usernames (switched off on this instance" in err and "PERSONAL_DATA_CATEGORIES=1" in err
    # A name in DEFAULT_CATEGORIES that is no category.
    monkeypatch.setattr(settings, "default_categories", ["email"])
    code, out2, err = run("scan", ACME, "--cap", "20")
    assert code == 2, err
    assert "email (in DEFAULT_CATEGORIES, not a category" in err
    assert out == out2 == b"" and calls["index"] == 0
    assert not (tmp / "waytrace.db").exists() or not _rows(tmp / "waytrace.db", "SELECT * FROM jobs")


def test_the_categories_left_out_are_named(archive, monkeypatch):
    from config import settings
    monkeypatch.setattr(settings, "personal_data_categories", False)
    code, out, err = run("scan", ACME, "--cap", "20", "--category", "emails", "--category", "usernames",
                         "-f", "json")
    assert code == 0, err
    assert "warning: not searched: usernames (switched off" in err
    assert json.loads(out)["meta"]["categories_searched"] == ["emails"]


def test_a_usage_error_exits_2(archive):
    with pytest.raises(SystemExit) as exc:
        run("scan", ACME, "--depth", "deep")
    assert exc.value.code == 2


def test_a_partial_scan_is_written_and_exits_3(archive, monkeypatch):
    synthetic, _, tmp = archive
    from routers import scan
    whole = scan.scrape_snapshots

    async def short(snapshots, job_id, on_page=None, stats=None, deadline=None):
        # The download stops at its budget halfway through the selection.
        pages = await whole(snapshots[: len(snapshots) // 2], job_id, on_page=on_page, stats=stats)
        stats["budget_exhausted"] = True
        return pages
    monkeypatch.setattr(scan, "scrape_snapshots", short)
    code, out, err = run("scan", ACME, "--cap", "40", "-o", tmp / "partial.jsonl")
    assert code == 3, err
    head = _lines((tmp / "partial.jsonl").read_bytes())[0]
    assert head["truncated"] is True and head["truncation_reason"] == "scrape_budget"
    assert head["limits"][0] == "scrape_budget" and head["coverage"] == 0.5
    assert "Partial report" in err


def test_a_scan_cut_short_by_refusals_says_how_many_pages_were_read(archive, monkeypatch):
    """The refused pages count as attempted, asked for or not: the line said
    40 of 40 selected pages were downloaded for six read."""
    _, _, tmp = archive
    from routers import scan
    whole = scan.scrape_snapshots

    async def refused(snapshots, job_id, on_page=None, stats=None, deadline=None):
        read = await whole(snapshots[:6], job_id, on_page=on_page, stats=stats)
        return read + [{"timestamp": s["timestamp"], "url": s["url"], "html": None, "error": "blocked"}
                       for s in snapshots[6:]]
    monkeypatch.setattr(scan, "scrape_snapshots", refused)
    code, out, err = run("scan", ACME, "--cap", "40", "-o", tmp / "partial.jsonl")
    assert code == 3, err
    head = _lines((tmp / "partial.jsonl").read_bytes())[0]
    read = head["pages_scraped"]
    assert 0 < read <= 6 and head["pages_attempted"] == 40
    assert f"Partial report: {read} of 40 selected pages were read" in err


def test_a_network_that_reaches_nothing_exits_5():
    import waytrace
    failure = waytrace._failure_from_meta({"error": "network_unreachable"})
    assert isinstance(failure, waytrace.ArchiveUnavailable) and failure.exit_code == 5


@pytest.mark.parametrize("kind,said", [
    ("conn_refused", "refused a connection from this machine"),
    ("http_block", "refused several pages in a row to this machine"),
])
def test_a_refusal_the_server_met_recently_holds_the_command_back(archive, kind, said):
    _, calls, tmp = archive
    import db

    async def seed():
        await db.init_db(str(tmp / "waytrace.db"))
        conn = await db.get_db()
        at = (datetime.now(timezone.utc) - timedelta(minutes=3)).strftime("%Y-%m-%dT%H:%M:%S")
        await conn.execute("INSERT INTO archive_events (occurred_at, endpoint, kind) VALUES (?, 'replay', ?)", (at, kind))
        await conn.commit()
        await conn.close()
    asyncio.run(seed())
    code, out, err = run("scan", ACME, "--cap", "10")
    assert code == 5 and out == b""
    assert said in err and "Try again after" in err
    assert calls["index"] == 0
    code, _, err = run("preflight", ACME)
    assert code == 5 and calls["index"] == 0


def test_the_settings_saved_on_the_settings_page_apply(archive):
    _, _, tmp = archive
    import db
    from config import settings

    async def seed():
        await db.init_db(str(tmp / "waytrace.db"))
        await db.set_app_state("cfg_overrides", json.dumps({"archive_rate_per_minute": 30, "scrape_delay_min": 2.0}))
    asyncio.run(seed())
    assert settings.archive_rate_per_minute != 30
    code, _, err = run("scan", ACME, "--cap", "10", "--no-save")
    assert code == 0, err
    assert settings.archive_rate_per_minute == 30 and settings.scrape_delay_min == 2.0


def test_no_option_can_make_a_scan_faster():
    """The rule of the command line: what governs the load on archive.org
    (rate, concurrency, delays, retries, timeouts, ceilings) is a setting of
    the instance, never an option. A new option must be added here, on
    purpose."""
    import waytrace
    parser = waytrace._parser()
    sub = next(a for a in parser._actions if a.dest == "command")
    allowed = {
        "scan": {"-h", "--help", "-v", "--verbose", "-q", "--quiet", "--no-progress", "--depth", "--from", "--to",
                 "--cap", "--include-subdomain", "--exclude-subdomain", "--exclude-keyword", "--site-files", "--category",
                 "-o", "--output", "-f", "--format", "--force", "--no-save", "--keep-partial"},
        "preflight": {"-h", "--help", "-v", "--verbose", "-q", "--quiet", "--no-progress", "--depth", "--from",
                      "--to", "--cap", "--include-subdomain", "--exclude-subdomain", "--exclude-keyword", "--site-files",
                      "--format"},
    }
    for name, expected in allowed.items():
        options = {o for a in sub.choices[name]._actions for o in a.option_strings}
        assert options == expected, f"{name}: {sorted(options ^ expected)}"
    assert "rate" not in json.dumps(sorted(allowed["scan"]))


def test_one_scan_at_a_time_in_a_process(archive):
    _, _, tmp = archive
    import waytrace

    async def scenario():
        first = asyncio.create_task(waytrace.scan_domain("northwind-logistics.example"))
        await asyncio.sleep(0.5)
        with pytest.raises(RuntimeError, match="one scan or preflight at a time"):
            await waytrace.scan_domain(ACME)
        first.cancel()
        with pytest.raises(asyncio.CancelledError):
            await first
    asyncio.run(scenario())
    # Cancelled the way the interface cancels: nothing kept.
    assert _rows(tmp / "waytrace.db", "SELECT COUNT(*) FROM jobs") == [(0,)]


def test_a_scan_cancelled_while_its_job_is_written_leaves_nothing(archive, monkeypatch):
    """Cancelled inside store.create_job, its row written and the connection
    still closing (a thread round trip, slow on a loaded machine): the row
    stayed, and the next start of a server on this database restored it and
    ran the whole scan that had been cancelled."""
    _, _, tmp = archive
    import db
    import waytrace
    real = db.save_queued_job

    async def scenario():
        written = asyncio.Event()

        async def save_then_close_slowly(**kw):
            await real(**kw)
            written.set()
            await asyncio.sleep(0.3)
        monkeypatch.setattr(db, "save_queued_job", save_then_close_slowly)
        first = asyncio.create_task(waytrace.scan_domain(ACME))
        await written.wait()
        first.cancel()
        with pytest.raises(asyncio.CancelledError):
            await first
        return await db.load_resumable_jobs()
    assert asyncio.run(scenario()) == []
    assert _rows(tmp / "waytrace.db", "SELECT COUNT(*) FROM jobs") == [(0,)]


def test_a_job_cancelled_before_it_starts_leaves_no_row(archive):
    _, calls, tmp = archive
    import db
    from routers import scan

    async def scenario():
        await db.init_db(str(tmp / "waytrace.db"))
        created = await scan.store.create_job(ACME, client_ip="127.0.0.1")
        await scan.store.cancel_job(created["job_id"])
        await scan.run_scan(created["job_id"])
        return await db.load_resumable_jobs()
    assert asyncio.run(scenario()) == []
    assert _rows(tmp / "waytrace.db", "SELECT COUNT(*) FROM jobs") == [(0,)]
    assert calls["index"] == 0


_TURN_SCRIPT = r"""
import asyncio, sys, time
sys.path.insert(0, sys.argv[1])
from services.archive_lock import archive_turn

async def main(hold):
    told = []
    async with archive_turn(on_wait=lambda holder, lock: told.append(holder)):
        print("in", time.monotonic(), "waited" if told else "free", flush=True)
        await asyncio.sleep(hold)
    print("out", time.monotonic(), flush=True)

asyncio.run(main(float(sys.argv[2])))
"""


def _turn_process(tmp, hold):
    import os
    import subprocess
    script = tmp / "turn.py"
    script.write_text(_TURN_SCRIPT)
    backend = Path(__file__).resolve().parents[1]
    return subprocess.Popen([sys.executable, str(script), str(backend), str(hold)],
                            stdout=subprocess.PIPE, text=True, env=dict(os.environ))


def _times(proc):
    out, _ = proc.communicate(timeout=30)
    return {line.split()[0]: (float(line.split()[1]), line.split()[2:]) for line in out.splitlines()}


def test_two_processes_take_turns(archive):
    """Each process has its own governor: two commands at once, or a command
    and a server, would add their rates up. The second waits for the first, on
    the file lock both take (services/archive_lock.py)."""
    _, _, tmp = archive
    first = _turn_process(tmp, 1.5)
    # The second starts once the first holds the turn, not after a fixed
    # delay: under load the first took longer than that to start, the
    # second got in first, and both saw the lock free.
    held = first.stdout.readline().split()
    assert held[0] == "in"
    second = _turn_process(tmp, 0)
    a = {"in": (float(held[1]), held[2:]), **_times(first)}
    b = _times(second)
    assert b["in"][0] >= a["out"][0]
    assert b["in"][1] == ["waited"] and a["in"][1] == ["free"]


def test_the_command_line_and_the_server_share_the_turn(archive):
    """The server takes the same lock around a scan: run_scan, inside a
    command, shares the command's turn instead of waiting for itself."""
    import waytrace
    from services import archive_lock

    async def scenario():
        async with waytrace._archive_turn(lambda e: None):
            async with archive_lock.archive_turn(wait_seconds=0):
                return True
    assert asyncio.run(scenario())


def _archived_hosts(records) -> set:
    """The hosts of the archived pages the findings were read on."""
    from urllib.parse import urlparse
    return {urlparse(re.sub(r"^https://web\.archive\.org/web/[0-9]+/", "", r["source_url"])).hostname
            for r in records if r.get("source_url")}


def test_a_lock_file_that_cannot_be_opened_is_skipped(archive):
    _, _, tmp = archive
    import os
    import waytrace
    blocked = tmp / ".waytrace-archive.lock"
    blocked.write_text("")
    os.chmod(blocked, 0)
    try:
        async def scenario():
            async with waytrace._archive_turn(lambda e: None):
                return True
        assert asyncio.run(scenario())
    finally:
        os.chmod(blocked, 0o600)


def test_include_subdomain_keeps_only_those_hosts(archive):
    code, out, err = run("scan", ACME, "--include-subdomain", "blog.acme-industries.example", "--cap", "30")
    assert code == 0, err
    assert _archived_hosts(_lines(out)[1:]) == {"blog.acme-industries.example"}
    code, out, err = run("scan", ACME, "--include-subdomain", "*.acme-industries.example",
                         "--exclude-subdomain", "blog.acme-industries.example", "--cap", "30", "--force")
    assert code == 0, err
    hosts = _archived_hosts(_lines(out)[1:])
    assert hosts and "blog.acme-industries.example" not in hosts
    assert all(h.endswith(".acme-industries.example") for h in hosts)


def test_a_host_filter_that_keeps_nothing_is_refused(archive):
    code, out, err = run("scan", ACME, "--include-subdomain", "nowhere.acme-industries.example")
    assert code == 2 and "no HTML capture" in err and out == b""


def _local_server(answer: dict | None):
    """A stand-in for a WayTrace server on a loopback port, answering
    /api/health with `answer`. Returns (base URL, stop)."""
    import http.server
    import threading

    class Health(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            body = json.dumps(answer).encode()
            self.send_response(200 if self.path == "/api/health" else 404)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Health)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    def stop():
        server.shutdown()
        server.server_close()
    return f"http://127.0.0.1:{server.server_address[1]}", stop


@pytest.mark.parametrize("instance,warned", [("someone-else", True), (None, True), ("mine", False)])
def test_a_local_server_working_in_another_database_is_pointed_out(archive, monkeypatch, instance, warned):
    """A server in Docker and a command run from the sources on the host have
    no lock in common (the database in the /data volume, a temporary
    directory of its own): both would send at their full rate. The command
    says so, and goes on: it cannot tell a server that takes turns with it
    through the temporary directory from one that does not."""
    _, _, tmp = archive
    import db
    from services import identity

    async def own():
        await db.init_db(str(tmp / "waytrace.db"))
        return identity.fingerprint(await identity.get_instance_id())
    mine = asyncio.run(own())
    answer = {"status": "ok", "active_jobs": 0, "uptime_seconds": 1.0, "version": "3.0.0"}
    if instance is not None:
        answer["instance"] = mine if instance == "mine" else instance
    url, stop = _local_server(answer)
    monkeypatch.setenv("WAYTRACE_SERVER_URL", url)
    try:
        code, out, err = run("preflight", ACME, "--format", "json")
    finally:
        stop()
    assert code == 0 and json.loads(out)["domain"] == ACME
    assert ("does not work in this command's database" in err) is warned


def test_nothing_is_said_when_no_server_answers(archive, monkeypatch):
    import socket
    with socket.socket() as s:          # a port nothing listens on
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    monkeypatch.setenv("WAYTRACE_SERVER_URL", f"http://127.0.0.1:{port}")
    code, _, err = run("preflight", ACME)
    assert code == 0 and "WayTrace server" not in err


def test_only_a_loopback_server_is_ever_asked():
    import waytrace
    assert waytrace._probe_local_server("http://example.com:8000") is None
    assert waytrace._probe_local_server("file:///etc/passwd") is None


def test_the_health_check_names_the_instance_without_its_id(monkeypatch, tmp_path):
    import db
    from services import identity
    from starlette.testclient import TestClient
    import main

    async def seed():
        await db.init_db(str(tmp_path / "wt.db"))
        identity.reset_state_for_tests()
        return await identity.get_instance_id()
    instance_id = asyncio.run(seed())
    try:
        body = TestClient(main.app).get("/api/health").json()
    finally:
        identity.reset_state_for_tests()
        db._db_path = None
    assert body["instance"] == identity.fingerprint(instance_id)
    assert instance_id not in json.dumps(body)


# --- preflight ---------------------------------------------------------------

def test_preflight_counts_the_pages_the_scan_then_downloads(archive):
    code, out, err = run("preflight", ACME, "--depth", "quick", "--format", "json")
    assert code == 0, err
    found = json.loads(out)
    assert found["domain"] == ACME and found["html_snapshots"] > 1000
    assert found["date_range"] == {"first": "2004-03", "last": "2025-06"}
    assert {"blog.acme-industries.example", "intranet.acme-industries.example"} <= {
        g["subdomain"] for g in found["subdomains"]}
    pages = found["scan"]["pages"]
    assert found["scan"]["minutes_likely"] <= found["scan"]["minutes_at_most"]
    code, out, _ = run("scan", ACME, "--depth", "quick", "--no-save")
    assert code == 0 and _lines(out)[0]["snapshots_selected"] == pages
    code, out, _ = run("preflight", ACME, "--include-subdomain", "blog.acme-industries.example")
    text = out.decode()
    assert code == 0 and "a scan would download" in text and "estimated duration" in text


def test_preflight_says_when_the_instance_ceiling_trims_the_scan(archive, monkeypatch):
    from config import settings
    monkeypatch.setattr(settings, "hosted_snapshot_ceiling", 50)
    code, out, _ = run("preflight", ACME, "--format", "json")
    scan = json.loads(out)["scan"]
    assert code == 0 and scan["pages"] == 50 and scan["trimmed_by_ceiling"] is True
    code, out, _ = run("preflight", ACME, "--cap", "20", "--format", "json")
    scan = json.loads(out)["scan"]
    assert scan["pages"] == 20 and scan["trimmed_by_ceiling"] is False


def test_preflight_downloads_nothing_but_the_index(archive, monkeypatch):
    from routers import scan

    async def no_download(*a, **k):
        raise AssertionError("the preflight downloaded pages")
    monkeypatch.setattr(scan, "scrape_snapshots", no_download)
    code, _, err = run("preflight", ACME)
    assert code == 0, err


def test_preflight_of_a_refused_domain_exits_4(archive):
    code, out, err = run("preflight", "walled-garden.example")
    assert code == 4 and out == b"" and "refuses access" in err


def test_preflight_names_each_kind_of_file_of_the_site(archive):
    code, out, err = run("preflight", ACME, "--site-files")
    [line] = [x for x in out.decode().splitlines() if x.lstrip().startswith("files of the site")]
    assert code == 0, err
    assert "security.txt 2" in line and "ads.txt 2" in line and "scripts" in line
    import waytrace
    said = waytrace._files_line({"files": 0, "by_kind": {}, "candidates": 0, "reason": "none",
                                 "unlisted": ["security", "ads"]})
    assert said == ("none: the index lists no file of the site to read; the index kept here was read before "
                    "security.txt, ads.txt were listed with it")


# --- export ------------------------------------------------------------------

def test_export_converts_a_file_and_a_stored_scan_like_the_api(archive, monkeypatch):
    _, _, tmp = archive
    code, out, _ = run("scan", ACME, "--cap", "30", "-o", tmp / "acme.json")
    assert code == 0
    report = json.loads((tmp / "acme.json").read_text())

    # From the file: the same JSON Lines as the scan would have written.
    code, from_file, _ = run("export", tmp / "acme.json", "--format", "jsonl")
    code2, from_scan, _ = run("scan", ACME, "--cap", "30", "--format", "jsonl")   # reused
    assert code == code2 == 0
    strip = lambda data: [{**r, "exported_at": None} for r in _lines(data)]  # noqa: E731
    assert strip(from_file) == strip(from_scan)

    # From the database, by id: what the API serves.
    from starlette.testclient import TestClient
    import main
    client = TestClient(main.app)
    for fmt in ("csv", "json"):
        code, mine, err = run("export", report["url_id"], "--format", fmt)
        assert code == 0, err
        api = client.get(f"/api/s/{report['url_id']}/export.{fmt}")
        assert api.status_code == 200
        if fmt == "csv":
            assert "\ufeff".encode() + mine == api.content
        else:
            a, b = json.loads(mine), api.json()
            a.pop("exported_at"), b.pop("exported_at")
            assert a == b

    # From stdin.
    code, out, _ = run("export", "-", "--format", "csv", stdin=(tmp / "acme.json").read_bytes(),
                       monkeypatch=monkeypatch)
    assert code == 0 and out.startswith(b"category,value")


def test_export_writes_into_a_named_pipe_and_through_a_link(archive):
    """-o replaced a named pipe with a file, whose reader got nothing, and a
    symbolic link with a file, leaving the one it points to as it was."""
    import os
    import threading
    _, _, tmp = archive
    (tmp / "r.json").write_text('{"domain": "acme-industries.example", "results": {}, "meta": {}}')
    pipe = tmp / "pipe"
    os.mkfifo(pipe)
    got = {}

    def read():
        with open(pipe, "rb") as handle:
            got["data"] = handle.read()
    reader = threading.Thread(target=read, daemon=True)
    reader.start()
    code, _, err = run("export", tmp / "r.json", "-f", "json", "-o", pipe)
    reader.join(10)
    assert code == 0, err
    assert pipe.is_fifo() and json.loads(got["data"])["domain"] == ACME
    real, link = tmp / "real.json", tmp / "link.json"
    real.write_text("old")
    link.symlink_to(real)
    code, _, err = run("export", tmp / "r.json", "-o", link)
    assert code == 0, err
    assert link.is_symlink() and json.loads(real.read_text())["domain"] == ACME
    assert not list(tmp.glob(".*.part"))

    # /dev/stdout led to the file of >>, which was replaced: what it held
    # was lost, and its mode with it.
    (tmp / "stdout").write_text("previous line\n")
    (tmp / "stdout").chmod(0o644)
    proc = child(tmp, "export", tmp / "r.json", "-f", "json", "-o", "/dev/stdout", append=True)
    assert proc.wait(60) == 0, proc.stderr.read()
    proc.stderr.close()
    kept, report = (tmp / "stdout").read_text().split("\n", 1)
    assert kept == "previous line" and json.loads(report)["domain"] == ACME
    assert (tmp / "stdout").stat().st_mode & 0o777 == 0o644


def test_export_reads_a_scan_whose_id_starts_with_a_dash(archive, monkeypatch):
    """Ids are no longer drawn so (services/ids.py), but one saved before is
    still a scan id: argparse used to take it for an option, one scan in 64."""
    import store as store_module
    old_style = "-GAHJeP4bCnRzRFSrHgmENVG"
    monkeypatch.setattr(store_module, "generate_url_id", lambda: old_style)
    code, out, err = run("scan", ACME, "--cap", "10", "--format", "json")
    assert code == 0, err
    assert json.loads(out)["url_id"] == old_style
    for argv in (("export", old_style, "--format", "csv"),
                 ("export", "--format", "csv", old_style),
                 ("export", "-f", "csv", "--", old_style)):
        code, out, err = run(*argv)
        assert code == 0, (argv, err)
        assert out.startswith(b"category,value")


@pytest.mark.parametrize("source,words", [
    ("acme.jsonl", "JSON Lines"),
    ("not-a-report.json", "not a WayTrace report"),
    ("missing.json", "neither a file nor a scan id"),
    ("AAAAAAAAAAAAAAAAAAAAAAAA", "no database"),
])
def test_export_refuses_what_it_cannot_read(archive, source, words):
    _, _, tmp = archive
    (tmp / "acme.jsonl").write_text('{"record":"scan"}\n{"record":"finding"}\n')
    (tmp / "not-a-report.json").write_text('{"hello": 1}')
    code, out, err = run("export", tmp / source if source.endswith((".json", ".jsonl")) else source)
    assert code == 2 and out == b"" and words in err


# --- list, categories, version -----------------------------------------------

def test_list_shows_the_saved_scans(archive):
    code, out, _ = run("list")
    assert code == 0 and b"No scan" in out
    assert run("scan", ACME, "--cap", "10")[0] == 0
    assert run("scan", "walled-garden.example")[0] == 4
    code, out, _ = run("list", "--format", "json")
    rows = {r["domain"]: r for r in json.loads(out)}
    assert {d: r["status"] for d, r in rows.items()} == {"walled-garden.example": "failed", ACME: "completed"}
    assert rows["walled-garden.example"]["error"] == "cdx_refused" and rows[ACME]["findings"] > 0
    code, out, _ = run("list", "--domain", "acme")
    text = out.decode()
    assert code == 0 and ACME in text and "walled-garden" not in text


def test_categories_and_version():
    from services.export_formats import LEVELS
    from services.extractor import ALL_CATEGORIES
    code, out, _ = run("categories", "--format", "json")
    rows = json.loads(out)
    assert code == 0 and [r["category"] for r in rows] == list(ALL_CATEGORIES)
    assert all(r["level"] in LEVELS and r["description"] and r["label"] for r in rows)
    code, out, _ = run("categories")
    assert code == 0 and out.decode().startswith("LEAK (") and "api_keys" in out.decode()
    code, out, _ = run("version", "--format", "json")
    assert code == 0 and json.loads(out)["schema_version"] == 1
    code, out, _ = run("version")
    assert out.decode().startswith("WayTrace ")


def test_ctrl_c_outside_a_scan_is_said_in_a_line(archive, monkeypatch):
    """A preflight interrupted while it waited for the index printed two
    chained tracebacks."""
    import waytrace

    async def interrupted(*args, **kwargs):
        raise KeyboardInterrupt
    monkeypatch.setattr(waytrace, "list_scans", interrupted)
    code, out, err = run("list")
    assert (code, out, err) == (130, b"", "Interrupted.\n")


def test_a_database_that_cannot_be_read_is_said_with_its_path(archive):
    _, _, tmp = archive
    (tmp / "waytrace.db").write_bytes(b"not a database. " * 64)
    code, out, err = run("list")
    assert code == 1 and out == b""
    assert "file is not a database" in err and f"(database: {tmp / 'waytrace.db'})" in err
    assert "Traceback" not in err
    code, _, err = run("list", "-v")
    assert code == 1 and "Traceback" in err


def test_an_output_that_cannot_be_written_is_said_in_a_line(archive):
    import io

    import waytrace
    _, _, tmp = archive
    (tmp / "r.json").write_text('{"domain": "acme-industries.example", "results": {}, "meta": {}}')

    class Full(io.BytesIO):
        def write(self, data):
            raise OSError(28, "No space left on device")
    err = io.StringIO()
    code = waytrace.main(["export", str(tmp / "r.json"), "-f", "json"], stdout=Full(), stderr=err,
                         setup_logging=False)
    assert code == 1 and "No space left on device" in err.getvalue()
    assert "database" not in err.getvalue() and "Traceback" not in err.getvalue()


def test_no_command_prints_the_help(archive):
    code, out, err = run()
    assert code == 2 and "scan" in err and "exit status" in err


# --- the library -------------------------------------------------------------

def test_the_library_returns_the_report_and_reports_progress(archive):
    import waytrace
    events = []
    report = waytrace.scan_domain_sync(ACME, cap=20, on_event=events.append)
    assert report["tool"] == "WayTrace" and report["meta"]["snapshots_analyzed"] == 20
    assert waytrace.report_outcome(report) == "complete"
    kinds = {e["event"] for e in events}
    assert {"started", "done"} <= kinds
    lines = list(waytrace.jsonl_lines(report))
    assert json.loads(lines[0])["findings"] == len(lines) - 1
    with pytest.raises(waytrace.InvalidInput):
        waytrace.scan_domain_sync("nope", cap=5)
    with pytest.raises(waytrace.DomainRefused):
        waytrace.scan_domain_sync("walled-garden.example")


def test_a_stop_keeps_what_was_downloaded(archive, monkeypatch):
    """The real scraper, against a fake session serving the synthetic pages.
    Stopping cancels the downloads still pending, as the scraper does at its
    own deadline; the scan then reads and saves what it has."""
    synthetic, calls, tmp = archive
    import waytrace
    from config import settings
    from routers import scan
    from services import archive_rate, scraper
    from tests.fake_archive import FakeArchive

    for module in (scan, scraper):
        monkeypatch.setattr(module, "scrape_snapshots", calls["real_scrape"])
    monkeypatch.setattr(settings, "scrape_delay_min", 0.0)
    monkeypatch.setattr(settings, "scrape_delay_max", 0.0)

    async def no_wait(max_wait=None):
        return None
    monkeypatch.setattr(archive_rate, "acquire", no_wait)
    plan = synthetic_plan(synthetic)
    stop: dict = {}

    def stopping_plan(number, url):
        if number == 6:
            stop["event"].set()
        return plan(number, url)
    fake = FakeArchive(stopping_plan, latency=0.2).install(monkeypatch, scraper)
    icons = []

    async def no_icon_after_a_stop(favicons, domain):
        icons.append(len(favicons))
        return 0
    monkeypatch.setattr(scan, "hash_favicons", no_icon_after_a_stop)

    events = []

    async def scenario():
        stop["event"] = asyncio.Event()
        return await waytrace.scan_domain(ACME, cap=60, stop=stop["event"], on_event=events.append)
    report = asyncio.run(scenario())
    kinds = [e["event"] for e in events]
    assert "stopping" in kinds and "stop_unavailable" not in kinds
    # The person asked for the requests to end: no favicon is asked for.
    assert icons == []
    meta = report["meta"]
    assert meta["truncated"] is True and meta["truncation_reason"] == "incomplete"
    assert 0 < meta["pages_attempted"] < 60
    assert len(fake.sent) < 30, "the download went on after the stop"
    assert waytrace.report_outcome(report) == "partial"
    assert report["results"]["emails"]
    assert _rows(tmp / "waytrace.db", "SELECT status FROM jobs") == [("completed",)]


# --- signals, in a child process ---------------------------------------------

def _wait_for(proc, text: str, timeout: float = 30) -> str:
    seen = ""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        line = proc.stderr.readline()
        if not line:
            break
        seen += line
        if text in line:
            return seen
    raise AssertionError(f"never saw {text!r} on stderr: {seen}")


@pytest.mark.slow
def test_ctrl_c_cancels_the_scan_and_keeps_nothing(tmp_path):
    proc = child(tmp_path, "scan", "northwind-logistics.example", "-o", tmp_path / "out.jsonl")
    try:
        _wait_for(proc, "Starting scan")
        time.sleep(1.5)     # its download stalls at page 30, for ever
        proc.send_signal(signal.SIGINT)
        rest = proc.communicate(timeout=30)[1]
    finally:
        proc.kill()
    assert proc.returncode == 130, rest
    assert "nothing was kept" in rest
    assert not (tmp_path / "out.jsonl").exists()
    assert _rows(tmp_path / "waytrace.db", "SELECT COUNT(*) FROM jobs") == [(0,)]


@pytest.mark.slow
def test_ctrl_c_with_keep_partial_writes_what_was_read(tmp_path):
    proc = child(tmp_path, "scan", ACME, "--cap", "80", "--keep-partial", "-o", tmp_path / "out.jsonl",
                 real_scraper=True)
    try:
        _wait_for(proc, "Starting scan")
        time.sleep(4)
        proc.send_signal(signal.SIGINT)
        rest = proc.communicate(timeout=60)[1]
    finally:
        proc.kill()
    assert proc.returncode == 130, rest
    assert "Stopping the download" in rest and "Partial report written" in rest
    head = _lines((tmp_path / "out.jsonl").read_bytes())[0]
    assert head["truncated"] is True and head["truncation_reason"] == "incomplete"
    assert 0 < head["pages_attempted"] < 80 and head["findings"] > 0
    assert _rows(tmp_path / "waytrace.db", "SELECT status FROM jobs") == [("completed",)]


@pytest.mark.slow
def test_sigterm_cancels_and_exits_143(tmp_path):
    proc = child(tmp_path, "scan", "northwind-logistics.example")
    try:
        _wait_for(proc, "Starting scan")
        time.sleep(1)
        proc.send_signal(signal.SIGTERM)
        proc.communicate(timeout=30)
    finally:
        proc.kill()
    assert proc.returncode == 143
    assert (tmp_path / "stdout").read_bytes() == b""


def test_the_help_counts_the_categories_of_the_registry():
    """It said 48 when the registry had 70."""
    import waytrace
    from services.extractor import registry
    parser = waytrace._parser()
    count = len(registry.names())
    assert f"{count}\ncategories" in parser.description
    sub = next(a for a in parser._actions if a.dest == "command")
    assert any(a.dest == "categories" and a.help.startswith(f"list the {count} categories")
               for a in sub._choices_actions)


def test_the_help_of_every_command_fits_in_80_columns(monkeypatch):
    """The descriptions were printed whole: lines of up to 348 characters."""
    import waytrace
    monkeypatch.setenv("COLUMNS", "80")
    parser = waytrace._parser()
    sub = next(a for a in parser._actions if a.dest == "command")
    for name, command in [("", parser), *sub.choices.items()]:
        longest = max(command.format_help().splitlines(), key=len)
        assert len(longest) <= 80, (name, longest)
