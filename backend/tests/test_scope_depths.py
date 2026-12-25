"""The scope page offers three depths, and opens on the middle one.

- The "recommended" button launched the strongest density that fitted under
  the ceiling, which on most domains was every capture: up to about an hour
  for a first look (audit UX-18). A six-step slider with an ambiguous unit sat
  beside it (UX-19). Three choices now, each in pages and minutes, measured
  on the domain, and Standard is the default.
- The settings were 2,000 px above the count and the button that reflect them
  (UX-24): the summary and the button now sit together, in view.
"""
import re
from pathlib import Path

FRONTEND = Path(__file__).resolve().parents[2] / "frontend"
APP = (FRONTEND / "app.js").read_text(encoding="utf-8")
INDEX = (FRONTEND / "index.html").read_text(encoding="utf-8")
CSS = (FRONTEND / "styles.css").read_text(encoding="utf-8")


def _fn(name: str) -> str:
    m = re.search(r"^(?:async )?function " + re.escape(name) + r"\(", APP, re.M)
    return APP[m.start():APP.index("\n}\n", m.start())]


def test_three_depths_over_the_existing_ladder():
    block = APP[APP.index("const SCOPE_DEPTHS = ["):]
    block = block[:block.index("];")]
    assert re.findall(r"key: '(\w+)', idx: (\d)", block) == [("quick", "2"), ("standard", "4"), ("full", "5")]
    assert re.search(r"^const SCOPE_STANDARD = 4;", APP, re.M)


def test_the_page_opens_on_standard_not_on_the_deepest_that_fits():
    fit = _fn("_scopeFitIdx")
    assert "d.idx <= SCOPE_STANDARD" in fit and "_scopeCap" in fit
    # The ladder is still the way out when even Quick is over the ceiling.
    assert "_bestFittingDensity()" in fit
    assert "_scopeFitIdx(" in _fn("_applyBestDensity")


def test_the_slider_is_gone_and_the_button_has_one_name():
    assert 'id="scope-density"' not in INDEX
    assert "onScopeDensity" not in APP
    label = _fn("_scopeLaunchLabel")
    assert "t('Launch scan')" in label and "scope.go_reco" not in label


def test_a_depth_over_the_ceiling_cannot_be_picked_and_says_why():
    body = _fn("_renderScopeDepths")
    assert "n > _scopeCap" in body and "inp.disabled" in body and "scope.depth.over" in body


def test_the_count_and_the_button_sit_together_and_stay_in_view():
    aside = INDEX[INDEX.index('id="scope-output"'):]
    aside = aside[:aside.index("</aside>")]
    assert 'id="scope-estimate"' in aside and 'id="scope-launch-btn"' in aside
    assert re.search(r"\.scope-output \{ position: sticky; top:", CSS)
    narrow = CSS[CSS.index("@media (max-width: 1023px) {\n      .scope {"):]
    assert re.search(r"\.scope-output \{\s*position: sticky; top: auto; bottom: 0;", narrow)


def test_every_new_label_exists_in_both_languages():
    en = APP[APP.index("const I18N_EN"):]
    fr = APP[APP.index("const I18N = {"):]
    for key in ("scope.depth.quick", "scope.depth.standard", "scope.depth.full", "scope.depth.over",
                "scope.what.h", "scope.sum.h", "scope.thin", "scope.prev.h", "est.span"):
        assert f"'{key}':" in en[:en.index("\n};")], key
        assert f"'{key}':" in fr[:fr.index("\n};")], key
