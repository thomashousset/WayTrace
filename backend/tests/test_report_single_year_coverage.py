"""A scan whose values all fall in one year says that year, not "undated".

A scan of a domain archived once (lone-page.example: one page, 2013-08) has eight
values, each dated 2013-08 on its row: the header names that month, and no
drawing of its history is attempted, since there is none.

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


def _v(value, first, last):
    return {"value": value, "first_seen": first, "last_seen": last, "occurrences": 1,
            "source_url": "https://web.archive.org/web/20130801000000/http://a.example/", "source_page_id": 1}


def _job(results):
    return {"url_id": "cov1", "domain": "a.example", "status": "completed",
            "created_at": "2026-12-22T03:00:00", "completed_at": "2026-12-22T03:02:00",
            "results": results,
            "meta": {"snapshots_analyzed": 1, "pages_scraped": 1, "total_snapshots_found": 2}}


def _page(job) -> dict:
    script = (f"const page = require({json.dumps(str(PAGE))}).load({json.dumps(str(APP_PATH))}, {{}});\n"
              f"page.win.__job = {json.dumps(job)};\n"
              "page.run('renderV2InLegacyView(__job)');\n"
              "page.done({hidden: page.el('r2-strata').hidden, strata: page.el('r2-strata').innerHTML, meta: page.text('res-meta')});")
    out = subprocess.run([_node(), "-e", script], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr[-2000:]
    return json.loads(out.stdout.strip().splitlines()[-1])


@needs_node
def test_one_month_is_named_and_draws_no_history():
    job = _job({"meta_tags": [_v("lone-page.example", "2013-08", "2013-08"), _v("index, follow", "2013-08", "2013-08")]})
    job["meta"].update(date_first_seen="2013-08", date_last_seen="2013-08")
    out = _page(job)
    assert out["hidden"] is True and out["strata"] == ""
    assert "August 2013" in out["meta"]


@needs_node
def test_several_years_draw_one_layer_each():
    out = _page(_job({"meta_tags": [_v("a", "2013-08", "2016-02"), _v("b", "2019-01", "2021-05")]}))
    assert out["hidden"] is False
    assert out["strata"].count('class="st-l"') == 2
    assert ">2013<" in out["strata"] and ">2021<" in out["strata"]
