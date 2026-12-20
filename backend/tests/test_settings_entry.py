"""The Settings page has a way in, where the instance offers the page.

#/config was a route with no link to it: not in the bar, not in the footer,
not in app.js. The setup wizard promised "you can change all of it later in
Settings" and the README sells the page as a reason to self-host, but the only
way to open it was to type its address. The hosted build keeps the page in its
account menu; the build without accounts has no menu, so the entry lives in
the bar and in the home footer.

It ships hidden and is shown by the service status, which already says whether
the instance exposes the panel: on an instance with the panel off the link
would lead to "the settings panel is disabled".
"""
import re
from pathlib import Path

FRONTEND = Path(__file__).resolve().parents[2] / "frontend"
APP = (FRONTEND / "app.js").read_text(encoding="utf-8")
INDEX = (FRONTEND / "index.html").read_text(encoding="utf-8")

_ACTIONS = INDEX[INDEX.index('<div class="nav-actions">'):INDEX.index("</nav>")]


def _tag(ident: str, text: str = INDEX) -> str:
    return re.search(r'<[a-z]+\b[^>]*\bid="' + ident + r'"[^>]*>', text).group(0)


def test_the_bar_links_to_the_settings_page():
    tag = " ".join(_tag("settings-btn", _ACTIONS).split())
    assert 'href="#/config"' in tag
    assert 'aria-label="Settings"' in tag and 'data-i18n-aria="nav.settings"' in tag


def test_the_home_footer_links_to_it_too():
    foot = INDEX[INDEX.index('<p class="home-foot">'):]
    foot = foot[:foot.index("</p>")]
    wrap = foot[foot.index('id="home-foot-settings"'):]
    assert 'href="#/config"' in wrap and 'data-i18n="nav.settings"' in wrap


def test_both_entries_ship_hidden():
    for ident in ("settings-btn", "home-foot-settings"):
        assert re.search(r"\shidden\b", _tag(ident)), f"{ident} must not show before the status is known"


def test_the_service_status_decides_whether_they_show():
    body = APP[APP.index("function renderHomeStatus("):]
    body = body[:body.index("\n}\n")]
    assert "'settings-btn', 'home-foot-settings'" in body
    assert "el.hidden = !svc.config_panel" in body


def test_the_label_exists_in_french():
    fr = APP[APP.index("const I18N = {"):]
    assert "'nav.settings': 'Réglages'" in fr[:fr.index("\n};")]


def test_the_page_says_when_it_can_be_reached_from_another_machine():
    # The panel has no password and can restart the server. A link makes it
    # easier to find, so the page states the exposure instead of hiding it.
    assert 'id="config-exposed"' in INDEX and re.search(r"\shidden\b", _tag("config-exposed"))
    body = APP[APP.index("async function renderConfigPage("):]
    body = body[:body.index("\n}\n")]
    assert "'localhost', '127.0.0.1'" in body and "location.hostname" in body
    fr = APP[APP.index("const I18N = {"):]
    assert "'config.exposed':" in fr[:fr.index("\n};")]
