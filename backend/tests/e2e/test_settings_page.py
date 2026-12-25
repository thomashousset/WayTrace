"""The Settings page of a self-hosted instance, against the local settings API.

Only /api/config is used: it writes to the throwaway database of the e2e
server and sends nothing anywhere. Opt-in: WT_E2E=1.
"""


def _open(page, live_server):
    page.goto(live_server + "/#/config", wait_until="networkidle")
    page.evaluate("() => { if (window.setLang) window.setLang('en'); }")
    page.wait_for_selector("#config-groups .config-row")


def _row(page, key):
    return page.locator(f"#config-groups .config-row[data-key='{key}']")


def test_the_page_is_reachable_from_the_bar(live_server, page):
    page.goto(live_server + "/", wait_until="networkidle")
    page.wait_for_timeout(700)
    page.locator("#settings-btn").click()
    page.wait_for_selector("#view-config.active #config-groups .config-row")


def test_saving_one_setting_keeps_the_others_being_edited(live_server, page):
    _open(page, live_server)
    queue, keep = _row(page, "max_queue_total"), _row(page, "scan_retention_days")
    before = queue.locator("input").input_value()
    queue.locator("input").fill("97")
    keep.locator("input").fill("21")
    assert queue.locator(".config-save").is_visible() and keep.locator(".config-save").is_visible()
    queue.locator(".config-save").click()
    page.wait_for_timeout(600)
    # The saved row is clean and can be reset...
    assert queue.locator("input").input_value() == "97"
    assert not queue.locator(".config-save").is_visible()
    assert queue.locator(".config-reset").is_visible()
    # ...and the other one still holds what was typed, still unsaved.
    assert keep.locator("input").input_value() == "21"
    assert keep.locator(".config-save").is_visible()
    queue.locator(".config-reset").click()
    page.wait_for_timeout(600)
    assert queue.locator("input").input_value() == before
    assert keep.locator("input").input_value() == "21"


def test_a_number_out_of_bounds_is_explained_under_the_field(live_server, page):
    _open(page, live_server)
    row = _row(page, "max_queue_total")
    row.locator("input").fill("999999")
    assert not row.locator(".config-save").is_visible()
    assert "between" in row.locator(".config-err").inner_text()
    row.locator("input").fill("50")
    assert not row.locator(".config-err").is_visible()
