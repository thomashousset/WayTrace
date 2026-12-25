"""A scan cut short says how much of the chosen pages it read, and why.

fintual.com, scanned twice with the same 514 pages: the first read all of
them in 7 min; an hour later archive.org answered 503 to 111 requests, the
scan spent 18 of its 25 min of download in pauses and stopped at 187. The
report said "187 pages lues sur 514 archivées" (514 is the selection, not
the archive) and, above it, "le budget de téléchargement a été atteint
avant la fin de la sélection". It now says which pages, why, and what
can be done about the rest.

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

CUT = {"total_snapshots_found": 514, "snapshots_analyzed": 514, "pages_scraped": 187, "pages_attempted": 187,
       "truncated": True, "truncation_reason": "scrape_budget",
       "timings": {"download_seconds": 1500.0}, "archive": {"paused_seconds": 1105.0}}
FULL = dict(CUT, pages_scraped=514, pages_attempted=514, truncated=False, truncation_reason=None,
            archive={"paused_seconds": 0})
QUIET = dict(CUT, archive={"paused_seconds": 30})


def _run(lang):
    script = (f"const page = require({json.dumps(str(PAGE))}).load({json.dumps(str(APP_PATH))}, {{}});\n"
              f"page.run(\"LANG = '{lang}'\");\n"
              f"page.win.__c = {json.dumps(CUT)}; page.win.__f = {json.dumps(FULL)}; page.win.__q = {json.dumps(QUIET)};\n"
              "page.done({cut: page.run('_partialScanText(__c)'), full: page.run('_partialScanText(__f)'), quiet: page.run('_partialScanText(__q)')});")
    out = subprocess.run([_node(), "-e", script], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr[-2000:]
    return json.loads(out.stdout.strip().splitlines()[-1])


@needs_node
def test_french_says_chosen_why_and_what_next():
    out = _run("fr")
    assert out["cut"] == ("Scan partiel\u00a0: <b>187</b> pages lues sur les <b>514</b> choisies. "
                          "archive.org a ralenti (18 min de pause sur 25), et un scan s'arrête au bout de 25 min. "
                          "Les <b>327</b> autres n'ont pas été lues. «\u00a0Scanner plus\u00a0» lance un nouveau scan\u00a0: "
                          "une période plus courte lui donne moins de pages à lire.")
    assert out["full"] == ""
    # Few pauses: archive.org is not blamed.
    assert "ralenti" not in out["quiet"] and "Un scan s'arrête au bout de 25 min." in out["quiet"]


@needs_node
def test_english_too():
    out = _run("en")
    assert out["cut"].startswith("Partial scan: <b>187</b> of the <b>514</b> chosen pages read. archive.org slowed down (18 min")
    # A new scan, not the rest of this one: it asks for its own pages.
    assert out["cut"].endswith('The other <b>327</b> were not read. "Scan more" starts a new scan: '
                               'a shorter period gives it fewer pages to read.')
