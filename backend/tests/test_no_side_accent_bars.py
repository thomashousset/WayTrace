"""No bar or glow on one edge of an element.

A coloured band down the left side of a selected row, an open rail line, a
callout, a card or a highlighted line of code is ruled out by the owner, who
judges the pattern a cliche of generated interfaces. A selection is told by
its ground, its text colour and weight, and marks inside its content.

What stays allowed: a thin neutral rule between two areas (the edge of a
drawer, the axis of a timeline), and an outline of equal width on all four
sides. This reads the stylesheet, since nothing on a screenshot fails a test.
"""
import re
from pathlib import Path

CSS = (Path(__file__).resolve().parents[2] / "frontend" / "styles.css").read_text(encoding="utf-8")
RULES = re.findall(r"([^{}]+)\{([^{}]*)\}", re.sub(r"/\*.*?\*/", "", CSS, flags=re.S))


def _px(value: str) -> float:
    m = re.match(r"\s*(-?\d*\.?\d+)(px)?", value)
    return abs(float(m.group(1))) if m else 0.0


def test_no_inset_shadow_draws_a_band_on_one_side():
    # Ruled out by the owner: "inset 2px 0 0 var(--accent)" and its kin.
    bad = []
    for selector, body in RULES:
        for shadow in re.findall(r"box-shadow:\s*([^;]+)", body):
            for layer in shadow.split(","):
                m = re.match(r"\s*inset\s+(-?\d*\.?\d+)(px)?\s+(-?\d*\.?\d+)(px)?", layer)
                if m and float(m.group(1)) != 0:
                    bad.append(f"{selector.strip()}: {layer.strip()}")
    assert not bad, "one-sided inset shadow (ruled out by the owner):\n  " + "\n  ".join(bad)


def test_no_left_border_is_thicker_than_a_hairline():
    # Ruled out by the owner: a left edge thicker than the other three.
    bad = []
    for selector, body in RULES:
        for prop, value in re.findall(r"(border-left(?:-width)?|border-inline-start(?:-width)?)\s*:\s*([^;]+)", body):
            widths = [_px(w) for w in re.findall(r"-?\d*\.?\d+px", value)]
            if any(w > 1 for w in widths):
                bad.append(f"{selector.strip()}: {prop}: {value.strip()}")
    assert not bad, "left border thicker than 1px (ruled out by the owner):\n  " + "\n  ".join(bad)


def test_no_coloured_glow_around_an_element():
    # A shadow in the accent is a halo; elevation shadows are neutral tokens.
    bad = [f"{s.strip()}: {sh.strip()}" for s, body in RULES
           for sh in re.findall(r"box-shadow:\s*([^;]+)", body) if "var(--accent" in sh]
    assert not bad, "coloured glow (ruled out by the owner):\n  " + "\n  ".join(bad)
