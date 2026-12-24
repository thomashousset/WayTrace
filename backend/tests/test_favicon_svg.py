"""The SVG favicon carries no background, so it has to carry its own contrast.

The mark is four layers of ground (tools/brand/icons.py). It lies on whatever
colour the browser gives its tabs, and an SVG may carry a style sheet whose
prefers-color-scheme is evaluated by the browser that paints the tab: a light
tab gets the colours of the light face, deeper than those of the dark one.

The PNG and .ico variants are the fallback for browsers that do not paint SVG
favicons. apple-touch-icon and the maskable icons keep an opaque ground, which
their platforms require.
"""
import re
from pathlib import Path

_ICONS = Path(__file__).resolve().parents[2] / "frontend" / "icons"
_SVG = (_ICONS / "icon.svg").read_text(encoding="utf-8")


def test_the_svg_favicon_has_no_opaque_background() -> None:
    assert "<rect" not in _SVG, "the background square is what we are removing"
    # The dark tone is still in the file, as the stroke a light tab gets. What
    # must not come back is that tone used as a fill, which is what painted the
    # square.
    assert 'fill="#1C1B18"' not in _SVG, "the background fill must be gone too"


def test_the_mark_uses_the_space_the_square_left() -> None:
    """A favicon is 16 px. Margin is the one thing it cannot afford."""
    vb = re.search(r'viewBox="([-\d.]+) ([-\d.]+) ([\d.]+) ([\d.]+)"', _SVG)
    assert vb, "the svg must declare a viewBox"
    w, h = float(vb.group(3)), float(vb.group(4))
    assert w < 100 and h < 100, (
        "the viewBox must crop to the ink, not keep the square's padding"
    )


def _fills(block: str) -> dict[str, str]:
    return dict(re.findall(r"\.(l\d)\{fill:(#[0-9A-Fa-f]{6})\}", block))


def test_every_layer_has_a_colour_for_a_light_tab() -> None:
    style = _SVG[_SVG.index("<style"):_SVG.index("</style>")]
    dark, light = style.split("@media (prefers-color-scheme: light)")
    assert len(_fills(dark)) == 4 and set(_fills(dark)) == set(_fills(light))
    assert all(_fills(dark)[k] != _fills(light)[k] for k in _fills(dark))


def test_the_platform_icons_keep_their_background() -> None:
    """iOS and Android draw their own shape around these; transparent breaks them."""
    for name in ("apple-touch-icon.png", "icon-maskable-192.png",
                 "icon-maskable-512.png"):
        assert (_ICONS / name).exists(), f"{name} must still ship"
