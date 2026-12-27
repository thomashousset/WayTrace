"""The category registry (services/extractor/registry.py) is complete, and
what is derived from it is up to date.

A category is declared once. These tests fail when one is declared by half:
a label without its French, a value read from a field it never stores, a
level its rules do not give, a module that declares a category nobody
listed, a new category without its contract page or its decoy, or a file
written from the registry (docs/SCHEMA.md, frontend/app.js) that was edited
by hand or not written again.
"""
from __future__ import annotations

import ast
import os
import pkgutil
import random
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import services.extractor as extractor_pkg  # noqa: E402
from services.extractor import core_categories, registry  # noqa: E402
from services.extractor.extract import CATEGORY_EXTRACTORS, _RUN_ORDER  # noqa: E402
from services.extractor.finalize import ALL_CATEGORIES  # noqa: E402
from services.extractor.item_values import item_value  # noqa: E402
from services.extractor.registry import KEY, LEVELS, REGISTRY, Rule  # noqa: E402

SPECS = list(REGISTRY.values())
NEW = [s for s in SPECS if not s.legacy_rules]
_ORDER = {level: i for i, level in enumerate(LEVELS)}
_PACKAGE = Path(extractor_pkg.__file__).parent
_TESTS = Path(__file__).parent


# ---------------------------------------------------------------------------
# Every category, declared whole
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("spec", SPECS, ids=[s.name for s in SPECS])
def test_the_category_is_declared_whole(spec):
    assert re.fullmatch(r"[a-z][a-z0-9_]+", spec.name)
    assert spec.level in LEVELS and spec.group in registry.GROUPS
    for text in (spec.label, spec.description):
        assert set(text) == {"en", "fr"} and all(v.strip() for v in text.values()), spec.name
    names = [name for name, _ in spec.fields]
    assert names and len(set(names)) == len(names), "fields: none, or one twice"
    assert spec.extract is not None or spec.filled_by, "nothing fills it: no extractor, no filled_by"
    if spec.extract is not None:
        assert callable(spec.extractor()) and spec.name in CATEGORY_EXTRACTORS
    assert spec.legacy_rules or all(isinstance(r, Rule) for r in spec.rules)
    assert all(t == t.lower() and len(t) >= 3 for t in spec.triggers), "triggers: lowercase, 3 characters or more"


@pytest.mark.parametrize("spec", NEW, ids=[s.name for s in NEW])
def test_a_new_category_reads_its_value_from_its_own_fields(spec):
    """The value terms are what the report and the exports show: a term
    naming a field the finding never has gives an empty row."""
    assert isinstance(spec.value, tuple) and spec.value, "a new category declares value terms"
    fields = {name for name, _ in spec.fields}
    for term in spec.value:
        used = set(re.findall(r"\{([a-z_]+)\}", term)) if "{" in term else {term}
        assert used <= fields, f"{term}: {sorted(used - fields)} is not a declared field"
    # Its first field holds the key, so a finding is never without a value.
    assert spec.fields[0][1] is KEY and spec.value[-1] == spec.fields[0][0]


@pytest.mark.parametrize("spec", NEW, ids=[s.name for s in NEW])
def test_a_new_category_level_is_that_of_its_rules(spec):
    best = min((r.level for r in spec.rules), key=_ORDER.get, default="BACKGROUND")
    assert spec.level == best, f"declared {spec.level}, its rules give at most {best}"


def test_the_order_and_the_lists_are_the_registry():
    assert ALL_CATEGORIES == list(REGISTRY)
    assert sorted(_RUN_ORDER) == sorted(CATEGORY_EXTRACTORS)
    assert set(registry.result_order()) == set(REGISTRY) and len(registry.result_order()) == len(REGISTRY)
    assert set(CATEGORY_EXTRACTORS) == {n for n, s in REGISTRY.items() if s.extract is not None}
    assert list(registry.result_order())[:48] == list(core_categories.RESULT_ORDER)


