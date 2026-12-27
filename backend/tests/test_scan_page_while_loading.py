"""What the page of a scan says before its first answer, and the scope page
after the index could not be read, when the language changes.

- A server answering in error left grey blocks without a word, for good.
- A change of language while a scan loaded announced "Scan not found", or
  drew the scan opened before under the new address.
- The page saying the index could not be read stayed in its first language
  in the middle of a page in the other.

The page's own code runs under Node, on tests/fake_page.js.
"""
import json
import re

from tests.node_page import FRONTEND, PAGE, needs_node, run_node


def _run(body: str, lang: str = "en") -> dict:
    head = (f"const page = require({json.dumps(str(PAGE))}).load({json.dumps(str(FRONTEND / 'app.js'))}, {{}});\n"
            f"page.run(\"LANG = '{lang}'\");\nlet out = {{}};\n"
            # The timers are fired by the test, one poll at a time.
            "const timers = []; page.win.setTimeout = (f) => { timers.push(f); return timers.length; };\n"
            "const tick = () => timers.splice(0).forEach(f => f());\n"
            "const later = (f) => new Promise(r => setImmediate(r)).then(f);\n")
    return run_node(head + body)


@needs_node
def test_a_server_in_error_is_said_after_three_tries():
    out = _run("""
page.run("fetch = async () => ({ ok: false, status: 502, json: async () => ({}) })");
page.run("navigate('#/s/abc')");
(async () => {
  for (let i = 0; i < 3; i++) { await later(() => {}); out['meta' + i] = page.text('public-scan-meta'); tick(); }
  out.role = page.el('public-scan-meta').getAttribute('role');
  page.done(out);
})();
""")
    assert out["meta0"] == out["meta1"] == ""
    assert out["meta2"] == "The server does not answer. This page tries again every 3 seconds."
    assert out["role"] == "status"


@needs_node
def test_a_change_of_language_while_a_scan_loads_draws_neither_absence_nor_the_scan_before():
    out = _run("""
page.win.__a = {url_id: 'a', domain: 'acme-industries.example', status: 'running', step: 'Scraping page 3/40'};
page.run(`fetch = () => new Promise(() => {});
  const _qs = document.querySelector; document.querySelector = s => s === '.view.active' ? document.getElementById('view-scan-public') : _qs(s);
  renderPublicScan(__a); navigate('#/s/b'); relocalizeActiveView();`);
out.domain = page.el('public-scan-domain').innerHTML;
page.done(out);
""")
    assert "acme-industries" not in out["domain"] and "not found" not in out["domain"]


_FALLBACK = """
page.run("showFallbackScopeUI('acme-industries.example', '')");
out.before = page.el('scope-sub').innerHTML;
page.run("LANG = 'en'; scopeFallback = true; _scopeRelabel()");
out.after = page.el('scope-sub').innerHTML;
"""


@needs_node
def test_the_unread_index_page_follows_the_language():
    out = _run(_FALLBACK + "page.done(out);", lang="fr")
    assert "index" in out["before"] and "We could not read" not in out["before"]
    assert "We could not read the archive index for this domain." in out["after"]
    # Nor a sentence of the English page left in the French one.
    english = re.split(r"(?<=[.!?])\s+", re.sub(r"<[^>]+>", " ", out["after"]))
    assert not [s for s in map(str.strip, english) if len(s) > 20 and s in out["before"]]
