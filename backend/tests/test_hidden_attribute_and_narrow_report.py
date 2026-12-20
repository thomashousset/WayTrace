"""Layout rules that silently undid what the markup said.

- An element carrying the hidden attribute stayed on screen whenever a class
  gave it a display value, because any author rule outranks the browser's own
  [hidden] rule. The stylesheet patched this one element at a time, and the
  category list of the scope page was missed: it showed all 48 boxes under a
  heading whose "+" and aria-expanded="false" both said folded.
- On a phone the four presence tabs of a report ran off the screen, and the
  page does not scroll sideways, so "Removed" could not be reached.
- On a phone each finding took four lines: the rule that was meant to put
  count, dates and source on one line used display: inline on the children of
  a grid, where every child is a block.
"""
import re
from pathlib import Path

FRONTEND = Path(__file__).resolve().parents[2] / "frontend"
CSS = (FRONTEND / "styles.css").read_text(encoding="utf-8")
INDEX = (FRONTEND / "index.html").read_text(encoding="utf-8")


def test_hidden_wins_over_any_display_rule():
    assert re.search(r"^\s*\[hidden\]\s*\{\s*display:\s*none\s*!important;\s*\}", CSS, re.M)


def test_the_category_list_of_the_scope_page_ships_folded():
    tag = re.search(r'<div class="catpick[^"]*" id="scope-cats"[^>]*>', INDEX).group(0)
    assert re.search(r"\shidden\b", tag)
    head = re.search(r'<div[^>]*id="scope-cats-head"[^>]*>', INDEX).group(0)
    assert 'aria-expanded="false"' in head
    # .catpick sets display: flex, which is what used to defeat the attribute.
    assert re.search(r"\.catpick\s*\{[^}]*display:\s*flex", CSS)


def test_the_presence_tabs_wrap_instead_of_leaving_the_screen():
    assert re.search(r"^\s*\.wt-tabs\s*\{\s*flex-wrap:\s*wrap;\s*\}", CSS, re.M)


def _narrow_rows() -> str:
    # The rows are a table since the redesign. Under 1200px the table is laid
    # out as a grid of two lines per finding (the columns asked for do not
    # fit a narrower line), and that holds down to a phone.
    start = CSS.index("@media (max-width: 1199px) {\n      .findings, .findings > tbody { display: block; }")
    return CSS[start:CSS.index("\n    }\n", start)]


def test_a_finding_takes_two_lines_on_a_phone_not_four():
    block = _narrow_rows()
    row = re.search(r"\.findings > tbody > tr\.r2-row \{([^}]*)\}", block).group(1)
    # A wrapping row: a grid sized to its content let a long value push the
    # line past the screen.
    assert "display: flex" in row and "flex-wrap: wrap" in row
    # The value has the first line with its buttons; state, trace and dates
    # share the next.
    assert re.search(r"\.findings \.c-val \{ order: 1; flex: 1 1 calc\(100% - \d+px\); \}", block)
    for cell, n in (("c-state", 4), ("c-trace", 5), ("c-first", 6), ("c-last", 7)):
        assert re.search(r"\.findings \.%s \{ order: %d;" % (cell, n), block), cell
    assert "grid-template-columns: 1fr;" not in block
