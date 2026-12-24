"""The settings, the category pickers and the bar at the top.

- A setting was named by its key in the .env, in capitals; what it does came
  second. The label comes first now, the key after it, and the pace asked of
  archive.org and the limits of a scan are the first groups of the page.
- The pickers offered analytics_ids, which a report never shows by itself
  (it is merged into the trackers): one instance announced 66, 67 or 70
  categories. It is no longer offered, and is still sent with the trackers.
- On a phone the bar had no field at all to type a domain in.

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
APP = APP_PATH.read_text(encoding="utf-8")
INDEX = (ROOT / "frontend" / "index.html").read_text(encoding="utf-8")
CSS = (ROOT / "frontend" / "styles.css").read_text(encoding="utf-8")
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


def _page(body: str) -> dict:
    script = f"const page = require({json.dumps(str(PAGE))}).load({json.dumps(str(APP_PATH))}, {{}});\n" + body
    out = subprocess.run([_node(), "-e", script], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr[-2000:]
    return json.loads(out.stdout.strip().splitlines()[-1])


@needs_node
def test_a_category_merged_into_another_is_sent_with_it_and_not_offered():
    out = _page("""
page.win.__all = ['emails', 'analytics_trackers', 'analytics_ids', 'phones'];
const send = (l) => page.run(`_catsToSend(new Set(${JSON.stringify(l)}), _catChoicesShown(__all, false), __all).join()`);
page.done({ shown: page.run("_catChoicesShown(__all, false).join()"), all: send(['emails', 'analytics_trackers', 'phones']),
  some: send(['emails', 'analytics_trackers']), none: send(['emails']),
  stored: page.run("_normCats(['emails', 'analytics_trackers'], _catChoicesShown(__all, false), __all).join()") });
""")
    assert out["shown"] == "emails,analytics_trackers,phones"
    assert out["all"] == ""                                            # every box: "all", whatever comes later
    assert out["some"] == "emails,analytics_trackers,analytics_ids"    # the trackers bring their ids
    assert out["none"] == "emails"
    # A list saved before the merge does not show as a change nobody made.
    assert out["stored"] == out["some"]


@needs_node
def test_a_setting_says_what_it_does_before_its_key():
    out = _page("""
const spec = { key: 'archive_rate_max', type: 'int', value: 200, min: 1, max: 600, recommended: 80, unit: 'req/min', desc: 'Ceiling the adaptive rate can climb to.',
  risk: { direction: 'above', orange: 100, red: 150 }, restart: true, overridden: true };
page.win.__s = spec;
const html = page.run('_cfgRow(__s)');
page.win.__groups = ['Instance & identity', 'Archive.org politeness', 'Snapshot selection', 'Scans & queue', 'Advanced'].map(title => ({ title }));
page.done({ html, order: page.run('_cfgOrder(__groups).map(g => g.title)') });
""")
    html = out["html"]
    assert html.index("Ceiling the adaptive rate") < html.index("ARCHIVE_RATE_MAX")
    assert '<label class="config-desc" for="cfg-archive_rate_max">' in html
    # The risk is a sentence, not a coloured dot.
    assert "Real risk that archive.org blocks your IP." in html and "hs-dot" not in html
    assert ">80 req/min<" in html
    assert out["order"][:3] == ["Archive.org politeness", "Snapshot selection", "Scans & queue"]


def test_the_bar_gives_a_phone_the_field_to_type_a_domain_in():
    actions = INDEX[INDEX.index('<div class="nav-actions">'):INDEX.index("</nav>")]
    assert 'id="nav-find"' in actions and 'onclick="navFind(true)"' in actions
    assert ".navbar.is-finding .nav-search" in CSS
    # The home page has its own field, and an offline copy scans nothing.
    assert "body:has(#view-home.view.active) #nav-find, body.wt-export #nav-find { display: none; }" in CSS
    # The brand is a link, reached and followed from the keyboard.
    assert '<a class="nav-brand" href="#/">' in INDEX


def test_two_weights_and_no_bold_inside_a_sentence():
    assert re.search(r"--fw-regular: 400;\s+--fw-medium: 500;\s+--fw-semibold: 500;", CSS)
    legal = INDEX[INDEX.index('id="view-legal"'):INDEX.index('id="view-results"')]
    assert "<strong>" not in legal and "<strong>" not in APP[APP.index("const I18N_EN"):APP.index("function t(key)")]


def test_one_form_of_apostrophe_in_french():
    texts = APP[APP.index("const I18N = {"):APP.index("function t(key)")]
    assert not re.search(r"[A-Za-zÀ-ÿ]’[A-Za-zÀ-ÿ]", texts)
    cats = APP[APP.index("const CAT_I18N_FR"):]
    assert not re.search(r"[A-Za-zÀ-ÿ]’[A-Za-zÀ-ÿ]", cats[:cats.index("\n};")])
