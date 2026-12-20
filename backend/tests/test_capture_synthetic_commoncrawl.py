"""The capture tool's synthetic archive also holds a Common Crawl of its main site.

So that the tool can photograph an instance with COMMONCRAWL_ENABLED on, the
synthetic archive (tools/capture/synthetic.py) answers in the shapes the
backend reads: an index result as commoncrawl.read_index returns it, and WARC
records cc_fetch turns into pages. Checked here against the backend's own
readers, so the two cannot drift apart.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

from services import cc_fetch, commoncrawl
from services.warc import parse_warc_record

TOOL = Path(__file__).resolve().parents[2] / "tools" / "capture"


@pytest.fixture(scope="module")
def synthetic():
    sys.path.insert(0, str(TOOL))
    try:
        import synthetic as module
        yield module
    finally:
        sys.path.remove(str(TOOL))


def test_the_second_archive_is_thin_and_the_same_on_every_call(synthetic):
    first, second = synthetic.cc_index(synthetic.DOMAIN), synthetic.cc_index(synthetic.DOMAIN)
    assert first == second
    rows = first["snapshots"]
    assert 20 < len(rows) < len(synthetic.index(synthetic.DOMAIN)) / 3
    years = {r["timestamp"][:4] for r in rows}
    assert min(years) == "2014" and len(years) >= 8
    assert synthetic.cc_index("nobody-declared-this.example")["snapshots"] == []
    assert [c["id"] for c in commoncrawl.clean_collinfo(synthetic.cc_crawls())][0].startswith("CC-MAIN-2025-")


def test_its_rows_and_records_pass_the_backend_readers(synthetic):
    rows = synthetic.cc_index(synthetic.DOMAIN)["snapshots"]
    assert all(commoncrawl.is_cc_usable(r, synthetic.DOMAIN) for r in rows)
    for row in rows[:: max(1, len(rows) // 12)]:
        gz = synthetic.cc_record(row["filename"], row["offset"], row["length"])
        rec = parse_warc_record(gz, 10 * 1024 * 1024)
        assert rec.target_uri == row["url"] and rec.date == row["timestamp"] and rec.truncated is None
        page = cc_fetch.page_from_record(row, gz)
        assert page["html"] and page["source"] == "commoncrawl", page.get("error")
        assert page["source_url"].startswith(f"{commoncrawl.INDEX_ORIGIN}/{row['crawl']}-index?url=")
    assert synthetic.cc_record("crawl-data/none.warc.gz", 0, 10) is None
