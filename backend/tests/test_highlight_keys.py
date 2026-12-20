"""Every highlight carries a stable key and the params of its title.

The title, detail and tip of a highlight are English sentences; an interface
in another language cannot translate a sentence with the numbers already in
it. So each highlight also says which rule gave it (``key``, the same in
every report) and the values its title is made of (``params``). The keys and
the English template of each title are listed in highlights.HIGHLIGHT_KEYS
and, for the categories of the registry, in their rules; docs/SCHEMA.md
lists both.
"""
from __future__ import annotations

import ast
import os
import re
import string
import sys
from pathlib import Path

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from services.extractor import compute_highlights, extract_all  # noqa: E402
from services.extractor.highlights import HIGHLIGHT_KEYS  # noqa: E402
from services.extractor.registry import REGISTRY  # noqa: E402

HIGHLIGHTS_PY = Path(__file__).resolve().parents[1] / "services" / "extractor" / "highlights.py"
RULE_KEYS = {rule.key: rule.title for spec in REGISTRY.values() if not spec.legacy_rules for rule in spec.rules}
ALL_KEYS = {**HIGHLIGHT_KEYS, **RULE_KEYS}


def _add_calls():
    return [node for node in ast.walk(ast.parse(HIGHLIGHTS_PY.read_text(encoding="utf-8")))
            if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "_add"]


def test_every_add_names_its_key_and_params():
    calls = _add_calls()
    assert len(calls) > 40
    missing = [node.lineno for node in calls
               if not {"key", "params"} <= {kw.arg for kw in node.keywords}]
    assert not missing, f"_add() without key= or params= at line(s) {missing}"


def _keys_written_in_highlights_py() -> set[str]:
    """The keys of the _add() calls: constants, and f-strings over the
    categories of the loop they sit in."""
    tree = ast.parse(HIGHLIGHTS_PY.read_text(encoding="utf-8"))
    keys: set[str] = set()

    def visit(node, bound):
        if isinstance(node, ast.For) and isinstance(node.target, ast.Tuple) and isinstance(node.iter, ast.Tuple):
            names = [getattr(e, "id", None) for e in node.target.elts]
            if "category" in names:
                i = names.index("category")
                bound = [e.elts[i].value for e in node.iter.elts if isinstance(e, ast.Tuple)]
        if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "_add":
            key = next(kw.value for kw in node.keywords if kw.arg == "key")
            if isinstance(key, ast.Constant):
                keys.add(key.value)
            elif isinstance(key, ast.JoinedStr):
                template = "".join(v.value if isinstance(v, ast.Constant) else "{}" for v in key.values)
                if template != "{}":       # the registry's rule.key, checked below
                    keys.update(template.format(c) for c in bound or [])
        for child in ast.iter_child_nodes(node):
            visit(child, bound)

    visit(tree, None)
    return keys


def test_the_keys_listed_are_the_keys_written():
    assert _keys_written_in_highlights_py() == set(HIGHLIGHT_KEYS)


@pytest.mark.parametrize("key", sorted(ALL_KEYS))
def test_a_key_says_its_level_and_category(key):
    level, category, *_ = key.split(".")
    assert level in ("leak", "pivot", "context", "background")
    assert category in REGISTRY or category == "outreach", key


def test_every_rule_of_the_registry_has_its_own_key():
    seen = set(HIGHLIGHT_KEYS)
    for spec in REGISTRY.values():
        if spec.legacy_rules:
            continue
        for rule in spec.rules:
            assert rule.key.startswith(f"{rule.level.lower()}.{spec.name}"), (spec.name, rule.key)
            assert rule.key not in seen, rule.key
            seen.add(rule.key)
            assert [f for _, f, _, _ in string.Formatter().parse(rule.title) if f] == ["count"], rule.title


_PAGE = ('<html><head><title>Acme</title><meta name="generator" content="WordPress 5.4">'
         '<script async src="https://www.googletagmanager.com/gtag/js?id=G-7KXQ2PLM3Z"></script>'
         '<link rel="alternate" type="application/rss+xml" href="/feed/"></head><body>'
         '<a href="mailto:jean.dupont@example.fr">x</a> <a href="mailto:contact@example.fr">c</a>'
         '<a href="https://blog.example.fr/">b</a><a href="/admin/login">a</a><a href="/backup.sql">d</a>'
         '<p>Serveur 10.20.30.40 et 127.0.0.1</p><a href="https://twitter.com/AcmeFR">t</a>'
         '<a href="https://partner.org/">p</a><!-- TODO remove staging link -->'
         '<pre>postgres://app:S3cretFAKE@db.example.fr:5432/prod</pre></body></html>')


def test_a_report_s_highlights_carry_a_known_key_and_its_params():
    results = extract_all([{"url": "https://www.example.fr/", "timestamp": "20200115000000", "html": _PAGE,
                            "response_headers": {"Server": "Apache/2.4.29"}}], "example.fr")
    highlights = compute_highlights(results, "example.fr")
    assert len(highlights) >= 8
    for h in highlights:
        assert h["key"] in ALL_KEYS, h["key"]
        wanted = {f for _, f, _, _ in string.Formatter().parse(ALL_KEYS[h["key"]]) if f}
        assert set(h["params"]) == wanted, (h["key"], sorted(h["params"]), sorted(wanted))


def test_the_keys_are_documented():
    doc = (Path(__file__).resolve().parents[2] / "docs" / "SCHEMA.md").read_text(encoding="utf-8")
    documented = set(re.findall(r"^\| `([a-z0-9_.]+)` \| [A-Z]+ \|", doc, re.MULTILINE))
    assert documented == set(ALL_KEYS)
