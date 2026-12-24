"""Build the sample report the application ships: backend/demo/report.json.gz.

    backend/.venv/bin/python tools/demo/build.py          # write it again
    backend/.venv/bin/python tools/demo/build.py --check  # does it still say what the code finds?

The site is the fictitious one of the capture tool (tools/capture/synthetic.py)
and the scans are real ones: the queue, the extractors and the database that
ship, with the archive replaced by that site. Nothing is asked of any network.
Two scans are made, so that the comparison has something to compare: one as it
would have been run in July 2022, when the archive held nothing later, and one
in July 2025. What a run leaves of its own (durations, the day it was made) is
written over, so that the file only changes when what is found does.

Run it again when the extractors or synthetic.py change. The steps of the guide
quote this report, and tests/test_demo_report.py holds them to it.
"""
from __future__ import annotations

import argparse
import base64
import gzip
import json
import sqlite3
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent.parent
OUT = REPO / "backend" / "demo" / "report.json.gz"
sys.path[:0] = [str(REPO / "tools" / "capture"), str(REPO / "backend")]

import offline  # noqa: E402
import synthetic  # noqa: E402

# url_id, the day it is said to have run, the first capture it could not know
SCANS = (
    ("demo-2022", "2022-07-01T09:00:00Z", "2022-07-01T09:04:00Z", "202207"),
    ("demo", "2025-07-01T09:00:00Z", "2025-07-01T09:06:00Z", None),
)
# What a scan writes about its own run, and no reader of a sample needs.
_OF_THE_RUN = ("scan_duration_seconds", "timings", "archive", "connections_opened", "pages_from_cache")


def _until(limit: str | None):
    whole = synthetic.index

    def index(domain: str) -> list[dict]:
        return [row for row in whole(domain) if limit is None or row["timestamp"] < limit]
    return index


def _saved(db: sqlite3.Connection, made: str) -> None:
    """The scan is shown as over a moment before it is in the database."""
    for _ in range(200):
        row = db.execute("SELECT status, meta FROM jobs WHERE url_id = ?", (made,)).fetchone()
        if row and row[0] == "completed" and row[1]:
            return
        time.sleep(0.05)
    raise SystemExit("the scan was never saved")


def _stored(db: sqlite3.Connection, made: str, url_id: str, begun: str, ended: str) -> dict:
    from services import url_inventory
    from services.extractor.captures import table_json

    def one(sql: str):
        row = db.execute(sql, (made,)).fetchone()
        return row[0] if row else None
    meta = json.loads(one("SELECT meta FROM jobs WHERE url_id = ?"))
    for key in _OF_THE_RUN:
        meta.pop(key, None)
    meta["demo"] = True
    return {
        "url_id": url_id, "domain": synthetic.DOMAIN, "created_at": begun, "completed_at": ended,
        "meta": meta,
        "results": json.loads(one("SELECT results FROM jobs WHERE url_id = ?")),
        "captures": json.loads(table_json(one("SELECT data FROM scan_captures WHERE url_id = ?"))),
        "urls": url_inventory.unpack(one("SELECT data FROM scan_urls WHERE url_id = ?")),
        "favicons": [[n, kind, base64.b64encode(data).decode()] for n, kind, data in db.execute(
            "SELECT n, content_type, data FROM scan_favicons WHERE url_id = ? ORDER BY n", (made,))],
        "pages": [list(row) for row in db.execute(
            "SELECT timestamp, url, text FROM scan_pages_fts WHERE url_id = ? ORDER BY rowid", (made,))],
    }


def build() -> bytes:
    """The file, as bytes: gzip of one JSON document."""
    scans = []
    with tempfile.TemporaryDirectory(prefix="waytrace-demo-") as scratch, offline.CaptureServer(scratch) as server:
        server.advance("empty")
        whole = synthetic.index
        try:
            for url_id, begun, ended, limit in SCANS:
                synthetic.index = _until(limit)
                made = server._scan(synthetic.DOMAIN, force=True, site_files=True)
                synthetic.index = whole
                db = sqlite3.connect(Path(scratch) / "waytrace.db")
                try:
                    _saved(db, made)
                    scans.append(_stored(db, made, url_id, begun, ended))
                finally:
                    db.close()
        finally:
            synthetic.index = whole
        if server.guard.blocked:
            raise SystemExit(f"something tried to leave this machine: {server.guard.blocked}")
    text = json.dumps({"format": 1, "scans": scans}, ensure_ascii=False, separators=(",", ":"), sort_keys=False)
    return gzip.compress(text.encode("utf-8"), 9, mtime=0)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="compare with the file that ships, write nothing")
    args = parser.parse_args()
    made = build()
    if args.check:
        same = OUT.exists() and gzip.decompress(OUT.read_bytes()) == gzip.decompress(made)
        print("up to date" if same else "the sample report is not what this code finds: run tools/demo/build.py")
        return 0 if same else 1
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_bytes(made)
    print(f"{OUT.relative_to(REPO)}: {len(made) / 1024:.0f} KB, {len(gzip.decompress(made)) / 1024:.0f} KB unpacked")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
