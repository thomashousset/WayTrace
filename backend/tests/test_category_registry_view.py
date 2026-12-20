"""The interface follows the category registry.

- The levels, groups and order come from the blocks the registry writes into
  app.js (CAT_META, CAT_GROUPS, CAT_DESCRIPTIONS), never from a list of its own.
- The categories that collect personal data stay out of the pickers while
  the instance does not run them, and out of a report that has none.
- Every highlight key has its French title and tip, with the params of the
  English template.
"""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
APP = (ROOT / "frontend" / "app.js").read_text(encoding="utf-8")


def _fn(name: str) -> str:
    m = re.search(r"^(?:async )?function " + re.escape(name) + r"\(", APP, re.M)
    return APP[m.start():APP.index("\n}\n", m.start())]


def _fr() -> str:
    start = APP.index("const I18N = {")
    return APP[start:APP.index("\n};", start)]


def test_the_personal_categories_stay_out_while_the_setting_is_off():
    shown = _fn("_catChoicesShown")
    assert "CAT_META[c] && CAT_META[c].personal" in shown
    # The scope page, the first-run wizard and the settings page all filter.
    assert APP.count("_catChoicesShown(") >= 4
    assert "flat.personal_data_categories" in _fn("_initScopeCats")
    assert "_cfgFlat.personal_data_categories" in APP
    # In a report, one only counts when it has findings.
    assert "CAT_META[c].personal && !(has.get(c) || []).length" in _fn("_r2ScopeCats")


def test_the_registry_order_breaks_the_ties():
    assert "REPORT2_SCOPE.indexOf(a) - REPORT2_SCOPE.indexOf(b)" in _fn("renderReport2")


def test_every_highlight_key_has_its_french_title_and_tip():
    sys.path.insert(0, str(ROOT / "backend"))
    from services.extractor.highlights import HIGHLIGHT_KEYS
    from services.extractor.registry import REGISTRY
    keys = dict(HIGHLIGHT_KEYS)
    for spec in REGISTRY.values():
        for rule in (spec.rules if isinstance(spec.rules, (list, tuple)) else ()):
            if getattr(rule, "key", ""):
                keys.setdefault(rule.key, rule.title)
    fr = _fr()
    for key, english in keys.items():
        m = re.search(r"'hl\." + re.escape(key) + r"':\s*\"((?:[^\"\\]|\\.)*)\"", fr)
        assert m, key
        assert set(re.findall(r"\{(\w+)\}", m.group(1))) == set(re.findall(r"\{(\w+)\}", english)), key
        assert f"'hl.{key}.tip':" in fr, key


def test_the_common_crawl_banner_is_for_a_scan_that_reads_it():
    running = _fn("renderPublicScan")
    assert "job.source === 'commoncrawl' || job.source === 'both'" in running
