"""My scans: rows that are links, a failure that says so, and more than 50.

- A row was a div with a click handler: no keyboard, no new tab (UX-49).
- A failure to load the list read "No scans yet" (UX-48).
- The list stopped at 50 without a word, although the server pages with
  before / next_before and filters with q (UX-51).
"""
import re
from pathlib import Path

FRONTEND = Path(__file__).resolve().parents[2] / "frontend"
APP = (FRONTEND / "app.js").read_text(encoding="utf-8")
CSS = (FRONTEND / "styles.css").read_text(encoding="utf-8")


def _fn(name: str) -> str:
    m = re.search(r"^(?:async )?function " + re.escape(name) + r"\(", APP, re.M)
    return APP[m.start():APP.index("\n}\n", m.start())]


def test_a_row_is_a_link_stretched_over_it():
    row = _fn("_histRow")
    assert '<a class="row-link" href="#/s/${uid}">' in row and "onclick" not in row
    assert re.search(r"\.row-link::after \{ content: \"\"; position: absolute; inset: 0; \}", CSS)
    # What can be pressed on the line stays above the link.
    assert re.search(r"\.hist-t \.c-act > \* \{ position: relative; z-index: 1; \}", CSS)


def test_a_failure_to_load_is_not_an_empty_history():
    body = _fn("renderMyScans")
    # The last "No scans yet.": the hosted build answers its accounts first.
    assert body.index("if (!await _histFetch(false))") < body.rindex("No scans yet.")
    assert "hist.error" in body and "renderMyScans()" in body


def test_the_server_pages_and_filters():
    fetch = _fn("_histFetch")
    assert "'/api/local-scans?'" in fetch
    assert "p.set('q', _hist.q)" in fetch and "p.set('before', _hist.next)" in fetch
    assert "d.next_before" in fetch
    # A slow answer to an older filter does not overwrite a newer one.
    assert "seq !== _hist.seq" in fetch
    assert "hist.older" in _fn("_histDraw")
