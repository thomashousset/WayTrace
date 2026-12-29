"""What the report puts on the clipboard: the proof of a value (from its
detail and from the selection), the table as it stands for a spreadsheet, and
a value whole, whichever button copies it. All of it from the page, with no
request."""
import csv
import gzip
import io
import json
import re

import pytest

from services import demo
from tests.node_page import FRONTEND, PAGE, needs_node, run_node
from tests.test_case_export import JOB, _i

APP = FRONTEND / "app.js"
INDEX = (FRONTEND / "index.html").read_text(encoding="utf-8")


def run(job, body, lang="en", saved=False):
    """*body*, in an async function, sets ``out``; ``copied`` is what went to
    the clipboard, ``toast()`` what the page said of it, ``at(value)`` the
    place of a finding in the report, ``fetched`` every request it made."""
    opts = json.dumps({"preload": job}) if saved else "{}"
    start = "page.run('renderPublicScan(window.__WAYTRACE_PRELOAD__)')" if saved else f"page.win.__job = {json.dumps(job)}; page.run('renderV2InLegacyView(__job)')"
    return run_node(f"""const page = require({json.dumps(str(PAGE))}).load({json.dumps(str(APP))}, {opts});
      page.run("LANG = '{lang}'"); {start};
      const copied = [], fetched = page.fetched; page.win.navigator.clipboard.writeText = async (v) => {{ copied.push(v); }};
      const toast = async () => {{ await new Promise(r => setTimeout(r, 0)); return page.el('toast').textContent; }};
      const at = (v) => {{ page.win.__v = v; return page.run('_r2.findings.findIndex(f => f.value === __v || (f.metadata || {{}}).comment === __v)'); }};
      const menu = (kind) => {{ page.win.__k = kind; page.run("document.querySelector('.r2-copym').open = true; report2CopyMenu(document.querySelector('.r2-copym'), __k)"); return page.run("document.querySelector('.r2-copym').querySelector('.wt-menu-pop').innerHTML"); }};
      (async () => {{ const out = {{}};
        {body}
        page.done(out); }})().catch(e => {{ console.error(e); process.exit(1); }});""")


# --- a value, whole --------------------------------------------------------------------

def _sample():
    """The sample report as the page receives it."""
    s = next(s for s in json.loads(gzip.decompress(demo._FILE.read_bytes()))["scans"] if s["url_id"] == "demo")
    job = {**{k: s[k] for k in ("url_id", "domain", "created_at", "completed_at", "meta", "results")}, "pages": s["captures"], "status": "completed"}
    return json.loads(json.dumps(job, ensure_ascii=False).replace("https://web.archive.org/web/", demo.WEB))


COPIES = """const row = (i) => ({ currentTarget: { closest: () => ({ dataset: { i: String(i) }, querySelector: () => ({ textContent: page.run('_writtenValue(_r2.findings[' + i + '])') }) }),
        classList: { add() {}, remove() {} }, innerHTML: '' }, stopPropagation() {} });
      const four = (i, cat) => { page.win.__ev = row(i); page.run('report2Copy(__ev)');
        page.win.__i = i; page.run('report2State.selected = new Set([__i]); report2CopySelection()');
        page.win.__c = cat; page.run("report2State.selected = new Set(); report2OpenCat(__c); report2State.filter = ''; report2CopyCol(__c, null)");
        page.run('openFindingDrawer(_r2.findings[__i].id)'); page.run('report2CopyDetail(null)');
        return copied.splice(0); };"""


@needs_node
def test_every_copy_of_a_value_cut_on_its_row_is_the_whole_of_it():
    job = _sample()
    comment = next(c["comment"] for c in job["results"]["html_comments"] if len(c["comment"]) == 425)
    out = run(job, COPIES + f"""
      const i = at({json.dumps(comment)}); out.shown = page.run('_writtenValue(_r2.findings[' + i + '])'); out.copies = four(i, 'html_comments');
      out.col = page.run("_r2CatList('html_comments').map(f => f.metadata.comment)");""")
    assert out["shown"].endswith("\u2026") and len(out["shown"]) == 201
    one, sel, col, detail = out["copies"]
    assert one == sel == detail == comment and len(comment) == 425
    assert col.split("\n") == out["col"] and comment in col.split("\n")


