"""Every theme the themes page offers must be readable, not only the default.

test_palette_contrast.py measures the stylesheet, which is the default theme.
The twenty presets, and any palette built with the two pickers, are computed
in the browser by the theme engine of app.js: 17 of their 40 faces put text or
the accent under 4.5:1 on one of their own surfaces, and nothing measured it.

The engine now derives borders by contrast and holds text, accent and focus
to a ratio, so no face can fall under it. This test checks that claim for
every preset. It cannot run JavaScript, so it carries a line-for-line copy of
the engine's arithmetic; the first test fails as soon as the engine's source
changes, which is the moment the copy has to be brought back in step.
"""
import hashlib
import json
import math
import re
from pathlib import Path

import pytest

APP = Path(__file__).resolve().parents[2] / "frontend" / "app.js"
pytestmark = pytest.mark.skipif(not APP.exists(), reason="frontend not present")
JS = APP.read_text(encoding="utf-8") if APP.exists() else ""

# sha256 of the engine's source, from "function _lum(" to computeThemeVars.
ENGINE_SHA256 = "3f3b4e1f682450ad573568b66d35801cf8ba69ec75f37286149e318ca2a922d9"


def _engine_source() -> str:
    start = JS.index("function _lum(hex) {")
    return JS[start:JS.index("// -> {dark: {...}, light: {...}}", start)]


def test_the_copy_below_is_the_engine_that_ships():
    digest = hashlib.sha256(_engine_source().encode("utf-8")).hexdigest()
    assert digest == ENGINE_SHA256, (
        "the theme engine of app.js changed: bring the functions of this file "
        "back in step with it, then set ENGINE_SHA256 to " + digest
    )


# --- the engine, in Python --------------------------------------------------

def _round(x: float) -> int:
    return math.floor(x + 0.5)          # Math.round: halves go up


def hsl_hex(h: float, s: float, l: float) -> str:
    s = max(0, min(100, s)) / 100
    l = max(0, min(100, l)) / 100
    a = s * min(l, 1 - l)

    def f(n):
        k = (n + ((h % 360) + 360) % 360 / 30) % 12
        return _round(255 * (l - a * max(-1, min(k - 3, min(9 - k, 1)))))
    return "#%02X%02X%02X" % (f(0), f(8), f(4))


def hex_rgb(hx: str):
    n = int(hx[1:], 16)
    return [(n >> 16) & 255, (n >> 8) & 255, n & 255]


def hex_hsl(hx: str):
    r, g, b = (v / 255 for v in hex_rgb(hx))
    mx, mn = max(r, g, b), min(r, g, b)
    l = (mx + mn) / 2
    if mx == mn:
        return [0, 0, l * 100]
    d = mx - mn
    s = d / (2 - mx - mn) if l > 0.5 else d / (mx + mn)
    if mx == r:
        h = ((g - b) / d + (6 if g < b else 0)) * 60
    elif mx == g:
        h = ((b - r) / d + 2) * 60
    else:
        h = ((r - g) / d + 4) * 60
    return [h, s * 100, l * 100]


def lum(hx: str) -> float:
    c = [v / 255 for v in hex_rgb(hx)]
    c = [v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4 for v in c]
    return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]


def contrast(a: str, b: str) -> float:
    la, lb = lum(a), lum(b)
    return (max(la, lb) + 0.05) / (min(la, lb) + 0.05)


def legible(hx: str, grounds, ratio: float) -> str:
    up = lum(grounds[0]) < 0.18
    h, s, l = hex_hsl(hx)
    out = hx
    while 0 < l < 100 and any(contrast(out, g) < ratio for g in grounds):
        l += 1 if up else -1
        out = hsl_hex(h, s, l)
    return out


def dark_ramp(bg):
    h, s, l = bg
    n = min(s + 3.5, 28)
    g = [hsl_hex(h, s, l), hsl_hex(h, s + 1, l + 2.5)]
    line = lambda r: legible(hsl_hex(h, n, l), g, r)
    return {
        "--bg": g[0], "--surface": g[1],
        "--surface2": hsl_hex(h, s + 2, l + 6), "--surface3": hsl_hex(h, s + 3.5, l + 10),
        "--border-subtle": line(1.17), "--border": line(1.43), "--border-hover": line(2.2),
        "--border-strong": line(3.2), "--text-disabled": line(3.2),
    }


def light_ramp(bg):
    h, s, l = bg
    n = min(s + 6, 28)
    g = [hsl_hex(h, s, l), hsl_hex(h, s, min(l + 2.5, 97))]
    line = lambda r: legible(hsl_hex(h, n, l), g, r)
    return {
        "--bg": g[0], "--surface": g[1],
        "--surface2": hsl_hex(h, s + 6, l - 5.5), "--surface3": hsl_hex(h, s + 8, l - 12),
        "--border-subtle": line(1.19), "--border": line(1.42), "--border-hover": line(2.17),
        "--border-strong": line(3.5), "--text-disabled": line(2.9),
    }


INK = "#14110E"


