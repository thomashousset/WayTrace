#!/usr/bin/env python3
"""Draw the WayTrace mark: every icon of frontend/icons/, and the symbol of
index.html, from one geometry and the colours of the stylesheet.

    python tools/brand/icons.py            write the icons
    python tools/brand/icons.py --check    say whether they are up to date

The mark is a block of ground cut open: four folded layers, the latest on
top, whose surface draws a W. It is the strata of a report (frontend/strata.js)
at the size of a stamp, so it takes its colours from the same tokens
(--st-0 the oldest, --st-4 the latest). Standard library only: the PNG are
filled here, line by line, with the exact share of each pixel in x and sixteen
lines to a pixel in y.
"""
from __future__ import annotations

import re
import struct
import sys
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ICONS = ROOT / "frontend" / "icons"
CSS = ROOT / "frontend" / "styles.css"

SIZE = 64                       # the mark's own units
XS = (0, 17, 32, 47, 64)        # the four strokes of the W
TOP, STEP, DEPTH, MIDDLE, FLATTEN = 3, 12.6, 33, .40, .11
RADIUS = 7
LAYERS = (4, 3, 2, 0)           # the tokens of the layers, from the top
GROUND = "--bg"
# What a system may ask of favicon.ico: a tab, a shortcut, a desktop icon.
ICO = (16, 24, 32, 48, 64, 128, 256)


def tokens(face: str) -> dict[str, str]:
    css = CSS.read_text(encoding="utf-8")
    light = css.index('[data-theme="light"] {')
    block = css[css.index(":root {"):light] if face == "dark" else css[light:css.index("}", light)]
    return dict(re.findall(r"(--[a-z0-9-]+):\s*(#[0-9A-Fa-f]{6})", block))


def surface(n: int) -> list[tuple[float, float]]:
    """The top edge of layer n: the W, flatter the deeper it lies."""
    y, a = TOP + n * STEP, DEPTH * (1 - FLATTEN * n)
    return list(zip(XS, (y, y + a, y + a * MIDDLE, y + a, y)))


def _num(v: float) -> str:
    return f"{v:.2f}".rstrip("0").rstrip(".")


def paths() -> list[str]:
    out = []
    for n in range(len(LAYERS)):
        top = "M" + "L".join(f"{_num(x)} {_num(y)}" for x, y in surface(n))
        if n + 1 < len(LAYERS):
            # A hair under the next layer, so that no ground shows between.
            out.append(top + "".join(f"L{_num(x)} {_num(y + .6)}" for x, y in reversed(surface(n + 1))) + "Z")
        else:
            r, s = RADIUS, SIZE
            out.append(top + f"V{s - r}A{r} {r} 0 0 1 {s - r} {s}H{r}A{r} {r} 0 0 1 0 {s - r}Z")
    return out


def symbol() -> str:
    """For the sprite of index.html: the colours are the theme's."""
    return '<symbol id="i-mark" viewBox="0 0 64 64">' + "".join(
        f'<path d="{d}" fill="var(--st-{t})"/>' for d, t in zip(paths(), LAYERS)) + "</symbol>"


def svg() -> str:
    dark, light = tokens("dark"), tokens("light")
    rules = "".join(f".l{i}{{fill:{dark[f'--st-{t}']}}}" for i, t in enumerate(LAYERS))
    rules += "@media (prefers-color-scheme: light){" + "".join(
        f".l{i}{{fill:{light[f'--st-{t}']}}}" for i, t in enumerate(LAYERS)) + "}"
    return ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">\n'
            "  <!-- Written by tools/brand/icons.py: four layers of a site, the latest on top. -->\n"
            f"  <style>{rules}</style>\n"
            + "".join(f'  <path class="l{i}" d="{d}"/>\n' for i, d in enumerate(paths())) + "</svg>\n")


# --- PNG ---------------------------------------------------------------------

def _polygons() -> list[list[tuple[float, float]]]:
    from math import cos, pi, sin
    out = []
    for n in range(len(LAYERS)):
        points = surface(n)
        if n + 1 < len(LAYERS):
            points = points + [(x, y + .6) for x, y in reversed(surface(n + 1))]
        else:
            r, s = RADIUS, SIZE
            arc = [i * pi / 24 for i in range(13)]
            points = (points + [(s - r + r * cos(a), s - r + r * sin(a)) for a in arc]
                      + [(r - r * sin(a), s - r + r * cos(a)) for a in arc])
        out.append(points)
    return out


