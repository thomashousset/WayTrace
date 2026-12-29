"""The scope page offers three depths, and opens on the middle one.

- The "recommended" button launched the strongest density that fitted under
  the ceiling, which on most domains was every capture: up to about an hour
  for a first look (audit UX-18). A six-step slider with an ambiguous unit sat
  beside it (UX-19). Three choices now, each in pages and minutes, measured
  on the domain, and Standard is the default.
- The settings were 2,000 px above the count and the button that reflect them
  (UX-24): the count and the button sit together, in view.
- The three depths were three cards, read one after the other: they are three
  lines of a table, their pages and minutes one under the other.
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


def test_the_depths_are_compared_in_a_table():
    table = INDEX[INDEX.index('id="scope-depth"'):INDEX.index('id="scope-depth-rows"')]
    assert table.count('<th scope="col"') == 4 and 'role="radiogroup"' in table
    rows = _fn("_renderScopeDepths")
    # A radio per line, described by what the depth brings; the line picks it too.
    assert 'type="radio" name="scope-depth"' in rows and "aria-describedby" in rows
    assert "inp.disabled" in _fn("scopeDepthRow")


def test_the_count_and_the_button_sit_together_and_stay_in_view():
    aside = INDEX[INDEX.index('id="scope-output"'):]
    aside = aside[:aside.index("</aside>")]
    assert 'id="scope-estimate"' in aside and 'id="scope-launch-btn"' in aside
    # At every width, at the foot of the window.
    assert re.search(r"\.scope-output \{\s*position: sticky; bottom: 0;", CSS)


def test_every_new_label_exists_in_both_languages():
    en = APP[APP.index("const I18N_EN"):]
    fr = APP[APP.index("const I18N = {"):]
    for key in ("scope.depth.quick", "scope.depth.standard", "scope.depth.full", "scope.depth.over",
                "scope.years.h", "scope.sum.h", "scope.sum.read", "scope.thin", "scope.prev.h", "est.span"):
        assert f"'{key}':" in en[:en.index("\n};")], key
        assert f"'{key}':" in fr[:fr.index("\n};")], key


def test_on_a_phone_the_warning_on_few_pages_is_under_the_depths():
    # In the launch bar it took six lines of a narrow column and covered the
    # depths it advises to change.
    depth = INDEX[INDEX.index('id="scope-depth"'):]
    depth = depth[:depth.index("</section>")]
    assert re.search(r'<p class="sc-note is-narrow" id="scope-thin" data-i18n="scope.thin" hidden>', depth)
    phone = [m.group(1) for m in re.finditer(r"@media \(max-width: 639px\) \{(.*?)\n    \}", CSS, re.S)]
    assert any(re.search(r"\.scope-output \.sum-warn \{ display: none; \}", b) for b in phone)
    est = _fn("updateScopeEstimate")
    assert "thin.hidden = over || n >= 25" in est
    # Hidden first, so an early return never leaves it from a former state.
    assert est.index("thin.hidden = true") < est.index("if (scopeFallback)")


def test_the_filters_of_the_lists_do_not_follow_to_the_next_domain():
    body = _fn("loadScope")
    reset = body[body.index("scopeFallback = false;"):body.index("$('scope-domain').textContent")]
    assert "'scope-sub-filter', 'scope-path-filter'" in reset and ".value = ''" in reset


def test_the_options_of_a_scan_are_not_called_settings_and_open_in_one_gesture():
    """"Settings" also names the page of the server, and each line of the
    block had a chevron and a "Change" link that did the same thing."""
    assert 'data-i18n="scope.opts.h">Scan options</h2>' in re.search(r'<h2 id="scope-what-h"[^>]*>[^<]*</h2>', INDEX).group(0)
    assert "'scope.opts.h': \"Options du scan\"" in APP
    lines = INDEX[INDEX.index('id="scope-custom"'):INDEX.index('id="scope-output"')]
    assert "set-edit" not in lines and "scope.set.change" not in APP and ".set-edit" not in CSS


def test_the_note_on_few_pages_states_the_fact_and_gives_no_advice():
    # The levers are on the page: the note says when it shows, not what to do.
    en = APP[APP.index("const I18N_EN"):]
    fr = APP[APP.index("const I18N = {"):]
    assert "'scope.thin': \"Fewer than 25 pages: the report will be thin.\"," in en[:en.index("\n};")]
    assert "'scope.thin': \"Moins de 25 pages : le rapport sera maigre.\"," in fr
    est = _fn("updateScopeEstimate")
    assert "n >= 25" in est and "n < 25" in est
