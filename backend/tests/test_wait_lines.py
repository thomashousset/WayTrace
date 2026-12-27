"""A wait on archive.org says what is going on.

Listing a large domain takes a minute or two, and the scope page showed one
fixed sentence and a spinner all along: it looked frozen. Reading the index
and choosing pages, on a running scan, showed nothing at all. A line now
shows under both waits (patienceStart). Several used to come in turn, and
most said nothing of the wait: one stays, the one that informs.

The page's own code runs under Node, on tests/fake_page.js.
"""
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
APP_PATH = ROOT / "frontend" / "app.js"
INDEX = ROOT / "frontend" / "index.html"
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


def _page(body: str, **opts) -> dict:
    script = (f"const page = require({json.dumps(str(PAGE))}).load({json.dumps(str(APP_PATH))}, "
              f"{json.dumps(opts)});\n" + body)
    out = subprocess.run([_node(), "-e", script], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr[-2000:]
    return json.loads(out.stdout.strip().splitlines()[-1])


_RUN = """
if (page.win.__lang) page.run("LANG = 'fr'");
const el = page.run("(() => { const e = document.createElement('p'); e.hidden = true; return e; })()");
page.win.__el = el;
const out = {};
page.run("patienceStart(__el, 'scope', () => true)");
out.first = el.textContent; out.hidden = el.hidden;
page.run("patienceStop(__el)");
out.stopped = [el.hidden, el.textContent];
page.run("patienceStart(__el, 'scope', () => false)");
out.over = [el.hidden, el.textContent];
out.sets = page.run("Object.keys(PATIENCE_LINES).join()");
page.done(out);
"""


@needs_node
def test_a_line_shows_and_stops():
    out = _page(_RUN)
    assert out["first"] == "A large domain can take a minute or two to list."
    assert out["hidden"] is False
    assert out["stopped"] == [True, ""]
    # A wait already over shows nothing.
    assert out["over"] == [True, ""]
    assert out["sets"] == "scope,run"


@needs_node
def test_the_lines_are_translated():
    out = _page("page.win.__lang = 'fr';\n" + _RUN)
    assert out["first"] == "Un grand domaine peut demander une minute ou deux."


def test_the_scope_line_is_hidden_from_screen_readers():
    html = INDEX.read_text(encoding="utf-8")
    tag = re.search(r'<p[^>]*id="scope-patience"[^>]*>', html)
    assert tag and 'aria-hidden="true"' in tag.group(0)


@needs_node
def test_one_line_that_informs_and_it_stays():
    # Seven lines came in turn under the scope wait, six under a scan, one
    # every six seconds, two of them anecdotes. One stays, without fading in
    # again, and a running scan that draws its steps every second does not
    # start it again.
    out = _page("""
page.win.__n = 0; page.run("setInterval = () => { __n++; return 1; }");
const el = page.run("(() => { const e = document.createElement('p'); e.hidden = true; return e; })()");
page.win.__el = el;
page.run("patienceStart(__el, 'run'); const again = _patienceTimers.has(__el)");
page.done({ sets: page.run("JSON.stringify(PATIENCE_LINES)"), timers: page.win.__n, kept: page.run('again'), text: el.textContent });
""")
    assert json.loads(out["sets"]) == {"scope": ["wait.long"], "run": ["wait.long"]}
    assert out["timers"] == 0 and out["kept"] is True
    assert out["text"] == "A large domain can take a minute or two to list."


@needs_node
@pytest.mark.parametrize("start,to,want", [
    ("en", "fr", "Un grand domaine peut demander une minute ou deux."),
    ("fr", "en", "A large domain can take a minute or two to list."),
])
def test_the_line_follows_a_change_of_language(start, to, want):
    # Drawn once and no longer every six seconds, the line kept its first
    # language through a switch, under a loading line already in the new one.
    out = _page(f"""
page.run("LANG = '{start}'");
const el = page.run("(() => {{ const e = document.createElement('p'); e.hidden = true; return e; }})()");
page.win.__el = el;
page.run("document.querySelectorAll = (s) => (s === '[data-wait]' && __el.dataset.wait ? [__el] : [])");
page.run("patienceStart(__el, 'scope', () => true); setLang('{to}')");
const after = el.textContent;
page.run("patienceStop(__el)");
page.done({{ after, stopped: 'wait' in el.dataset }});
""")
    assert out["after"] == want
    assert out["stopped"] is False
