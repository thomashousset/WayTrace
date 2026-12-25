"""The rail groups a category by what its rows are in this report.

The LEAK group counted "16 categories · 917": endpoints, assets and linked
documents sat in it whole, because the registry allows them to leak, when
only a few of their values did. A category now sits under the most serious
level one of its rows reaches in this report, its line says how many of its
rows are at that level ("3 / 471"), and the group counts those rows.
"""
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

APP = (Path(__file__).resolve().parents[2] / "frontend" / "app.js").read_text(encoding="utf-8")


def _fn(name: str) -> str:
    m = re.search(r"^(?:async )?function " + re.escape(name) + r"\(", APP, re.M)
    return APP[m.start():APP.index("\n}\n", m.start()) + 2]


def _line(prefix: str) -> str:
    m = re.search(r"^" + re.escape(prefix) + r".*$", APP, re.M)
    return m.group(0)


def test_the_registry_level_no_longer_groups_a_category_that_has_classified_rows():
    group = _fn("_r2GroupCats")
    assert "_r2Level(f.severity)" in group and "TIERS.indexOf(lvl) < TIERS.indexOf(best)" in group
    # The registry's level only for a report without any highlight.
    assert "hasHighlights ? 'BACKGROUND'" in group
    assert "_r2TierBy = _r2GroupCats(byCat, highlights.length > 0);" in _fn("renderReport2")


def test_the_rail_counts_the_rows_at_the_level_of_the_group():
    rail = _fn("report2RenderRail")
    assert "filter(_r2RowAtGroup)" in rail
    assert "cats.reduce((k, c) => k + atLevel(c), 0)" in rail
    assert "k < n ?" in rail                                   # "3 / 471"
    assert "rows = rows.filter(_r2RowAtGroup)" in _fn("_r2List")


def _node():
    """A node that runs: a version-manager shim on the PATH may not."""
    for cand in (os.environ.get("WT_NODE"), shutil.which("node")):
        if not cand:
            continue
        try:
            if subprocess.run([cand, "-e", "0"], capture_output=True, timeout=20).returncode == 0:
                return cand
        except (OSError, subprocess.SubprocessError):
            continue
    return None


@pytest.mark.skipif(not _node(), reason="no node binary (set WT_NODE to run the page's own code)")
def test_471_values_with_3_leaks_count_3_in_the_leak_group():
    rows = [{"category": "assets", "severity": "LEAK" if i < 3 else None} for i in range(471)]
    other = [{"category": "endpoints", "severity": None} for _ in range(5)]
    script = "\n".join([
        "const CAT_META = {assets: {level: 'LEAK'}, endpoints: {level: 'LEAK'}};",
        "const _r2CatTier = {};",
        _line("const TIERS = "), _line("const LEGACY_TIER = "),
        _line("function _r2Level("), "let _r2TierBy = {};", _line("function _r2RowTier("),
        _fn("_r2GroupCats"), _fn("_r2RowAtGroup"),
        f"const rows = {json.dumps(rows)}; const other = {json.dumps(other)};",
        "_r2TierBy = _r2GroupCats(new Map([['assets', rows], ['endpoints', other]]), true);",
        "console.log(JSON.stringify({assets: _r2TierBy.assets.tier, at: rows.filter(_r2RowAtGroup).length,",
        "  endpoints: _r2TierBy.endpoints.tier, old: _r2GroupCats(new Map([['endpoints', other]]), false).endpoints.tier}));",
    ])
    out = json.loads(subprocess.run([_node(), "-e", script], capture_output=True, text=True, check=True).stdout)
    # Under LEAK for its 3 leaks, and the group counts 3, not 471.
    assert out == {"assets": "LEAK", "at": 3, "endpoints": "BACKGROUND", "old": "LEAK"}
