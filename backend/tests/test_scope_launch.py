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
    assert [m.replace("\xa0", " ") for m in out["toasts"]] == [
        "Déjà scanné, avec une version antérieure de WayTrace. « Nouveau scan de acme-industries.example », dans Détails du scan, le relit avec celle-ci."]


@needs_node
def test_a_report_already_made_names_the_way_to_a_new_one():
    answers = [{"status": 200, "body": {"url_id": "old", "reused": True, "retention_days": 14}}]
    out = page(_LAUNCH % json.dumps(answers) + """
page.run("scopeDomain = 'acme-industries.example';");
page.run('launchScopedScan()');
setTimeout(() => { out.toasts = page.run('__toasts'); page.done(out); }, 30);
""")
    # The button by its name and where it is, as the head of the report has it.
    assert out["toasts"] == ['Already scanned: this is the report kept. "New scan of acme-industries.example", in the scan details, makes a fresh one.']


@needs_node
def test_another_archive_reads_every_capture_as_the_page_says():
    # cc.mode.p: every distinct capture. A scan sent without a depth has the
    # server's, standard, which reads 50 a year; the Wayback Machine alone
    # still goes without one when its index could not be read.
    answers = [{"status": 200, "body": {"url_id": "n1"}}, {"status": 200, "body": {"url_id": "n2"}}]
    out = page(_LAUNCH % json.dumps(answers) + """
page.run("_ccOn = () => true; scopeDomain = 'acme-industries.example'; scopeSource = 'both';");
page.run('launchScopedScan()');
setTimeout(() => { page.run("scopeSource = 'wayback'; launchScopedScan()"); setTimeout(() => {
  out.sent = page.run('__sent.map(b => b.config || null)'); page.done(out); }, 30); }, 30);
""")
    assert out["sent"] == [{"source": "both", "depth": "full"}, None]


_PREFLIGHT = """
page.run(`
  _lastSvc = { snapshot_ceiling: 3000, waiting: 0, max_active: 2, active: 0 };
  if (typeof authState !== 'undefined') Object.assign(authState, { loaded: true, requireAccount: false });
  const snaps = Array.from({ length: 40 }, (_, i) => ({ timestamp: '20' + (10 + i % 8) + '0601000000', url: 'http://a.example/p' + i }));
  fetch = async (u) => ({ ok: true, status: 200, headers: { get: () => null }, json: async () => String(u).endsWith('/api/scan/preflight')
    ? { html_snapshots: 40, subdomain_groups: [{ subdomain: 'a.example', snapshot_count: 40, first: '2010-06', last: '2017-06' }],
        path_groups: [{ path: '/', count: 40, snapshots: snaps }] } : {} });
  document.getElementById('scope-launch-btn').focus = () => { window.__focused = true; };
  document.getElementById('scope-depth-rows').children = [2, 4, 5].map(i => { const tr = document.createElement('tr'); tr.id = 'depth-' + i; return tr; });
`);
"""


@needs_node
def test_enter_then_enter_launches_the_scan():
    """Enter in the bar opened the scope page with the focus left in the
    field: a second Enter asked archive.org for the domain again, and the
    launch was 18 presses of Tab away. Once the page is ready, the launch has
    the focus, unless another domain is being typed.

    Only after Enter: a page reached by a link, the address or Back gave it
    the focus too, and a Space to scroll launched the scan."""
    out = page(_PREFLIGHT + """
(async () => {
  await page.run("loadScope('a.example')");
  out.link = !!page.win.__focused;
  page.run("_scopeByEnter = 'a.example'");
  await page.run("loadScope('a.example')");
  out.ready = !!page.win.__focused;
  page.win.__focused = false;
  await page.run("loadScope('a.example')");
  out.again = !!page.win.__focused;
  page.win.__focused = false;
  page.run("_scopeByEnter = 'a.example'");
  page.win.document.activeElement = { matches: () => true, value: 'other.example' };
  await page.run("loadScope('a.example')");
  out.typing = !!page.win.__focused;
  page.done(out);
})();""")
    assert out == {"link": False, "ready": True, "again": False, "typing": False}


def test_tab_reaches_the_launch_before_the_switch_beside_it():
    html = (FRONTEND / "index.html").read_text(encoding="utf-8")
    bar = html[html.index('id="scope-output"'):html.index("</aside>")]
    if "scope-notify" in bar:       # the switch of the service, which mails the link
        assert bar.index('id="scope-launch-btn"') < bar.index("scope-notify")