def test_every_module_that_declares_a_category_is_listed():
    """A module with a CATEGORY that is not in CATEGORY_MODULES is never
    loaded: its category does not exist, silently."""
    declaring = set()
    for info in pkgutil.iter_modules([str(_PACKAGE)]):
        source = (_PACKAGE / f"{info.name}.py").read_text(encoding="utf-8")
        if re.search(r"^CATEGORY\s*=", source, re.MULTILINE):
            declaring.add(info.name)
    assert declaring == set(registry.CATEGORY_MODULES)
    for module in registry.CATEGORY_MODULES:
        spec = REGISTRY[module.removesuffix("_extract")]
        assert spec is sys.modules[f"services.extractor.{module}"].CATEGORY, module


@pytest.mark.parametrize("spec", NEW, ids=[s.name for s in NEW])
def test_a_new_category_has_its_tests(spec):
    """Its contract page and near miss, at least one decoy, its own test file."""
    from tests.extractor_decoys import DECOYS
    from tests.test_category_contract import CONTRACT
    assert spec.name in CONTRACT
    assert any(spec.name in (d.get("forbid") or {}) or spec.name in (d.get("no_leak") or ())
               for d in DECOYS), "no decoy forbids anything of it"
    assert (_TESTS / f"test_{spec.name}_extract.py").exists()


def test_the_triggers_let_the_contract_page_through():
    """A category with triggers skips a page that holds none of them: its
    own contract page must hold one. (No category declares triggers yet:
    their patterns are gated one by one by the pre-filter.)"""
    from tests.test_category_contract import CONTRACT
    for spec in SPECS:
        if spec.triggers:
            page = CONTRACT[spec.name][0]
            html = (page[0] if isinstance(page, tuple) else page).lower()
            assert any(t in html for t in spec.triggers), (spec.name, spec.triggers)


# ---------------------------------------------------------------------------
# What is derived
# ---------------------------------------------------------------------------

def test_the_files_written_from_the_registry_are_up_to_date():
    stale = [path.name for path, text in registry.outputs().items()
             if path.read_text(encoding="utf-8") != text]
    assert not stale, (f"{stale} differ from the registry: run `python -m services.extractor --write` "
                       "from backend/ (and edit the registry, not the generated blocks)")


def test_the_frontend_blocks_are_where_the_declarations_were():
    src = registry.APP_JS.read_text(encoding="utf-8")
    for name in ("category labels", "category groups", "category descriptions"):
        assert src.count(f"// BEGIN GENERATED: {name} ") == 1 and src.count(f"// END GENERATED: {name}\n") == 1
    # The French texts come from the registry only: one left in the
    # dictionary would be a second copy, and the later one wins.
    fr_block = src[src.index("const I18N = {"):src.index("\n};", src.index("const I18N = {"))]
    declared = {s.label["en"] for s in SPECS} | {s.description["en"] for s in SPECS}
    keys = {m.group(1).replace("\\'", "'") for m in re.finditer(r"^    '((?:[^'\\]|\\.)*)':", fr_block, re.M)}
    assert not declared & keys, sorted(declared & keys)[:5]


def test_the_catalogue_is_the_registry():
    from services import export_formats as ef
    assert ef.CATEGORY_INFO == registry.catalog()
    assert [c["category"] for c in ef.categories()] == ALL_CATEGORIES


# ---------------------------------------------------------------------------
# The values of the older categories, as item_value gave them before
# ---------------------------------------------------------------------------

