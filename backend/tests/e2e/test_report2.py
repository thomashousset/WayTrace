"""E2E for the report: rail by tier, one table, the timeline of the same rows.

Drives the browser with a synthetic completed scan (no archive.org), then asserts
the rail, the table and the timeline actually render and respond to clicks.
Opt-in: WT_E2E=1.

The Activity view, its checkbox rail and its "pivots" were replaced by the
timeline, which draws the rows of the table; the tests of those controls were
replaced by tests of what took their place.
"""
import json

# A realistic synthetic result set: several categories, one disappeared
# subdomain, a favicon with an archived source, an analytics tracker.
FINDINGS = [
    {"id": 1, "category": "emails", "value": "contact@ecole.example", "first_seen": "2016-03", "last_seen": "2025-06", "occurrences": 214, "metadata": {"source_url": "https://web.archive.org/web/20200101000000/http://ecole.example/"}},
    {"id": 2, "category": "emails", "value": "rh@ecole.example", "first_seen": "2019-01", "last_seen": "2023-11", "occurrences": 31, "metadata": {"source_url": "https://web.archive.org/web/20231101000000/http://ecole.example/contact"}},
    {"id": 3, "category": "emails", "value": "admissions@ecole.example", "first_seen": "2018-09", "last_seen": "2025-06", "occurrences": 96, "metadata": {}},
    {"id": 4, "category": "subdomains", "value": "www.ecole.example", "first_seen": "2016-03", "last_seen": "2025-06", "occurrences": 388, "metadata": {}},
    {"id": 5, "category": "subdomains", "value": "staging.ecole.example", "first_seen": "2021-06", "last_seen": "2021-08", "occurrences": 3, "metadata": {"source_url": "https://web.archive.org/web/20210801000000/http://staging.ecole.example/"}},
    {"id": 6, "category": "technologies", "value": "nginx", "first_seen": "2016-03", "last_seen": "2025-06", "occurrences": 388, "metadata": {"version": "1.24"}},
    {"id": 7, "category": "analytics_trackers", "value": "UA-38xxxx", "first_seen": "2016-03", "last_seen": "2023-04", "occurrences": 276, "metadata": {"type": "Google Analytics"}},
    {"id": 8, "category": "favicons", "value": "https://ecole.example/favicon.ico", "first_seen": "2022-05", "last_seen": "2025-06", "occurrences": 40, "metadata": {"md5": "91af7c00", "source_url": "https://web.archive.org/web/20230101000000/http://ecole.example/favicon.ico"}},
]

INFO = {"name": "ecole.example", "findings_summary": {}, "scanMeta": {}}


def _open_report(page, live_server, info=None):
    page.goto(live_server + "/", wait_until="networkidle")
    page.evaluate(
        """([findings, info]) => {
            if (window.setLang) window.setLang('en');   // stable labels for assertions
            document.querySelectorAll('.view').forEach(v => v.classList.remove('active'));
            document.getElementById('view-results').classList.add('active');
            window.renderReport2(info, findings, {url_id: 'e2etest', domain: 'ecole.example'});
        }""",
        [FINDINGS, info or INFO],
    )


def test_categories_view_renders_rail_and_detail(live_server, page):
    _open_report(page, live_server)
    rail = page.locator("#r2-rail")
    assert rail.is_visible()
    # Found categories are listed with counts.
    assert page.locator(".r2-rlink", has_text="Emails").count() >= 1
    assert page.locator(".r2-rlink", has_text="Subdomains").count() >= 1
    # The default-open category (emails, most findings) shows rows.
    main = page.locator("#r2-main")
    assert "contact@ecole.example" in main.inner_text()
    # Provenance columns present.
    assert "occ." in main.inner_text().lower()
    # Neutral: no severity UI anywhere (stats bar, filter dropdown, per-row dot).
    assert page.locator(".sev-stat").count() == 0
    assert page.locator("#r2-main .col-sev").count() == 0
    assert page.locator("#filter-severity:visible").count() == 0


def test_clicking_a_category_opens_it(live_server, page):
    _open_report(page, live_server)
    page.locator(".r2-rlink", has_text="Tech stack").first.click()
    main = page.locator("#r2-main")
    assert "nginx" in main.inner_text()
    # One category: a table without its category column.
    assert page.locator("#r2-main table.findings.is-onecat").count() == 1


