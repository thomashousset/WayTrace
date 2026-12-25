"""The report says when part of the pages was downloaded but never analysed.

A scan that reaches its time limit during the extraction now saves what it
has instead of being lost: the pages it had no time for are counted in the
scan's meta (pages_unextracted, truncation_reason "extract_budget"). The
report header showed nothing of it, and its sentence counted those pages
among the ones "retrieved and analysed".

These read app.js as text, like the other frontend tests here.
"""
import inspect
import re
from pathlib import Path

from routers import scan

FRONTEND = Path(__file__).resolve().parents[2] / "frontend"
APP = (FRONTEND / "app.js").read_text(encoding="utf-8")
CSS = (FRONTEND / "styles.css").read_text(encoding="utf-8")


def _fn(name: str) -> str:
    start = APP.index(f"function {name}(")
    return APP[start:APP.index("\n}\n", start)]


HEADER = _fn("renderResultsHeader")


def test_the_header_reads_the_field_the_pipeline_writes():
    pipeline = inspect.getsource(scan._scan_pipeline)
    assert '"pages_unextracted": pages_unextracted,' in pipeline
    assert 'truncation_reason = "extract_budget"' in pipeline
    assert "const unread = m.pages_unextracted || 0;" in HEADER


def test_the_line_exists_in_english_and_in_french():
    note = HEADER[HEADER.index("const unreadNote ="):HEADER.index("el.innerHTML =")]
    assert "LANG === 'fr'" in note
    assert "Partial report: the scan reached its time limit" in note
    assert "Rapport partiel : le scan a atteint sa limite de durée" in note
    # Both say how many pages, out of how many, and that nothing of them is
    # in the report.
    assert note.count("<b>${n(unread)}</b>") == 2 and note.count("<b>${n(got)}</b>") == 2
    assert "is in this report" in note and "ne figure dans ce rapport" in note
    assert "—" not in note               # house style: no em dashes


def test_it_is_only_shown_when_pages_were_left_out():
    assert "const unreadNote = !unread ? '' :" in HEADER
    assert "(unreadNote ? `<div class=\"rm-explain\">${unreadNote}</div>` : '')" in HEADER


def test_it_is_plain_text_in_a_class_the_stylesheet_already_has():
    assert re.search(r"\.rm-explain\b", CSS)
    note = HEADER[HEADER.index("const unreadNote ="):HEADER.index("el.innerHTML =")]
    # No new markup: figures in bold, like the lines around it.
    assert set(re.findall(r"</?([a-z]+)", note)) == {"b"}


def test_the_denominator_is_never_smaller_than_the_pages_left_out():
    assert "const got = Math.max(scr || 0, unread);" in HEADER
