"""Every decoy of tests/extractor_decoys.py goes through the whole extractor
and the highlights, and nothing it forbids comes out.

The negative cases used to be spread over some forty files, and several
false positives the audit found had none. A false positive reported by a
user is added to the decoys before it is fixed: it cannot come back
unnoticed.
"""
from __future__ import annotations

import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from services.extractor import compute_highlights, extract_all  # noqa: E402
from services.extractor.finalize import ALL_CATEGORIES  # noqa: E402
from services.extractor.item_values import item_value  # noqa: E402
from tests.extractor_decoys import DECOYS  # noqa: E402

DOMAIN = "example.fr"
_KNOWN_KEYS = {"html", "headers", "file", "forbid", "no_leak", "no_highlight", "personal", "why", "ref"}


@pytest.fixture(autouse=True)
def _personal_data_categories_on(monkeypatch):
    """Decoys are run against every category, the personal-data ones too."""
    from config import settings
    monkeypatch.setattr(settings, "personal_data_categories", True)


def _strings(item: dict) -> set[str]:
    return {str(v) for v in item.values() if isinstance(v, (str, int))}


@pytest.mark.parametrize("decoy", DECOYS, ids=[f"{d['ref']}:{d['why']}" for d in DECOYS])
def test_a_decoy_is_not_a_finding(decoy, monkeypatch):
    assert set(decoy) <= _KNOWN_KEYS, set(decoy) - _KNOWN_KEYS
    if decoy.get("personal") is False:
        from config import settings
        monkeypatch.setattr(settings, "personal_data_categories", False)
    page = {"url": f"https://www.{DOMAIN}/page", "timestamp": "20200115000000",
            "html": decoy["html"], "response_headers": decoy.get("headers"), "file": decoy.get("file")}
    results = extract_all([page], DOMAIN)
    for category, forbidden in (decoy.get("forbid") or {}).items():
        assert category in ALL_CATEGORIES, category
        items = results[category]
        if forbidden == "*":
            assert items == [], f"{category}: {[item_value(category, i) for i in items]}"
            continue
        for item in items:
            hit = set(forbidden) & (_strings(item) | {str(item_value(category, item))})
            assert not hit, f"{category}: {sorted(hit)}"
    highlights = compute_highlights(results, DOMAIN)
    for category in decoy.get("no_leak") or ():
        leaks = [h["title"] for h in highlights
                 if h["severity"] == "LEAK" and h["category"].replace("_public", "") == category]
        assert not leaks, leaks
    for category in decoy.get("no_highlight") or ():
        assert not [h["title"] for h in highlights if h["category"] == category]


def test_every_decoy_says_what_it_guards():
    for decoy in DECOYS:
        assert decoy.get("why") and decoy.get("ref")
        assert decoy.get("forbid") or decoy.get("no_leak") or decoy.get("no_highlight"), decoy["why"]