def test_empty_categories_toggle(live_server, page):
    _open_report(page, live_server)
    # Empty categories are collapsed by default, revealed on toggle.
    assert page.locator(".r2-emptylist").count() == 0
    page.locator(".r2-emptytoggle").click()
    assert page.locator(".r2-emptylist").count() == 1
    assert page.locator(".r2-emptylist .r2-rlink.zero").count() > 10


def test_timeline_view_draws_the_rows(live_server, page):
    _open_report(page, live_server)
    page.locator("#r2-vbtn-activity").click()
    assert page.locator("#r2-main .r2-tl").count() == 1
    # One lane per category of the rows, the favicons the site had.
    assert page.locator("#r2-main .r2-tl .r2-lanes .r2-lane").count() >= 3
    assert page.locator(".r2-favstrip").count() == 1


def test_ticked_values_are_followed_in_the_timeline(live_server, page):
    _open_report(page, live_server)
    page.locator("#r2-main .r2-row .r2-sel").first.click()
    assert page.locator("#r2-selbar:not([hidden])").count() == 1
    page.locator("#r2-vbtn-activity").click()
    assert page.locator("#r2-main .r2-follow .r2-lane").count() == 1


def test_filter_narrows_the_open_category(live_server, page):
    _open_report(page, live_server)
    # Open emails, filter to "rh". The findings ROWS narrow (the per-category
    # activity below deliberately still shows the full history).
    page.locator(".r2-rlink", has_text="Emails").first.click()
    page.fill("#r2-filter", "rh")
    assert page.locator("#r2-main .r2-row", has_text="rh@ecole.example").count() >= 1
    assert page.locator("#r2-main .r2-row", has_text="contact@ecole.example").count() == 0


# --- regression tests for reported UI bugs (fixed) ---

LONG_VAL = "https://cdn.ecole.example/assets/js/vendor/analytics.bundle.min.js?v=8f3a9c2e1b7d4f60a1c2e3b4d5f6a7b8&ts=1699999999"

# Two categories with DISJOINT date ranges, to prove the timeline axis adapts.
DATED = [
    {"id": 1, "category": "emails", "value": "old@x.com", "first_seen": "2005-01", "last_seen": "2008-06", "occurrences": 5, "metadata": {}},
    {"id": 2, "category": "subdomains", "value": "new.x.com", "first_seen": "2021-01", "last_seen": "2024-06", "occurrences": 9, "metadata": {}},
    {"id": 3, "category": "js_urls", "value": LONG_VAL, "first_seen": "2019-05", "last_seen": "2020-02", "occurrences": 3, "metadata": {}},
]


def _open_with(page, live_server, findings):
    page.goto(live_server + "/", wait_until="networkidle")
    page.evaluate(
        """([findings]) => {
            if (window.setLang) window.setLang('en');
            document.querySelectorAll('.view').forEach(v => v.classList.remove('active'));
            document.getElementById('view-results').classList.add('active');
            window.renderReport2({name: 'x.com'}, findings, {url_id: 't', domain: 'x.com'});
        }""",
        [findings],
    )


def test_long_value_shown_in_full_not_truncated(live_server, page):
    _open_with(page, live_server, DATED)
    page.locator(".r2-rlink", has_text="JavaScript URLs").first.click()
    # The full long URL is present in the DOM (no ellipsis truncation of content).
    txt = page.locator("#r2-main .r2-val-text").first.inner_text()
    assert LONG_VAL in txt


def test_copy_button_is_reachable_on_a_long_row(live_server, page):
    _open_with(page, live_server, DATED)
    page.locator(".r2-rlink", has_text="JavaScript URLs").first.click()
    btn = page.locator("#r2-main .r2-row", has_text="analytics.bundle").locator(".r2-copy")
    assert btn.count() == 1
    box = btn.first.bounding_box()
    main_box = page.locator("#r2-main").bounding_box()
    # The copy button sits within the visible main column (not clipped off-row).
    assert box is not None and box["x"] >= main_box["x"] - 1
    btn.first.click()   # must not throw


def test_the_trace_column_spans_the_whole_scan(live_server, page):
    _open_with(page, live_server, DATED)
    # Every trace sits on the axis of the scan, so two values can be compared
    # at a glance: the header names the first and the last year of the scan.
    years = page.locator("#r2-main thead .c-trace .axis").first.inner_text()
    assert "2005" in years and "2024" in years


