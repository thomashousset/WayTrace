"""The mark, the scale of the strata and the themes, kept in step."""
import re
import subprocess
import sys

import pytest

from tests.node_page import ROOT, needs_node, page

SCRIPT = ROOT / "tools" / "brand" / "icons.py"
CSS = (ROOT / "frontend" / "styles.css").read_text(encoding="utf-8")


def _scale(face: str) -> list[str]:
    light = CSS.index('[data-theme="light"] {')
    block = CSS[:light] if face == "dark" else CSS[light:]
    return re.findall(r"--st-[0-4]:\s*(#[0-9A-Fa-f]{6})", block)[:5]


def _lum(hexa: str) -> float:
    c = [int(hexa[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    c = [v / 12.92 if v <= .03928 else ((v + .055) / 1.055) ** 2.4 for v in c]
    return .2126 * c[0] + .7152 * c[1] + .0722 * c[2]


@pytest.mark.skipif(not SCRIPT.exists(), reason="the tools are not shipped here")
def test_the_icons_are_those_the_stylesheet_would_draw():
    out = subprocess.run([sys.executable, "-B", str(SCRIPT), "--check"], capture_output=True, text=True, timeout=120)
    assert out.returncode == 0, out.stdout + out.stderr


@pytest.mark.parametrize("face", ["dark", "light"])
def test_the_scale_reads_without_its_hues(face):
    """Each age is lighter than the one before, enough to be told apart by a
    reader who does not see the hues, or on a black and white print."""
    lums = [_lum(c) for c in _scale(face)]
    assert len(lums) == 5
    for older, later in zip(lums, lums[1:]):
        assert (later + .05) / (older + .05) >= 1.25, (face, lums)


@needs_node
def test_every_theme_brings_a_whole_scale():
    out = page("""out = page.run(`THEME_PRESETS.map(p => { const v = computeThemeVars({ preset: p.id });
      return [p.id, ...['dark', 'light'].map(f => ['--st-0', '--st-1', '--st-2', '--st-3', '--st-4', '--trace', '--mark'].every(k => /^#[0-9A-F]{6}$/i.test(v[f][k])))]; })`);""")
    assert len(out) >= 23 and all(dark and light for _id, dark, light in out), out


@needs_node
def test_a_named_instance_keeps_the_mark():
    out = page("""page.run("setInstanceName('<b>Acme</b> recon')"); out = page.run("document.querySelector('.nav-brand .brand-name').innerHTML");""")
    assert out == "&lt;b&gt;Acme&lt;/b&gt; recon"


def test_every_icon_is_one_the_page_or_the_manifest_names():
    """Six sizes were drawn and served that nothing asked for."""
    named = "".join((ROOT / "frontend" / name).read_text(encoding="utf-8")
                    for name in ("index.html", "manifest.webmanifest"))
    unused = [p.name for p in (ROOT / "frontend" / "icons").glob("icon-*.png") if f"icons/{p.name}" not in named]
    assert not unused


@pytest.mark.parametrize("name", ["README.md", "README.fr.md"])
def test_the_readme_opens_with_the_mark(name):
    first = (ROOT / name).read_text(encoding="utf-8").split("\n", 1)[0]
    assert first == '# <img src="frontend/icons/icon.svg" width="32" height="32" alt=""> WayTrace'
