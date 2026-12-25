"""A running scan shows its first values, masked as the report will be.

The page of a running scan only counted findings per category. It now gets
the first few values of each category, computed on a copy of the scan's
accumulator by the same finalize_accum as the report: a URL password is
masked, personal categories stay out unless asked for, and the scan's own
accumulator is left as it was.
"""
import copy
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from routers import public as public_router
from routers.scan import _LIVE_PREVIEW_MAX_CHARS, _LIVE_PREVIEW_PER_CAT, _live_preview
from services.extractor import new_accum, process_page

_HTML = """<html><head><title>Acme</title></head><body>
<a href="mailto:alice@acme.example">a</a> <a href="mailto:bob@acme.example">b</a>
<a href="mailto:carol@acme.example">c</a> <a href="mailto:dave@acme.example">d</a>
<a href="https://admin:hunter2secret@files.partner-site.example/drop/">files</a>
<p>%s</p></body></html>"""


def _accum():
    accum = new_accum()
    page = {"timestamp": "20190101000000", "url": "http://acme.example/",
            "html": _HTML % ("x" * 2000), "status": 200}
    process_page(page, "acme.example", accum, None, {})
    return accum


def test_the_preview_leaves_the_scan_accumulator_alone():
    accum = _accum()
    before = copy.deepcopy(accum)
    _live_preview(accum, None)
    assert accum == before


def test_a_few_plain_values_per_category():
    out = _live_preview(_accum(), None)
    emails = out["emails"]
    assert emails["n"] == 4
    assert len(emails["top"]) == _LIVE_PREVIEW_PER_CAT
    for cat in out.values():
        for item in cat["top"]:
            for v in item.values():
                assert v is None or isinstance(v, (str, int, float, bool))
                assert not isinstance(v, str) or len(v) <= _LIVE_PREVIEW_MAX_CHARS


def test_a_url_password_is_masked_as_in_the_report():
    accum = _accum()
    # The scan did find it: the accumulator holds the password in the clear.
    assert "hunter2secret" in repr(accum)
    out = _live_preview(accum, None)
    assert "url_credentials" in out
    assert "hunter2secret" not in repr(out)


def test_categories_left_out_stay_out():
    out = _live_preview(_accum(), ["emails"])
    assert set(out) <= {"emails"}


def test_the_running_job_carries_it():
    live = {"url_id": "u1", "domain": "acme.example", "status": "queued", "created_at": "2026-12-22T05:00:00Z",
            "id": "j1", "live_preview": {"emails": {"n": 1, "top": [{"value": "a@acme.example"}]}}}
    payload = public_router._live_to_payload(live)
    assert payload["live_preview"] == live["live_preview"]
