"""The first-run wizard of a self-hosted instance: the contact, then the name.

Its first screen held the name and 24 themes. The contact of the operator,
the one choice that matters to archive.org, was under the fold, and the save
button at the foot of a page 2,450 px tall, under 69 boxes: the one button
in view was "Skip for now", which ended the wizard for good, while "Back"
left it to come again. The theme and the categories are set in Themes and
Settings; the wizard keeps the contact, first, with what each request will
carry, then the name, and one way out beside the save.

The page's own code runs under Node, on tests/fake_page.js.
"""
import re

from tests.node_page import FRONTEND, PAGE, needs_node, run_node

INDEX = (FRONTEND / "index.html").read_text(encoding="utf-8")
APP = (FRONTEND / "app.js").read_text(encoding="utf-8")
WIZARD = INDEX[INDEX.index('<div id="view-setup"'):INDEX.index('<div id="view-changelog"')]


def test_the_contact_comes_first_with_the_signature_then_the_name():
    fields = re.findall(r'<input[^>]*id="(setup-[\w-]+)"', WIZARD)
    assert fields == ["setup-contact", "setup-name"]
    contact = WIZARD[:WIZARD.index('id="setup-name"')]
    assert 'id="setup-ua-preview"' in contact


def test_no_theme_no_category_and_one_way_out_beside_the_save():
    for gone in ('id="setup-themes"', "setup-mode", 'id="setup-cats"', "setup.back", 'id="setup-instance-id"'):
        assert gone not in WIZARD, gone
    assert "<button" not in WIZARD[:WIZARD.index('class="setup-footer"')]
    foot = re.findall(r"<button[^>]*onclick=\"(\w+)\(\)\"", WIZARD[WIZARD.index('class="setup-footer"'):])
    assert foot == ["setupSave", "setupSkip"]


def test_the_words_are_facts():
    fr = APP[APP.index("const I18N = {"):]
    assert "'setup.skip': 'Passer'," in fr
    for said in ("facultatif", "Fortement recommandé"):
        assert said not in re.search(r"'setup\.contact': \"([^\"]*)\"", fr).group(1)
        assert said not in re.search(r"'setup\.contact\.desc': \"([^\"]*)\"", fr).group(1)
    # A blank field is said as Settings says it, and the two alike: "the
    # address of the project" read as an e-mail address beside "contact".
    desc = lambda key, text: re.search(r"'setup\.%s\.desc': \"([^\"]*)\"" % key, text).group(1)  # noqa: E731
    assert desc("contact", fr).endswith(" Laissé vide : l'URL du projet.")
    assert desc("name", fr).endswith(" Laissé vide : WayTrace.")
    assert 'data-i18n="setup.contact.desc">' in WIZARD and " Left blank: the project URL.</p>" in WIZARD
    assert " Left blank: WayTrace.</p>" in WIZARD and "address of the project" not in WIZARD


@needs_node
def test_the_save_sends_the_contact_and_the_name_only():
    out = run_node(f"""
let sent = null;
const page = require({PAGE.as_posix()!r}).load({(FRONTEND / 'app.js').as_posix()!r}, {{
  fetch: async (u, o) => {{ if (o && o.method === 'PUT') sent = JSON.parse(o.body); return {{ ok: true, status: 200, json: async () => ({{}}) }}; }} }});
(async () => {{
  page.el('setup-contact').value = ' ops@atelier.example ';
  page.el('setup-name').value = 'Atelier';
  await page.run('setupSave()');
  page.done({{ sent, hash: page.win.location.hash }});
}})();""")
    assert out == {"sent": {"operator_contact": "ops@atelier.example", "instance_name": "Atelier"}, "hash": "#/"}


def test_its_buttons_stay_in_view_at_the_foot_of_the_window():
    # At 360 x 780 the save sat under the fold, below the two fields.
    css = (FRONTEND / "styles.css").read_text(encoding="utf-8")
    assert re.search(r"\.setup-footer \{ position: sticky; bottom: 0;[^}]*background: var\(--bg\);", css)
