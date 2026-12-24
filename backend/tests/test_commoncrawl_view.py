"""Common Crawl in the interface: only when the instance offers it.

Common Crawl is a second archive, off by default (COMMONCRAWL_ENABLED). The
interface offers it only when /api/service-status lists "commoncrawl" in
service.sources, and nothing of it shows on an instance where it is off.
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
APP = (ROOT / "frontend" / "app.js").read_text(encoding="utf-8")
INDEX = (ROOT / "frontend" / "index.html").read_text(encoding="utf-8")
SETTINGS = (ROOT / "backend" / "services" / "runtime_config.py").read_text(encoding="utf-8")


def _fn(name: str) -> str:
    m = re.search(r"^(?:async )?function " + re.escape(name) + r"\(", APP, re.M)
    return APP[m.start():APP.index("\n}\n", m.start())]


def _dict(marker: str) -> str:
    start = APP.index(marker)
    return APP[start:APP.index("\n};", start)]


def test_it_is_offered_only_when_the_instance_lists_it():
    assert "_lastSvc.sources.includes('commoncrawl')" in _fn("_ccOn")
    render = _fn("_renderScopeSource")
    assert "if (!_ccOn() || scopeFallback) { box.hidden = true; return; }" in render
    assert "jsArg(s)" in render                         # never a quoted value in a handler
    assert re.search(r'<div class="scope-src" id="scope-src" hidden>', INDEX)
    assert re.search(r'<p id="legal-cc"[^>]*\shidden>', INDEX)
    assert "legal.hidden = !on" in _fn("_ccSync")


def test_another_archive_sends_its_source_and_no_list_of_captures():
    load = _fn("loadScope")
    assert "asked !== 'wayback' ? {domain, config: {source: asked}} : {domain}" in load
    # Switched off meanwhile: back to the Wayback Machine, with the reason.
    assert "why === 'commoncrawl_disabled' || why === 'selection_unsupported'" in load
    launch = _fn("launchScopedScan")
    assert "const selected = (scopeFallback || other) ? [] : _scopeAssembleSelected();" in launch
    assert "if (other) cfg.source = scopeSource;" in launch
    # The settings that build a list of captures are put away.
    mode = _fn("_scopeSourceMode")
    for el in ("'scope-depth'", "'scope-set-period'", "'scope-card-subs'", "'scope-card-paths'"):
        assert el in mode


def test_a_reading_cut_short_is_a_note_not_a_failure():
    html = _fn("_scopeSourcesHTML")
    assert "cc.partial" in html and "cc.available === false" in html
    assert "callout-danger" not in html


def test_the_report_says_which_archive_saw_a_value():
    assert "if (!_r2.cc) return '';" in _fn("_r2SrcBadges")
    assert "f.metadata && f.metadata.sources" in _fn("_r2SrcBadges")
    assert "_r2SrcBadges(f)" in _fn("_r2Rows")
    assert "_r2SrcDetail(f)" in _fn("renderFindingDrawer")
    # A Common Crawl provenance is an index lookup, labelled as such.
    assert "index\\.commoncrawl\\.org" in APP and "'cc.record'" in APP
    details = _fn("_r2ScanDetails")
    assert "_r2CcDetails(m)" in details and "_r2SourcesFailed(m)" in details and "searchable === false" in details


def test_every_label_exists_in_both_languages():
    en, fr = _dict("const I18N_EN"), _dict("const I18N = {")
    for key in ("api.commoncrawl_disabled", "api.selection_unsupported", "err.commoncrawl_paused",
                "err.commoncrawl_blocked", "err.commoncrawl_unreachable", "err.commoncrawl_disabled",
                "cc.src.wayback", "cc.src.commoncrawl", "cc.src.both", "cc.record", "cc.search", "legal.p7cc"):
        assert f"'{key}':" in en and f"'{key}':" in fr, key


def test_the_twelve_settings_of_common_crawl_are_translated():
    descriptions = re.findall(r'Tunable\(\s*"[a-z]+", "[a-z]+", "([^"]*Common Crawl[^"]*)"', SETTINGS)
    assert len(descriptions) == 12, descriptions
    fr = _dict("const I18N = {")
    for d in descriptions:
        assert '"' + d + '":' in fr, d