def _rgb(hexa: str) -> tuple[int, int, int]:
    return tuple(int(hexa[i:i + 2], 16) for i in (1, 3, 5))


def _cover(poly, width: int, scale: float, dx: float, dy: float, y: int, lines: int = 16) -> list[float]:
    """The share of each pixel of row y inside the polygon."""
    row = [0.0] * (width + 1)
    points = [(x * scale + dx, py * scale + dy) for x, py in poly]
    for k in range(lines):
        at = y + (k + .5) / lines
        cuts = []
        for (x0, y0), (x1, y1) in zip(points, points[1:] + points[:1]):
            if (y0 <= at) != (y1 <= at):
                cuts.append(x0 + (at - y0) * (x1 - x0) / (y1 - y0))
        cuts.sort()
        for a, b in zip(cuts[::2], cuts[1::2]):
            a, b = max(0.0, a), min(float(width), b)
            i, j = int(a), int(b)
            if b <= a:
                continue
            if i == j:
                row[i] += b - a
                continue
            row[i] += i + 1 - a
            for x in range(i + 1, j):
                row[x] += 1
            row[j] += b - j
    return [v / lines for v in row[:width]]


def png(size: int, colours: list[str], ground: str | None = None, share: float = 1.0) -> bytes:
    """The mark on a transparent square, or on `ground`, over `share` of it."""
    scale = size * share / SIZE
    off = size * (1 - share) / 2
    polys, rgb = _polygons(), [_rgb(c) for c in colours]
    raw = bytearray()
    for y in range(size):
        acc = [[*_rgb(ground), 1.0] if ground else [0.0, 0.0, 0.0, 0.0] for _ in range(size)]
        for poly, colour in zip(polys, rgb):
            for x, c in enumerate(_cover(poly, size, scale, off, off, y)):
                if c <= 0:
                    continue
                r, g, b, a = acc[x]
                left = a * (1 - c)
                total = c + left
                acc[x] = [(n * c + o * left) / total for n, o in zip(colour, (r, g, b))] + [total]
        raw.append(0)
        for r, g, b, a in acc:
            raw += bytes((round(r), round(g), round(b), round(a * 255)))

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(bytes(raw), 9)) + chunk(b"IEND", b""))


def ico(images: dict[int, bytes]) -> bytes:
    head = struct.pack("<HHH", 0, 1, len(images))
    at, entries, data = 6 + 16 * len(images), b"", b""
    for size, image in images.items():
        entries += struct.pack("<BBBBHHII", size % 256, size % 256, 0, 0, 1, 32, len(image), at + len(data))
        data += image
    return head + entries + data


def build() -> dict[str, bytes]:
    dark, light = tokens("dark"), tokens("light")
    # One set for a light tab and a dark one: the lighter face's, deeper.
    both = [light[f"--st-{t}"] for t in LAYERS]
    on_dark = [dark[f"--st-{t}"] for t in LAYERS]
    out = {"icon.svg": svg().encode()}
    # The sizes the manifest names, and no other: the small ones are frames
    # of favicon.ico, which holds every size from a tab to a desktop.
    for size in (192, 512):
        out[f"icon-{size}.png"] = png(size, both)
    out["favicon.ico"] = ico({size: png(size, both) for size in ICO})
    # Opaque by their platform's rule, the mark inside the safe zone.
    out["apple-touch-icon.png"] = png(180, on_dark, dark[GROUND], .62)
    for size in (192, 512):
        out[f"icon-maskable-{size}.png"] = png(size, on_dark, dark[GROUND], .54)
    return out


def main() -> int:
    files = build()
    if "--check" in sys.argv:
        stale = [n for n, data in files.items() if not (ICONS / n).exists() or (ICONS / n).read_bytes() != data]
        if symbol() not in (ROOT / "frontend" / "index.html").read_text(encoding="utf-8"):
            stale.append("the symbol of index.html")
        print("\n".join(f"out of date: {n}" for n in stale) or "up to date")
        return 1 if stale else 0
    for name, data in files.items():
        (ICONS / name).write_bytes(data)
        print(f"{name:26} {len(data):>7} bytes")
    print(symbol())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
