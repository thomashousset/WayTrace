"""What the highlights tell the reader to do next.

The column read "test if the key is still active", "test forged signatures",
"check whether the login still opens the host", "aws s3 ls": trying what
was found, which the terms of use forbid. What is left to do is passive:
read the archived copy, note the period, rotate what is one's own. A tip
that does speak of trying keeps it to the owner or an authorised audit.
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

from services.extractor.registry import REGISTRY

ROOT = Path(__file__).resolve().parents[2]
APP = (ROOT / "frontend" / "app.js").read_text(encoding="utf-8")
FR = APP[APP.index("const I18N = {"):]
HIGHLIGHTS_PY = ROOT / "backend" / "services" / "extractor" / "highlights.py"


def _english_tips() -> list[str]:
    strings = [n.value for n in ast.walk(ast.parse(HIGHLIGHTS_PY.read_text(encoding="utf-8")))
               if isinstance(n, ast.Constant) and isinstance(n.value, str) and " " in n.value]
    return strings + [rule.tip for spec in REGISTRY.values()
                      if not spec.legacy_rules for rule in spec.rules]


def _french_tips() -> list[str]:
    return [v for _k, v in re.findall(r"\n\s*'(hl\.[a-z0-9_.]+\.tip)': \"([^\"\n]*)\"", FR)]


TRYING = re.compile(
    r"still (?:active|works?|served|answers?|in use|opens?|reachable)|forged|aws s3 ls|gsutil|\blive\b|dns brute"
    r"|encore (?:active|servis?|utilisés?|accessibles?)|fonctionnent? encore|répondent encore|ouvre encore"
    r"|forgées|force brute|testez|en ligne :", re.IGNORECASE)
ALLOWED = re.compile(r"authori[sz]ed|autorisée?", re.IGNORECASE)


def test_there_are_tips_in_both_languages():
    assert len(_english_tips()) > 60 and len(_french_tips()) > 80


@pytest.mark.parametrize("lang", ["en", "fr"])
def test_no_tip_asks_to_try_what_was_found(lang):
    tips = _english_tips() if lang == "en" else _french_tips()
    bad = [tip for tip in tips if TRYING.search(tip) and not ALLOWED.search(tip)]
    assert not bad


def test_the_owner_is_still_told_to_rotate_a_key():
    fr = dict(re.findall(r"\n\s*'(hl\.[a-z0-9_.]+\.tip)': \"([^\"\n]*)\"", FR))
    assert "Changez-la si elle est à vous" in fr["hl.leak.api_keys.secret.tip"]
    assert any("Rotate it if it is yours" in tip for tip in _english_tips())


@pytest.mark.parametrize("category,item", [
    ("phones", {"value": "+33199001234"}),
    ("github_repos", {"owner": "acme", "repo": "site", "pivot_url": "https://github.com/acme/site"}),
    ("social_profiles", {"platform": "twitter", "handle": "acme", "url": "https://twitter.com/acme"}),
])
def test_a_value_two_sites_share_is_a_lead_not_one_owner(category, item):
    """A repository, a profile or a number a page only cites is somebody
    else's: two sites that have it are not proved to have one operator."""
    from services.extractor.highlights import compute_highlights
    [h] = [h for h in compute_highlights({category: [{**item, "first_seen": "2020-01", "last_seen": "2020-01"}]}, "acme.example")
           if h["category"] == category]
    fr = dict(re.findall(r"\n\s*'(hl\.[a-z0-9_.]+\.tip)': \"([^\"\n]*)\"", FR))[f"hl.{h['key']}.tip"]
    assert "is a lead" in h["pivot_tip"] and "est une piste" in fr
    for tip in (h["pivot_tip"], fr):
        assert not re.search(r"⇒|same operator|one owner|as its own|même opérateur|même propriétaire\b(?! sur)|relie|comme les siens", tip)
