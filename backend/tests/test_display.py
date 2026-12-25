"""The reader's display (frontend/display.js): what is kept, what is believed of
the storage, and that no kind of list loses anything of a report."""
import json
import re

from services.html_export import build_standalone_html
from tests.node_page import FRONTEND, needs_node, page, run_node
from tests.test_report_query_language import JOB
from tests.test_report_workbench import _indexed

CSS = (FRONTEND / "styles.css").read_text(encoding="utf-8")


def _alone(body, stored=None, refuse=False):
    """The module on a bare <html>, with what its storage held; body sets out."""
    return run_node(f"""
      const attrs = {{}}, kept = new Map({json.dumps([["wt_display", stored]] if stored is not None else [])});
      globalThis.document = {{ documentElement: {{ setAttribute: (k, v) => {{ attrs[k] = v; }} }} }};
      globalThis.localStorage = {'{ getItem() { throw new Error("no"); }, setItem() { throw new Error("no"); }, removeItem() { throw new Error("no"); } }' if refuse
                                 else '{ getItem: k => (kept.has(k) ? kept.get(k) : null), setItem: (k, v) => kept.set(k, v), removeItem: k => kept.delete(k) }'};
      const M = require({json.dumps(str(FRONTEND / "display.js"))}); let out = {{}};
      {body}
      console.log(JSON.stringify(out));""")


DEFAULT = {"data-view": "table", "data-text": "normal", "data-strata": "full", "data-rail": "on", "data-detail": "right", "data-cols": "default"}


@needs_node
def test_a_choice_is_kept_and_written_on_the_page_as_soon_as_the_module_loads():
    out = _alone("""out.first = { ...attrs }; out.kept = M.set({ view: 'compact', cols: ['occ', 'cat'] }); out.after = { ...attrs }; out.raw = JSON.parse(kept.get('wt_display'));
      let n = 0; M.onChange(() => n++); M.set({ text: 'large' }); M.reset(); out.n = n; out.reset = { ...attrs }; out.left = kept.size;""")
    assert out["first"] == out["reset"] == DEFAULT
    assert out["kept"] is True
    assert out["after"] == {**DEFAULT, "data-view": "compact", "data-cols": "own"}
    assert out["raw"]["cols"] == ["cat", "occ"]          # in the order of the table
    assert out["n"] == 2 and out["left"] == 0
    out = _alone("out = attrs;", stored=json.dumps({"view": "list", "rail": "off"}))
    assert out == {**DEFAULT, "data-view": "list", "data-rail": "off"}


@needs_node
def test_only_known_choices_are_read():
    for bad in ("not json", "[]", "7", '"x"', '{"view":"\\"><img>","text":5,"cols":"all","strata":null,"rail":{"on":1},"detail":"left"}'):
        assert _alone("out = attrs;", stored=bad) == DEFAULT, bad
    out = _alone("M.set({ view: 'nope', cols: ['cat', '<b>', 'cat', 'constructor'], other: 1 }); out = M.get();")
    assert out["view"] == "table" and out["cols"] == ["cat"] and "other" not in out


@needs_node
def test_a_browser_without_storage_reads_the_defaults_and_still_changes():
    out = _alone("out.a = { ...attrs }; out.kept = M.set({ view: 'values' }); out.b = attrs['data-view']; M.reset(); out.c = attrs['data-view'];", refuse=True)
    assert out == {"a": DEFAULT, "kept": False, "b": "values", "c": "table"}


@needs_node
def test_the_form_holds_every_choice_and_sets_what_is_pressed():
    out = _alone("""M.set({ view: 'list', cols: ['cat'] }); out.html = M.form(k => k + '<b>');
      let on = {}; const box = { addEventListener: (k, f) => { on[k] = f; }, querySelectorAll: () => [], querySelector: () => null }; M.bind(box); M.bind(box);
      on.change({ target: { dataset: { dsp: 'cols' }, value: 'last', checked: true } }); on.change({ target: { dataset: { dsp: 'cols' }, value: 'cat', checked: false } });
      on.change({ target: { dataset: { dsp: 'detail' }, value: 'bottom' } }); on.change({ target: {} }); out.now = M.get();
      on.click({ target: { closest: () => true } }); out.reset = M.get().view;""")
    html = out["html"]
    assert "<b>" not in html
    for k, values in {"view": 4, "text": 2, "strata": 3, "rail": 2, "detail": 3, "cols": 8}.items():
        assert len(re.findall(rf'data-dsp="{k}"', html)) == values
    assert re.findall(r'data-dsp="view" value="(\w+)" checked', html) == ["list"] and re.findall(r'data-dsp="cols" value="(\w+)" checked', html) == ["cat"]
    assert "data-dsp-reset" in html
    assert out["now"]["cols"] == ["last"] and out["now"]["detail"] == "bottom" and out["reset"] == "table"


