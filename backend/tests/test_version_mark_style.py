"""The version on the wordmark: a still label, in the site's sans.

Since v2.4 the version is the way into what changed: a hover or a tap opens
the notes of that version. It used to be a title-screen splash, tilted,
breathing in a loop and painted with the accent. The redesign keeps the way
in and drops the splash: nothing loops in this interface but a running scan,
nothing is tilted, and the accent is kept for the main action, the selection
and the focus. What still holds from the earlier rule is the face: a
fixed-width number next to a logo is the terminal cliche the mark was moved
away from.

None of that is visible to a test that renders the page, because the rule is
what it is at rest. So this reads the declaration.
"""
import re
from pathlib import Path

_CSS = (Path(__file__).resolve().parents[2] / "frontend" / "styles.css").read_text(
    encoding="utf-8"
)


def _rule(selector: str) -> str:
    """Return the body of the first rule whose selector list matches exactly."""
    i = _CSS.index(selector)
    j = _CSS.index("{", i)
    return _CSS[j + 1 : _CSS.index("}", j)]


def test_version_mark_uses_the_site_sans() -> None:
    body = _rule(".home-ver-btn {")
    assert "font: inherit" in body, "the mark must be set in the site's sans"
    assert "var(--mono)" not in body, (
        "monospace is the terminal cliche the mark was moved away from"
    )


def test_version_mark_takes_its_colour_from_a_token_and_not_the_accent() -> None:
    body = _rule(".home-ver-btn {")
    colour = re.search(r"(?<!-)\bcolor:\s*([^;]+);", body)
    assert colour, "the mark must state its own colour"
    value = colour.group(1).strip()
    assert re.fullmatch(r"var\(--text[a-z-]*\)", value), (
        "the mark is text: it takes a text token, so it follows the palette"
    )
    assert "var(--accent" not in body, (
        "the accent belongs to the main action, the selection and the focus"
    )


def test_the_version_mark_stands_still() -> None:
    body = _rule(".home-ver-btn {")
    assert "animation" not in body, "nothing loops but a running scan"
    assert "rotate(" not in body, "the mark is upright"
    assert "@keyframes splash" not in _CSS, "the keyframes of the splash went with it"


def test_the_version_string_is_never_parsed_as_html() -> None:
    app = (Path(__file__).resolve().parents[2] / "frontend" / "app.js").read_text(
        encoding="utf-8"
    )
    fn = app[app.index("function showVersionMark") :][:400]
    assert "textContent" in fn and "innerHTML" not in fn, (
        "the version string comes from the API and must never be parsed as HTML"
    )
