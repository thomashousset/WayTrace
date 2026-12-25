"""The case file (frontend/casefile.js): what the reader decided of a finding,
kept in the browser, never as a value, and written in the exports."""
import csv
import io
import json
import re

import pytest

from routers.public import _csv_export
from services.html_export import build_standalone_html
from tests.node_page import module, needs_node, page
from tests.test_report_query_language import JOB

STORE = """const store = (max) => { const m = new Map(); return { m, getItem: (k) => (m.has(k) ? m.get(k) : null), removeItem: (k) => m.delete(k),
  setItem: (k, v) => { if (max && v.length > max) throw new Error('QuotaExceededError'); m.set(k, v); } }; };
"""


@needs_node
def test_a_decision_is_kept_per_domain_without_the_value():
    out = module("casefile.js", STORE + """const s = store(), a = M.open('Acme.example', s), b = M.open('acme.example', s), other = M.open('else.example', s);
      out.set = a.set('api_keys', 'sk_live_FAKEfake0000', { state: 'kept', note: ' tell the client ' });
      out.raw = [...s.m][0]; b.reload(); out.b = b.get('api_keys', 'sk_live_FAKEfake0000'); out.other = other.size(); out.cat = b.get('emails', 'sk_live_FAKEfake0000');
      b.set('emails', 'x@y', { state: 'aside' }); a.set('emails', 'z@y', { state: 'check' }); out.both = M.open('acme.example', s).size();
      a.set('api_keys', 'sk_live_FAKEfake0000', { state: null, note: '' }); a.set('emails', 'x@y', { state: null }); a.set('emails', 'z@y', { state: null }); out.empty = s.m.size;""".replace("out.set", "out = {}; out.set", 1))
    key, raw = out["raw"]
    assert out["set"] is True and key == "wt_case:acme.example"
    assert "sk_live" not in raw and "api_keys" not in raw
    assert out["b"]["s"] == "kept" and out["b"]["n"] == "tell the client"
    assert out["other"] == 0 and out["cat"] is None
    # Two tabs: neither loses what the other wrote.
    assert out["both"] == 3
    assert out["empty"] == 0


@needs_node
def test_a_browser_that_refuses_is_said_and_nothing_is_pretended():
    out = module("casefile.js", STORE + """const c = M.open('a.example', store(20)); out = [c.set('emails', 'x', { state: 'kept' }), c.get('emails', 'x'), c.size()];""")
    assert out == [False, None, 0]


@needs_node
def test_what_was_stored_is_checked_before_it_is_read():
    bad = ['not json', '[]', '{"v":2,"e":{"a":{"s":"kept"}}}', '{"v":1,"e":{"a":{"s":"<img>"},"b":null,"<x>":{"s":"kept"},"c":{"n":5}}}']
    out = module("casefile.js", STORE + f"""out = {json.dumps(bad)}.map(v => {{ const s = store(); s.setItem('wt_case:a', v); return M.open('a', s).size(); }});
      const s = store(); s.setItem('wt_case:a', JSON.stringify({{ v: 1, e: {{ k: {{ s: 'kept', n: 'x'.repeat(9000), z: 1 }} }} }})); out.push(M.open('a', s).data().e.k.n.length);""")
    assert out == [0, 0, 0, 0, 2000]


@needs_node
def test_no_two_values_share_a_fingerprint():
    out = module("casefile.js", "const seen = new Set(); for (let i = 0; i < 200000; i++) seen.add(M.fingerprint('assets', '/js/app-' + i + '.js')); out = seen.size;")
    assert out == 200000


NOTE = '=HYPERLINK("http://x","go") </script><script>alert(1)</script>, "quoted"\nsecond line'
FINDINGS = [{"category": "emails", "value": "jane@a.example"}, {"category": "html_comments", "value": '=1+1, "a"\nb'}, {"category": "emails", "value": "old@gmail.com"}]
RESULTS = {"emails": [{"value": "jane@a.example", "first_seen": "2004-03", "last_seen": "2025-06", "occurrences": 4}, {"value": "old@gmail.com", "first_seen": "2004-03", "last_seen": "2009-01", "occurrences": 1}],
           "html_comments": [{"value": '=1+1, "a"\nb', "comment": '=1+1, "a"\nb', "first_seen": "2010-01", "last_seen": "2010-01", "occurrences": 1}]}


def _annotated(text, fmt):
    body = STORE + f"""const c = M.open('a.example', store()), F = {json.dumps(FINDINGS)};
      c.set('emails', 'jane@a.example', {{ state: 'kept', note: {json.dumps(NOTE)} }}); c.set('html_comments', F[1].value, {{ state: 'aside' }});
      out = M.annotate({json.dumps(text)}, '{fmt}', c, F);"""
    return module("casefile.js", body)


