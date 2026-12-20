"""Outgoing links grouped by site, a place of its own in the report.

A reader asked for "another tab with unique outgoing domains": the view
existed since 2.4, as a toggle inside the category, and was not found. It is
now a line of the rail under "Outgoing links", it is kept in the address,
and "copy column" copies the domains it shows rather than the links behind
them.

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


def _link(url):
    return {"value": url, "first_seen": "2020-01", "last_seen": "2024-05", "occurrences": 2,
            "source_url": "https://web.archive.org/web/20200101000000/https://a.example/", "source_page_id": 1}


JOB = {"url_id": "outdom1", "domain": "a.example", "status": "completed",
       "created_at": "2026-12-01T10:00:00", "completed_at": "2026-12-01T10:05:00",
       "results": {"outgoing_links": [_link("https://www.partner.example/a"), _link("https://partner.example/b"),
                                      _link("https://other.example/"), _link("https://third.example/x")],
                   "emails": [{**_link("x"), "value": "a@a.example"}]},
       "meta": {"snapshots_analyzed": 10, "pages_scraped": 10, "total_snapshots_found": 100}}

BODY = """
page.win.__job = %s;
page.run('copyText = async (v) => { globalThis.__copied = v; return true; }');
page.run('renderV2InLegacyView(__job)');
const rail = () => page.el('r2-rail').innerHTML;
const out = {};
out.railHasSub = /r2-rsub[^>]*>[\\s\\S]*?Unique domains[\\s\\S]*?<span class="r2-c">3<\\/span>/.test(rail());
page.run("report2OpenCat('outgoing_links', true, true)");
out.byDomain = page.run('report2State.outByDomain');
out.query = page.run('_r2UrlQuery()');
out.subOn = /r2-rlink r2-rsub on/.test(rail());
out.mainOn = /r2-rlink on[^>]*cat:outgoing_links"/.test(rail());
page.run("report2CopyCol('outgoing_links', null)");
out.copiedDomains = page.run('globalThis.__copied');
const main = page.el('r2-main').innerHTML;
out.table = /<table class="dt findings is-onecat r2-domtable">/.test(main) && /<th scope="col" class="c-val">Domain<\/th>/.test(main);
out.partner = /data-host="partner.example"[\s\S]*?2 links/.test(main);
page.run("report2OpenCat('outgoing_links', true)");
out.backToLinks = page.run('report2State.outByDomain');
page.run("report2CopyCol('outgoing_links', null)");
out.copiedLinks = page.run('globalThis.__copied').split('\\n').length;
page.run("_r2ReadUrlState('cat=outgoing_links&out=domains')");
out.fromUrl = page.run('report2State.outByDomain');
page.run("_r2ReadUrlState('cat=emails&out=domains')");
out.otherCat = page.run('report2State.outByDomain');
page.done((out));
""" % json.dumps(JOB)


@needs_node
def test_unique_domains_is_a_line_of_the_rail_kept_in_the_address_and_copied_as_domains():
    out = _page(BODY)
    assert out["railHasSub"]                              # a line under Outgoing links, 3 sites
    assert out["byDomain"] and out["subOn"] and not out["mainOn"]
    assert out["table"] and out["partner"]                # the table of the report, www. folded in
    assert "out=domains" in out["query"]
    assert sorted(out["copiedDomains"].split("\n")) == ["other.example", "partner.example", "third.example"]
    assert out["backToLinks"] is False                    # the category line shows the links again
    assert out["copiedLinks"] == 4
    assert out["fromUrl"] is True and out["otherCat"] is False


@needs_node
def test_unique_domains_is_said_in_french():
    out = _page("""
page.done(({ fr: page.run("I18N.fr['out.domains']"), en: page.run("t('out.domains')") }));
""")
    assert out["en"] == "Unique domains"
    assert out["fr"] == "Domaines uniques"
