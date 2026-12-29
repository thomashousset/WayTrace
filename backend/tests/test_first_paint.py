"""The first paint of the page, before app.js has come.

- The home page is in index.html, but only app.js, the last of twenty
  scripts, showed it: on a slow line, seconds of an empty page under the bar.
  A short script right after it shows it when the address is the home page.
  Its field gave up autofocus: focusDomainField gives the focus, and keeps
  it from raising the keyboard of a touch screen.
- A reader of French saw the bar in English, then in French, on every load:
  the <head> marks a page to be read in French (.i18n-wait), whose words to
  translate wait hidden until setLang has put them in place.

The inline scripts of index.html run under Node, on a page of their own.
"""
import json
import re
from pathlib import Path

from tests.node_page import FRONTEND, needs_node, run_node

INDEX = (FRONTEND / "index.html").read_text(encoding="utf-8")
CSS = (FRONTEND / "styles.css").read_text(encoding="utf-8")
APP = (FRONTEND / "app.js").read_text(encoding="utf-8")


def _inline_scripts() -> list[str]:
    return re.findall(r"<script>\n(.*?)</script>", INDEX, re.S)


def _run(script: str, *, hash="", pathname="/", lang="en-US", saved=None, key="wt_lang", preload=False) -> dict:
    body = f"""
const vm = require('vm');
const cls = new Set(), active = new Set(), timers = [];
const ctx = {{
  location: {{ hash: {json.dumps(hash)}, pathname: {json.dumps(pathname)} }},
  navigator: {{ language: {json.dumps(lang)} }},
  localStorage: {{ getItem: (k) => k === {json.dumps(key)} ? {json.dumps(saved)} : null }},
  setTimeout: (f) => timers.push(f),
  document: {{
    documentElement: {{ classList: {{ add: (c) => cls.add(c), remove: (c) => cls.delete(c) }}, setAttribute() {{}}, style: {{ setProperty() {{}} }} }},
    getElementById: (id) => ({{ classList: {{ add: (c) => active.add(id + '.' + c) }} }}),
  }},
}};
ctx.window = ctx;
if ({json.dumps(preload)}) ctx.__WAYTRACE_PRELOAD__ = {{}};
vm.runInContext({json.dumps(script)}, vm.createContext(ctx));
const before = [...cls];
timers.forEach(f => f());
console.log(JSON.stringify({{ cls: before, after: [...cls], active: [...active] }}));
"""
    return run_node(body)


def _head() -> str:
    return next(s for s in _inline_scripts() if "wt_theme" in s)


def _home() -> str:
    return next(s for s in _inline_scripts() if "view-home" in s)


@needs_node
def test_the_home_page_shows_before_the_scripts():
    assert _run(_home(), hash="")["active"] == ["view-home.active"]
    assert _run(_home(), hash="#/")["active"] == ["view-home.active"]
    # Another page, a report as a path, an exported report: the router's.
    assert _run(_home(), hash="#/history")["active"] == []
    assert _run(_home(), pathname="/s/abc")["active"] == []
    assert _run(_home(), preload=True)["active"] == []


def test_the_script_follows_the_home_page_and_its_field_has_no_autofocus():
    home = INDEX[INDEX.index('<div id="view-home" class="view">'):INDEX.index('<div id="view-scan-public"')]
    assert "<script>" in home and "classList.add('active')" in home
    field = re.search(r'<input class="home-search-input"[^>]*>', home, re.S).group(0)
    assert "autofocus" not in field


@needs_node
def test_a_page_to_be_read_in_french_hides_its_english_until_set_lang():
    key, by_browser = "wt_lang", ["i18n-wait"]
    fr = _run(_head(), lang="fr-FR")
    assert fr["cls"] == by_browser and fr["after"] == []          # and never for good
    assert _run(_head(), lang="en-US")["cls"] == []
    assert _run(_head(), lang="en-US", saved="fr", key=key)["cls"] == ["i18n-wait"]
    assert _run(_head(), lang="fr-FR", saved="en", key=key)["cls"] == []
    body = APP[APP.index("function setLang(l, picked = true) {"):]
    body = body[:body.index("\n}\n")]
    assert body.index("applyI18n();") < body.index("classList.remove('i18n-wait')")


def test_what_waits_is_hidden_and_the_example_waits_for_its_drawing():
    assert re.search(r"\.i18n-wait \[data-i18n\], \.i18n-wait \[data-i18n-html\] \{ visibility: hidden; \}", CSS)
    assert re.search(r"\.i18n-wait \[data-i18n-ph\]::placeholder \{ color: transparent; \}", CSS)
    assert re.search(r"\.home-ex:has\(#home-strata:empty\) \{ display: none; \}", CSS)


@needs_node
def test_the_language_a_page_opens_on_is_kept_only_once_picked():
    """The language of a first visit was saved as if chosen: a browser in
    French kept French after its first page, whatever the instance said."""
    out = run_node(f"""
const page = require({json.dumps(str(FRONTEND.parent / "backend" / "tests" / "fake_page.js"))}).load({json.dumps(str(FRONTEND / "app.js"))}, {{ lang: 'fr-FR' }});
page.run('initLang()'); const key = page.run('LANG_KEY');
const first = [page.run('LANG'), page.win.localStorage.getItem(key)];
page.run('toggleLang()'); const picked = [page.run('LANG'), page.win.localStorage.getItem(key)];
page.run('initLang()'); console.log(JSON.stringify({{ first, picked, again: page.run('LANG') }}));""")
    first = "fr"
    other = "en" if first == "fr" else "fr"
    assert out == {"first": [first, None], "picked": [other, other], "again": other}
    # A report saved to a disk opens in the language of its reader's browser.
    saved = run_node(f"""
const page = require({json.dumps(str(FRONTEND.parent / "backend" / "tests" / "fake_page.js"))}).load({json.dumps(str(FRONTEND / "app.js"))}, {{ lang: 'fr-FR', preload: {{ url_id: 'x' }} }});
page.run('initLang()'); console.log(JSON.stringify(page.run('LANG')));""")
    assert saved == "fr"