def test_a_column_sorts_the_table(live_server, page):
    _open_with(page, live_server, DATED)
    page.locator('#r2-main th[data-col="first"] .th-sort').click()
    assert page.locator('#r2-main th[data-col="first"]').get_attribute("aria-sort") == "ascending"
    assert "old@x.com" in page.locator("#r2-main tbody .r2-row").first.inner_text()
    page.locator('#r2-main th[data-col="first"] .th-sort').click()
    assert "new.x.com" in page.locator("#r2-main tbody .r2-row").first.inner_text()


def test_the_rail_groups_categories_by_tier(live_server, page):
    # The tiers come from the report's highlights, in either vocabulary; a
    # category no highlight names is BACKGROUND.
    info = {**INFO, "scanResults": {"highlights": [
        {"severity": "PIVOT", "category": "emails", "title": "named mailboxes", "values": ["rh@ecole.example"]},
        {"severity": "HIGH", "category": "technologies", "title": "stack"}]}}
    _open_report(page, live_server, info)
    assert page.locator("#r2-rail .r2-rgroup.tier-pivot .r2-rlink", has_text="Emails").count() == 1
    assert page.locator("#r2-rail .r2-rgroup.tier-background .r2-rlink", has_text="Subdomains").count() == 1
    assert page.locator("#r2-rail .r2-rgroup.tier-leak").count() == 0
    page.locator("#r2-rail .r2-rgroup.tier-pivot .r2-rgh").click()
    assert "nginx" in page.locator("#r2-main").inner_text()    # HIGH reads as PIVOT


def test_the_timeline_log_lists_each_appearance_once(live_server, page):
    _open_report(page, live_server)
    page.locator("#r2-vbtn-activity").click()
    rows = page.locator("#r2-main .r2-tl .r2-ev.up", has_text="staging.ecole.example")
    assert rows.count() == 1


def test_a_list_without_dates_has_an_empty_timeline(live_server, page):
    undated = [{"id": 1, "category": "emails", "value": "a@x.com", "occurrences": 1, "metadata": {}}]
    _open_with(page, live_server, undated)
    page.locator("#r2-vbtn-activity").click()
    assert page.locator("#r2-main .r2-tl-empty").count() == 1


def test_all_findings_is_one_table_with_a_category_column(live_server, page):
    _open_report(page, live_server)
    page.locator(".r2-rall").click()
    assert page.locator("#r2-main .r2-catblock").count() == 1
    assert page.locator("#r2-main table.findings:not(.is-onecat)").count() == 1
    cats = set(page.locator("#r2-main tbody .c-cat").all_inner_texts())
    assert len(cats) >= 4


def test_copy_column_button_present_per_category(live_server, page):
    _open_report(page, live_server)
    assert page.locator("#r2-main .r2-copycol").count() >= 1


def test_copy_click_shows_a_confirmation_animation(live_server, page):
    page.context.grant_permissions(["clipboard-read", "clipboard-write"])
    _open_report(page, live_server)
    page.locator(".r2-rlink", has_text="Emails").first.click()
    btn = page.locator("#r2-main .r2-row .r2-copy").first
    btn.click()
    # In-place confirmation: the button gets the .copied class and shows a check
    # (the check of the icon set since the redesign, no longer a character).
    page.wait_for_selector("#r2-main .r2-copy.copied", timeout=2000)
    assert btn.locator('use[href="#i-check"]').count() == 1
    # And the value actually reached the clipboard.
    clip = page.evaluate("() => navigator.clipboard.readText()")
    assert "@ecole.example" in clip


def test_the_period_filters_rather_than_dims(live_server, page):
    _open_with(page, live_server, DATED)
    page.evaluate("report2SetPeriod(2005, 2008)")
    rows = page.locator("#r2-main tbody .r2-row")
    assert rows.count() == 1 and "old@x.com" in rows.first.inner_text()
    assert page.locator("#r2-tokens .token", has_text="2005").count() == 1
    page.locator("#r2-tokens .token", has_text="2005").click()
    assert page.locator("#r2-main tbody .r2-row").count() == 3


