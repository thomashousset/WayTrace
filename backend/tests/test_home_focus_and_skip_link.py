"""Focus lands where the visitor can see it, and the skip link skips.

Three keyboard defects of the shell, each invisible to a mouse user:

- Arriving on the home page, focus was sent to the search field of the bar.
  The bar hides that field on the home page (the big field in the middle
  replaces it) with opacity alone, so it still took focus: whatever was typed
  appeared nowhere, and Tab crossed two invisible controls.
- The skip link points at #wt-main. The router read that hash as a route it
  did not know and showed "Page not found".
- The Scan button of the bar styled keyboard focus exactly like no focus.
"""
import json
import re
from pathlib import Path

FRONTEND = Path(__file__).resolve().parents[2] / "frontend"
APP = (FRONTEND / "app.js").read_text(encoding="utf-8")
INDEX = (FRONTEND / "index.html").read_text(encoding="utf-8")
CSS = (FRONTEND / "styles.css").read_text(encoding="utf-8")


def _fn(name: str) -> str:
    start = APP.index(f"function {name}(")
    return APP[start:APP.index("\n}\n", start)]


def _rule(selector: str) -> str:
    start = CSS.index(selector + " {")
    return CSS[start:CSS.index("}", start)]


def test_one_function_decides_which_field_takes_focus():
    body = _fn("focusDomainField")
    # The visible field of the home page first, the bar's field elsewhere.
    assert body.index(".home-search-input") < body.index("$('domain-input')")
    assert "view-home" in body


def test_nothing_focuses_the_bar_field_directly_any_more():
    # Every caller goes through focusDomainField, which knows the home page.
    for text, name in ((APP, "app.js"), (INDEX, "index.html")):
        assert "getElementById('domain-input').focus()" not in text, name
        assert "$('domain-input').focus()" not in re.sub(
            r"function focusDomainField\(.*?\n}\n", "", text, flags=re.S), name
    assert "focusDomainField();" in _fn("navigate")


def test_the_hidden_bar_field_leaves_the_tab_order():
    rule = _rule("body:has(#view-home.view.active) .navbar .nav-search")
    assert "visibility: hidden" in rule


def test_a_touch_screen_gets_no_scripted_focus():
    # It would raise the keyboard over a page nobody asked to type in.
    assert "(hover: none) and (pointer: coarse)" in _fn("focusDomainField")


def test_the_skip_link_moves_focus_without_changing_the_address():
    tag = re.search(r'<a class="skip-link"[^>]*>', INDEX).group(0)
    assert 'onclick="skipToMain(event)"' in tag
    assert 'href="#wt-main"' in tag            # still a real link without the script
    body = _fn("skipToMain")
    assert "preventDefault()" in body and "main.focus()" in body
    assert re.search(r'<main id="wt-main" tabindex="-1">', INDEX)


def test_an_anchor_in_the_hash_is_never_a_route():
    assert "indexOf('#/') === 0" in _fn("_isRoute")
    nav = _fn("navigate")
    assert nav.index("_isRoute(hash)") < nav.index("const parts")
    listener = APP[APP.index("window.addEventListener('hashchange'"):]
    listener = listener[:listener.index("});")]
    assert listener.index("if (!_isRoute(location.hash)) return;") < listener.index("_go(location.hash)")


def test_the_scan_button_shows_keyboard_focus():
    # The defect: the button listed :focus-visible next to :focus, with the
    # very shadow it had at rest. It then had a ring of its own. Since the
    # redesign there is one ring for the whole interface, an outline, and the
    # button is covered by it as long as no rule of its own takes it away.
    ring = re.search(r"^\s*:focus-visible\s*\{([^}]*)\}", CSS, re.M)
    assert ring, "the global focus ring is gone"
    assert "outline: 2px solid var(--focus)" in ring.group(1)
    for rule in re.findall(r"[^{}]*\.nav-scan-btn[^{}]*:focus[^{}]*\{[^}]*\}", CSS):
        assert "outline: none" not in rule and "outline: 0" not in rule, rule
    assert not re.search(r"\.nav-scan-btn:focus,\s*\.nav-scan-btn:focus-visible", CSS)


# The page itself, under Node: the dialog guard of navigate().
from tests.node_page import needs_node, page  # noqa: E402

_FOCUS_SETUP = (
    "window.__focused = 0;"
    " document.querySelector('.home-search-input').focus = () => { window.__focused++; };"
    # As in the real page: no element carries the classes the guard once looked for.
    " const _qs = document.querySelector; document.querySelector = s => /auth/.test(s) ? null : _qs(s);"
)


@needs_node
def test_home_takes_the_focus_when_no_dialog_is_open():
    out = page(f"page.run({json.dumps(_FOCUS_SETUP)}); page.run(\"navigate('#/')\");"
               " out.focused = page.run('window.__focused');")
    assert out["focused"] == 1


@needs_node
def test_an_open_dialog_keeps_the_focus_when_the_page_goes_home():
    # The sign-in wall opens and sends the visitor home at the same time: the
    # letters of the address went into the search field behind the dialog.
    out = page(f"page.run({json.dumps(_FOCUS_SETUP)});"
               " page.run(\"wtDialogOpened(document.getElementById('auth-overlay'), () => {}, '#auth-email'); navigate('#/')\");"
               " out.focused = page.run('window.__focused');")
    assert out["focused"] == 0
