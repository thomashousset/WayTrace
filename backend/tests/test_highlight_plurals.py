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


TITLES = [
    # key, params, French title, English title of the server
    ("pivot.external_resources.scripts", {"count": 1}, "1 site tiers d'où viennent des scripts", None),
    ("context.external_resources", {"count": 1}, "1 site tiers d'où viennent images, styles ou médias", None),
    ("context.js_libraries", {"count": 1}, "1 version de bibliothèques JavaScript", None),
    ("pivot.cms_components", {"count": 1}, "1 version de modules de CMS", None),
    ("pivot.microsoft365_tenants", {"count": 1}, "1 compte Microsoft 365", "1 tenant identifier(s) of Microsoft 365"),
    ("leak.url_credentials", {"count": 2}, "2 mots de passe ou jetons écrits dans une adresse web", None),
    ("pivot.pgp_keys", {"count": 3, "kinds": ["fingerprint", "keyid"]}, "3 références PGP (fingerprint, keyid)", None),
    ("pivot.sitemaps_and_robots.disclosures", {"count": 1, "kinds": ["ads"]}, "1 fichier security.txt ou ads.txt (ads)", None),
]


@needs_node
def test_a_title_of_one_agrees_in_both_languages():
    cases = [{"key": k, "params": p, "title": en or "x"} for k, p, _fr, en in TITLES]
    script = (f"const page = require({json.dumps(str(PAGE))}).load({json.dumps(str(APP_PATH))}, {{}});\n"
              f"page.win.__h = {json.dumps(cases)};\n"
              "page.run(`LANG = 'fr'`); const fr = page.run('__h.map(h => _r2HlText(h, \"title\"))');\n"
              "const more = page.run(\"_plural(t('rp.hl.others').replace('{n}', '1'))\");\n"
              "page.run(`LANG = 'en'`); const en = page.run('__h.map(h => _r2HlText(h, \"title\"))');\n"
              "page.done({fr, en, more});")
    out = subprocess.run([_node(), "-e", script], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr[-2000:]
    got = json.loads(out.stdout.strip().splitlines()[-1])
    assert got["fr"] == [fr for _k, _p, fr, _en in TITLES]
    assert got["en"][4] == "1 tenant identifier of Microsoft 365"
    assert got["more"] == "et 1 de plus"


@needs_node
def test_a_technology_removed_is_dated_by_the_period_it_went_in():
    """`month` is the last month it was seen, `by` the first read without it."""
    h = {"key": "pivot.technologies.changes", "title": "x", "params": {"count": 3, "changes": [
        {"technology": "WordPress", "change": "removed", "month": "2015-06", "by": "2021-03"},
        {"technology": "jQuery", "change": "removed", "month": "2015-06"},
        {"technology": "React", "change": "appeared", "month": "2020-05"}]}}
    script = (f"const page = require({json.dumps(str(PAGE))}).load({json.dumps(str(APP_PATH))}, {{}});\n"
              f"page.win.__h = {json.dumps(h)}; page.run(`LANG = 'fr'`);\n"
              "page.done({fr: page.run('_r2HlText(__h, \"title\")')});")
    out = subprocess.run([_node(), "-e", script], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr[-2000:]
    assert json.loads(out.stdout.strip().splitlines()[-1])["fr"] == (
        "3 changements de technologie (WordPress retiré entre 2015-06 et 2021-03, jQuery vu jusqu'en 2015-06, React apparu 2020-05)")


@needs_node
def test_a_line_of_older_scans_keeps_its_french():
    """Its rule is gone; the reports that have the line still show it."""
    h = {"key": "background.outreach", "params": {"profiles": 3, "links": 1},
         "title": "Public-web presence: 3 social profile(s) + 1 external link(s)",
         "pivot_tip": "Useful for profile confirmation and content-timing checks"}
    script = (f"const page = require({json.dumps(str(PAGE))}).load({json.dumps(str(APP_PATH))}, {{}});\n"
              f"page.win.__h = {json.dumps(h)}; page.run(`LANG = 'fr'`);\n"
              "page.done({title: page.run('_r2HlText(__h, \"title\")'), tip: page.run('_r2HlText(__h, \"tip\")')});")
    out = subprocess.run([_node(), "-e", script], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr[-2000:]
    assert json.loads(out.stdout.strip().splitlines()[-1]) == {
        "title": "Sur le web\u00a0: 3 profils sociaux, 1 lien externe", "tip": "Utile pour confirmer un profil et dater des contenus"}
