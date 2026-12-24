"""The pause callout does not flicker.

archive.org's short pauses (a few seconds, the ordinary pace of a scan)
made "archive.org asked for a pause" appear and vanish every two seconds.
It now shows for a pause of 15 s or more, and stays until the pause has
been over for a few seconds.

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


@needs_node
def test_short_pauses_stay_quiet_and_a_long_one_holds():
    script = (f"const page = require({json.dumps(str(PAGE))}).load({json.dumps(str(APP_PATH))}, {{}});\n" + """
const seq = [
  [true, 3, 0], [false, 0, 2000], [true, 3, 4000], [false, 0, 6000],   // short pauses: never shown
  [true, 120, 10000], [true, 110, 12000], [false, 0, 14000],           // a long one, then over
  [false, 0, 17000], [false, 0, 19000],                                 // 4 s after the last pause: hidden
];
const out = seq.map(([p, s, t]) => page.run(`_arcBanner(${p}, ${s}, ${t})`));
page.done({out});
""")
    out = subprocess.run([_node(), "-e", script], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr[-2000:]
    got = json.loads(out.stdout.strip().splitlines()[-1])["out"]
    assert got == [False, False, False, False, True, True, True, False, False]
