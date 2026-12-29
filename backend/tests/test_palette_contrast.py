"""Both palettes must stay readable, not just look right to whoever picked them.

The light theme shipped an accent that failed WCAG AA as a text colour on every
one of its own surfaces, and six rules painted #fff on the accent fill instead
of using --accent-text, which put the navbar Scan button at 2.87 in dark mode.
Nothing caught either, because contrast is invisible until someone measures it.

These read the real stylesheet, so a future palette edit is checked by the same
numbers rather than by eye.
"""
import colorsys
import re
from pathlib import Path

import pytest

CSS = Path(__file__).resolve().parents[2] / "frontend" / "styles.css"
pytestmark = pytest.mark.skipif(not CSS.exists(), reason="frontend not present")

AA_NORMAL = 4.5   # body-size text
AA_LARGE = 3.0    # >=24px, or >=18.66px bold


def _lum(hex_colour: str) -> float:
    h = hex_colour.lstrip("#")
    chan = [int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    chan = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in chan]
    return 0.2126 * chan[0] + 0.7152 * chan[1] + 0.0722 * chan[2]


def contrast(a: str, b: str) -> float:
    la, lb = _lum(a), _lum(b)
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


def _vars(scope: str) -> dict[str, str]:
    """Hex custom properties declared in :root or in [data-theme="light"]."""
    src = CSS.read_text(encoding="utf-8")
    start = src.index(scope)
    block = src[start:src.index("\n    }", start)]
    return dict(re.findall(r"(--[a-z0-9-]+):\s*(#[0-9A-Fa-f]{6})", block))


DARK = _vars(":root {")
LIGHT = _vars('[data-theme="light"] {')

# Text colours that land on a plain surface somewhere in the app, and the
# surfaces they can land on.
SURFACES = ("--bg", "--surface", "--surface2")
ON_SURFACE = ("--text", "--text-dim", "--text-faint", "--text-bright", "--accent", "--green")


@pytest.mark.parametrize("palette,name", [(DARK, "dark"), (LIGHT, "light")])
def test_every_text_colour_passes_AA_on_every_surface(palette, name):
    failures = []
    for fg in ON_SURFACE:
        for bg in SURFACES:
            if fg not in palette or bg not in palette:
                continue
            r = contrast(palette[fg], palette[bg])
            if r < AA_NORMAL:
                failures.append(f"{name}: {fg} ({palette[fg]}) on {bg} ({palette[bg]}) = {r:.2f}")
    assert not failures, "below AA:\n  " + "\n  ".join(failures)


@pytest.mark.parametrize("palette,name", [(DARK, "dark"), (LIGHT, "light")])
def test_accent_text_is_readable_on_the_accent_fill(palette, name):
    """--accent-text exists precisely so the label on an accent button follows
    the palette. In dark mode the fill is a light orange and the label must be
    near-black; six rules hardcoded #fff and sat at 2.87."""
    r = contrast(palette["--accent-text"], palette["--accent"])
    assert r >= AA_NORMAL, f"{name}: --accent-text on --accent = {r:.2f}"


def test_no_rule_hardcodes_white_on_the_accent_fill():
    src = CSS.read_text(encoding="utf-8")
    bad = re.findall(r"background:\s*var\(--accent\);\s*color:\s*#fff", src, re.IGNORECASE)
    assert not bad, (
        f"{len(bad)} rule(s) paint white on the accent fill instead of var(--accent-text); "
        "that is unreadable in whichever theme has a light accent"
    )


# ---------------------------------------------------------------------------
# The tokens of the redesign. Every pair below is one the interface actually
# puts together: a label on its fill, a tint under its own colour, a line
# around a field.
# ---------------------------------------------------------------------------

BOTH = [(DARK, "dark"), (LIGHT, "light")]


def _check(palette, name, pairs, minimum):
    failures = []
    for fg, bg in pairs:
        assert fg in palette and bg in palette, f"{name}: {fg} or {bg} is not a hex token of the block"
        r = contrast(palette[fg], palette[bg])
        if r < minimum:
            failures.append(f"{name}: {fg} ({palette[fg]}) on {bg} ({palette[bg]}) = {r:.2f}")
    assert not failures, f"below {minimum}:\n  " + "\n  ".join(failures)