def _old_item_value(category: str, item: dict):
    """item_value() as it was before the registry, branch for branch."""
    if category == "analytics_trackers":
        return item.get("id") or item.get("value")
    if category == "social_profiles":
        return item.get("url") or item.get("handle")
    if category == "technologies":
        return item.get("technology") or item.get("value")
    if category == "persons":
        return item.get("name") or item.get("value")
    if category == "phones":
        return item.get("normalized") or item.get("raw") or item.get("value")
    if category == "api_keys":
        return item.get("value")
    if category == "jwt_tokens":
        return item.get("token") or item.get("value")
    if category == "endpoints":
        return item.get("path") or item.get("value")
    if category == "directory_listings":
        return item.get("path") or item.get("url") or item.get("value")
    if category == "organizations":
        return item.get("name") or item.get("value")
    if category == "addresses":
        return item.get("value") or ", ".join(filter(None, [item.get("street"), item.get("city")]))
    if category == "linked_documents":
        # The address when the link alone does not tell which file it is.
        return item.get("address") or item.get("url") or item.get("value")
    if category in ("iframe_sources", "js_urls", "favicons", "outgoing_links",
                    "rss_feeds", "sitemaps_and_robots"):
        return item.get("url") or item.get("value")
    if category in ("html_comments",):
        return item.get("comment", "")[:200]
    if category in ("meta_info", "html_titles"):
        return item.get("content", "")[:200]
    if category == "hidden_fields":
        return f"{item.get('name', '')}:{item.get('value', '')[:40]}"
    if category == "internal_ips":
        return item.get("ip") or item.get("value")
    if category == "adsense_ids":
        return item.get("id") or item.get("value")
    if category == "verification_tags":
        return item.get("verification_id") or item.get("value")
    if category == "connection_strings":
        return item.get("value")
    if category == "crypto_addresses":
        return item.get("address") or item.get("value")
    if category == "hosting":
        return item.get("provider") or item.get("value")
    if category == "http_headers":
        t = item.get("type", "")
        v = item.get("value", "")
        return f"{t}: {v}" if t else v
    if category == "bug_bounty_programs":
        return item.get("pivot_url") or f"{item.get('platform','')}/{item.get('handle','')}"
    if category == "captcha_providers":
        sk = item.get("sitekey") or ""
        return f"{item.get('provider','?')}:{sk}" if sk else item.get("provider", "")
    if category == "status_pages":
        return item.get("pivot_url") or item.get("slug") or item.get("value")
    if category == "job_boards":
        return item.get("pivot_url") or f"{item.get('platform','')}/{item.get('slug','')}"
    if category == "auth_providers":
        # Since a console address is no longer made up: no "/" without a tenant.
        return item.get("pivot_url") or "/".join(filter(None, (item.get("platform", ""), item.get("tenant", ""))))
    if category == "support_chat":
        tid = item.get("tenant_id") or ""
        return f"{item.get('vendor','')}:{tid}" if tid else item.get("vendor")
    if category == "email_marketing":
        acct = item.get("account_id") or ""
        return f"{item.get('platform','')}:{acct}" if acct else item.get("platform")
    if category == "payment_processors":
        mid = item.get("merchant_id") or ""
        return f"{item.get('processor','')}:{mid}" if mid else item.get("processor")
    if category == "mobile_apps":
        return item.get("pivot_url") or f"{item.get('store','')}:{item.get('app_id','')}"
    if category == "cdn_accounts":
        acct = item.get("account_id") or ""
        return f"{item.get('vendor','')}:{acct}" if acct else item.get("vendor")
    if category == "assets":
        return item.get("path") or item.get("value")
    if category == "analytics_ids":
        plat = item.get("platform", "")
        idv = item.get("id_value") or ""
        if plat and idv:
            return f"{plat}:{idv}"
        return idv or item.get("value")
    if category == "cookie_consent":
        plat = item.get("platform", "")
        acct = item.get("account_id") or ""
        if plat and acct:
            return f"{plat}:{acct}"
        return plat or item.get("value")
    if category == "github_repos":
        pivot = item.get("pivot_url")
        if pivot:
            return pivot
        owner, repo = item.get("owner", ""), item.get("repo", "")
        if owner and repo:
            return f"{owner}/{repo}"
        return item.get("value")
    if category == "pgp_keys":
        return item.get("identifier") or item.get("pivot_url") or item.get("value")
    return item.get("value")


def _random_items(fields: list[str], rng: random.Random, n: int):
    """Items with each field absent, empty, None or set, in every mix."""
    for _ in range(n):
        item = {}
        for f in fields:
            pick = rng.random()
            if pick < 0.25:
                continue
            item[f] = "" if pick < 0.45 else None if pick < 0.55 else f"v-{f}-{rng.randint(0, 9)}" * rng.randint(1, 30)
        yield item


@pytest.mark.parametrize("category", list(core_categories.RESULT_ORDER) + ["outreach", "jwt"])
def test_an_older_category_gives_the_value_it_gave(category):
    rng = random.Random(category)
    fields = ["value", "url", "id", "handle", "technology", "name", "normalized", "raw", "token", "path",
              "street", "city", "comment", "content", "ip", "verification_id", "address", "provider", "type",
              "pivot_url", "platform", "sitekey", "slug", "tenant", "tenant_id", "vendor", "account_id",
              "processor", "merchant_id", "store", "app_id", "id_value", "owner", "repo", "identifier"]
    for item in _random_items(fields, rng, 400):
        # The old code sliced `item.get(f, "")`: a None stored under the
        # field was a crash then and is one now; such items never exist.
        if any(item.get(f, "") is None for f in ("comment", "content", "value")):
            continue
        assert item_value(category, item) == _old_item_value(category, item), item


