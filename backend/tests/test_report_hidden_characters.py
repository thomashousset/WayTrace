"""A character that turns the direction of a line, held by an archived page,
is written as its code on screen, and the copy is the value as it is."""
import copy

from tests.node_page import needs_node, page
from tests.test_report_query_language import JOB, HOME

VALUE = "https://partner.example/‮gpj.exe"


def _job():
    job = copy.deepcopy(JOB)
    job["results"]["outgoing_links"] = [{"url": VALUE, "first_seen": "2012-09", "last_seen": "2012-09", "occurrences": 1, "source_url": HOME, "source_page_id": 1}]
    return job


@needs_node
def test_a_turning_mark_is_shown_as_its_code_and_copied_as_it_is():
    out = page("""const copied = []; page.win.navigator.clipboard.writeText = async (v) => { copied.push(v); };
      page.run("report2OpenCat('outgoing_links')"); out.row = page.el('r2-main').innerHTML;
      const i = page.run("_r2.findings.findIndex(f => f.category === 'outgoing_links')");
      page.win.__ev = { stopPropagation() {}, currentTarget: { classList: { add() {}, remove() {} }, innerHTML: '',
        closest: () => ({ dataset: { i: String(i) }, querySelector: () => ({ textContent: 'what the screen shows' }) }) } };
      page.run('report2Copy(__ev)');
      page.run("openFindingDrawer(_r2.findings[" + i + "].id)"); out.hero = page.el('fd-body').innerHTML;
      page.run('report2CopyDetail(null)');
      // The clipboard is written at once, before the promise of the copy settles.
      out.copied = copied;""", _job())
    assert "partner.example/[U+202E]gpj.exe" in out["row"] and "‮" not in out["row"]
    assert "partner.example/[U+202E]gpj.exe" in out["hero"]
    assert out["copied"] == [VALUE, VALUE]


@needs_node
def test_the_comparison_shows_a_turning_mark_as_its_code_and_links_the_value_as_it_is():
    out = page("""page.win.__v = %r; out.plain = page.run('_cmpVal(__v, null, false)'); out.link = page.run("_cmpVal(__v, 'q1', true)");""" % VALUE)
    assert out["plain"] == '<code class="cmp-v">https://partner.example/[U+202E]gpj.exe</code>'
    assert "‮" not in out["link"] and "view=urls&q=%22https%3A%2F%2Fpartner.example%2F%E2%80%AEgpj.exe%22" in out["link"]
