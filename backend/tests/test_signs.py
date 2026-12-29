"""A state and a tier are read by their shape before their tint
(frontend/styles.css): in grey, as a deuteranope or in forced colours, the
shape is all that is left. The disc and the ring are the states'."""
import re
from pathlib import Path

CSS = re.sub(r"/\*.*?\*/", "", (Path(__file__).resolve().parents[2] / "frontend" / "styles.css").read_text(encoding="utf-8"), flags=re.S)
STATES = ("present", "quiet", "removed", "pagegone", "unread", "undet")
TIERS = ("leak", "pivot", "context", "background")


def _decl(selector: str) -> str:
    """The declarations of every rule whose list of selectors names this one."""
    return ";".join(body.strip() for sel, body in re.findall(r"([^{}]+)\{([^{}]*)\}", CSS)
                    if selector in [s.strip() for s in sel.split(",")])


def _shape(decl: str) -> str:
    # What is left once the colour is taken away.
    return re.sub(r"var\(--(state|tier)[\w-]*(, currentColor)?\)", "C", decl)


def test_no_two_states_differ_by_their_colour_alone():
    """Not captured again was the disc of a value still there, in grey."""
    shapes = {s: _shape(_decl(".glyph-" + s)) for s in STATES}
    assert all(shapes.values()), shapes
    assert len(set(shapes.values())) == len(STATES), shapes


def test_no_tier_is_a_disc_or_a_ring():
    """Context was the disc of a value still there, background the ring of
    one removed. They are two triangles, the second hollow."""
    shapes = {t: _decl(f".tier-{t} .shape") for t in TIERS}
    for tier, decl in shapes.items():
        assert decl and "radius-full" not in decl and "border:" not in decl, tier
    assert "polygon(50% 0, 100% 100%, 0 100%)" in shapes["context"]
    assert "evenodd" in shapes["background"]
    assert len({_shape(d) for d in shapes.values()}) == len(TIERS)
