"""A page change interrupted by another one is not an error. No scan."""


def test_a_quick_second_navigation_raises_no_error(live_server, page):
    errors = []
    page.on("console", lambda m: errors.append(m.text) if "client error" in m.text else None)
    page.goto(live_server + "/", wait_until="networkidle")
    # The second route starts a transition while the first one is still
    # running: the browser skips the first and rejects its promise.
    page.evaluate("() => { location.hash = '#/legal'; setTimeout(() => { location.hash = '#/'; }, 0); }")
    page.wait_for_timeout(1500)
    assert errors == []
    assert not page.locator("#toast.show").count()
