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
    # The link appears only once the server names a sample report.
    assert "link.hidden = false" in body and "d.url_id" in body
    # A refused route (the hosted build) leaves the block hidden.
    assert "box.hidden = !scans.length" in body and "if (!r.ok" in body


def test_home_draws_them_on_arrival():
    router = APP[APP.index("  if (view === 'home') {"):]
    router = router[:router.index("} else if")]
    assert "renderHomeExtras();" in router


def test_a_scan_row_is_a_link():
    assert '<a class="home-scan" href="#/s/${encodeURIComponent(s.url_id)}">' in _fn("_homeScanRow")


def test_every_new_label_exists_in_both_languages():
    en = APP[APP.index("const I18N_EN"):]
    en = en[:en.index("\n};")]
    fr = APP[APP.index("const I18N = {"):]
    fr = fr[:fr.index("\n};")]
    for key in ("home.promise", "home.sub2", "home.f.archive", "home.f.target", "home.f.scope",
                "home.sample.h", "home.sample.open", "home.scans.h", "home.ago"):
        assert f"'{key}':" in en and f"'{key}':" in fr, key
