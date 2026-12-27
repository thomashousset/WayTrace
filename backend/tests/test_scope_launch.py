"""The launch of a scan from the scope page.

- "Scan more" asked the server for a fresh scan once. When archive.org asked
  for a pause, the page waited it out and launched again without the request,
  and the server handed back the report kept, with the advice to use the very
  button just pressed.
- A report kept from an earlier version opened with nothing to say so.

The page's own code runs under Node, on tests/fake_page.js.
"""
import json

from tests.node_page import FRONTEND, PAGE, needs_node, run_node


def page(body: str, lang: str = "en") -> dict:
    # As node_page.page, but the body ends the run itself: the launch awaits.
    head = (f"const page = require({json.dumps(str(PAGE))}).load({json.dumps(str(FRONTEND / 'app.js'))}, {{}});\n"
            f"page.run(\"LANG = '{lang}'\");\nlet out = {{}};\n")
    return run_node(head + body)

_LAUNCH = """
page.win.__sent = []; page.win.__toasts = [];
page.win.__answers = %s;
page.run(`
  fetch = async (u, o) => { __sent.push(JSON.parse(o.body)); const a = __answers.shift();
    return { ok: a.status === 200, status: a.status, headers: { get: () => null }, json: async () => a.body }; };
  showToast = m => __toasts.push(m); scopeWaitStart = () => {}; _scopeNothingTicked = () => '';
  scopeFallback = true;
`);
"""


def _paused():
    return {"status": 503, "body": {"detail": {"error": "archive_paused", "retry_after": 30}}}


@needs_node
def test_scan_more_survives_a_pause_of_the_archive():
    answers = [_paused(), {"status": 200, "body": {"url_id": "n1"}}]
    out = page(_LAUNCH % json.dumps(answers) + """
page.run("scanMore('WWW.Acme-Industries.example'); scopeDomain = 'acme-industries.example';");
page.run('launchScopedScan()');
setTimeout(() => { page.run('launchScopedScan()'); setTimeout(() => {
  out.sent = page.run('__sent.map(b => !!b.force)'); out.after = page.run('_forceRescan');
  page.done(out); }, 30); }, 30);
""")
    assert out["sent"] == [True, True]
    assert out["after"] == ""


@needs_node
def test_scan_more_is_not_carried_to_another_domain():
    answers = [{"status": 200, "body": {"url_id": "n1"}}]
    out = page(_LAUNCH % json.dumps(answers) + """
page.run("scanMore('acme-industries.example'); scopeDomain = 'lumen-press.example';");
page.run('launchScopedScan()');
setTimeout(() => { out.sent = page.run('__sent.map(b => !!b.force)'); page.done(out); }, 30);
""")
    assert out["sent"] == [False]


@needs_node
def test_a_report_read_by_an_earlier_version_says_so():
    answers = [{"status": 200, "body": {"url_id": "old", "reused": True, "older_reading": True, "retention_days": 14}}]
    out = page(_LAUNCH % json.dumps(answers) + """
page.run("scopeDomain = 'acme-industries.example';");
page.run('launchScopedScan()');
setTimeout(() => { out.toasts = page.run('__toasts'); page.done(out); }, 30);
""", lang="fr")
    assert [m.replace("\xa0", " ") for m in out["toasts"]] == ["Déjà scanné, avec une version antérieure de WayTrace. « Scanner plus » le relit avec celle-ci."]