@pytest.mark.parametrize("palette,name", BOTH)
def test_the_label_of_the_main_button_is_readable_in_its_three_states(palette, name):
    """The fill and the text accent are two tokens since the light face: the
    button keeps a vivid amber there, which white could not be read on."""
    _check(palette, name, [("--accent-fg", "--accent-fill"), ("--accent-fg", "--accent-fill-hover"),
                           ("--accent-fg", "--accent-fill-active")], AA_NORMAL)


@pytest.mark.parametrize("palette,name", BOTH)
def test_the_accent_reads_on_its_own_tint(palette, name):
    _check(palette, name, [("--accent", "--accent-soft")], AA_NORMAL)


@pytest.mark.parametrize("palette,name", BOTH)
def test_text_stays_readable_on_the_pressed_surface(palette, name):
    """--surface3 carries the active option of a segmented control, a neutral
    tag and the toast: text on it is not an accident."""
    _check(palette, name, [(fg, "--surface3") for fg in ("--text", "--text-dim", "--text-faint")], AA_NORMAL)


TIERS = ("leak", "pivot", "context", "background")
STATUSES = ("ok", "warn", "danger", "info")


@pytest.mark.parametrize("palette,name", BOTH)
def test_each_tier_reads_as_text_and_on_its_tint(palette, name):
    pairs = [(f"--tier-{t}", bg) for t in TIERS for bg in SURFACES]
    pairs += [(f"--tier-{t}", f"--tier-{t}-soft") for t in TIERS]
    _check(palette, name, pairs, AA_NORMAL)


@pytest.mark.parametrize("palette,name", BOTH)
def test_each_presence_state_reads_as_text_and_on_its_tint(palette, name):
    pairs = [(s, bg) for s in ("--state-present", "--state-absent", "--state-removed") for bg in SURFACES]
    pairs.append(("--state-present", "--state-present-soft"))
    _check(palette, name, pairs, AA_NORMAL)


@pytest.mark.parametrize("palette,name", BOTH)
def test_each_status_reads_as_text_on_its_tint_and_under_body_text(palette, name):
    """A status colour is set as text (a failed scan), as a tag on its tint,
    and its tint is the ground of a callout whose text is --text."""
    pairs = [(f"--{s}", bg) for s in STATUSES for bg in SURFACES]
    pairs += [(f"--{s}", f"--{s}-soft") for s in STATUSES]
    pairs += [("--text", f"--{s}-soft") for s in STATUSES]
    _check(palette, name, pairs, AA_NORMAL)


@pytest.mark.parametrize("palette,name", BOTH)
def test_the_outline_of_a_field_and_the_focus_ring_reach_three_to_one(palette, name):
    """WCAG 1.4.11: what tells a field from the page around it is its border,
    so that border needs 3:1 against the grounds a field is drawn on. The
    focus ring is the same kind of object."""
    pairs = [("--border-strong", "--bg"), ("--border-strong", "--surface")]
    pairs += [("--focus", bg) for bg in SURFACES]
    _check(palette, name, pairs, AA_LARGE)


def _rule(selector: str) -> str:
    src = CSS.read_text(encoding="utf-8")
    start = src.index(selector)
    return src[start:src.index("}", start)]


@pytest.mark.parametrize("palette,name", BOTH)
def test_a_box_on_the_open_row_keeps_its_outline(palette, name):
    """An unchecked box is told from its row by its border alone, and the
    row a detail is open on is drawn on --surface3 (.dt tbody tr.is-open):
    the dark face's border was 2.61:1 there."""
    _check(palette, name, [("--border-strong", "--surface2"), ("--border-strong", "--surface3")], AA_LARGE)


def _token(rule: str, prop: str) -> str:
    m = re.search(r"(?:^|[\s;{])" + re.escape(prop) + r":\s*var\((--[a-z0-9-]+)\)", rule)
    assert m, f"no {prop}: var(--…) in {rule[:80]!r}"
    return m.group(1)