def accent_vars(ac: str, mode: str, grounds):
    dark = mode == "dark"
    h, s, _ = hex_hsl(ac)
    bg_l = hex_hsl(grounds[0])[2]
    fg = "#FFFFFF" if contrast("#FFFFFF", ac) > contrast(INK, ac) else INK
    fill = legible(ac, [fg], 4.5)
    fh, fs, fl = hex_hsl(fill)
    soft = hsl_hex(h, min(s, 54), bg_l + 8) if dark else hsl_hex(h, s, bg_l - 5)
    text = legible(ac, grounds + [soft], 4.5)
    th, ts, tl = hex_hsl(text)
    return {
        "--accent": text, "--focus": text,
        "--accent-fill": fill, "--accent-fg": fg,
        "--accent-fill-hover": legible(hsl_hex(fh, fs, fl + (5 if dark else -5)), [fg], 4.5),
        "--accent-fill-active": legible(hsl_hex(fh, fs, fl + (-6 if dark else -10)), [fg], 4.5),
        "--accent-soft": soft,
        "--accent-line": hsl_hex(h, min(s, 66), bg_l + 22) if dark else hsl_hex(h, min(s, 78), bg_l - 25),
        "--accent-text": "#FFFFFF" if contrast("#FFFFFF", text) > contrast(INK, text) else INK,
        "--accent-dim": hsl_hex(th, ts, tl - 8),
    }


def theme_face(mode: str, bg, ac: str, x, default):
    v = dark_ramp(bg) if mode == "dark" else light_ramp(bg)
    grounds = [v["--bg"], v["--surface"], v["--surface2"]]
    accent = accent_vars(ac, mode, grounds)
    own = {"--text": default["--text"], "--text-dim": default["--text-dim"],
           "--text-faint": default["--text-faint"], "--text-bright": default["--text"]}
    own.update(x or {})
    dim = grounds + [v["--surface3"], accent["--accent-soft"]]
    for k, val in own.items():
        v[k] = legible(val, dim if k == "--text-dim" else grounds, 4.5) if k.startswith("--text") else val
    v["--tier-background"] = v["--state-absent"] = v["--text-faint"]
    v["--tier-background-soft"] = v["--surface3"]
    v["--state-removed"] = v["--text"]
    v.update(accent)
    return v


# --- the presets, read from app.js -------------------------------------------

def _js_object(text: str):
    text = re.sub(r"(?<![\w'-])([a-z]+):", r'"\1":', text).replace("'", '"')
    return json.loads(re.sub(r",\s*([}\]])", r"\1", text))      # JSON has no trailing comma


def _presets():
    block = JS[JS.index("const THEME_PRESETS = ["):]
    block = block[block.index("[") + 1:block.index("\n];")]
    return [_js_object(line.strip().rstrip(",")) for line in block.splitlines() if line.strip().startswith("{")]


def _default():
    block = JS[JS.index("const THEME_DEFAULT = {"):]
    block = block[block.index("{"):block.index("\n};") + 2]
    return _js_object(re.sub(r"\s+", " ", block))


PRESETS = _presets() if JS else []
DEFAULT = _default() if JS else {}
FACES = [(p["id"], mode, theme_face(mode, p[key]["bg"], p[key]["ac"], p[key].get("x"), DEFAULT[mode]))
         for p in PRESETS for mode, key in (("dark", "d"), ("light", "l"))]
SURFACES = ("--bg", "--surface", "--surface2")


def test_every_preset_was_read():
    assert len(PRESETS) >= 20 and len(FACES) == 2 * len(PRESETS)
    # One face computed by the engine itself, as an anchor for the copy.
    truffe_light = next(f for i, m, f in FACES if i == "truffe" and m == "light")
    assert truffe_light["--accent"] == "#A8471A"
    assert truffe_light["--accent-fill"] == "#C3521E"
    assert truffe_light["--border-strong"] == "#6C81A0"


@pytest.mark.parametrize("ident,mode,face", FACES, ids=[f"{i}-{m}" for i, m, _ in FACES])
def test_a_preset_face_is_readable(ident, mode, face):
    low = []

    def need(fg, bg, minimum):
        r = contrast(face[fg], face[bg])
        if r < minimum:
            low.append(f"{fg} ({face[fg]}) on {bg} ({face[bg]}) = {r:.2f}, wants {minimum}")

    for token in ("--text", "--text-dim", "--text-faint", "--text-bright", "--accent"):
        for ground in SURFACES:
            need(token, ground, 4.5)
    need("--accent", "--accent-soft", 4.5)
    # The secondary text of a line ticked or open, and of the filters in force.
    for ground in ("--surface3", "--accent-soft"):
        need("--text-dim", ground, 4.5)
    for fill in ("--accent-fill", "--accent-fill-hover", "--accent-fill-active"):
        need("--accent-fg", fill, 4.5)
    need("--accent-text", "--accent", 4.5)
    # A field is told from the page by its outline; the ring marks the focus.
    for ground in ("--bg", "--surface"):
        need("--border-strong", ground, 3.0)
        need("--focus", ground, 3.0)
    assert not low, f"{ident} ({mode}):\n  " + "\n  ".join(low)