# ---------------------------------------------------------------------------
# The personal-data categories
# ---------------------------------------------------------------------------

def test_the_personal_data_categories_are_off_unless_the_setting_says_so(monkeypatch):
    from config import settings
    monkeypatch.setattr(settings, registry.PERSONAL_SETTING, False)
    assert registry.switched_off() == registry.personal()
    monkeypatch.setattr(settings, registry.PERSONAL_SETTING, True)
    assert registry.switched_off() == frozenset()


def test_the_setting_is_off_by_default_and_documented():
    from config import Settings
    assert Settings().model_fields[registry.PERSONAL_SETTING].default is False
    root = Path(__file__).resolve().parents[2]
    assert "PERSONAL_DATA_CATEGORIES=" in (root / ".env.example").read_text(encoding="utf-8")
    from services import runtime_config
    assert runtime_config.TUNABLES[registry.PERSONAL_SETTING].type == "bool"
    assert runtime_config.TUNABLES[registry.PERSONAL_SETTING].desc == registry.PERSONAL_SETTING_TEXT["en"]


# ---------------------------------------------------------------------------
# The levels of the older categories, read from highlights.py
# ---------------------------------------------------------------------------

def highest_levels_in_highlights() -> dict[str, str]:
    """The highest level each rule of highlights.compute_highlights gives,
    per category: ``_add(level, category, ...)`` calls, including those whose
    category is the variable of a ``for category, ... in ((...), ...)`` loop
    (the reader used to skip those, and eleven categories were catalogued
    below the level the report gives them)."""
    tree = ast.parse((_PACKAGE / "highlights.py").read_text(encoding="utf-8"))
    best: dict[str, str] = {}

    def note(level: str, category: str) -> None:
        category = category.removesuffix("_public")
        if category not in best or _ORDER[level] < _ORDER[best[category]]:
            best[category] = level

    def visit(node, bound: dict) -> None:
        if isinstance(node, ast.For) and isinstance(node.target, ast.Tuple) and isinstance(node.iter, ast.Tuple):
            names = [getattr(e, "id", None) for e in node.target.elts]
            if "category" in names:
                i = names.index("category")
                bound = dict(bound, category=[e.elts[i].value for e in node.iter.elts
                                              if isinstance(e, ast.Tuple) and isinstance(e.elts[i], ast.Constant)])
        if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "_add" and len(node.args) >= 2:
            level, category = node.args[0], node.args[1]
            if isinstance(level, ast.Constant):
                if isinstance(category, ast.Constant):
                    note(level.value, category.value)
                elif isinstance(category, ast.Name):
                    for c in bound.get(category.id, ()):
                        note(level.value, c)
        for child in ast.iter_child_nodes(node):
            visit(child, bound)

    visit(tree, {})
    return best


@pytest.mark.parametrize("spec", [s for s in SPECS if s.legacy_rules], ids=[s.name for s in SPECS if s.legacy_rules])
def test_an_older_category_level_is_that_of_highlights_py(spec):
    assert spec.level == highest_levels_in_highlights().get(spec.name, "BACKGROUND")


def test_the_offline_export_carries_the_category_declarations():
    """The exported report is one file: the declarations the registry writes
    into app.js must be in it, every category with its French name."""
    from services.html_export import build_standalone_html
    html = build_standalone_html({"url_id": "x", "domain": "example.fr", "status": "completed", "results": {}})
    for marker in ("const CAT_LABELS", "const CAT_DESCRIPTIONS", "const CAT_I18N_FR", "const CAT_VALUE_TERMS",
                   "const CAT_GROUPS", "Object.assign(I18N.fr, CAT_I18N_FR);"):
        assert marker in html, marker
    for spec in SPECS:
        assert f"  {spec.name}: " in html and registry._js(spec.label["fr"]) in html, spec.name