@pytest.mark.parametrize("palette,name", BOTH)
def test_a_checked_control_and_a_progress_bar_reach_three_to_one(palette, name):
    """WCAG 1.4.11. The edge of a checked box, radio or switch, the colour
    of the native controls, and the fill of a progress bar, against every
    ground they are drawn on. The light face's fill, #F58028, is 2.62:1 on
    white: they take a token that reaches 3:1 there."""
    src = CSS.read_text(encoding="utf-8")
    edge = _token(_rule('input[type="checkbox"]:checked, input[type="checkbox"]:indeterminate'), "border-color")
    native = re.search(r"accent-color:\s*var\((--[a-z0-9-]+)\)", src).group(1)
    fill = _token(_rule(".progress > i, .pub-run-bar-fill {"), "background")
    track = _token(_rule(".progress, .pub-run-bar, .scope-wait-bar {"), "background")
    grounds = SURFACES + ("--surface3",)
    pairs = [(edge, bg) for bg in grounds] + [(native, bg) for bg in grounds]
    pairs += [(fill, track)] + [(fill, bg) for bg in SURFACES]
    _check(palette, name, pairs, AA_LARGE)


def test_fields_are_outlined_with_the_token_that_reaches_three_to_one():
    """The measure above is worth nothing if the field uses another border."""
    body = _rule("\n    .input")
    assert "border: 1px solid var(--border-strong)" in body


def test_the_default_theme_card_repeats_the_stylesheet():
    """app.js draws the card of the default theme, and seeds the text ramp of
    every preset, from a copy of a few tokens. The palette used to be defined
    twice that way and the two copies had drifted apart."""
    js = (CSS.parent / "app.js").read_text(encoding="utf-8")
    block = js[js.index("const THEME_DEFAULT = {"):]
    block = block[:block.index("\n};")]
    for face, palette in (("dark", DARK), ("light", LIGHT)):
        part = block[block.index(face + ":"):]
        part = part[:part.index("}")]
        copied = dict(re.findall(r"'(--[a-z0-9-]+)':\s*'(#[0-9A-Fa-f]{6})'", part))
        assert len(copied) >= 6, f"{face}: could not read the copy in app.js"
        for token, value in copied.items():
            assert palette[token].upper() == value.upper(), (
                f"{face}: {token} is {value} in app.js and {palette[token]} in styles.css")


@pytest.mark.parametrize("palette,name", [(DARK, "dark"), (LIGHT, "light")])
def test_the_toast_label_is_readable_on_the_toast(palette, name):
    """The toast is a pill filled with --text. Its label was a fixed cream,
    which is the colour of --text in dark mode: 1.06 to 1, on the message that
    confirms every copy and reports every error. The label now takes --bg,
    the one colour every palette guarantees against --text."""
    src = CSS.read_text(encoding="utf-8")
    start = src.index("\n    .toast {")
    rule = src[start:src.index("}", start)]
    bg = re.search(r"background:\s*var\((--[a-z0-9-]+)\)", rule).group(1)
    fg = re.search(r"[;\s]color:\s*var\((--[a-z0-9-]+)\)", rule)
    assert fg, "the toast label must follow the palette, not a fixed colour"
    r = contrast(palette[fg.group(1)], palette[bg])
    assert r >= AA_NORMAL, f"{name}: toast label {fg.group(1)} on {bg} = {r:.2f}"


@pytest.mark.parametrize("palette,name", BOTH)
def test_no_colour_of_the_palette_is_yellow(palette, name):
    """The scale goes from violet to orange by way of green, and the rest has
    no hue of its own. The mark of a word found, the callouts and the banner
    of a long queue were yellow, and olive or mustard in the dark face."""
    yellow = []
    for token, value in palette.items():
        r, g, b = (int(value[i:i + 2], 16) / 255 for i in (1, 3, 5))
        h, _, s = colorsys.rgb_to_hls(r, g, b)
        if s > .15 and 38 <= h * 360 <= 75:
            yellow.append(f"{token} {value}")
    assert not yellow, f"{name}: " + ", ".join(yellow)


@pytest.mark.parametrize("palette,name", BOTH)
def test_a_word_found_reads_on_its_mark(palette, name):
    _check(palette, name, [("--text", "--mark")], AA_NORMAL)


@pytest.mark.parametrize("palette,name", BOTH)
def test_a_warning_is_never_paler_than_the_text_it_stands_for(palette, name):
    """Without a hue, the line that says why a scan cannot start took the ink
    of secondary text: paler than the ordinary line it replaces, and the same
    as the legal notice under it."""
    for bg in SURFACES + ("--warn-soft",):
        assert contrast(palette["--warn"], palette[bg]) >= contrast(palette["--text"], palette[bg]), f"{name}: --warn on {bg}"
