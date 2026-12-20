"""The rail groups categories by tier, and that tier comes from the server.

The report shows four groups, LEAK, PIVOT, CONTEXT and BACKGROUND. The tier of
a category is the strongest severity a rule of highlights.py gives it, and
BACKGROUND when no rule does: the README's own definition ("listed, never
highlighted"). app.js keeps a copy of that map (CAT_TIER) so the rail does not
depend on which highlights one scan happened to produce; this keeps the copy
equal to the rules. It is a grouping of categories, never a verdict on one
value: the per-row severity removed in v1.6.0 stays removed.
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
APP = (ROOT / "frontend" / "app.js").read_text(encoding="utf-8")
RULES = (ROOT / "backend" / "services" / "extractor" / "highlights.py").read_text(encoding="utf-8")
RANK = {"LEAK": 0, "PIVOT": 1, "CONTEXT": 2, "BACKGROUND": 3}


def _rule_tiers() -> dict:
    best = {}
    for sev, cat in re.findall(r'_add\(\s*"(LEAK|PIVOT|CONTEXT|BACKGROUND)"\s*,\s*"([a-z_]+)"', RULES):
        if cat not in best or RANK[sev] < RANK[best[cat]]:
            best[cat] = sev
    return best


def _client_tiers() -> dict:
    block = APP[APP.index("const CAT_TIER = {"):]
    block = block[:block.index("};")]
    return dict(re.findall(r"([a-z_]+):\s*'(LEAK|PIVOT|CONTEXT|BACKGROUND)'", block))


def test_the_rules_were_read():
    assert len(_rule_tiers()) > 20, "the pattern no longer matches highlights.py"


def test_every_category_sits_in_the_tier_its_rules_give_it():
    from services.extractor.finalize import ALL_CATEGORIES
    rules, client = _rule_tiers(), _client_tiers()
    wrong = {c: (client.get(c, "BACKGROUND"), rules.get(c, "BACKGROUND"))
             for c in ALL_CATEGORIES if client.get(c, "BACKGROUND") != rules.get(c, "BACKGROUND")}
    assert not wrong, f"tier in app.js vs rules of highlights.py: {wrong}"


def test_the_copy_names_only_real_categories():
    from services.extractor.finalize import ALL_CATEGORIES
    assert set(_client_tiers()) <= set(ALL_CATEGORIES)


def test_no_row_carries_a_severity_of_its_own():
    rows = APP[APP.index("function _r2Rows("):]
    rows = rows[:rows.index("\n}\n")]
    assert "osintValue(" not in rows and "f.severity" not in rows
