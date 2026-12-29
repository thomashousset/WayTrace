"""My scans: rows that are links, a failure that says so, and more than 50.

- A row was a div with a click handler: no keyboard, no new tab (UX-49).
- A failure to load the list read "No scans yet" (UX-48).
- The list stopped at 50 without a word, although the server pages with
  before / next_before and filters with q (UX-51).
"""
import json
import re
from pathlib import Path

from tests.node_page import PAGE, needs_node, run_node

FRONTEND = Path(__file__).resolve().parents[2] / "frontend"
APP = (FRONTEND / "app.js").read_text(encoding="utf-8")
CSS = (FRONTEND / "styles.css").read_text(encoding="utf-8")


def _page(body: str) -> dict:
    return run_node(f"const page = require({json.dumps(str(PAGE))}).load({json.dumps(str(FRONTEND / 'app.js'))}, {{}});\n" + body)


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


@needs_node
def test_the_empty_lists_of_the_account_say_it_the_same_way():
    # "Aucun scan pour le moment." beside "Aucun terme pour l'instant."
    out = _page("page.run(\"LANG = 'fr'\"); page.done([page.run(\"t('No scans yet.')\"), page.run(\"t('tm.empty')\")]);")
    assert out == ["Aucun scan pour l'instant.", "Aucun terme pour l'instant."]


def test_the_server_pages_and_filters():
    fetch = _fn("_histFetch")
    assert "'/api/local-scans?'" in fetch
    assert "p.set('q', _hist.q)" in fetch and "p.set('before', _hist.next)" in fetch
    assert "d.next_before" in fetch
    # A slow answer to an older filter does not overwrite a newer one.
    assert "seq !== _hist.seq" in fetch
    assert "hist.older" in _fn("_histDraw")


@needs_node
def test_each_scan_says_the_day_it_is_deleted_and_none_kept_for_good():
    # A scan of the service is kept a week or two, and My scans did not say
    # until when: the report it had cited was gone the week after.
    out = _page(
        "page.run(\"LANG = 'fr'\");"
        "const row = (e) => page.run('_histRow(' + JSON.stringify({ url_id: 'u1', domain: 'acme.example', status: 'completed', "
        "created_at: '2026-12-27T10:50:00Z', expires_at: e }) + ', false, null)');"
        "page.done({ soon: row('2027-01-10T10:50:00'), forever: row('2126-12-03T10:50:00'), none: row(undefined) });")
    assert '<span class="hist-exp">expire le 10 janv. 2027</span>' in out["soon"]
    assert "hist-exp" not in out["forever"] and "hist-exp" not in out["none"]
    assert 'aria-label="Supprimer le scan acme.example du 27 déc. 2026 ' in out["soon"]


def test_an_instance_lists_the_day_each_scan_is_deleted():
    db = (FRONTEND.parent / "backend" / "db.py").read_text(encoding="utf-8")
    fn = db[db.index("async def list_recent_scans("):]
    assert "completed_at, expires_at\"" in fn[:fn.index("FROM jobs")]


def test_my_scans_starts_no_scan_of_its_own():
    # "New scan" and "Run a scan" doubled the field of the bar just above.
    index = (FRONTEND / "index.html").read_text(encoding="utf-8")
    page = index[index.index('<div id="view-history"'):index.index('<div id="view-terms"')]
    assert "hist-new" not in page and 'data-i18n="New scan"' not in page
    body = _fn("renderMyScans")
    empty = body[body.index("if (!_hist.items.length && !q)"):]
    empty = empty[:empty.index("return;")]
    assert "btn" not in empty and "No scans yet." in empty


@needs_node
def test_an_expired_scan_starts_no_scan_of_its_own():
    # "Run a new scan" doubled the field of the bar, as "New scan" did on My
    # scans. An unknown address keeps its way back to the home page.
    out = _page("page.run('renderPublicScanExpired()'); const gone = page.el('public-scan-body').innerHTML;"
                " page.run('renderPublicScanNotFound()'); page.done([gone, page.el('public-scan-body').innerHTML]);")
    assert "pub-end-acts" not in out[0] and "btn" not in out[0] and "kept for a limited time" in out[0]
    assert 'href="#/" class="btn btn-primary">Back to homepage<' in out[1]