def test_a_row_opens_its_detail(live_server, page):
    _open_report(page, live_server)
    page.locator("#r2-main .r2-row", has_text="staging.ecole.example").locator(".r2-open").click()
    drawer = page.locator("#finding-drawer.open")
    assert drawer.count() == 1
    assert "staging.ecole.example" in drawer.inner_text()
    assert page.locator("#r2-main .r2-row.is-open").count() == 1


def test_the_selection_copies_the_ticked_values(live_server, page):
    page.context.grant_permissions(["clipboard-read", "clipboard-write"])
    _open_report(page, live_server)
    page.locator(".r2-rlink", has_text="Emails").first.click()
    page.locator("#r2-main .r2-selall").click()
    page.locator("#r2-selbar button", has_text="Copy").click()
    clip = page.evaluate("() => navigator.clipboard.readText()")
    assert "contact@ecole.example" in clip and "rh@ecole.example" in clip and "nginx" not in clip


def test_value_with_a_quote_does_not_break_the_row(live_server, page):
    # Regression: a finding value containing a double quote used to break the
    # inline onclick attribute (esc() didn't escape quotes). The row must render
    # intact and copy the exact value.
    page.context.grant_permissions(["clipboard-read", "clipboard-write"])
    tricky = 'title="Accueil" & <b>x</b>'
    findings = [{"id": 1, "category": "html_titles", "value": tricky,
                 "first_seen": "2020-01", "last_seen": "2020-06", "occurrences": 2, "metadata": {}}]
    _open_with(page, live_server, findings)
    row = page.locator("#r2-main .r2-row")
    assert row.count() == 1
    # The full value is shown verbatim (not truncated/broken by the quote).
    assert page.locator("#r2-main .r2-val-text").inner_text() == tricky
    # Copy still works and yields the exact value.
    row.locator(".r2-copy").click()
    assert page.evaluate("() => navigator.clipboard.readText()") == tricky


def test_applyfilters_is_null_safe_without_the_old_table(live_server, page):
    # Regression 4A: the old findings-table filter controls are gone; a leftover
    # caller (timeline drawer) must not crash on null.value.
    _open_report(page, live_server)
    err = page.evaluate("""() => {
        try { if (typeof applyFilters === 'function') applyFilters(); return null; }
        catch (e) { return String(e); }
    }""")
    assert err is None, f"applyFilters threw: {err}"


def test_empty_scan_shows_a_no_findings_state(live_server, page):
    _open_with(page, live_server, [])   # a scan that found nothing
    assert page.locator("#r2-main .r2-noresults").count() == 1
    # The count comes from the category list, so the test reads it the same way
    # rather than pinning a number: a hardcoded 43 is what let the UI drift.
    total = page.evaluate("REPORT2_SCOPE.length")
    assert str(total) in page.locator("#r2-main .r2-noresults").inner_text()


def test_rail_keyboard_navigation(live_server, page):
    _open_report(page, live_server)
    links = page.locator("#r2-rail .r2-rlink")
    links.first.focus()
    page.keyboard.press("ArrowDown")
    # Focus moved to the 2nd rail link.
    idx = page.evaluate("() => Array.from(document.querySelectorAll('#r2-rail .r2-rlink')).indexOf(document.activeElement)")
    assert idx == 1
    page.keyboard.press("Enter")   # opens the focused category
    # The opened category's detail is now shown (its name is the 2nd found cat).
    assert page.locator("#r2-main .r2-dhead .r2-name").count() == 1


def test_copy_column_shows_confirmation(live_server, page):
    page.context.grant_permissions(["clipboard-read", "clipboard-write"])
    _open_report(page, live_server)
    page.locator(".r2-rlink", has_text="Emails").first.click()
    btn = page.locator("#r2-main .r2-copycol").first
    btn.click()
    page.wait_for_selector("#r2-main .r2-copycol.copied", timeout=2000)
    clip = page.evaluate("() => navigator.clipboard.readText()")
    assert "@ecole.example" in clip


# --- summary header, presence filter, co-occurrence ---

PRES = [
    {"id": 1, "category": "emails", "value": "live@x.com", "first_seen": "2016-01", "last_seen": "2025-06", "occurrences": 9, "metadata": {"source_page_id": 1, "source_url": "https://web.archive.org/web/20200101/http://x.com/"}},
    {"id": 2, "category": "emails", "value": "gone@x.com", "first_seen": "2017-01", "last_seen": "2019-06", "occurrences": 4, "metadata": {"source_page_id": 2}},
    {"id": 3, "category": "persons", "value": "Jane Doe", "first_seen": "2018-01", "last_seen": "2025-06", "occurrences": 3, "metadata": {"source_page_id": 1}},
]