def _hidden():
    job = json.loads(json.dumps(JOB))
    job["results"]["hidden_fields"] = [{**_i("x", "2"), "name": "csrf_token", "value": "v" * 60}]
    return job


@needs_node
def test_a_hidden_field_is_copied_without_its_name():
    out = run(_hidden(), COPIES + """const i = page.run("_r2.findings.findIndex(f => f.category === 'hidden_fields')");
      out.shown = page.run('_r2.findings[' + i + '].value'); out.copies = four(i, 'hidden_fields');""")
    assert out["shown"] == "csrf_token:" + "v" * 40
    assert out["copies"] == ["v" * 60] * 4


@needs_node
def test_a_masked_hidden_field_is_copied_with_its_name():
    """The value of a field named for a secret is masked by the extractor:
    its name is the one thing to search for, and it stays in every copy."""
    job = _hidden()
    job["results"]["hidden_fields"].append({**_i("x", "3"), "name": "api_secret", "value": "****", "secret_sha8": "deadbeef"})
    out = run(job, COPIES + """const i = page.run("_r2.findings.findIndex(f => f.category === 'hidden_fields' && f.metadata.secret_sha8)");
      out.copies = four(i, 'hidden_fields');""")
    one, sel, col, detail = out["copies"]
    assert one == sel == detail == "api_secret:****"
    # Beside it, the field whose value is there is still copied without its name.
    assert sorted(col.split("\n")) == sorted(["api_secret:****", "v" * 60])


# --- the proof -------------------------------------------------------------------------

@needs_node
@pytest.mark.parametrize("lang", ["en", "fr"])
def test_the_proof_of_the_open_value_and_of_the_ticked_ones_is_copied_without_a_request(lang):
    out = run(JOB, """const had = fetched.length;
      page.win.__i = at('jane@a.example'); page.run('openFindingDrawer(_r2.findings[__i].id)'); page.run('report2CopyProof()'); out.one = [copied.pop(), await toast()];
      page.win.__j = at('staging.a.example'); page.run('report2State.selected = new Set([__i, __j]); report2RenderSelbar()');
      out.bar = page.el('r2-selbar').innerHTML; page.run("report2CopyProof('sel')"); out.two = [copied.pop(), await toast()];
      page.run('closeFindingDrawer()'); page.run('report2CopyProof()'); out.none = copied.length;
      page.win.__l = page.run('[_r2.findings[__i]]'); out.cite = page.run('CaseExport.cite(__l, _exportInput())');
      out.fetched = fetched.slice(had);""", lang=lang)
    one, said = out["one"]
    assert one == out["cite"] and one.startswith("jane@a.example\n") and one.count("\n\n") == 0
    assert said == ("Proof copied" if lang == "en" else "Preuve copiée")
    two, said = out["two"]
    assert [b.split("\n")[0] for b in two.split("\n\n")] == ["jane@a.example", "staging.a.example"]
    assert said == ("2 proofs copied" if lang == "en" else "2 preuves copiées")
    # The bar of the selection copies nothing of its own: a value and its proof
    # are copied from its row and its detail, several from the drawer.
    assert "report2Copy" not in out["bar"] and "selbar-cite" not in (FRONTEND / "styles.css").read_text(encoding="utf-8")
    # Nothing open, nothing copied; and nothing asked of the server.
    assert out["none"] == 0 and out["fetched"] == []


@needs_node
def test_a_report_saved_as_one_file_copies_its_proofs_too():
    out = run(JOB, """page.run('report2State.selected = new Set(_r2.findings.map((f, i) => i))'); page.run("report2CopyProof('sel')");
      out.text = copied.pop(); out.fetched = fetched.slice();""", saved=True)
    assert out["text"].count("\n\n") == sum(len(v) for k, v in JOB["results"].items() if k != "highlights") - 1
    assert "First capture: https://web.archive.org/web/20040307041509/http://www.a.example/" in out["text"] and out["fetched"] == []


