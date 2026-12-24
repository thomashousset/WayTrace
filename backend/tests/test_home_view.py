"""Home says what WayTrace does in one sentence, and shows a report first.

- The page opened on the name, a slogan and a paragraph; nothing showed what
  a scan gives before one was run (audit UX-08), and the example report the
  server keeps (/api/example-scan) was never asked for.
- A scan in flight could only be found again through the history (UX-72).
- The hint under the field announced a difference between Enter and the
  button that no longer exists (UX-07).
"""
import re
from pathlib import Path

FRONTEND = Path(__file__).resolve().parents[2] / "frontend"
APP = (FRONTEND / "app.js").read_text(encoding="utf-8")
INDEX = (FRONTEND / "index.html").read_text(encoding="utf-8")


def _fn(name: str) -> str:
    m = re.search(r"^(?:async )?function " + re.escape(name) + r"\(", APP, re.M)
    return APP[m.start():APP.index("\n}\n", m.start())]


def _home() -> str:
    return INDEX[INDEX.index('<div id="view-home"'):INDEX.index('<div id="view-scan-public"')]


def test_the_promise_heads_the_page():
    home = _home()
    assert re.search(r'<h1 class="home-title" data-i18n="home.promise">', home)
    assert 'class="home-hint"' not in home


def test_the_sample_report_and_the_scans_are_asked_for():
    body = _fn("renderHomeExtras")
    assert "'/api/example-scan'" in body and "'/api/local-scans?limit=5'" in body
    # The link opens the sample that ships, or the report the server names.
    assert "Demo.link(" in body
    assert re.search(r'<a [^>]*id="home-try-link" href="#/s/demo"', _home())
    # A refused route (the hosted build) leaves the block hidden.
    assert "box.hidden = !scans.length" in body and "if (!r.ok" in body


def test_home_draws_them_on_arrival():
    router = APP[APP.index("  if (view === 'home') {"):]
    router = router[:router.index("} else if")]
    assert "renderHomeExtras();" in router


def test_a_scan_row_is_a_link():
    # Its domain, stretched over the line by .row-link::after.
    assert '<a class="row-link" href="#/s/${encodeURIComponent(s.url_id)}"' in _fn("_homeScanRow")


def test_the_example_is_said_to_be_one():
    home = _home()
    assert re.search(r'data-i18n="home.ex.h">Example: a site that does not exist<', home)
    # The words come before the drawing, and the drawing is made by the page.
    assert home.index('id="home-ex-h"') < home.index('id="home-strata"')
    assert "Scenes.home($('home-strata'))" in _fn("renderHomeExtras")


def test_the_findings_are_a_table_with_named_columns():
    head = _home()[_home().index('home-sample"'):]
    head = head[:head.index("</thead>")]
    assert re.findall(r'<th [^>]*data-i18n="([a-z.]+)"', head) == [
        "tb.cat", "tb.value", "tb.first", "tb.last", "tb.state"]


def test_every_new_label_exists_in_both_languages():
    en = APP[APP.index("const I18N_EN"):]
    en = en[:en.index("\n};")]
    fr = APP[APP.index("const I18N = {"):]
    fr = fr[:fr.index("\n};")]
    for key in ("home.promise", "home.sub2",
                "home.sample.h", "home.sample.open", "home.scans.h", "home.ago", "home.field",
                "home.ex.h", "home.ex.p", "home.ex.aria", "home.ex.redesign", "home.ex.leak", "home.ex.gone",
                "home.st.live", "home.st.removed", "tier1.LEAK", "tier1.PIVOT", "tier1.CONTEXT", "tier1.BACKGROUND",
                "tb.cat", "tb.value", "tb.first", "tb.last", "tb.state", "tb.domain", "tb.values", "tb.status", "tb.date"):
        assert f"'{key}':" in en and f"'{key}':" in fr, key