def test_summary_strip_shows_stats(live_server, page):
    _open_with(page, live_server, PRES)
    txt = page.locator("#r2-summary").inner_text()
    assert "3 of 3 findings" in txt
    # Presence tabs: all, removed, present, undetermined.
    assert page.locator("#r2-summary .wt-tab").count() == 4


def test_presence_filter_narrows_to_still_present(live_server, page):
    _open_with(page, live_server, PRES)
    page.locator(".r2-rlink", has_text="Emails").first.click()
    # Default: both emails shown.
    assert page.locator("#r2-main .r2-row", has_text="live@x.com").count() == 1
    assert page.locator("#r2-main .r2-row", has_text="gone@x.com").count() == 1
    # Click "Present" -> only the live one remains.
    page.locator(".wt-tab", has_text="Present").click()
    assert page.locator("#r2-main .r2-row", has_text="live@x.com").count() == 1
    assert page.locator("#r2-main .r2-row", has_text="gone@x.com").count() == 0
    # "Undetermined" -> only the gone one.
    page.locator(".wt-tab", has_text="Undetermined").click()
    assert page.locator("#r2-main .r2-row", has_text="gone@x.com").count() == 1
    assert page.locator("#r2-main .r2-row", has_text="live@x.com").count() == 0


def test_cooccurrence_chip_expands_same_page_findings(live_server, page):
    _open_with(page, live_server, PRES)
    page.locator(".r2-rlink", has_text="Emails").first.click()
    # live@x.com shares source_page_id 1 with "Jane Doe" -> a "⋯ 1" chip.
    chip = page.locator("#r2-main .r2-row", has_text="live@x.com").locator(".r2-cooc-chip")
    assert chip.count() == 1
    assert page.locator("#r2-main .r2-cooc-panel").count() == 0
    chip.click()
    panel = page.locator("#r2-main .r2-cooc-panel")
    assert panel.count() == 1
    assert "Jane Doe" in panel.inner_text()
    # gone@x.com is alone on its page -> no chip.
    assert page.locator("#r2-main .r2-row", has_text="gone@x.com").locator(".r2-cooc-chip").count() == 0


# --- code-audit regressions ---

# Category "emails" all disappeared by 2018; "subdomains" reaches the archive end
# (2025). The global "still present" bound must stay 2025 even after opening the
# 2018-only emails category (which locally mutates the timeline bound).
GLOBALHI = [
    {"id": 1, "category": "emails", "value": "old1@x.com", "first_seen": "2012-01", "last_seen": "2018-03", "occurrences": 4, "metadata": {}},
    {"id": 2, "category": "emails", "value": "old2@x.com", "first_seen": "2013-01", "last_seen": "2017-06", "occurrences": 2, "metadata": {}},
    {"id": 3, "category": "subdomains", "value": "www.x.com", "first_seen": "2012-01", "last_seen": "2025-06", "occurrences": 99, "metadata": {}},
]


def test_presence_bound_stable_after_opening_an_old_category(live_server, page):
    _open_with(page, live_server, GLOBALHI)
    # Open the emails category (its newest last_seen is 2018) — this used to shrink
    # the global bound and misclassify presence on the next render.
    page.locator(".r2-rlink", has_text="Emails").first.click()
    # Now filter to "Present": ONLY www.x.com (2025) should qualify; the 2018
    # emails must NOT be counted live.
    page.locator(".wt-tab", has_text="Present").click()
    page.locator(".r2-rlink", has_text="Subdomains").first.click()
    assert page.locator("#r2-main .r2-row", has_text="www.x.com").count() == 1
    page.locator(".r2-rlink", has_text="Emails").first.click()
    # Emails category under "Present" must be empty (all disappeared in 2018).
    assert page.locator("#r2-main .r2-row", has_text="@x.com").count() == 0
    assert page.locator("#r2-main .r2-emptystate").count() == 1


