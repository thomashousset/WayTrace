"""A report outside the page: printed, it says what narrows it; saved as a file,
it offers nothing that needs the server."""
import json
import re
from pathlib import Path

from tests.node_page import FRONTEND, PAGE, needs_node, page, run_node

CSS = (Path(__file__).resolve().parents[2] / "frontend" / "styles.css").read_text(encoding="utf-8")


def test_a_printed_report_keeps_the_search_and_the_filters():
    paper = CSS[CSS.index("@media print"):]
    hidden = re.search(r"\.navbar > :not\(\.nav-brand\), \.results-actions.*?\{ display: none", paper, re.S).group(0)
    assert not re.search(r"\.rp-query\s*,|\.rq-tokens|#r2-tokens", hidden)
    assert ".r2-search:has(#r2-filter:placeholder-shown)" in hidden, "an empty field says nothing on paper"
    assert ".scrub-empty" in hidden
    # How to press the bars does nothing on paper; what the drawing is stays.
    assert ".st-head p:has(.if-mouse)" in hidden and not re.search(r"\.st-head p\s*,", hidden)


def test_a_saved_report_has_no_search_of_the_pages():
    assert re.search(r"body\.wt-export #r2-vbtn-text \{ display: none; \}", CSS)


@needs_node
def test_the_arrows_pass_over_the_view_a_saved_report_lacks():
    job = {"url_id": "u1", "domain": "a.example", "status": "completed", "created_at": "2026-12-22T03:00:00", "meta": {"pages_scraped": 1},
           "results": {"emails": [{"value": "a@a.example", "first_seen": "2010-01", "last_seen": "2010-01", "occurrences": 1}], "highlights": []}}
    # The arrows move the focus from tab to tab; the view stays the one open.
    walk = """const seen = []; for (const v of ['cats', 'cards', 'text', 'changes', 'urls', 'activity', 'marks']) page.el('r2-vbtn-' + v).focus = () => seen.push(v);
      let at = 'cats'; for (let i = 0; i < 7; i++) { page.run('report2ViewKey')({ key: 'ArrowRight', target: page.el('r2-vbtn-' + at), preventDefault() {} }); at = seen[seen.length - 1]; }
      out = seen.concat(page.run('report2State.view'));"""
    assert page(walk, job) == ["cards", "text", "changes", "urls", "activity", "marks", "cats", "cats"]
    head = "const page = require(%r).load(%r, { preload: %s });\nlet out;\npage.run('renderPublicScan(window.__WAYTRACE_PRELOAD__)');\n"
    out = run_node(head % (str(PAGE), str(FRONTEND / "app.js"), json.dumps(job)) + walk + "\npage.done(out);")
    assert out == ["cards", "urls", "activity", "marks", "cats", "cards", "urls", "cats"]
