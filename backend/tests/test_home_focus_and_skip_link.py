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
    focus = _rule(".nav-scan-btn:focus-visible")
    rest = _rule(".nav-scan-btn:focus:not(:focus-visible)")
    assert "var(--accent)" in focus
    # The two states must not paint the same shadow, which was the defect.
    assert re.search(r"box-shadow:[^;]+;", focus).group(0) != re.search(r"box-shadow:[^;]+;", rest).group(0)
    assert not re.search(r"\.nav-scan-btn:focus,\s*\.nav-scan-btn:focus-visible", CSS)
