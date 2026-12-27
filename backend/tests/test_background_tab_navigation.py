"""A route change in a background tab is not an error.

A tab in the background (a scan opened in a new tab, a reader who switched
away while it ran) cannot animate: the browser skips the view transition
and rejects its `ready` promise with InvalidStateError. _go let that reach
the global handler, which showed "Something went wrong" to the reader.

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


def _run(body: str) -> dict:
    script = (f"const page = require({json.dumps(str(PAGE))}).load({json.dumps(str(APP_PATH))}, {{}});\n" + body)
    out = subprocess.run([_node(), "-e", script], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr[-2000:]
    return json.loads(out.stdout.strip().splitlines()[-1])


@needs_node
def test_a_hidden_tab_changes_page_without_a_transition():
    out = _run("""
page.run("window.__vt = 0; window.__nav = []; navigate = h => window.__nav.push(h);"
         + "document.startViewTransition = () => { window.__vt++; return {ready: Promise.resolve()}; };"
         + "document.hidden = true; _go('#/history')");
page.done({vt: page.run('window.__vt'), nav: page.run('window.__nav.join()')});
""")
    assert out == {"vt": 0, "nav": "#/history"}


@needs_node
def test_a_transition_skipped_meanwhile_is_not_reported():
    out = _run("""
page.run("window.__errs = 0; _reportClientError = () => { window.__errs++; }; navigate = () => {};"
         + "document.hidden = false;"
         + "document.startViewTransition = (cb) => { cb(); const e = new Error('skipped'); e.name = 'InvalidStateError';"
         + " return {ready: Promise.reject(e)}; };"
         + "window.__caught = null; try { _go('#/history'); } catch (e) { window.__caught = String(e); }");
setTimeout(() => page.done({caught: page.run('window.__caught')}), 50);
""")
    assert out["caught"] is None


@needs_node
@pytest.mark.parametrize("transition", [False, True])
def test_a_new_page_opens_at_its_top(transition):
    # The scroll of the page left was kept: on a phone the footer links opened
    # the legal page halfway down, its title above the screen.
    vt = ("document.startViewTransition = (cb) => { cb(); return {ready: Promise.resolve()}; };"
          if transition else "document.startViewTransition = undefined;")
    out = _run("""
page.run("window.__top = []; window.scrollTo = o => window.__top.push(o && o.top); navigate = () => {};"
         + "document.hidden = false;" + %s + "_go('#/legal')");
setTimeout(() => page.done({top: page.run('window.__top')}), 50);
""" % json.dumps(vt))
    assert out["top"] == [0]
