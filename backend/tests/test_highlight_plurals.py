"""Highlight titles agree with their numbers.

The titles wrote every plural both ways: "5 secret API key(s) exposed",
"1 clé(s) d'API secrète(s) exposée(s)". _plural makes each word(s),
word(es) and social(aux) agree with the nearest number before it.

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

CASES = [
    ("en", "5 secret API key(s) exposed (AWS, GitHub, Stripe)", "5 secret API keys exposed (AWS, GitHub, Stripe)"),
    ("en", "1 page title(s)", "1 page title"),
    ("en", "1 directory listing(s) exposed in archive", "1 directory listing exposed in archive"),
    ("en", "2 address(es) found", "2 addresses found"),
    ("en", "1 address(es) found", "1 address found"),
    ("en", "1,234 value(s)", "1,234 values"),
    ("en", "No number, value(s)", "No number, values"),
    ("fr", "1 clé(s) d'API secrète(s) exposée(s) (AWS)", "1 clé d'API secrète exposée (AWS)"),
    ("fr", "4 clé(s) d'API secrète(s) exposée(s) (AWS)", "4 clés d'API secrètes exposées (AWS)"),
    ("fr", "3 profil(s) social(aux) + 1 lien(s)", "3 profils sociaux + 1 lien"),
    ("fr", "1 profil(s) social(aux) + 2 lien(s)", "1 profil social + 2 liens"),
    ("fr", "1 404 trouvaille(s)", "1 404 trouvailles"),
    ("en", "A title without any plural", "A title without any plural"),
]


@needs_node
def test_every_title_agrees():
    script = (f"const page = require({json.dumps(str(PAGE))}).load({json.dumps(str(APP_PATH))}, {{}});\n"
              f"const cases = {json.dumps(CASES)};\n"
              "page.done({out: cases.map(([l, s]) => { page.run(`LANG = '${l}'`); page.win.__s = s; return page.run('_plural(__s)'); })});")
    out = subprocess.run([_node(), "-e", script], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr[-2000:]
    got = json.loads(out.stdout.strip().splitlines()[-1])["out"]
    assert got == [want for _l, _s, want in CASES]