def test_a_followed_value_with_a_quote_does_not_inject(live_server, page):
    tricky = 'x" onmouseover="window.__hacked=1'
    findings = [
        {"id": 1, "category": "subdomains", "value": tricky, "first_seen": "2020-01", "last_seen": "2025-06", "occurrences": 3, "metadata": {}},
        {"id": 2, "category": "emails", "value": "a@x.com", "first_seen": "2020-01", "last_seen": "2025-06", "occurrences": 5, "metadata": {}},
    ]
    _open_with(page, live_server, findings)
    page.locator("#r2-main .r2-row", has_text="onmouseover").locator(".r2-sel").click()
    page.locator("#r2-vbtn-activity").click()
    lane = page.locator("#r2-main .r2-follow .r2-lane", has_text="onmouseover")
    assert lane.count() == 1
    lane.first.hover()
    assert page.evaluate("() => window.__hacked") in (None, 0)


def test_copy_column_respects_presence_filter(live_server, page):
    page.context.grant_permissions(["clipboard-read", "clipboard-write"])
    _open_with(page, live_server, GLOBALHI)
    page.locator(".r2-rlink", has_text="Subdomains").first.click()
    page.locator(".wt-tab", has_text="Undetermined").click()
    # Subdomains has only the live www.x.com -> under "Undetermined" nothing shows,
    # so copy column copies nothing (not the full category).
    page.locator(".r2-rlink", has_text="Emails").first.click()
    page.locator("#r2-main .r2-copycol").first.click()
    clip = page.evaluate("() => navigator.clipboard.readText()")
    assert "old1@x.com" in clip and "www.x.com" not in clip


def test_favicon_source_url_with_quote_does_not_inject(live_server, page):
    # A favicon whose archived source_url carries an attribute-breakout payload
    # (planted on a site, then archived) must not execute when the favicon
    # gallery renders it — it is attribute-escaped, not injected.
    payload = 'https://web.archive.org/web/20230101000000/http://x/f"onerror="window.__xss=1"'
    findings = [
        {"id": 1, "category": "favicons", "value": "https://x/favicon.ico",
         "first_seen": "2023-01", "last_seen": "2025-06", "occurrences": 10,
         "metadata": {"md5": "deadbeef", "source_url": payload}},
        {"id": 2, "category": "emails", "value": "a@x.com", "first_seen": "2023-01",
         "last_seen": "2025-06", "occurrences": 5, "metadata": {}},
    ]
    _open_with(page, live_server, findings)
    page.locator("#r2-vbtn-activity").click()
    # The scan kept no copy of this icon: no image is loaded (the page never
    # asks archive.org for one), the tile is the placeholder and a link to
    # the archived icon, built on the icon's own address.
    assert page.locator("#r2-main img.r2-favimg").count() == 0
    tile = page.locator("#r2-main a.r2-favico")
    assert tile.count() == 1
    assert tile.first.get_attribute("href") == "https://web.archive.org/web/20230101000000im_/https://x/favicon.ico"
    assert tile.first.get_attribute("onerror") is None
    # And nothing executed.
    assert page.evaluate("() => window.__xss") in (None, 0)


def test_switching_language_relabels_the_report_without_losing_the_place(live_server, page, tmp_path):
    """applyI18n only repaints data-i18n elements, so the report, which builds
    every label in JS, kept whatever language it first rendered in. Switching
    to English on a French report changed nothing at all."""
    import json
    from datetime import datetime, timedelta, timezone
    # A scan with two categories, so there is a place to be in.
    import sqlite3
    import urllib.request
    now = datetime.now(timezone.utc)
    payload = {
        "url_id": "langswitch0000000000000", "domain": "lang-demo.com",
        "status": "completed",
        "results": {
            "emails": [{"value": "a@lang-demo.com", "first_seen": "2019-01",
                        "last_seen": "2021-01", "occurrences": 3}],
            "subdomains": [{"value": "api.lang-demo.com", "first_seen": "2018-01",
                            "last_seen": "2022-01", "occurrences": 9}],
        },
    }
    page.goto(live_server + "/", wait_until="networkidle")
    page.evaluate("(p) => { window.__T = p; }", payload)
    page.evaluate("""() => {
      document.querySelectorAll('.view').forEach(v => v.classList.remove('active'));
      renderPublicScan(window.__T);
    }""")
    page.evaluate("() => setLang('fr')")
    page.wait_for_timeout(500)
    page.evaluate("() => report2OpenCat('subdomains')")
    page.wait_for_timeout(300)
    before = page.evaluate("() => report2State.openCat")
    fr = page.evaluate("() => [...document.querySelectorAll('.wt-tab')].map(e => e.innerText.trim())")

    page.evaluate("() => setLang('en')")
    page.wait_for_timeout(600)
    en = page.evaluate("() => [...document.querySelectorAll('.wt-tab')].map(e => e.innerText.trim())")
    assert fr != en, "the report ignored the language switch"
    assert any("All" in t for t in en)
    # and the reader is still where they were
    assert page.evaluate("() => report2State.openCat") == before


