"""The list of categories never holds none.

The first-run wizard took "0 of 69" and saved it; the scope page that came
next read "69 of 69", since an empty list means every category, and nothing
said so. The same picker is in the settings and on the scope page. It no
longer has a button that empties it, and the last box ticked cannot be
unticked, nor a group that holds every box ticked: one place for three
screens.

The page's own code runs under Node, on tests/fake_page.js.
"""
import json

from tests.node_page import FRONTEND, PAGE, needs_node, run_node

_PICKER = """
const page = require(%s).load(%s, {});
page.run(`
  window.__boxes = ['api_keys', 'emails', 'phones'].map(c => ({ dataset: { cat: c }, checked: false, disabled: false, addEventListener() {} }));
  window.__toggles = {}; window.__count = { textContent: '' };
  window.__box = (selected) => ({
    _catSelected: new Set(selected), _catChoices: ['api_keys', 'emails', 'phones'],
    set innerHTML(v) { window.__html = v; },
    querySelector: (sel) => sel === '[data-catcount]' ? __count
      : (sel.startsWith('input[data-catgroup=') ? (__toggles[sel] = __toggles[sel] || { checked: false, disabled: false }) : null),
    querySelectorAll: (sel) => sel === 'input[data-cat]' ? __boxes : [],
  });
`);
const state = () => page.run(`({ boxes: __boxes.map(b => b.disabled ? 1 : 0).join(''), count: __count.textContent,
  groups: Object.entries(__toggles).map(([k, t]) => k.split('"')[1] + ':' + (t.disabled ? 1 : 0)).sort().join(' ') })`);
const out = {};
page.run("_catPickerRefresh(__box(['emails']))"); out.one = state();
page.run("_catPickerRefresh(__box(['emails', 'phones']))"); out.group = state();
page.run("_catPickerRefresh(__box(['api_keys', 'emails']))"); out.two = state();
page.run("renderCatPicker(__box(['emails']), new Set(['emails']), ['api_keys', 'emails', 'phones'])");
out.html = page.run('window.__html');
page.done(out);
""" % (json.dumps(str(PAGE)), json.dumps(str(FRONTEND / "app.js")))


@needs_node
def test_the_last_box_and_a_group_holding_every_one_ticked_cannot_be_unticked():
    out = run_node(_PICKER)
    assert out["one"] == {"boxes": "010", "count": "1 of 3, at least one",
                          "groups": "setup.grp.identity:0 setup.grp.sensitive:0"}
    # emails and phones are the whole of their group here.
    assert out["group"]["boxes"] == "000" and out["group"]["groups"] == "setup.grp.identity:1 setup.grp.sensitive:0"
    assert out["two"] == {"boxes": "000", "count": "2 of 3", "groups": "setup.grp.identity:0 setup.grp.sensitive:0"}


@needs_node
def test_no_button_empties_the_list():
    html = run_node(_PICKER)["html"]
    assert "data-catall" in html and "data-catnone" not in html
