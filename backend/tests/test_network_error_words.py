"""A request that fails is said in the language of the page.

The browser's own words for a network failure ("NetworkError when
attempting to fetch resource.", "Failed to fetch"...) are English and differ
from one browser to the next: they were written as they came, in the middle
of a French page, on the scope page, at the launch of a scan and when a
scan was deleted. A refusal of the server keeps its sentence.

The page's own code runs under Node, on tests/fake_page.js.
"""
import json

from tests.node_page import FRONTEND, PAGE, needs_node, run_node

RAW = "NetworkError when attempting to fetch resource."


def _run(body: str) -> dict:
    head = (f"const page = require({json.dumps(str(PAGE))}).load({json.dumps(str(FRONTEND / 'app.js'))}, {{}});\n"
            "page.run(\"LANG = 'fr'\");\nlet out = {};\n"
            f"page.run(`fetch = async () => {{ throw new TypeError({json.dumps(RAW)}); }};"
            " showToast = m => { window.__toast = m; };"
            # Where accounts exist, a visitor allowed to scan without one.
            " if (typeof authState !== 'undefined') Object.assign(authState, { loaded: true, requireAccount: false });`);\n")
    return run_node(head + body)


def _said(text: str) -> str:
    return text.replace("\xa0", " ")


@needs_node
def test_the_scope_page_says_a_network_failure_in_french():
    out = _run("""
page.run("loadScope('acme-industries.example')");
setTimeout(() => { out.sub = page.el('scope-sub').innerHTML; page.done(out); }, 50);
""")
    assert RAW not in out["sub"] and "Erreur réseau. Réessayez." in _said(out["sub"])


@needs_node
def test_the_launch_says_a_network_failure_in_french():
    out = _run("""
page.run("scopeFallback = true; scopeDomain = 'acme-industries.example'; _scopeNothingTicked = () => ''; launchScopedScan()");
setTimeout(() => { out.err = page.text('error-scope'); page.done(out); }, 50);
""")
    assert _said(out["err"]) == "Erreur réseau. Réessayez."


@needs_node
def test_a_deletion_says_a_network_failure_in_french():
    out = _run("""
page.win.__btn = { closest: () => ({ dataset: { uid: 'u1' } }) };
page.run('confirmDeleteMyScan(__btn)');
setTimeout(() => { out.toast = page.run('window.__toast'); page.done(out); }, 50);
""")
    assert _said(out["toast"]) == "Erreur réseau. Réessayez."


@needs_node
def test_a_refusal_of_the_server_keeps_its_sentence():
    out = _run("""
out.said = page.run("_netErrorText(new Error('Scan failed'))");
page.done(out);
""")
    assert out["said"] == "Scan failed"