@needs_node
@pytest.mark.parametrize("lang", ["en", "fr"])
def test_the_proof_is_the_first_button_under_the_value_and_says_its_whole_name(lang):
    head = INDEX[INDEX.index('<header class="fd-header">'):INDEX.index("</header>", INDEX.index('<header class="fd-header">'))]
    assert "report2CopyProof" not in head and "report2Step(-1)" in head
    out = run(JOB, """page.win.__i = at('jane@a.example'); page.run('openFindingDrawer(_r2.findings[__i].id)'); out.body = page.el('fd-body').innerHTML;
      out.short = page.run("t('cp.proof.short')");""", lang=lang)
    body = out["body"]
    acts = body[body.index('<div class="fd-acts">'):body.index('<div class="fd-case"')]
    buttons = re.findall(r'<button[^>]*>.*?</button>', acts)
    proof, copy, watch = (("Copy proof", "Copy", "Add to watched terms") if lang == "en"
                          else ("Copier la preuve", "Copier", "Ajouter aux termes suivis"))
    # The proof first, the one strong button, then the value; the same two
    # whatever the value, so the sorting under them keeps its place.
    assert [re.sub(r"<[^>]*>", "", b).strip() for b in buttons] == [proof, copy]
    assert 'class="btn btn-primary btn-sm fd-cite" onclick="report2CopyProof()"' in buttons[0]
    # Under the value, before the sorting, whatever the width: no short word.
    # The term, for a value that can be one, on the last line of the head.
    val = body[:body.index('<dl class="fd-dl">')]
    assert val.index("fd-hero-value") < val.index("fd-acts") < val.index('id="fd-case"') < val.index('data-fk="tm-follow"')
    assert re.search(r'data-fk="tm-follow"[^>]*>' + watch + r'</button></div>$', val)
    assert out["short"] == "cp.proof.short"
    css = (FRONTEND / "styles.css").read_text(encoding="utf-8")
    assert "fd-cite-short" not in css and ".fd-acts, .fd-case-b { display: flex; flex-wrap: wrap;" in css
    # The tick of the state chosen is drawn in the margin of its option: none
    # of the options moves when one is chosen (review-place).
    assert '.fd-case-b .seg-opt[aria-pressed="true"]::before { content: "\u2713"; content: "\u2713" / ""; position: absolute;' in css


# --- the table -------------------------------------------------------------------------

HOSTILE = {"=cmd|' /C calc'!A0": "'=cmd|' /C calc'!A0", "one\ttwo\nthree\r\nfour": "one two three four",
           '"quoted" then not': '"""quoted"" then not"', "+33 1 99 00 12 34": "'+33 1 99 00 12 34", "plain": "plain"}


def _comments(values):
    job = json.loads(json.dumps(JOB))
    job["results"]["html_comments"] = [_i("x", str(k % 5 + 1), comment=v) for k, v in enumerate(values)]
    return job


def _tsv(text):
    rows = text.split("\n")
    assert all("\r" not in r for r in rows)
    return [r.split("\t") for r in rows]


