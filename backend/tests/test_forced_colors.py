"""What is drawn only by a background must stay drawn in forced colours.

High contrast modes (Windows, Firefox's own colours) paint every background
in the colour of the page. A radio button whose dot is a background then
looks empty when it is chosen, a switch has no state, the bars of the years
and the marks of the states are gone. No screen of the walk runs in that
mode, so this reads the rule that keeps them.
"""
import re
from pathlib import Path

CSS = (Path(__file__).resolve().parents[2] / "frontend" / "styles.css").read_text(encoding="utf-8")


def _forced() -> tuple[int, str]:
    at = CSS.index("@media (forced-colors: active)")
    i = CSS.index("{", at) + 1
    depth, k = 1, i
    while depth:
        depth += {"{": 1, "}": -1}.get(CSS[k], 0)
        k += 1
    return at, CSS[i:k - 1]


def test_a_chosen_radio_and_a_switch_are_seen_in_forced_colours():
    at, block = _forced()
    # After the boxes it redraws, or they win.
    assert at > CSS.index('input[type="checkbox"].switch:checked::after')
    rule = re.search(r'([^{}]*input\[type="radio"\]:checked::after[^{}]*)\{([^}]*)\}', block)
    assert rule, "the dot of a chosen radio"
    for box in ('input[type="checkbox"]:indeterminate::after', 'input[type="checkbox"].switch::after'):
        assert box in rule.group(1)
    assert "background: CanvasText" in rule.group(2) and "forced-color-adjust: none" in rule.group(2)


def test_the_bars_and_the_marks_keep_their_drawing():
    _, block = _forced()
    kept = re.search(r"([^{}]*\.glyph[^{}]*)\{\s*forced-color-adjust: none;\s*\}", block)
    assert kept
    for part in (".yr i", ".glyph", ".shape", ".trace", ".tl-bar i", ".r2-density i", ".sc-key i", ".st-mark::before"):
        assert part in kept.group(1), part
    # The marks of the states in colours of the system, whatever the theme.
    for token in ("--state-present", "--state-absent", "--state-removed"):
        assert re.search(token + r": (CanvasText|GrayText) !important", block), token


def test_the_end_of_a_removed_trace_stays_a_ring():
    # The trace keeps the colours of the theme, and the ring of a value
    # removed is filled with its page: dark on the light page of the system,
    # it would read as the dot of a value still there.
    assert re.search(r"\.trace\.is-removed \.trace-b \{[^}]*background: var\(--row-bg, var\(--bg\)\)", CSS)
    _, block = _forced()
    assert re.search(r"\.trace\.is-removed \.trace-b \{\s*background: Canvas;\s*\}", block)


def test_what_is_chosen_or_open_is_outlined_in_forced_colours():
    """The tint of a category chosen, of a classement pressed and of the line
    a detail is open on is painted over with the page."""
    _, block = _forced()
    rule = re.search(r"([^{}]*\.r2-rlink\.on[^{}]*)\{([^}]*)\}", block)
    assert rule, "the rule of what is chosen"
    for part in (".r2-rall.on", '.btn[aria-pressed="true"]', ".r2-row:is(.is-open, .was-open) > td"):
        assert part in rule.group(1), part
    assert "outline: 2px solid Highlight" in rule.group(2)


def test_a_404_is_hollow_and_the_cells_of_the_timeline_take_one_hue():
    """A 200 and a 404 differed by their lightness alone; the cells of the
    timeline by the colour of their year and their count at once."""
    gone = re.search(r"\.sfz \.trace-in > \.sf-gone, \.u-key \.sf-gone \{([^}]*)\}", CSS).group(1)
    assert "background: none" in gone and "inset 0 0 0 1.5px var(--state-removed)" in gone
    cell = re.search(r"\n\s*\.r2-density i \{([^}]*)\}", CSS).group(1)
    assert "var(--trace) var(--o)" in cell and "var(--f)" not in cell
