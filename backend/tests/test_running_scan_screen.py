"""The screen of a running scan: one progress figure, and a way to stop.

- It showed "Scraped 132 / 400 archived pages" above a large "24%": the page
  count was squeezed into the first 74% of an overall bar, so the two numbers
  on screen contradicted each other. Then the last pass displayed the
  server's fixed "94", after the pages had reached their end.
- It had no button to stop the scan, although the server has been able to
  stop a download for a while. The only way out was the history page.
- When the scan ended in a background tab, nothing said so: the title went
  back to the generic one and the toast lasted two seconds.
"""
import json
import re
from pathlib import Path

FRONTEND = Path(__file__).resolve().parents[2] / "frontend"
APP = (FRONTEND / "app.js").read_text(encoding="utf-8")
CSS = (FRONTEND / "styles.css").read_text(encoding="utf-8")


def _fn(name: str) -> str:
    m = re.search(r"^(?:async )?function " + re.escape(name) + r"\(", APP, re.M)
    return APP[m.start():APP.index("\n}\n", m.start())]


def _running() -> str:
    body = _fn("renderPublicScan")
    return body[body.index("} else if (status === 'running') {"):body.index("} else if (status === 'completed') {")]


def test_the_large_figure_is_the_share_of_pages_the_sentence_states():
    running = _running()
    assert "Math.round((done / total) * 100)" in running
    assert "* 74" not in running and "Math.min(74" not in running


def test_the_last_pass_shows_no_made_up_percentage():
    running = _running()
    extraction = running[running.index("if (phaseIdx === 3) {"):running.index("} else {")]
    assert "pctTxt =" not in extraction and "fillPct =" not in extraction
    assert "job.progress" not in extraction


def test_a_running_scan_can_be_stopped_from_its_own_screen():
    assert "_stopScanHTML(false)" in _running()
    html = _fn("_stopScanHTML")
    assert "scan.stop" in html and '<button type="button"' in html


def test_stopping_asks_first_and_in_place():
    html = _fn("_stopScanHTML")
    # The first button only asks; the request is behind the second one.
    assert html.index("askStopScan(true)") < html.index("confirmStopScan(this)")
    assert "scan.stop_q" in html and "scan.stop_no" in html
    assert "confirm(" not in _fn("askStopScan") + _fn("confirmStopScan")      # no native dialog


def test_stopping_uses_the_route_that_cancels_the_download():
    # DELETE /api/s/{id}: store.cancel_job stops the scrape and frees the slot
    # (tests/test_cancel_stops_scan.py), then the row is deleted.
    body = _fn("confirmStopScan")
    assert "'/api/s/' + encodeURIComponent(urlId)" in body and "method: 'DELETE'" in body
    assert "stopPublicScanPolling()" in body
    # A refusal leaves the scan on screen and says so.
    assert "scan.stop_failed" in body


def test_the_end_of_a_scan_shows_in_the_tab_title():
    body = _fn("renderPublicScan")
    assert "_scanTabTitle(t(status === 'failed' ? 'Failed' : 'Cancelled'), job.domain)" in body
    assert "_scanEndedUnseen = (prevStatus === 'running' || prevStatus === 'queued') && document.hidden === true;" in body
    # The mark goes when the reader comes back to the tab.
    listener = APP[APP.index("document.addEventListener('visibilitychange'"):]
    listener = listener[:listener.index("});")]
    assert "_scanEndedUnseen = false;" in listener and "_reportTabTitle()" in listener


def test_no_system_notification_is_requested():
    # The title is enough to notice a finished scan, and a notification would
    # put the scanned domain on a shared screen.
    assert "Notification" not in APP


def test_every_new_label_exists_in_both_languages():
    en = APP[APP.index("const I18N_EN"):]
    en = en[:en.index("\n};")]
    fr = APP[APP.index("const I18N = {"):]
    fr = fr[:fr.index("\n};")]
    for key in ("scan.stop", "scan.stop_q", "scan.stop_yes", "scan.stop_no", "scan.stopped", "scan.stop_failed"):
        assert f"'{key}':" in en and f"'{key}':" in fr, key


def test_the_stop_controls_are_styled():
    assert ".pub-run-stop" in CSS and ".pub-stop-q" in CSS


# The page's own code, under Node.
from tests.node_page import needs_node, page  # noqa: E402


def _job(url_id: str, step: str, **extra) -> dict:
    return {"url_id": url_id, "domain": url_id + ".example", "status": "running", "step": step, **extra}


@needs_node
def test_a_scan_opened_after_another_starts_from_its_own_figure():
    out = page(f"""
page.win.__a = {json.dumps(_job("a", "Scraping page 320/400"))};
page.win.__b = {json.dumps(_job("b", "Scraping page 3/400"))};
page.run("renderPublicScan(__a); navigate('#/s/b'); renderPublicScan(__b)");
out.pct = page.run('_runStats.pct');
""")
    assert out["pct"] == 1


@needs_node
def test_captures_asked_for_again_do_not_leave_the_bar_at_its_end():
    out = page(f"""
page.win.__a = {json.dumps(_job("a", "Scraping page 59/59"))};
page.win.__b = {json.dumps(_job("a", "Scraping page 1/12"))};
page.run("renderPublicScan(__a); renderPublicScan(__b)");
out.pct = page.run('_runStats.pct');
""")
    assert out["pct"] == 8


@needs_node
def test_the_time_in_the_queue_is_not_time_the_scan_has_run():
    # Asked for 41 minutes ago, 40 of them in the queue.
    out = page("""
page.win.__j = {created_at: new Date(Date.now() - 41 * 60000).toISOString(), timings: {queued_seconds: 2400}};
out.meta = page.run('_runMetaHTML(__j)');
""")
    assert out["meta"].startswith("Running for 1 min,"), out["meta"]