@needs_node
def test_the_table_is_the_rows_shown_in_their_order_one_value_a_cell():
    out = run(_comments(list(HOSTILE)), """page.run("report2OpenCat('html_comments')"); out.head = page.el('r2-main').innerHTML; out.menu = menu('html_comments');
      page.run("report2CopyTable('html_comments')"); out.table = copied.pop(); out.said = await toast();
      out.rows = page.run("_r2List().rows.map(f => [f.metadata.comment, _r2PagesOf(f).slice(-1)[0].href])");
      page.run("report2Sort('value')"); page.run("report2CopyTable('html_comments')"); out.sorted = copied.pop();
      out.sorted_rows = page.run("_r2List().rows.map(f => f.metadata.comment)");
      page.run("report2State.selected = new Set(_r2List().rows.map(f => _r2.findings.indexOf(f)))"); page.run("report2CopyTable('sel')"); out.ticked = copied.pop();""")
    # One menu over the list copies it: its values, or its table.
    assert 'class="wt-menu r2-copym"' in out["head"] and "report2CopyTable(" not in out["head"]
    assert 'onclick="report2CopyTable(&quot;html_comments&quot;)"' in out["menu"] and 'onclick="report2CopyCol(&quot;html_comments&quot;)"' in out["menu"]
    table = _tsv(out["table"])
    assert table[0] == ["Value", "First seen", "Last seen", "State", "Captures", "Last capture"]
    assert len(table) == 1 + len(out["rows"]) and all(len(r) == len(table[0]) for r in table)
    assert [r[0] for r in table[1:]] == [HOSTILE[v] for v, _ in out["rows"]]
    # The arrow of the row: its last capture.
    assert [r[-1] for r in table[1:]] == [href for _, href in out["rows"]] and all(r[-1].startswith("https://web.archive.org/web/") for r in table[1:])
    assert out["said"] == f"Table copied: {len(out['rows'])} rows"
    assert [r[0] for r in _tsv(out["sorted"])[1:]] == [HOSTILE[v] for v in out["sorted_rows"]] != [r[0] for r in table[1:]]
    # Every row ticked: the table of the selection is in the order of the screen too.
    assert _tsv(out["ticked"]) == _tsv(out["sorted"])


@needs_node
def test_the_table_of_every_category_its_groups_and_the_ticked_rows():
    out = run(JOB, """page.run("report2SetGroup('page')"); page.run("report2CopyTable('__list__')"); out.grouped = copied.pop();
      out.groups = page.run("_r2Grouped(_r2List().rows).map((f, k) => [_r2.groupAt[k].label, f.value])");
      page.run("report2SetGroup('')"); page.run("report2CopyTable('__list__')"); out.all = copied.pop(); out.n = page.run('_r2List().rows.length');
      page.win.__i = at('old@a.example'); page.run('report2State.selected = new Set([__i]); report2RenderSelbar()');
      page.run("report2CopyTable('sel')"); out.sel = copied.pop(); out.said = await toast();""", lang="fr")
    grouped = _tsv(out["grouped"])
    # A row under two groups is there under each, and says which.
    assert grouped[0][:2] == ["Page", "Valeur"] and [r[:2] for r in grouped[1:]] == out["groups"]
    every = _tsv(out["all"])
    assert every[0][:2] == ["Valeur", "Catégorie"] and len(every) == 1 + out["n"]
    sel = _tsv(out["sel"])
    assert len(sel) == 2 and sel[1][:2] == ["old@a.example", "E-mails"] and out["said"].replace("\u00a0", " ") == "Tableau copié : 1 ligne"


@needs_node
def test_the_table_copied_says_since_when_whatever_the_columns_shown():
    """Due diligence asks since when: the first and the last seen go, even
    with their columns put away or the values alone on screen."""
    out = run(JOB, """page.run("Display.set({ cols: ['state'] }); report2OpenCat('emails')"); page.run("report2CopyTable('emails')"); out.own = copied.pop();
      page.run("Display.set({ view: 'values' }); report2Render()"); page.run("report2CopyTable('emails')"); out.values = copied.pop();""", lang="fr")
    assert _tsv(out["own"])[0] == ["Valeur", "Première vue", "Dernière vue", "État", "Dernière capture"]
    assert _tsv(out["values"])[0] == ["Valeur", "Première vue", "Dernière vue", "Dernière capture"]