def test_the_report_prints_legibly_under_every_palette(live_server, page):
    """The print block repaints the design tokens, but the themes page applies
    a palette as inline styles on documentElement, and inline beats any
    stylesheet rule. Ten of the twenty presets retint the text ramp, and those
    printed near-white on white paper: the exact bug the print block exists to
    prevent, still live for half the palettes."""
    page.goto(live_server + "/", wait_until="networkidle")
    page.emulate_media(media="print")
    worst = []
    for preset in ("truffe", "fjord", "retro", "vampire", "tokyo", "pastel",
                   "mousse", "estampe", "solaire", "horizon", "terminal"):
        page.evaluate("(p) => setThemePref({preset: p, mode: 'dark'})", preset)
        page.wait_for_timeout(120)
        ratio = page.evaluate("""() => {
          const cs = getComputedStyle(document.body);
          const lum = (c) => {
            const [r, g, b] = c.match(/\\d+/g).slice(0, 3).map(Number).map(v => v / 255);
            const f = (v) => v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4);
            return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b);
          };
          const a = lum(cs.backgroundColor), b = lum(cs.color);
          return (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
        }""")
        if ratio < 4.5:
            worst.append((preset, round(ratio, 2)))
    assert worst == [], f"unreadable on paper: {worst}"


def _header_text(page, meta):
    page.evaluate("""(m) => {
      renderResultsHeader({name: 'x.test', scanMeta: m, total_findings: 12});
    }""", meta)
    page.wait_for_timeout(120)
    return page.inner_text("#res-meta")


def test_the_coverage_sentence_never_invents_a_zero(live_server, page):
    """A written 0 is a fact; a missing key is not zero. The sentence ran the
    page count through Number(v || 0), so a scan whose meta had no
    pages_scraped announced "0 pages were retrieved and analysed" directly
    under a headline saying thousands of snapshots were analysed, with the
    findings from those pages listed below it."""
    page.goto(live_server + "/", wait_until="networkidle")
    page.evaluate("() => setLang('en')")

    # A real zero, written by the no-HTML-snapshots path, must still be said.
    real_zero = _header_text(page, {"snapshots_analyzed": 0, "pages_scraped": 0,
                                    "total_snapshots_found": 40})
    assert "0" in real_zero

    # An absent count must not become one. Match on a standalone zero: the
    # fallback value 4,800 ends in "0 pages" as a substring.
    import re
    bare_zero = re.compile(r"(?<![\d,])0 pages")
    unknown = _header_text(page, {"snapshots_analyzed": 4800,
                                  "total_snapshots_found": 5200})
    assert not bare_zero.search(unknown), unknown
    # Name the count in the sentence, not merely somewhere in the block: the
    # headline above says "4,800 snapshots analysed" too, so a looser check
    # passes even when the fallback is gone. Mutation testing caught that.
    assert "4,800 pages" in unknown or "4800 pages" in unknown, unknown

    # Nothing known at all: no number claimed.
    silent = _header_text(page, {"total_findings": 12})
    assert not bare_zero.search(silent), silent


# --- a category longer than one page ---

def _many(n, cat="endpoints"):
    return [{"id": i, "category": cat, "value": f"/path/{i:05d}", "first_seen": "2015-01",
             "last_seen": "2024-06", "occurrences": n - i, "metadata": {}} for i in range(n)]


