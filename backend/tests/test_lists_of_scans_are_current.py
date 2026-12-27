"""The lists of scans say what the server holds now.

- The home page of a build without accounts kept its list of scans for a
  minute: a scan just deleted was still there, its link leading to "Scan not
  found", and one just launched was missing.
- Opening the history twice before the first answer came back let the first
  call go on with the emptied list of the second: "No scans yet" while there
  were scans (an error, where scans belong to accounts).

Run on the page as the public build ships it, under Node (tests/fake_page.js).
"""
import json
import re

import pytest

from tests.node_page import FRONTEND, PAGE, needs_node, run_node

# Spelt in two, or the public build would take this line for a block.
_MARK = "WAYTRACE_SERVER_" + "ONLY"
_BLOCK = re.compile(r"[^\n]*>>> " + _MARK + r".*?<<< " + _MARK + r"[^\n]*\n", re.S)


@pytest.fixture
def public_app(tmp_path):
    # Where there is no server block (the public tree), this is the page itself.
    for f in [*FRONTEND.glob("*.js"), FRONTEND / "index.html"]:
        (tmp_path / f.name).write_text(_BLOCK.sub("", f.read_text(encoding="utf-8")), encoding="utf-8")
    return tmp_path / "app.js"


def _run(app, body: str) -> dict:
    head = (f"const page = require({json.dumps(str(PAGE))}).load({json.dumps(str(app))}, {{}});\n"
            "let out = {};\n"
            # Answers in turn, each after its own delay.
            "page.win.__answers = [];\n"
            "page.run(`fetch = (u) => { const a = /local-scans/.test(u) ? __answers.shift() : null;"
            " const r = a ? { ok: true, status: 200, json: async () => ({ scans: a.scans }) } : { ok: false, status: 404, json: async () => ({}) };"
            " return new Promise(res => setTimeout(() => res(r), a ? a.after : 0)); };`);\n")
    return run_node(head + body)


_SCAN = {"url_id": "u1", "domain": "acme-industries.example", "status": "completed", "created_at": "2026-01-02T10:00:00"}


@needs_node
def test_the_home_page_reads_the_scans_on_every_visit(public_app):
    out = _run(public_app, f"""
page.win.__answers.push({{ after: 0, scans: [{json.dumps(_SCAN)}] }}, {{ after: 0, scans: [] }});
page.run('renderHomeExtras()');
setTimeout(() => {{
  out.first = page.run("document.getElementById('home-scans').hidden");
  page.run('renderHomeExtras()');
  setTimeout(() => {{ out.second = page.run("document.getElementById('home-scans').hidden"); page.done(out); }}, 30);
}}, 30);
""")
    assert out == {"first": False, "second": True}


@needs_node
def test_a_history_opened_twice_is_never_said_empty(public_app):
    out = _run(public_app, f"""
page.win.__answers.push({{ after: 40, scans: [{json.dumps(_SCAN)}] }}, {{ after: 80, scans: [{json.dumps(_SCAN)}] }});
page.run('renderMyScans(); renderMyScans()');
setTimeout(() => {{
  out.said = page.sinks.filter(s => s.id === 'my-scans').map(s => s.html.includes('No scans yet') ? 'empty' : s.html.includes('myscans-list') ? 'list' : 'loading');
  page.done(out);
}}, 150);
""")
    assert out["said"] == ["loading", "loading", "list"]
