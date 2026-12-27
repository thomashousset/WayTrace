"""Saving one setting leaves the others as they were being edited.

Each row of the Settings page has its own Save button. Saving a row fetched
the whole page again and rebuilt every row, so any other field that had been
edited and not yet saved went back to its server value, without a word:
someone who changed three settings and saved the first lost the other two.
A refusal by the server was a toast of two seconds, after which the value
typed was gone too, and a network failure said nothing at all.

After a save or a reset, only the rows concerned are updated. A refusal is
written under its field, which keeps what was typed.
"""
import re
from pathlib import Path

FRONTEND = Path(__file__).resolve().parents[2] / "frontend"
APP = (FRONTEND / "app.js").read_text(encoding="utf-8")
CSS = (FRONTEND / "styles.css").read_text(encoding="utf-8")


def _fn(name: str) -> str:
    m = re.search(r"^(?:async )?function " + re.escape(name) + r"\(", APP, re.M)
    return APP[m.start():APP.index("\n}\n", m.start())]


def test_saving_does_not_rebuild_the_page():
    body = _fn("_cfgSave")
    assert "renderConfigPage(" not in body
    assert "_cfgSyncRows(keys, values)" in body


def test_resetting_one_setting_does_not_rebuild_the_page_either():
    page = _fn("_cfgDraw")
    handler = page[page.index("querySelectorAll('.config-reset')"):]
    assert "renderConfigPage(" not in handler
    assert "_cfgSyncRows([key]" in handler


def test_only_the_rows_concerned_are_written():
    sync = _fn("_cfgSyncRows")
    assert "keys.forEach(key =>" in sync
    assert '.config-row[data-key="' in sync
    assert ".innerHTML" not in sync                    # no row is rebuilt
    # The value shown is the one the server now holds, read back from it.
    assert "fetch(API + '/api/config')" in sync and "spec.value = fresh[key].value" in sync


def test_a_refusal_is_written_under_its_field_and_keeps_the_value():
    body = _fn("_cfgSave")
    failed = body[body.index("if (!ok) {"):body.index("return false;")]
    assert "_cfgRowError(rowOf(key), why)" in failed
    assert "_cfgSyncRows" not in failed and "_cfgWriteControl" not in failed
    assert '<small class="config-err" role="alert" hidden></small>' in _fn("_cfgRow")


def test_a_network_failure_is_no_longer_silent():
    body = _fn("_cfgSave")
    catch = body[body.index("} catch (_) {"):]
    assert "why = t('cfg.net');" in catch[:catch.index("if (!ok) {")]


def test_a_number_out_of_bounds_is_explained_before_it_is_sent():
    body = _fn("_cfgRefreshRow")
    assert "val < spec.min" in body and "val > spec.max" in body
    assert "t('cfg.range')" in body and "_cfgRowError(row, problem)" in body


def test_a_save_that_went_through_says_so():
    assert "showToast(t('cfg.saved'))" in _fn("_cfgSave")


def test_every_new_label_exists_in_both_languages():
    en = APP[APP.index("const I18N_EN"):]
    en = en[:en.index("\n};")]
    fr = APP[APP.index("const I18N = {"):]
    fr = fr[:fr.index("\n};")]
    for key in ("cfg.saved", "cfg.refused", "cfg.net", "cfg.range"):
        assert f"'{key}':" in en and f"'{key}':" in fr, key


def test_the_message_under_a_field_is_styled():
    assert ".config-err" in CSS


# The page's own code, under Node.
from tests.node_page import needs_node, page  # noqa: E402


@needs_node
def test_a_reset_counts_only_the_categories_a_box_shows():
    # The server lists categories no box shows (merged ones, personal data
    # when it is off): after a reset the line read "73 of 69".
    out = page("""
page.run(`_catPickerSync = () => {};
  window.__el = { _catChoices: ['a', 'b'], _catSelected: new Set() };
  window.__row = { querySelector: () => __el };`);
page.run("_cfgWriteControl(__row, { type: 'multichoice', choices: ['a', 'b', 'c', 'd'], value: [] })");
out.all = page.run('[...__el._catSelected].join()');
page.run("_cfgWriteControl(__row, { type: 'multichoice', choices: ['a', 'b', 'c', 'd'], value: ['a', 'c'] })");
out.some = page.run('[...__el._catSelected].join()');
""")
    assert out == {"all": "a,b", "some": "a"}
