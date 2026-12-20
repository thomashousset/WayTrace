"""The scope page, with the preflight faked inside the page.

Nothing reaches the server's scan routes or archive.org. Opt-in: WT_E2E=1.
"""
FAKE_PREFLIGHT = """
const realFetch = window.fetch.bind(window);
window.__scans = [];
window.fetch = (url, opts) => {
  const u = String(url);
  if (u.endsWith('/api/scan')) { window.__scans.push(JSON.parse(opts.body)); return new Promise(() => {}); }
  if (!u.endsWith('/api/scan/preflight')) return realFetch(url, opts);
  const snaps = (host, n) => Array.from({length: n}, (_, i) => ({
    timestamp: String(2015 + (i % 5)) + '0' + (1 + i % 9) + '01000000', url: 'http://' + host + '/p' + i}));
  const body = JSON.stringify({
    html_snapshots: 60,
    subdomain_groups: [
      {subdomain: 'scope.example', snapshot_count: 40, first: '2015-01', last: '2019-09'},
      {subdomain: 'blog.scope.example', snapshot_count: 20, first: '2015-01', last: '2019-09'}],
    path_groups: [
      {path: '/', count: 40, snapshots: snaps('scope.example', 40)},
      {path: '/blog', count: 20, snapshots: snaps('blog.scope.example', 20)}],
  });
  return Promise.resolve(new Response(body, {status: 200, headers: {'Content-Type': 'application/json'}}));
};
"""


def _open(page, live_server):
    page.add_init_script(FAKE_PREFLIGHT)
    page.goto(f"{live_server}/#/scope/scope.example")
    page.wait_for_selector("#scope-adv", state="visible")
    page.evaluate("() => { if (window.setLang) window.setLang('en'); setScopeCustom(true, false); }")
    page.wait_for_selector("#scope-list .scope-item")


def test_the_category_list_opens_folded(live_server, page):
    _open(page, live_server)
    assert not page.locator("#scope-cats").is_visible()
    assert page.locator("#scope-cats-head").get_attribute("aria-expanded") == "false"
    page.locator("#scope-cats-head").click()
    assert page.locator("#scope-cats").is_visible()
    page.locator("#scope-cats-head").click()
    assert not page.locator("#scope-cats").is_visible()


def test_no_subdomain_ticked_blocks_the_launch_and_says_why(live_server, page):
    _open(page, live_server)
    assert page.locator("#scope-launch-btn").is_enabled()
    page.locator("#scope-card-subs .scope-mini-btn", has_text="Select none").click()
    assert "0 of 2" in page.locator("#scope-sub-meta").inner_text()
    assert page.locator("#scope-launch-btn").is_disabled()
    assert "Tick at least one subdomain." in page.locator("#scope-estimate").inner_text()
    page.locator("#scope-card-subs .scope-mini-btn", has_text="Select all").click()
    assert page.locator("#scope-launch-btn").is_enabled()
    assert "60" in page.locator("#scope-estimate").inner_text()


def test_one_subdomain_ticked_sends_only_its_snapshots(live_server, page):
    _open(page, live_server)
    page.locator("#scope-card-subs .scope-mini-btn", has_text="Select none").click()
    page.locator("#scope-list .scope-item", has_text="blog.scope.example").locator("input").check()
    page.locator("#scope-launch-btn").click()
    page.wait_for_timeout(300)
    sent = page.evaluate("window.__scans")
    assert len(sent) == 1 and len(sent[0]["selected_snapshots"]) == 20
    assert all("blog.scope.example" in s["url"] for s in sent[0]["selected_snapshots"])


def test_no_category_ticked_blocks_the_launch(live_server, page):
    _open(page, live_server)
    page.locator("#scope-cats-head").click()
    page.locator("#scope-cats [data-catnone]").click()
    assert page.locator("#scope-launch-btn").is_disabled()
    assert "Tick at least one category." in page.locator("#scope-estimate").inner_text()
    page.locator("#scope-cats [data-catall]").click()
    assert page.locator("#scope-launch-btn").is_enabled()


def test_the_page_opens_on_the_standard_depth(live_server, page):
    # Not the deepest that fits: that was every capture behind "recommended".
    _open(page, live_server)
    assert page.locator('#scope-depth-cards input[value="4"]').is_checked()
    page.locator('#scope-depth-cards .depth-card', has_text="Quick").click()
    assert page.locator('#scope-depth-cards input[value="2"]').is_checked()
    assert "Quick" in page.locator("#scope-estimate").inner_text()