@needs_node
def test_the_csv_of_the_server_gains_two_columns_and_loses_nothing():
    before = "".join(_csv_export(json.dumps(RESULTS).encode()))
    after = _annotated(before, "csv")
    a, b = list(csv.reader(io.StringIO(before))), list(csv.reader(io.StringIO(after)))
    assert b[0] == a[0] + ["review", "review_note"]
    assert [r[:-2] for r in b] == a
    by = {r[1]: r[-2:] for r in b[1:]}
    # A note is typed by a person and opened in a spreadsheet: no formula either.
    assert by["jane@a.example"] == ["kept", "'" + NOTE]
    assert by["old@gmail.com"] == ["", ""]
    assert next(v for k, v in by.items() if "1+1" in k) == ["aside", ""]


@needs_node
def test_json_and_json_lines_carry_it_too():
    lines = json.dumps({"record": "scan", "domain": "a.example"}) + "\n" + "".join(
        json.dumps({"record": "finding", "category": f["category"], "value": f["value"]}) + "\n" for f in FINDINGS)
    got = [json.loads(x) for x in _annotated(lines, "jsonl").splitlines()]
    assert "review" not in got[0] and got[1]["review"] == "kept" and got[1]["review_note"] == NOTE
    assert "review" not in got[3]
    got = json.loads(_annotated(json.dumps({"domain": "a.example", "results": RESULTS}), "json"))
    assert got["results"] == RESULTS
    assert [(x["value"], x["review"]) for x in got["review"]] == [("jane@a.example", "kept"), (FINDINGS[1]["value"], "aside")]


@needs_node
def test_an_exported_report_carries_it_and_cannot_be_broken_by_a_note():
    html = _annotated(build_standalone_html({"url_id": "x", "domain": "a.example", "results": RESULTS}), "html")
    block = re.search(r"<script>window\.__WAYTRACE_CASE__ = (.*?);</script>", html).group(1)
    assert not re.search(r"[<>&]", block)
    assert any(x.get("n") == NOTE for x in json.loads(block)["e"].values())
    assert html.index("__WAYTRACE_CASE__") < html.index("window.__WAYTRACE_PRELOAD__ = {")


JANE = "_r2.findings.find(f => f.value === 'jane@a.example')"


@needs_node
def test_nothing_shows_until_it_is_used_then_the_row_the_rail_and_the_search_know():
    out = page(f"""const all = () => page.el('r2-main').innerHTML + page.el('r2-rail').innerHTML; page.run('report2Render()');
      out.before = [/class="r2-rev"/.test(all()), /Case file/.test(page.el('r2-rail').innerHTML)];
      page.run("openFindingDrawer({JANE}.id)"); out.quiet = page.el('fd-body').innerHTML.match(/<div class="fd-case".*?<\\/div><\\/div>/)[0];
      page.run("report2Case('kept')"); page.run('report2Render()'); out.row = /<span class="r2-rev">kept<\\/span>/.test(page.el('r2-main').innerHTML); out.rail = /Case file/.test(page.el('r2-rail').innerHTML);
      out.detail = page.el('fd-case').innerHTML;
      const ask = (q) => {{ page.win.__q = q; page.run('report2State.filter = __q'); return [page.run('_r2List().rows.length'), page.run('_r2Q.errors.length')]; }};
      out.q = ['review:kept', 'dossier:retenue', '-review:kept', 'review:none', 'review:*', 'review:nope'].map(ask); page.run("report2State.filter = ''");
      page.run("report2Case('kept')"); out.back = page.run('_r2.case.size()');""", JOB)
    assert out["before"] == [False, False]
    # The buttons are there, and not a word more.
    assert "To check" in out["quiet"] and "browser only" not in out["quiet"] and "textarea" not in out["quiet"]
    assert out["row"] and out["rail"]
    assert 'aria-pressed="true" onclick="report2Case(&quot;kept&quot;)"' in out["detail"]
    assert "Kept in this browser only" in out["detail"]
    assert out["q"] == [[1, 0], [1, 0], [5, 0], [5, 0], [1, 0], [6, 1]]
    assert out["back"] == 0