@needs_node
def test_the_copy_menu_copies_the_ticked_values_once_there_are_some():
    """One Copy over the list, whose reach follows the selection, as the
    export does: there is no second one in the bar of the selection to find."""
    out = run(JOB, """page.run("report2OpenCat('emails')"); out.list = menu('emails'); out.n = page.run("_r2CatList('emails').length");
      page.win.__i = at('old@a.example'); page.run('report2State.selected = new Set([__i])'); out.ticked = menu('emails');""", lang="fr")
    assert f"{out['n']} valeurs de cette liste" in out["list"].replace("\u00a0", " ") and "report2CopyCol(&quot;emails&quot;)" in out["list"]
    assert "1 valeur cochée<" in out["ticked"] and "report2CopySelection()" in out["ticked"] and "report2CopyTable(&quot;sel&quot;)" in out["ticked"]
    assert "report2CopyCol(" not in out["ticked"]
    # The proofs of the ticked values, which the bar of the selection no longer holds.
    assert ">Preuves</b></button>" in out["ticked"] and "report2CopyProof('sel')" in out["ticked"] and "report2CopyProof" not in out["list"]


@needs_node
def test_the_ticked_rows_of_two_categories_each_say_their_own():
    """The selection is kept from one category to the next: copied from one,
    a row ticked in another says its category and takes no note of this one."""
    out = run(JOB, """page.run("report2OpenCat('analytics_trackers')"); page.win.__u = at('UA-1234567-1');
      page.run('report2State.selected = new Set([__u])'); page.run("report2CopyTable('sel')"); out.one = copied.pop();
      page.run("report2OpenCat('emails')"); page.win.__i = at('jane@a.example'); page.run('report2State.selected.add(__i)');
      page.run("report2OpenCat('analytics_trackers')"); page.run("report2CopyTable('sel')"); out.two = copied.pop();
      out.label = page.run("catLabel('analytics_trackers')");""", lang="fr")
    # Only rows of the category open: as its list, with its note and no category.
    one = _tsv(out["one"])
    assert one[0][:2] == ["Valeur", "Type"] and "Catégorie" not in one[0] and one[1][:2] == ["UA-1234567-1", "UA"]
    two = _tsv(out["two"])
    assert two[0][:3] == ["Valeur", "Catégorie", "Première vue"] and "Type" not in two[0] and all(len(r) == len(two[0]) for r in two)
    # The rows of the list open first, then those it does not show.
    assert [r[:2] for r in two[1:]] == [["UA-1234567-1", out["label"]], ["jane@a.example", "E-mails"]]


@needs_node
def test_a_cell_of_the_table_is_neutralised_as_one_of_the_csv():
    """The rule of formatExport, and no second one: every value that a
    spreadsheet runs gets what the CSV gives it."""
    values = ["=1+1", "+1", "-1", "@SUM(A1)", "\uff1d1", "a;=1+1", "plain", "=HYPERLINK(\"https://evil.example\")"]
    out = run(_comments(values), """page.run("report2OpenCat('html_comments')"); page.run("report2CopyTable('html_comments')"); out.table = copied.pop();
      out.csv = page.run("formatExport(_r2List().rows, 'csv')");""")
    sheet = list(csv.reader(io.StringIO(out["csv"].lstrip("\ufeff"))))
    at = sheet[0].index("value")
    assert [r[0] for r in _tsv(out["table"])[1:]] == [r[at] for r in sheet[1:]]
    assert "'=1+1" in [r[at] for r in sheet[1:]]
    assert "_neutralCell(" in APP.read_text(encoding="utf-8").split("function _r2Cell(")[1].split("\n}\n")[0]


@needs_node
def test_a_list_of_sites_has_no_table_to_copy():
    out = run(JOB, """page.run("report2OpenCat('outgoing_links')"); page.run('report2OutByDomain(true)'); out.menu = menu('outgoing_links');""")
    assert "report2CopyCol(" in out["menu"] and "report2CopyTable(" not in out["menu"]




@needs_node
def test_a_row_of_the_table_keeps_the_name_of_a_hidden_field():
    out = run(_hidden(), """page.run("report2OpenCat('hidden_fields')"); page.run("report2CopyTable('hidden_fields')"); out.table = copied.pop();""")
    # As the screen shows it, whole.
    assert _tsv(out["table"])[1][0] == "csrf_token:" + "v" * 60