@needs_node
def test_no_kind_of_list_loses_a_value_a_group_a_tick_or_the_detail():
    out = page("""page.run("report2SetGroup('new'); report2State.selected = new Set([0])");
      for (const v of ['table', 'compact', 'list', 'values']) { page.win.__v = v; page.run('Display.set({ view: __v }); report2Render()'); const h = page.el('r2-main').innerHTML;
        out[v] = [(h.match(/class="r2-val-text"/g) || []).length, (h.match(/class="r2-grow"/g) || []).length, (h.match(/class="r2-sel"[^>]* checked/g) || []).length,
                  (h.match(/report2Open\\(event\\)/g) || []).length, /id="r2-sort"/.test(h), page.run('_r2UrlQuery()')]; }
      page.run("Display.set({ view: 'table', cols: ['page', 'last'] }); report2SetGroup('')"); out.cols = page.el('r2-main').innerHTML.match(/<th[^>]*class="c-(\\w+)/g);
      page.run("Display.set({ cols: [] })"); out.none = page.el('r2-main').innerHTML.match(/<th[^>]*class="c-(\\w+)/g);""", _indexed())
    assert out["table"] == out["compact"] == out["list"] == out["values"]
    n, groups, ticked, details, sort, url = out["table"]
    assert n == 6 == details and groups == 4 and ticked == 1 and sort
    # Never in the address: a shared link does not change how somebody else reads.
    assert url == "g=new"
    assert [c.split("c-")[-1] for c in out["cols"]] == ["sel", "val", "page", "last", "copy"]
    assert [c.split("c-")[-1] for c in out["none"]] == ["sel", "val", "copy"]


@needs_node
def test_a_value_cut_on_its_line_can_be_read_in_full():
    long = "x" * 90 + '"><img src=x>'
    job = json.loads(json.dumps(JOB))
    job["results"]["html_comments"] = [{"comment": long, "first_seen": "2012-01", "last_seen": "2012-01", "occurrences": 1}]
    out = page("""page.run("report2OpenCat('html_comments')"); out.table = page.el('r2-main').innerHTML; page.run("Display.set({ view: 'compact' })"); out.compact = page.el('r2-main').innerHTML;""", job)
    assert 'class="r2-val-text" title="' not in out["table"]
    assert 'class="r2-val-text" title="' + "x" * 90 + '&quot;&gt;&lt;img src=x&gt;"' in out["compact"]


@needs_node
def test_the_sort_can_be_chosen_without_the_head_of_the_table():
    out = page("""page.run("report2Sort('first')"); out.a = page.el('r2-main').innerHTML.match(/<span class="r2-sortby">.*?<\\/span>/)[0]; page.run("report2Sort('first')"); out.b = page.run('report2State.sort');""", JOB)
    assert '<option value="first" selected>First seen</option>' in out["a"] and "Ascending" in out["a"]
    assert out["b"] == {"col": "first", "dir": "desc"}


def test_an_exported_report_has_its_display():
    html = build_standalone_html({"url_id": "x", "domain": "a.example", "results": {}})
    assert "const Display = (() => {" in html and html.index("const Display = ") < html.index("const Strata = ")


def test_the_stylesheet_knows_every_choice():
    known = re.findall(r"^    (\w+): \[('[^\]]+')\],", (FRONTEND / "display.js").read_text(encoding="utf-8"), re.M)
    assert len(known) == 5
    for name, values in known:
        # The first is how the page is without a word of the reader.
        for value in re.findall(r"'(\w+)'", values)[1:]:
            if (name, value) != ("detail", "over"):       # over the page: the drawer as it is by itself
                assert f'[data-{name}="{value}"]' in CSS, (name, value)