@needs_node
def test_a_note_is_searched_and_the_rail_leaves_out_what_was_set_aside():
    out = page(f"""page.run("openFindingDrawer({JANE}.id)"); page.run('report2CaseNoteOpen()'); out.open = page.el('fd-case').innerHTML;
      page.win.__el = {{ dataset: {{ i: String(page.run("_r2.idx.get({JANE})")) }}, value: 'call <b>her</b> lawyer' }}; page.run('report2CaseNote(__el)');
      page.run('closeFindingDrawer()'); page.run("report2State.selected = new Set([0, 1, 2]); report2CaseSel('aside')");
      out.n = page.run('_r2.case.size()'); page.run("report2Filter('lawyer')"); out.found = page.run('_r2List().rows.map(f => f.value)'); out.html = page.el('r2-main').innerHTML;
      page.run("report2Filter('note:her')"); out.field = page.run('_r2List().rows.length'); page.run("report2Filter('')"); page.run('report2Render()'); out.rail = page.el('r2-rail').innerHTML;
      page.run("report2SetGroup('review')"); out.groups = page.run('[...new Set(_r2.groupAt.map(g => g.label))]');""", JOB)
    assert "<textarea" in out["open"]
    assert out["found"] == ["jane@a.example"] and out["field"] == 1
    assert "<b>her" not in out["html"] and "call &lt;b&gt;her&lt;/b&gt; <mark>lawyer</mark>" in out["html"]
    assert "All but those set aside" in out["rail"] and "-review:aside" in out["rail"]
    assert set(out["groups"]) == {"Set aside", "Not sorted"}


@needs_node
def test_a_storage_that_refuses_is_said_where_the_reader_is():
    out = page(f"""page.win.localStorage.setItem = () => {{ throw new Error('quota'); }}; page.run("openFindingDrawer({JANE}.id)"); page.run("report2Case('kept')");
      out = [page.el('fd-case').innerHTML, page.run('_r2.case.size()')];""", JOB)
    assert "refused to keep it" in out[0] and 'role="alert"' in out[0] and 'aria-pressed="true"' not in out[0] and out[1] == 0


@needs_node
def test_the_exports_built_here_carry_it_and_only_the_fields_of_a_finding():
    out = page(f"""page.run("openFindingDrawer({JANE}.id)"); page.run("openFindingDrawer(_r2.findings.find(f => f.value === 'old@gmail.com').id)");
      out.plain = ['json', 'csv', 'markdown'].map(k => {{ page.win.__k = k; return page.run('formatExport(_r2.findings, __k)'); }});
      page.run("openFindingDrawer({JANE}.id)"); page.run("report2Case('kept')"); page.run("_r2.case.set('emails', 'jane@a.example', {{ note: '=cmd|x' }})");
      out.with = ['json', 'csv', 'markdown'].map(k => {{ page.win.__k = k; return page.run('formatExport(_r2.findings, __k)'); }});""", JOB)
    plain, with_case = out["plain"], out["with"]
    first = json.loads(plain[0])[0]
    assert set(first) == {"id", "category", "value", "first_seen", "last_seen", "occurrences", "severity", "metadata"}
    assert "review" not in plain[1].splitlines()[0]
    row = next(f for f in json.loads(with_case[0]) if f["value"] == "jane@a.example")
    assert row["review"] == "kept" and row["review_note"] == "=cmd|x"
    table = list(csv.DictReader(io.StringIO(with_case[1])))
    assert next(r for r in table if r["value"] == "jane@a.example")["review_note"] == "'=cmd|x"
    assert re.search(r"- `jane@a\.example`.*, kept\. =cmd\\\|x", with_case[2])


@needs_node
def test_an_exported_report_shows_it_and_changes_nothing():
    case = {"v": 1, "e": {}}
    case["e"][module("casefile.js", "out = M.fingerprint('emails', 'jane@a.example');")] = {"s": "kept", "n": "first contact"}
    script = f"""page.win.__WAYTRACE_CASE__ = {json.dumps(case)}; page.win.__job = {json.dumps(JOB)};"""
    out = page(script + f"""page.run("_r2.case = CaseFile.open('a.example', localStorage, __WAYTRACE_CASE__)"); page.run("openFindingDrawer({JANE}.id)"); out.jane = page.el('fd-body').innerHTML;
      page.run("report2Case('aside')"); out.still = page.run("_caseOf({JANE}).s"); page.run("openFindingDrawer(_r2.findings.find(f => f.value === 'old@gmail.com').id)"); out.old = page.el('fd-body').innerHTML;""", JOB)
    assert "first contact" in out["jane"] and "report2Case(" not in out["jane"]
    assert out["still"] == "kept" and "report2Case(" not in out["old"]


@pytest.mark.parametrize("key", ["v", "r", "x", "c"])
def test_the_keys_are_written_in_the_help(key):
    from tests.node_page import FRONTEND
    assert re.search(rf'<span class="kb-key">[^<]*\b{key}\b', (FRONTEND / "index.html").read_text(encoding="utf-8"))
