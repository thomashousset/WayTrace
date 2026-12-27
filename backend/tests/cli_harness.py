"""The command line, run against the synthetic archive of tools/capture.

Two ways, both offline:

  * in this process: install() swaps the three functions through which a scan
    reaches archive.org (capture index, page download, favicons) for the
    synthetic archive's doubles, points the settings at a scratch database,
    and gives the scan a job store of its own; run() calls waytrace.main().
  * in a child process, for what needs a real signal: child() starts the
    command with the same doubles, or with the real scraper talking to a fake
    HTTP session that serves the synthetic pages, and the network guard of
    the capture tool, which makes the child exit with 99 if anything tried to
    leave the machine.
"""
from __future__ import annotations

import io
import os
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
TOOL = REPO / "tools" / "capture"
BACKEND = REPO / "backend"


def capture_modules():
    if str(TOOL) not in sys.path:
        sys.path.insert(0, str(TOOL))
    import offline
    import synthetic
    return offline, synthetic


def install(monkeypatch, tmp_path, stall_at: int = 30):
    """The synthetic archive in place of archive.org, a scratch database, a
    fresh job store. Every setting is put back after the test, the values a
    scan applies from the Settings page included."""
    offline, synthetic = capture_modules()
    import db
    import store as store_module
    import waytrace
    from config import Settings, settings
    from routers import scan
    from services import cdx, favicon_hash, identity, scraper

    for name in Settings.model_fields:
        monkeypatch.setattr(settings, name, getattr(settings, name))
    monkeypatch.setattr(settings, "database_url", str(tmp_path / "waytrace.db"))
    monkeypatch.setattr(db, "_db_path", db._db_path)
    fresh = store_module.JobStore()
    for module in (store_module, scan, scraper):
        monkeypatch.setattr(module, "store", fresh)
    index, download, favicons = offline._make_doubles(stall_at)
    # The scraper's own function, for the tests that run the real download.
    calls = {"index": 0, "real_scrape": scraper.scrape_snapshots}

    async def counted_index(domain, **options):
        calls["index"] += 1
        return await index(domain, **options)

    for module in (cdx, scan):
        monkeypatch.setattr(module, "fetch_cdx_snapshots", counted_index)
    for module in (scraper, scan):
        monkeypatch.setattr(module, "scrape_snapshots", download)
    for module in (favicon_hash, scan):
        monkeypatch.setattr(module, "hash_favicons", keep_sources(favicons))
    monkeypatch.setattr(waytrace, "_busy", {"now": False})
    identity.reset_state_for_tests()
    return synthetic, calls


def keep_sources(hash_favicons):
    """The capture tool's favicon double, with whatever it does to source_url
    undone. It used to point it at the capture server's own copy of the
    archive, for the screenshots; it no longer does, and a report keeps its
    Wayback addresses either way."""
    async def hashed(favicons, domain):
        sources = [item.get("source_url") for item in favicons]
        try:
            return await hash_favicons(favicons, domain)
        finally:
            for item, source in zip(favicons, sources):
                if source is not None:
                    item["source_url"] = source
    return hashed


def run(*argv, stdin: bytes | None = None, monkeypatch=None):
    """waytrace.main(argv): (exit status, stdout bytes, stderr text)."""
    import waytrace
    if stdin is not None and monkeypatch is not None:
        class _Stdin:
            buffer = io.BytesIO(stdin)
        monkeypatch.setattr(sys, "stdin", _Stdin())
    out, err = io.BytesIO(), io.StringIO()
    code = waytrace.main([str(a) for a in argv], stdout=out, stderr=err, setup_logging=False)
    return code, out.getvalue(), err.getvalue()


def synthetic_plan(synthetic):
    """A FakeArchive plan that answers a Wayback page request with the
    synthetic archive's page, or a 404 where the archive has none."""
    import re

    from tests.fake_archive import FakeResponse

    pattern = re.compile(r"^https://web\.archive\.org/web/([0-9]{14})id_/(.+)$")

    def plan(number, url):
        m = pattern.match(url)
        page = synthetic.page(m.group(2), m.group(1)) if m else {"html": None}
        if page.get("html") is None:
            return FakeResponse(404, body=b"not archived")
        return FakeResponse(200, headers={"Content-Type": "text/html; charset=utf-8"},
                            body=page["html"].encode("utf-8"))

    return plan


_CHILD = r'''
import os, sys
sys.path.insert(0, {backend!r})
sys.path.insert(0, {tool!r})
import offline
guard = offline.NetworkGuard()
guard.install()
from routers import scan
from services import cdx, favicon_hash, scraper
index, download, favicons = offline._make_doubles(int(os.environ.get("WT_STALL", "30")))
from tests.cli_harness import keep_sources
cdx.fetch_cdx_snapshots = scan.fetch_cdx_snapshots = index
favicon_hash.hash_favicons = scan.hash_favicons = keep_sources(favicons)
if os.environ.get("WT_REAL_SCRAPER"):
    # The real scraper, governor and pauses included, against a session that
    # serves the synthetic pages slowly enough to be interrupted.
    import synthetic
    from tests.fake_archive import FakeArchive
    from tests.cli_harness import synthetic_plan
    class _Patch:
        def setattr(self, obj, name, value):
            setattr(obj, name, value)
    FakeArchive(synthetic_plan(synthetic), latency=float(os.environ.get("WT_LATENCY", "0.3"))).install(_Patch(), scraper)
else:
    scraper.scrape_snapshots = scan.scrape_snapshots = download
import waytrace
code = waytrace.main(sys.argv[1:])
if guard.blocked:
    print("network attempts: " + "; ".join(guard.blocked), file=sys.stderr)
    code = 99
sys.exit(code)
'''


def child(tmp_path, *argv, real_scraper: bool = False, env: dict | None = None,
          append: bool = False) -> subprocess.Popen:
    """The command in a child process, offline, on a scratch database in
    tmp_path. stderr is a pipe (text), stdout goes to tmp_path/stdout
    (added to, as >> does, with append)."""
    script = tmp_path / "child.py"
    script.write_text(_CHILD.format(backend=str(BACKEND), tool=str(TOOL)))
    environ = {k: v for k, v in os.environ.items() if not k.upper().endswith("_PROXY")}
    environ.update({
        "DATABASE_URL": str(tmp_path / "waytrace.db"),
        "CDX_CACHE_DIR": str(tmp_path / "cdx-cache"),
        "LOG_DIR": str(tmp_path / "logs"),
        "PYTHONPATH": str(BACKEND),
        "PYTHONUNBUFFERED": "1",
    })
    if real_scraper:
        environ["WT_REAL_SCRAPER"] = "1"
    environ.update(env or {})
    stdout = open(tmp_path / "stdout", "ab" if append else "wb")
    return subprocess.Popen([sys.executable, str(script), *map(str, argv)], cwd=str(tmp_path),
                            stdout=stdout, stderr=subprocess.PIPE, text=True, env=environ)
