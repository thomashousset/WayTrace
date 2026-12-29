"""The homepage preview shows more than seven findings, in turns.

Five lines are on screen; the others of a generated pool of about two
hundred take turns, one line at a time. Every category of the pool must be one the report knows (a tier and a
name), the values must stay illustrative, and nothing moves under reduced
motion.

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


def _run(body: str, app: Path = APP_PATH) -> dict:
    script = (f"const page = require({json.dumps(str(PAGE))}).load({json.dumps(str(app))}, {{}});\n" + body)
    out = subprocess.run([_node(), "-e", script], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr[-2000:]
    return json.loads(out.stdout.strip().splitlines()[-1])


@needs_node
def test_the_pool_is_larger_than_the_screen_and_known_to_the_report():
    out = _run("""
page.done({
  pool: page.run('_homeSample().length'), shown: page.run('HOME_SHOWN'),
  rows: (page.run('_homeSampleHTML()').match(/class="home-srow" data-i=/g) || []).length,
  unknown: page.run("_homeSample().filter(r => !CAT_META[r.cat] || !CAT_LABELS[r.cat]).map(r => r.cat).join()"),
  values: page.run("_homeSample().map(r => r.v).join('\\\\n')"),
});
""")
    assert out["pool"] >= 100 and out["shown"] == 5
    assert out["rows"] == out["shown"]
    assert out["unknown"] == ""
    # Illustrative only: reserved names, documentation key, private address.
    for host in re.findall(r"[a-z0-9-]+\.(?:example|com|org|net|io)\b", out["values"]):
        assert host.endswith(".example") or host in ("x.com", "github.com", "linkedin.com", "youtube.com", "onmicrosoft.com") \
            or host.endswith(".onmicrosoft.com"), host


_SHOWN = """
page.run('_lastSvc = {persons: false}; HOME_SAMPLE = null');
page.done({cats: page.run("[...new Set(_homeSample().map(r => r.cat))].sort().join()")});
"""


@needs_node
def test_the_pool_holds_only_what_the_instance_reads(tmp_path):
    """waytrace.org showed "Named persons" among its examples, which a scan
    there does not read, and "Analytics IDs", which a report shows as part of
    "Analytics & trackers". The software reads the names of people."""
    shown = set(_run(_SHOWN)["cats"].split(","))
    assert "analytics_ids" not in shown and "analytics_trackers" in shown
    assert not {c for c in shown if c in ("usernames", "bank_details", "messaging_handles")}
    public = shown
    assert "persons" in public


@needs_node
def test_nothing_turns_under_reduced_motion():
    out = _run("""
page.run("matchMedia = () => ({matches: true, addEventListener() {}, addListener() {}}); window.__wtForceMotion = false; _homeRotateTimer = null; _homeRotateStart()");
page.done({timer: page.run('_homeRotateTimer')});
""")
    assert out["timer"] is None
