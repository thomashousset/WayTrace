"""Categories compared on the timeline, as the 2.x activity view composed them.

2.x let a reader tick a few categories and see them on one axis; the 3.0
timeline drew every category and lost the choice. A box on each lane ticks
it into "Compared categories", kept in the address (cmp=a,b), at most eight.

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


def _page(body: str, **opts) -> dict:
    script = (f"const page = require({json.dumps(str(PAGE))}).load({json.dumps(str(APP_PATH))}, "
              f"{json.dumps(opts)});\n" + body)
    out = subprocess.run([_node(), "-e", script], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr[-2000:]
    return json.loads(out.stdout.strip().splitlines()[-1])


def _v(value, cat_first="2015-01", last="2020-06"):
    return {"value": value, "first_seen": cat_first, "last_seen": last, "occurrences": 1,
            "source_url": "https://web.archive.org/web/20150101000000/https://a.example/", "source_page_id": 1}


JOB = {"url_id": "tlcmp1", "domain": "a.example", "status": "completed",
       "created_at": "2026-12-01T10:00:00", "completed_at": "2026-12-01T10:05:00",
       "results": {"emails": [_v("a@a.example"), _v("b@a.example", "2018-01", "2024-01")],
                   "subdomains": [_v("x.a.example")], "api_keys": [_v("AKIAFAKE")]},
       "meta": {"snapshots_analyzed": 10, "pages_scraped": 10, "total_snapshots_found": 100}}


@needs_node
def test_ticked_categories_are_compared_and_kept_in_the_address():
    out = _page("""
page.win.__job = %s;
page.run('renderV2InLegacyView(__job)');
page.run("report2SetView('activity')");
const main = () => page.el('r2-main').innerHTML;
const cmp = () => { const m = main(); const a = m.indexOf('r2-tlsec-cmp'), b = m.indexOf('r2-tlsec-bycat'); return a < 0 ? '' : m.slice(a, b); };
const out = {};
out.hint = /a box lists them/.test(main()) && cmp() === '';
out.boxes = (main().match(/class="r2-tlcmp"/g) || []).length;
page.run("report2TlCompare('emails', true)"); page.run("report2TlCompare('api_keys', true)");
out.state = page.run('report2State.tlCmp.join()');
out.inCmp = (cmp().match(/r2-lane r2-lane-cmp/g) || []).length;
out.order = cmp().indexOf('Emails') < cmp().indexOf('API keys');
out.query = page.run('_r2UrlQuery()');
page.run("report2TlCompare('emails', false)");
out.after = page.run('report2State.tlCmp.join()');
page.run("report2TlCompare(null, false)");
out.cleared = page.run('report2State.tlCmp.length');
page.run("_r2ReadUrlState('view=activity&cmp=emails,emails,Bad-Name,subdomains')");
out.read = page.run('report2State.tlCmp.join()');
page.run("for (let i = 0; i < 12; i++) report2TlCompare('c' + i, true)");
out.capped = page.run('report2State.tlCmp.length');
page.done((out));
""" % json.dumps(JOB))
    assert out["hint"] and out["boxes"] == 3
    assert out["state"] == "emails,api_keys" and out["inCmp"] == 2 and out["order"]
    assert "cmp=emails%2Capi_keys" in out["query"]
    assert out["after"] == "api_keys" and out["cleared"] == 0
    assert out["read"] == "emails,subdomains"          # doubles and malformed names dropped
    assert out["capped"] == 8


@needs_node
def test_the_shortcut_button_says_what_it_is():
    # In words, over the list: an icon alone was not found.
    import re
    js = (ROOT / "frontend" / "app.js").read_text(encoding="utf-8")
    form = js[js.index("function report2DisplayForm("):js.index("function _r2OrderShown(")]
    btn = re.search(r'<button [^>]*class="[^"]*r2-kbhint[^"]*"[^>]*>.*?</button>', form, re.S).group(0)
    assert "t('kb.hint')" in btn and "<svg" not in btn and "icon(" not in btn
    # Not over the list, where it was taken for an action on the table.
    assert "r2-kbhint" not in js[js.index("function _r2ListHead("):js.index("function report2CatBlock(")]
