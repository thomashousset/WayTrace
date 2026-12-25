"""The running scan page lists what it found, secrets first.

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
    "endpoints": {"n": 70, "top": [{"value": "/login"}]},
}
COUNTS = {"meta_info": 40, "emails": 5, "api_keys": 1, "subdomains": 9, "endpoints": 70, "phones": 3, "assets": 0}


def _run(body):
    script = (f"const page = require({json.dumps(str(PAGE))}).load({json.dumps(str(APP_PATH))}, {{}});\n"
              f"page.win.__pv = {json.dumps(PV)}; page.win.__n = {json.dumps(COUNTS)};\n" + body)
    out = subprocess.run([_node(), "-e", script], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr[-2000:]
    return json.loads(out.stdout.strip().splitlines()[-1])


@needs_node
def test_a_line_per_category_secrets_first_and_escaped():
    out = _run("""
const a = page.run("_liveFindingsHTML(__n, 'job1', __pv)");
page.run("__pv.emails.top[2] = {value: 'new@acme.example'}; __pv.api_keys.top.push({value: 'AIza****beef'})");
const b = page.run("_liveFindingsHTML(__n, 'job1', __pv)");
page.done({a, b});
""")
    a = out["a"]
    rows = a.split('<tr role="row" class="live-row">')[1:]
    # Every category counted, one line each; one at zero is not a finding.
    assert len(rows) == 6 and "Asset files" not in a
    names = [re.search(r'c-cat">([^<]+)<', r).group(1) for r in rows]
    # Secrets, then the largest: an order the reader can see.
    assert names == ["API keys", "Endpoints", "Meta tags", "Subdomains", "Emails", "Phone numbers"]
    assert [re.search(r'c-num">([^<]+)<', r).group(1) for r in rows][:2] == ["1", "70"]
    assert "AKIA****EXAMPLE" in rows[0]
    # A category whose values have not come yet still has its count.
    assert any("Phone numbers" in r and 'c-some"></td>' in r for r in rows)
    assert "<img" not in a and "&lt;img" in a             # a hostile value is text
    assert "128 values found so far, in 6 categories" in a
    assert "is-in" not in a                               # nothing fades in on the first draw
    assert out["b"].count("is-in") == 2                   # the two new values do


@needs_node
def test_no_level_is_guessed_before_the_end():
    out = _run("""page.done({a: page.run("_liveFindingsHTML(__n, 'job1', __pv)")});""")
    assert "tier-" not in out["a"] and "shape" not in out["a"]


@needs_node
def test_nothing_without_a_count():
    out = _run("""page.done({a: page.run("_liveFindingsHTML(null, 'x', null)"), b: page.run("_liveFindingsHTML({}, 'x', {})"),
  c: page.run("_liveFindingsHTML({emails: 2}, 'x', null)")});""")
    assert (out["a"], out["b"]) == ("", "")
    assert "2 values found so far, in one category" in out["c"]
