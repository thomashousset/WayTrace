"""The rail groups categories by tier, and that tier comes from the report.

The report shows four groups, LEAK, PIVOT, CONTEXT and BACKGROUND. The tier of
a category is the strongest level the report's own highlights give it, by the
rule that gives each finding its level (v2BuildLegacyFindings, and
finding_levels on the server), and BACKGROUND when no highlight names it: the
README's own definition ("listed, never highlighted"). app.js used to keep a
copy of the server's rules, which went stale when seven categories changed
level. It is a grouping of categories, never a verdict on one value: the
per-row severity removed in v1.6.0 stays removed.
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
APP = (ROOT / "frontend" / "app.js").read_text(encoding="utf-8")


def _fn(name: str) -> str:
    m = re.search(r"^function " + re.escape(name) + r"\(", APP, re.M)
    return APP[m.start():APP.index("\n}\n", m.start())]


def test_no_copy_of_the_rules_is_written_in_the_page():
    assert "const CAT_TIER" not in APP
    assert "_r2CatTier[c] || 'BACKGROUND'" in _fn("_r2Tier")


def test_the_tiers_are_read_from_the_highlights_of_the_report():
    body = _fn("_r2SetTiers")
    assert "h.severity" in body and "_r2Level(" in body
    assert "replace(/_public$/, '')" in body          # api_keys_public is api_keys
    assert "'outreach'" in body and "'social_profiles'" in body and "'outgoing_links'" in body
    # The old vocabulary of older scans reads as the same four levels.
    legacy = APP[APP.index("const LEGACY_TIER = {"):]
    legacy = legacy[:legacy.index("};")]
    for old, new in (("CRITICAL", "LEAK"), ("HIGH", "PIVOT"), ("MEDIUM", "CONTEXT"), ("LOW", "BACKGROUND")):
        assert f"{old}: '{new}'" in legacy


def test_the_tiers_are_known_before_the_categories_are_sorted_by_them():
    body = _fn("renderReport2")
    assert body.index("_r2SetTiers(highlights)") < body.index("_r2TierRank(a)")


def test_the_merged_category_is_neither_listed_nor_counted():
    body = _fn("renderReport2")
    assert "!MERGED_AWAY_CATS.has(c)" in body and "_r2ScopeCats()" in body
    assert "REPORT2_SCOPE.length" not in APP


def test_no_row_carries_a_severity_of_its_own():
    rows = APP[APP.index("function _r2Rows("):]
    rows = rows[:rows.index("\n}\n")]
    assert "osintValue(" not in rows and "f.severity" not in rows


def test_a_running_scan_does_not_guess_levels():
    # The highlights are made at the end of a scan: before that there is no
    # level to read, so the findings so far are not grouped by one.
    assert "_r2Tier(" not in _fn("_liveFindingsHTML")


def test_highlights_in_another_language_are_not_shown_in_english():
    card = _fn("_r2HighlightsCard")
    assert "en && h.detail" in card and "en && h.pivot_tip" in card
    assert "_r2HighlightTitle(h, cat, vals)" in card
    title = _fn("_r2HighlightTitle")
    assert "LANG === 'en'" in title and "rp.hl.title" in title
