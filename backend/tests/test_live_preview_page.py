"""The running scan page lists the first values, leaks first.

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

PV = {
    "meta_info": {"n": 40, "top": [{"value": "index, follow"}, {"value": "noarchive"}]},
    "emails": {"n": 5, "top": [{"value": "a@acme.example"}, {"value": "b@acme.example"}, {"value": "c@acme.example"}]},
    "api_keys": {"n": 1, "top": [{"value": "AKIA****EXAMPLE"}]},
    "subdomains": {"n": 9, "top": [{"value": "vpn.acme.example"}, {"value": "<img src=x onerror=alert(1)>"}]},
}


def _run(body):
    script = (f"const page = require({json.dumps(str(PAGE))}).load({json.dumps(str(APP_PATH))}, {{}});\n"
              f"page.win.__pv = {json.dumps(PV)};\n" + body)
    out = subprocess.run([_node(), "-e", script], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr[-2000:]
    return json.loads(out.stdout.strip().splitlines()[-1])


@needs_node
def test_leaks_first_capped_and_escaped():
    out = _run("""
const a = page.run("_livePreviewHTML(__pv, 'job1')");
page.run("__pv.emails.top.push({value: 'new@acme.example'}); __pv.api_keys.top.push({value: 'AIza****beef'})");
const b = page.run("_livePreviewHTML(__pv, 'job1')");
page.done({a, b});
""")
    a = out["a"]
    vals = [seg.split("</code>")[0] for seg in a.split('<code class="live-pv-val"')[1:]]
    assert len(vals) <= 8
    assert "AKIA****EXAMPLE" in vals[0]                 # the leak heads the list
    assert "<img" not in a and "&lt;img" in a            # a hostile value is text
    assert "is-in" not in a                              # nothing slides in on the first draw
    assert out["b"].count("is-in") >= 1                  # a new value does


@needs_node
def test_nothing_without_a_preview():
    out = _run("""page.done({a: page.run("_livePreviewHTML(null, 'x')"), b: page.run("_livePreviewHTML({}, 'x')")});""")
    assert out == {"a": "", "b": ""}
