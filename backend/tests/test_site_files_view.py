"""The setting of the scope page that reads the files of a site, and what a
report says of the values they gave (frontend/sitefiles.js)."""
from __future__ import annotations

import json

import pytest

from tests.node_page import FRONTEND, PAGE, needs_node, page, run_node

PLAN = {"requests": 40, "pages": 34, "files": 6, "by_kind": {"script": 5, "robots": 1}, "pages_left_out": 6,
        "candidates": 9, "left_out": {"library": 1}, "reason": None, "listed": 1,
        "chosen": [{"timestamp": "20150101000000", "url": "https://x.example/<img src=x>.js", "kind": "script"}]}

pytestmark = needs_node


def run(body: str):
    return page("page.run(`scopeDomain = 'x.example'; scopeSource = 'wayback'; scopeFallback = false; scopeExcludeKeywords = ['blog'];`);\n"
                "out = page.run(`(() => { " + body + " })()`);")


def test_off_until_asked_for():
    off, on = run("SiteFiles.reset(); const a = SiteFiles.into({}); updateScopeEstimate = () => {}; SiteFiles.toggle(true);"
                  "const b = SiteFiles.into({}); return [a, b];")
    assert off == {}
    assert on == {"config": {"site_files": True, "exclude_keywords": ["blog"]}}


def test_not_for_another_archive():
    assert run("updateScopeEstimate = () => {}; SiteFiles.toggle(true); scopeSource = 'both'; return SiteFiles.into({});") == {}


def test_a_value_says_which_file_gave_it():
    marks = run("return [['script'], ['script', 'sitemap'], ['page', 'script'], undefined, ['<b>']].map(r => SiteFiles.mark({ metadata: { read_in: r } }));")
    assert "in a script" in marks[0] and "in files of the site" in marks[1] and marks[2] == marks[3] == ""
    assert "<b>" not in marks[4]


def test_the_scan_details_say_what_was_read():
    meta = {"site_files": {**PLAN, "read": {"script": 4}}}
    said, none, absent = run(f"return [SiteFiles.row({json.dumps(meta)}), SiteFiles.row({{ site_files: {{ files: 0, reason: 'old_index' }} }}), SiteFiles.row({{}})];")
    assert said == ["Files of the site", "4 scripts read, in place of 6 pages"]
    assert "not asked again" in none[1] and absent is None


def test_security_txt_and_ads_txt_are_counted_and_marked():
    said = run("return [SiteFiles.kind('security'), SiteFiles.kind('ads'), SiteFiles.mark({ metadata: { read_in: ['security'] } }),"
               "SiteFiles.mark({ metadata: { read_in: ['ads'] } }),"
               "SiteFiles.row({ site_files: { files: 3, read: { script: 1, security: 1, ads: 1 }, pages_left_out: 3 } })];")
    assert said[:2] == ["security.txt", "ads.txt"] and "in security.txt" in said[2] and "in ads.txt" in said[3]
    assert said[4][1] == "1 script, 1 security.txt, 1 ads.txt read, in place of 3 pages"


@pytest.mark.parametrize("lang,said", [("en", "read before security.txt, ads.txt were listed"),
                                       ("fr", "lu avant que security.txt, ads.txt y soient listés")])
def test_the_scope_page_says_which_kinds_an_older_index_does_not_list(lang, said):
    plan = {**PLAN, "unlisted": ["security", "ads", "<b>"]}
    script = (f"const page = require({json.dumps(str(PAGE))}).load({json.dumps(str(FRONTEND / 'app.js'))}, {{}});\n"
              f"page.run(\"LANG = '{lang}'\");\n"
              f"page.win.fetch = async () => ({{ ok: true, json: async () => ({json.dumps(plan)}) }});\n"
              "page.run(`scopeDomain = 'x.example'; scopeSource = 'wayback'; scopeFallback = false; updateScopeEstimate = () => {};"
              "SiteFiles.toggle(true); SiteFiles.sync([{ timestamp: '20150101000000', url: 'https://x.example/' }]);`);\n"
              "setTimeout(() => page.done(page.el('scope-files-plan').innerHTML), 1000);")
    html = run_node(script)
    assert said in html and "<b>" not in html


def test_the_fields_the_files_add_are_named_in_french():
    said = page("page.run(\"LANG = 'fr'\");\n"
                "out = page.run(`[['relationship', 'expires', 'sellers', 'cited'].map(_noteName),"
                " ['fingerprint', 'keyserver', 'url'].map(k => _r2Word('pgp_keys', 'kind', k))]`);")
    assert said == [["Relation", "Expire le", "Vendeurs", "Citée"], ["empreinte", "serveur de clés", "adresse de la clé"]]
