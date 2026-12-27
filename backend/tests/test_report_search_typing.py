"""Typing in the search field: the report is drawn again once the typing
pauses, from what the search holds then."""
import json

from tests.node_page import FRONTEND, PAGE, needs_node, run_node
from tests.test_report_query_language import JOB


def _typed(body):
    return run_node(f"""const page = require({json.dumps(str(PAGE))}).load({json.dumps(str(FRONTEND / "app.js"))}, {{}});
      const wait = (ms) => new Promise(r => setTimeout(r, ms));
      const rows = () => (page.el('r2-main').innerHTML.match(/class="r2-val-text"/g) || []).length;
      let out = {{}};
      (async () => {{ page.win.__job = {json.dumps(JOB)}; page.run('renderV2InLegacyView(__job)');
        {body}
        page.done(out); }})();""")


@needs_node
def test_the_list_is_drawn_once_the_typing_pauses():
    out = _typed("""out.all = rows(); for (const v of ['j', 'ja', 'jan', 'jane']) page.run(`report2FilterSoon('${v}')`);
      out.typing = rows(); await wait(250); out.after = rows(); out.state = page.run('report2State.filter');""")
    assert out["typing"] == out["all"] > 1 and out["after"] == 1 and out["state"] == "jane"


@needs_node
def test_what_is_done_meanwhile_is_not_undone_by_the_letters_typed():
    out = _typed("""page.run("report2FilterSoon('wpx')"); page.run('report2FilterClear()'); await wait(250);
      out.cleared = page.run('report2State.filter'); out.n = rows();
      page.run("report2FilterSoon('jane')"); page.run("report2AddQuery('cat:emails')"); await wait(250);
      out.added = page.run('report2State.filter');""")
    assert out["cleared"] == "" and out["n"] > 1
    assert out["added"] == "jane cat:emails"
