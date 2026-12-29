"""The hosted service says why a depth stops at its ceiling.

A depth above the ceiling of the free service showed "Above the ceiling of
3,000 pages" and nothing else: no reason, and no word that the open-source
version reads a domain in full. A line under the depth cards now says both,
only when a depth is over the ceiling, and only in the hosted build. It was
a paragraph of three sentences: one line says it.

The page's own code runs under Node, on tests/fake_page.js.
"""
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
APP_PATH = ROOT / "frontend" / "app.js"
PAGE = Path(__file__).resolve().parent / "fake_page.js"


def _node():
    for cand in (os.environ.get("WT_NODE"), shutil.which("node")):
        if not cand:
            continue
        try:
            if subprocess.run([cand, "-e", "0"], capture_output=True, timeout=20).returncode == 0:
                return cand
        except (OSError, subprocess.SubprocessError):
            continue
    return None


needs_node = pytest.mark.skipif(not _node(), reason="no node binary (set WT_NODE to run the page's own code)")
hosted = pytest.mark.skipif("_scopeCeilingNote" not in APP_PATH.read_text(encoding="utf-8"),
                            reason="the note is part of the hosted build only")


def _page(body: str) -> dict:
    script = (f"const page = require({json.dumps(str(PAGE))}).load({json.dumps(str(APP_PATH))}, {{}});\n" + body)
    out = subprocess.run([_node(), "-e", script], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr[-2000:]
    return json.loads(out.stdout.strip().splitlines()[-1])


@needs_node
@hosted
def test_the_note_shows_only_when_a_depth_is_over():
    out = _page("""
const note = page.el('scope-depth-note');
page.run('_scopeCap = 3000');
page.run('_scopeCeilingNote({raw: {2: 500, 4: 2400, 5: 9100}})');
const over = {hidden: note.hidden, html: note.innerHTML};
page.run('_scopeCeilingNote({raw: {2: 120, 4: 400, 5: 900}})');
page.done({over, under: {hidden: note.hidden, html: note.innerHTML}});
""")
    assert out["over"]["hidden"] is False
    assert "3,000 pages" in out["over"]["html"]
    assert 'href="https://github.com/thomashousset/WayTrace"' in out["over"]["html"]
    # One line under the depths, not a paragraph with its reasons.
    assert out["over"]["html"].count(". ") == 0 and "so that" not in out["over"]["html"]
    assert out["under"] == {"hidden": True, "html": ""}