def _wait_rows(page, n, timeout_ms=15000):
    # wait_for_function evaluates a string, which the app's CSP refuses.
    for _ in range(timeout_ms // 50):
        if page.evaluate("document.querySelectorAll('#r2-main .r2-row').length") == n:
            return
        page.wait_for_timeout(50)
    raise AssertionError(f"never reached {n} rows")


def test_a_long_category_offers_the_following_rows(live_server, page):
    _open_with(page, live_server, _many(520))
    assert page.locator("#r2-main .r2-row").count() == 200
    bar = page.locator("#r2-main .r2-more[data-kind='rows']")
    assert "200" in bar.inner_text() and "520" in bar.inner_text()
    # The heading says the list is cut, before any scrolling.
    assert "200" in page.locator("#r2-main .r2-dhead .r2-filtered").inner_text()
    # Mark the first row: appended means it is still the same node afterwards.
    page.evaluate("document.querySelector('#r2-main .r2-row').__kept = true")
    bar.locator(".r2-morebtn", has_text="Show 200 more").click()
    _wait_rows(page, 400)
    assert page.evaluate("document.querySelector('#r2-main .r2-row').__kept") is True
    page.locator("#r2-main .r2-more[data-kind='rows'] .r2-morebtn", has_text="Show 120 more").click()
    _wait_rows(page, 520)
    assert page.locator("#r2-main .r2-more[data-kind='rows']").count() == 0
    assert "/path/00519" in page.locator("#r2-main").inner_text()


def test_show_all_fills_a_huge_category_without_freezing_the_page(live_server, page):
    _open_with(page, live_server, _many(6000))
    page.evaluate("() => { window.__frames = 0; (function f(){ window.__frames++; requestAnimationFrame(f); })(); }")
    page.locator("#r2-main .r2-more[data-kind='rows'] .r2-morebtn", has_text="Show all").click()
    _wait_rows(page, 6000)
    # Frames kept coming while the rows were added: the work was sliced.
    assert page.evaluate("window.__frames") > 5
    assert page.locator("#r2-main .r2-more[data-kind='rows']").count() == 0


def test_appended_rows_follow_the_filter_that_was_typed(live_server, page):
    _open_with(page, live_server, _many(900))
    page.fill("#r2-filter", "/path/00")          # 00000..00899 all match
    assert page.locator("#r2-main .r2-row").count() == 200
    page.fill("#r2-filter", "/path/000")         # 00000..00099
    assert page.locator("#r2-main .r2-row").count() == 100
    assert page.locator("#r2-main .r2-more[data-kind='rows']").count() == 0


def test_the_co_occurrence_panel_opens_without_dropping_appended_rows(live_server, page):
    data = _many(450)
    for f in data:
        f["metadata"] = {"source_page_id": f["id"] // 2}
    _open_with(page, live_server, data)
    page.locator("#r2-main .r2-more[data-kind='rows'] .r2-morebtn", has_text="Show 200 more").click()
    _wait_rows(page, 400)
    page.locator("#r2-main .r2-row", has_text="/path/00390").locator(".r2-cooc-chip").click()
    assert page.locator("#r2-main .r2-row").count() == 400
    assert "/path/00391" in page.locator("#r2-main .r2-cooc-panel").first.inner_text()


# --- the filter and the rail ---

def test_clicking_a_category_while_filtering_narrows_the_search(live_server, page):
    _open_report(page, live_server)
    page.fill("#r2-filter", "exempla")
    # Every category that matches is listed...
    assert page.locator("#r2-main .r2-catblock").count() > 1
    page.locator(".r2-rlink", has_text="Subdomains").first.click()
    # ...and a click on one keeps the text and keeps only that category.
    assert page.input_value("#r2-filter") == "exempla"
    assert page.locator("#r2-main .r2-catblock").count() == 1
    assert "staging.ecole.example" in page.locator("#r2-main").inner_text()
    assert "contact@ecole.example" not in page.locator("#r2-main").inner_text()
    # The way back to every category is on the page.
    page.locator("#r2-main .r2-filterbtn", has_text="Search every category").click()
    assert page.locator("#r2-main .r2-catblock").count() > 1
    page.locator("#r2-main .r2-filterbtn", has_text="Clear the filter").click()
    assert page.input_value("#r2-filter") == ""


def test_the_tab_names_the_domain_of_the_report(live_server, page):
    _open_report(page, live_server)
    title = page.title()
    assert title.startswith("ecole.example") and title.endswith("WayTrace")
    assert "e2etest" not in title            # the scan id is the key to the scan
    page.locator(".r2-rlink", has_text="Tech stack").first.click()
    assert "Tech stack" in page.title()
