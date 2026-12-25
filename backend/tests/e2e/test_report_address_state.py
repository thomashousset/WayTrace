"""The state of a report survives a reload and travels in its address.

Category, filter, presence tab and view lived in memory only: a reload went
back to the first category, a link could not say "the removed subdomains",
and Back left the report. The scan API is faked inside the page; nothing
reaches the server's scan routes or archive.org. Opt-in: WT_E2E=1.
"""
UID = "S" * 24

FAKE_API = """
window.__loads = 0;
const realFetch = window.fetch.bind(window);
window.fetch = (url, opts) => {
  if (!/\\/api\\/s\\/S{24}$/.test(String(url))) return realFetch(url, opts);
  window.__loads++;
  const row = (value, last, extra) => Object.assign({value, first_seen: '2015-01', last_seen: last, occurrences: 2}, extra || {});
  const body = JSON.stringify({url_id: 'SSSSSSSSSSSSSSSSSSSSSSSS', domain: 'state.example', status: 'completed',
    results: {
      emails: [row('ops@state.example', '2024-06'), row('old@state.example', '2016-01', {metadata: {presence: 'removed'}}),
               row('jobs@state.example', '2024-06')],
      subdomains: [row('staging.state.example', '2017-01', {metadata: {presence: 'removed'}}), row('www.state.example', '2024-06')],
    },
    meta: {snapshots_analyzed: 10}, created_at: '2026-10-01T00:00:00', expires_at: '2026-11-01T00:00:00'});
  return Promise.resolve(new Response(body, {status: 200, headers: {'Content-Type': 'application/json'}}));
};
"""


def _open(page, live_server, query=""):
    page.add_init_script(FAKE_API)
    page.goto(f"{live_server}/#/s/{UID}{query}")
    page.wait_for_selector("#view-results.active #r2-main .r2-row")
    page.evaluate("() => { if (window.setLang) window.setLang('en'); }")


def test_a_plain_link_stays_plain(live_server, page):
    _open(page, live_server)
    assert page.evaluate("location.hash") == f"#/s/{UID}"


def test_the_address_follows_what_the_reader_does(live_server, page):
    _open(page, live_server)
    page.locator(".r2-rlink", has_text="Subdomains").first.click()
    assert "cat=subdomains" in page.evaluate("location.hash")
    page.locator(".wt-tab", has_text="Removed").click()
    assert "p=removed" in page.evaluate("location.hash")
    page.fill("#r2-filter", "staging")
    page.wait_for_timeout(500)                    # typing rewrites the entry, after a pause
    assert "q=staging" in page.evaluate("location.hash")
    # None of this fetched the scan again.
    assert page.evaluate("window.__loads") == 1


def test_a_reload_opens_the_report_where_it_was(live_server, page):
    _open(page, live_server, "?cat=subdomains&p=removed")
    assert page.locator("#r2-rail .r2-rlink.on").inner_text().startswith("Subdomains")
    assert page.locator("#r2-summary .wt-tab.on").inner_text().startswith("Removed")
    rows = page.locator("#r2-main .r2-row")
    assert rows.count() == 1 and "staging.state.example" in rows.first.inner_text()
    page.reload()
    page.wait_for_selector("#view-results.active #r2-main .r2-row")
    assert page.locator("#r2-main .r2-row").count() == 1
    assert "staging.state.example" in page.locator("#r2-main").inner_text()


def test_a_link_carries_the_filter_and_its_category(live_server, page):
    _open(page, live_server, "?q=state&in=emails")
    assert page.input_value("#r2-filter") == "state"
    assert page.locator("#r2-main .r2-catblock").count() == 1
    assert "ops@state.example" in page.locator("#r2-main").inner_text()
    assert "www.state.example" not in page.locator("#r2-main").inner_text()


def test_back_returns_to_the_previous_category_without_reloading(live_server, page):
    _open(page, live_server)
    # A report opens on all its findings, not on its first category.
    assert page.locator("#r2-rail .r2-rall.on").count() == 1
    page.locator(".r2-rlink", has_text="Subdomains").first.click()
    page.locator("#r2-vbtn-activity").click()
    assert "view=activity" in page.evaluate("location.hash")
    page.go_back()
    page.wait_for_timeout(300)
    assert page.locator("#r2-vbtn-cats.active").count() == 1
    assert page.locator("#r2-rail .r2-rlink.on").inner_text().startswith("Subdomains")
    page.go_back()
    page.wait_for_timeout(300)
    assert page.locator("#r2-rail .r2-rall.on").count() == 1
    assert page.locator("#view-results.active").count() == 1     # still on the report
    assert page.evaluate("window.__loads") == 1


def test_an_address_written_by_hand_cannot_inject_anything(live_server, page):
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("dialog", lambda d: (errors.append("dialog: " + d.message), d.dismiss()))
    _open(page, live_server, "?cat=%27)%3Balert(1)%2F%2F&in=%22%3E%3Cimg%20src%3Dx%20onerror%3Dalert(2)%3E&q=x&p=nope&view=nope")
    assert errors == []
    assert page.locator("#r2-main img[src='x']").count() == 0
    assert page.input_value("#r2-filter") == "x"
