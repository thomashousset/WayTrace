"""No rule of the stylesheet may style only what nothing renders any more.

Screens are rewritten and their old classes stay behind: 69 rules were found
for a menu, a share card, an old list of scans and a copy button that no page
drew. They cost nothing until somebody reads them as the way the page looks,
or edits one to change a screen and sees nothing move.
"""
import importlib.util
import re
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[2]
_FRONT = _ROOT / "frontend"
# The script that makes the public tree out of this one, where this is the
# full tree. A rule the public tree keeps must style what its pages render:
# a rule for a dialog of the hosted service only is dead there.
_BUILD = _ROOT / "deploy" / "scripts" / "build_public.py"


def _public_build():
    spec = importlib.util.spec_from_file_location("build_public", _BUILD)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _read(p: Path, build) -> str:
    text = p.read_text(encoding="utf-8")
    if build is None:
        return text
    rel = p.relative_to(_ROOT).as_posix()
    if rel in build.SERVER_ONLY_FILES or rel.startswith(build.SERVER_ONLY_PREFIXES):
        return ""
    return build.strip_blocks(text)[0]


def _dead(build=None) -> list[str]:
    files = [*_FRONT.glob("*.js"), _FRONT / "index.html",
             *(_ROOT / "backend" / "routers").glob("*.py"), *(_ROOT / "backend" / "services").rglob("*.py"), _ROOT / "backend" / "main.py"]
    src = "\n".join(_read(p, build) for p in files if p.exists())
    names = set(re.findall(r"[A-Za-z_][\w-]*", src))
    # A class made of a prefix and a value: "tier-" + name, `is-${state}`.
    made = set(re.findall(r"(?<![\w-])([A-Za-z][\w-]*-)(?:\$\{|['\"]\s*\+)", src))
    css = re.sub(r"/\*.*?\*/", "", _read(_FRONT / "styles.css", build), flags=re.S)
    dead = []
    for sel in re.findall(r"([^{}]+)\{[^{}]*\}", css):
        sel = sel.strip()
        if not sel or sel.startswith("@"):
            continue
        parts = re.split(r",(?![^(]*\))", sel)

        def unknown(part: str) -> list[str]:
            return [c for c in re.findall(r"\.(-?[A-Za-z_][\w-]*)", re.sub(r":not\([^)]*\)", "", part))
                    if c not in names and not any(c.startswith(p) for p in made)]
        if all(unknown(p) for p in parts):
            dead.append(sel[:80])
    return dead


def test_every_rule_styles_something_the_pages_render():
    dead = _dead()
    assert dead == [], "rules for classes nothing renders:\n  " + "\n  ".join(dead)


@pytest.mark.skipif(not _BUILD.exists(), reason="this is the public tree")
def test_every_rule_of_the_public_tree_styles_something_its_pages_render():
    dead = _dead(_public_build())
    assert dead == [], "rules the public tree keeps for classes it does not render:\n  " + "\n  ".join(dead)
