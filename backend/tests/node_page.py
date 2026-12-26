"""Run JavaScript of the page under Node: a module of frontend/ alone, or the
whole page on tests/fake_page.js. Shared by the tests of the report."""
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
FRONTEND = ROOT / "frontend"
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


NODE = _node()
# A skipped test passes. Where these have to run, a missing Node is an error.
if not NODE and (os.environ.get("CI") or os.environ.get("WT_REQUIRE_NODE")):
    raise RuntimeError("Node is required here and was not found: set WT_NODE to its binary")
needs_node = pytest.mark.skipif(not NODE, reason="no node binary (set WT_NODE to run the page's own code)")


def run_node(script: str):
    # On its standard input: a report as an argument soon exceeds what one may hold.
    out = subprocess.run([NODE, "-"], input=script, capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr[-2000:]
    # Not splitlines(): a value may hold a U+2028, which JSON leaves as it is.
    return json.loads(out.stdout.strip().split("\n")[-1])


def module(name: str, body: str):
    """body sets ``out``; the module is ``M``."""
    return run_node(f"const M = require({json.dumps(str(FRONTEND / name))}); let out;\n{body}\nconsole.log(JSON.stringify(out));")


def page(body: str, job: dict | None = None, lang: str = "en"):
    """body sets ``out``; ``page`` is the page, the report of *job* open on it."""
    app = FRONTEND / "app.js"
    head = (f"const page = require({json.dumps(str(PAGE))}).load({json.dumps(str(app))}, {{}});\n"
            f"page.run(\"LANG = {json.dumps(lang)[1:-1]!r}\");\n"
            "let out = {};\n")
    if job is not None:
        head += f"page.win.__job = {json.dumps(job)};\npage.run('renderV2InLegacyView(__job)');\n"
    return run_node(head + body + "\npage.done(out);")
