"""The scope page says what will be scanned, and scans what it says.

- Nothing ticked meant everything: with no subdomain selected the counter
  read "0/6 selected" and the scan took all six; with no category selected it
  ran all of them under "0 of 48 categories". An empty selection of
  subdomains is now empty and the launch is refused with the reason; the list
  of categories cannot be emptied (tests/test_category_picker_never_empty.py).
- The snapshot ceiling was a constant of the page, 5,000, while the server
  applies the operator's own (3,000 by default). In between, the page promised
  a number of pages and a duration the server then quietly cut. The page now
  reads the ceiling from the server when a route gives it.
- Somebody running their own instance was told to "run WayTrace locally" to
  go past the ceiling.
"""
import re
from pathlib import Path

from models import JobCreate
from services import runtime_config

FRONTEND = Path(__file__).resolve().parents[2] / "frontend"
APP = (FRONTEND / "app.js").read_text(encoding="utf-8")
INDEX = (FRONTEND / "index.html").read_text(encoding="utf-8")


def _fn(name: str) -> str:
    m = re.search(r"^(?:async )?function " + re.escape(name) + r"\(", APP, re.M)
    return APP[m.start():APP.index("\n}\n", m.start())]


def _dict(marker: str) -> str:
    start = APP.index(marker)
    return APP[start:APP.index("\n};", start)]


def _text(key: str, marker: str) -> str:
    m = re.search(r"'" + re.escape(key) + r"':\s*(\"(?:[^\"\\]|\\.)*\"|'(?:[^'\\]|\\.)*')", _dict(marker))
    assert m, f"{key} missing from {marker}"
    return m.group(1)[1:-1]


# --- an empty selection is empty -------------------------------------------

def test_no_subdomain_ticked_no_longer_means_every_subdomain():
    assert "hosts.size === 0 ||" not in APP
    for name in ("_scopeInScope", "_scalScoped"):
        assert "hosts.has(s.host)" in _fn(name), name


def test_an_empty_selection_has_a_reason_for_each_list():
    body = _fn("_scopeNothingTicked")
    assert "scopeCheckedSubs.size === 0" in body and "scope.need_sub" in body
    # No subdomain list at all (the index could not be read) is not "none ticked".
    assert "!scopeFallback" in body


def test_the_launch_is_refused_and_says_why():
    est = _fn("updateScopeEstimate")
    assert "_scopeNothingTicked()" in est and "b.disabled = on" in est and "block(true)" in est
    launch = _fn("launchScopedScan")
    # Before the button is touched and before anything is sent.
    assert launch.index("_scopeNothingTicked()") < launch.index("fetch(API + '/api/scan'")


def test_unticking_the_last_category_refreshes_the_launch_button():
    assert "updateScopeEstimate();" in _fn("_updateScopeCatSummary")


def test_subdomains_get_two_buttons_that_each_say_what_they_do():
    card = INDEX[INDEX.index('id="scope-card-subs"'):INDEX.index('id="scope-card-paths"')]
    assert 'onclick="setAllScopes(true)"' in card and 'onclick="setAllScopes(false)"' in card
    assert "All / none" not in card


# --- the ceiling is the instance's -----------------------------------------

def test_the_request_bound_of_the_page_is_the_one_the_api_enforces():
    page = int(re.search(r"^const SCOPE_CAP = (\d+);", APP, re.M).group(1))
    api = next(m.max_length for m in JobCreate.model_fields["selected_snapshots"].metadata
               if getattr(m, "max_length", None))
    assert page == api


def test_nothing_measures_a_selection_against_the_constant_any_more():
    for name in ("_bestFittingDensity", "_scopeAssembleSelected", "updateScopeEstimate", "launchScopedScan"):
        body = _fn(name)
        assert "SCOPE_CAP" not in body, f"{name} still compares with the constant"
        assert "_scopeCap" in body, name


def test_the_ceiling_is_read_from_the_server():
    body = _fn("_loadScopeCap")
    assert "svc.snapshot_ceiling" in body            # the status, when it carries it
    assert "'/api/config'" in body and "'hosted_snapshot_ceiling'" in body
    assert "svc.config_panel" in body                # /api/config answers 404 without the panel
    # Whatever the ceiling says, one request lists at most SCOPE_CAP snapshots.
    assert "Math.min(ceiling, bound)" in body and "Math.min(SCOPE_CAP" in body
    # Known before the first count is shown.
    load = _fn("loadScope")
    assert load.index("await _loadScopeCap();") < load.index("_applyBestDensity(true);")


def test_a_slow_answer_for_another_domain_is_dropped():
    # Waiting for the ceiling adds a pause to a flow that already had one (the
    # preflight, up to a minute). After each, the page checks it is still
    # preparing the same domain before it draws anything.
    load = _fn("loadScope")
    guard = "if (scopeDomain !== domain) return;"
    assert load.count(guard) == 2
    assert load.index("fetch(API + '/api/scan/preflight'") < load.index(guard) < load.index("scopeSubdomains = subs;")
    assert load.index("await _loadScopeCap();") < load.rindex(guard) < load.index("_applyBestDensity(true);")


def test_the_settings_api_still_lists_the_ceiling_under_that_name():
    assert "hosted_snapshot_ceiling" in runtime_config.TUNABLES


def test_an_instance_of_ones_own_is_not_told_to_install_waytrace():
    est = _fn("updateScopeEstimate")
    assert "_lastSvc.hosted === false || !!_lastSvc.config_panel" in est
    for key in ("cap.self_over", "cap.self_near", "cap.self_settings", "cap.self_api"):
        for marker in ("const I18N_EN", "const I18N = {"):
            said = _text(key, marker).lower()
            assert "locally" not in said and "en local" not in said and "github" not in said, key
    assert '<a href="#/config">' in est


def test_every_new_label_exists_in_both_languages():
    for key in ("scope.need_sub", "cap.self_over", "cap.self_near",
                "cap.self_settings", "cap.self_api"):
        assert _text(key, "const I18N_EN") and _text(key, "const I18N = {")
