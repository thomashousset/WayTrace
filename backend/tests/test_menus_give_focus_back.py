"""A menu closed gives the focus back to its button, and closes when the
keyboard leaves it.

- Choosing an item of a menu (a download of Export, a scan of Compare...)
  took the focus with the item: it fell on the body, and the next Tab began
  again from the top of the page. Escape in the dialogs opened from the
  Feedback menu, the password dialog and the calendar of the scope page did
  the same.
- A menu stayed open when Tab left it, over the list the focus went on in.
- The entries of the Feedback menu were links playing buttons, which the
  space bar does not press.

The page's own code runs under Node, on tests/fake_page.js, with elements of
its own where the fake page cannot tell what contains what.
"""
import re
from pathlib import Path

from tests.node_page import needs_node, page

FRONTEND = Path(__file__).resolve().parents[2] / "frontend"
APP = (FRONTEND / "app.js").read_text(encoding="utf-8")
INDEX = (FRONTEND / "index.html").read_text(encoding="utf-8")

_MENU = """
page.run(`window.__focused = '';
  const el = (name, kids = []) => ({ name, open: true, focus() { __focused = name; },
    contains: (x) => x === this || kids.includes(x), closest: () => true, querySelector: () => null });
  window.__item = el('item'); window.__summary = el('summary');
  window.__menu = { open: true, contains: (x) => x === __item || x === __summary, querySelector: () => __summary };
  document.querySelectorAll = (s) => s === 'details.wt-menu[open]' && __menu.open ? [__menu] : [];`);
"""


@needs_node
def test_an_item_chosen_gives_the_focus_back_to_the_menu_button():
    out = page(_MENU + """
page.run("document.activeElement = __item; wtMenuDismiss({ type: 'click', target: __item })");
out.focused = page.run('__focused'); out.open = page.run('__menu.open');
""")
    assert out == {"focused": "summary", "open": False}


@needs_node
def test_what_an_item_opened_keeps_the_focus():
    # The export drawer took it before the menu closed: it is not taken back.
    out = page(_MENU + """
page.run("document.activeElement = { name: 'drawer' }; wtMenuDismiss({ type: 'click', target: __item })");
out.focused = page.run('__focused');
""")
    assert out["focused"] == ""


@needs_node
def test_the_calendar_closed_gives_the_focus_back_to_its_button():
    out = page("""
page.run(`window.__focused = ''; const pop = document.getElementById('scal-pop'); pop.hidden = false;
  const inner = { name: 'day' }; pop.contains = (x) => x === inner; document.activeElement = inner;
  document.getElementById('scal-field').focus = () => { __focused = 'scal-field'; };
  scalClose();`);
out.focused = page.run('__focused');
""")
    assert out["focused"] == "scal-field"


def test_a_menu_closes_when_the_keyboard_leaves_it():
    listener = APP[APP.index("document.addEventListener('focusin', (e) => {"):]
    listener = listener[:listener.index("});")]
    assert "details.wt-menu[open]" in listener and "if (!d.contains(e.target)) d.open = false" in listener


def test_the_syntax_example_gives_the_focus_to_the_field():
    hints = (FRONTEND / "hints.js").read_text(encoding="utf-8")
    run = hints[hints.index("function run(q)"):]
    run = run[:run.index("\n  }\n")]
    assert run.index("report2AddQuery(q, true)") < run.index("getElementById('r2-filter')?.focus()")
