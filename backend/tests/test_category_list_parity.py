"""The extraction category list exists twice: once in the backend, once in the
frontend rail. They drifted, and the report header carried a third copy as the
literal 43 while both lists had grown to 48, so the page told the reader it had
searched five categories it had in fact searched.

These tests read both files and compare them, so the next category can only be
added in one place before something fails.
"""
import re
from pathlib import Path

import pytest

from services.extractor.extract import CATEGORY_EXTRACTORS
from services.extractor.finalize import ALL_CATEGORIES

APP_JS = Path(__file__).resolve().parents[2] / "frontend" / "app.js"


def _frontend_categories() -> set[str]:
    src = APP_JS.read_text(encoding="utf-8")
    start = src.index("const CAT_DESCRIPTIONS")
    end = src.index("\n};", start)
    return set(re.findall(r"^  ([a-z][a-z0-9_]*):", src[start:end], re.MULTILINE))


def test_every_registered_extractor_is_a_declared_category():
    """One direction only.

    CATEGORY_EXTRACTORS maps a category to the module that owns it, but several
    modules fill more than one category: jsonld_structured_extract alone writes
    persons, phones, organizations and addresses. So a category can legitimately
    be in ALL_CATEGORIES without its own entry here. The reverse cannot happen:
    an extractor registered under a key finalize does not know about writes into
    an accumulator slot that is never read back out.
    """
    orphans = set(CATEGORY_EXTRACTORS) - set(ALL_CATEGORIES)
    assert not orphans, f"extractor registered for a category finalize drops: {sorted(orphans)}"


@pytest.mark.skipif(not APP_JS.exists(), reason="frontend not present in this build")
def test_frontend_rail_describes_every_backend_category():
    missing = set(ALL_CATEGORIES) - _frontend_categories()
    extra = _frontend_categories() - set(ALL_CATEGORIES)
    assert not missing, f"extracted but never shown in the report rail: {sorted(missing)}"
    assert not extra, f"shown in the report rail but never extracted: {sorted(extra)}"


@pytest.mark.skipif(not APP_JS.exists(), reason="frontend not present in this build")
def test_no_hardcoded_category_total_in_the_frontend():
    """The report header said 9/43 while there were 48. Read the list instead."""
    src = APP_JS.read_text(encoding="utf-8")
    assert "'/43'" not in src and "/43'" not in src, (
        "the category total is hardcoded again; derive it from REPORT2_SCOPE.length"
    )


@pytest.mark.skipif(not APP_JS.exists(), reason="frontend not present in this build")
def test_every_category_has_an_explicit_label():
    """Without an entry in CAT_LABELS the label is invented from the key and then
    passed through t(), which cannot match a string that exists nowhere in the
    dictionary. 'addresses' surfaced as the English 'Addresses' in the middle of
    a French settings page, and with the English spelling at that.
    """
    src = APP_JS.read_text(encoding="utf-8")

    def keys_of(name: str) -> set[str]:
        start = src.index("const " + name)
        return set(re.findall(r"^  ([a-z][a-z0-9_]*):", src[start:src.index("\n};", start)], re.MULTILINE))

    missing = keys_of("CAT_DESCRIPTIONS") - keys_of("CAT_LABELS")
    assert not missing, (
        "no CAT_LABELS entry, so the label is guessed from the key and never "
        f"translated: {sorted(missing)}"
    )


def test_report_reads_every_category_value_the_server_reads():
    """The report renders a row's value through _v2ItemValue, the exports
    through item_value(). A category item_value() knows how to read but the
    report does not falls to the report's default branch, which looks for a
    `value` key, and five categories (support_chat and the other SaaS tenant
    ids) rendered as rows with an occurrence count and no value at all.
    The older categories have a case of their own; the others are read from
    the value terms the registry writes into CAT_VALUE_TERMS. Only
    categories whose items really keep their value under `value` may be
    left to the default."""
    from services.extractor.registry import REGISTRY
    src = APP_JS.read_text(encoding="utf-8")
    start = src.index("function _v2ItemValue")
    report = set(re.findall(r"case '([a-z_]+)'", src[start:src.index("\n}\n", start)]))
    terms_start = src.index("const CAT_VALUE_TERMS")
    terms = set(re.findall(r"^  ([a-z][a-z0-9_]*):", src[terms_start:src.index("\n};", terms_start)], re.MULTILINE))
    plain_value = {"addresses", "api_keys", "connection_strings", "emails", "subdomains", "cloud_buckets",
                   "french_business_ids"}
    older = {n for n, s in REGISTRY.items() if callable(s.value)}
    assert older - plain_value <= report, sorted(older - plain_value - report)
    assert set(REGISTRY) - older == terms, sorted((set(REGISTRY) - older) ^ terms)


# ---------------------------------------------------------------------------
# Writers, readers and values of the categories (EXT-109)
# ---------------------------------------------------------------------------

# Filled outside CATEGORY_EXTRACTORS: by the JSON-LD pass (organizations,
# addresses), by process_page (jwt_tokens, directory_listings) and by the
# meta extractor (html_titles, next to meta_info). The registry says so
# (``filled_by``); these five are the ones it has always been.
_WRITTEN_ELSEWHERE = {"organizations", "addresses", "jwt_tokens", "directory_listings", "html_titles"}


def test_the_categories_filled_elsewhere_are_those_the_registry_names():
    from services.extractor.registry import REGISTRY
    assert {n for n, s in REGISTRY.items() if s.extract is None} == _WRITTEN_ELSEWHERE


def test_every_category_has_a_writer():
    assert set(CATEGORY_EXTRACTORS) | _WRITTEN_ELSEWHERE == set(ALL_CATEGORIES)


def test_finalize_returns_exactly_the_categories():
    from services.extractor.finalize import finalize_accum, new_accum
    assert set(finalize_accum(new_accum())) == set(ALL_CATEGORIES)


def test_the_highlights_read_only_real_categories():
    src = (Path(__file__).resolve().parents[1] / "services" / "extractor" / "highlights.py").read_text(encoding="utf-8")
    read = set(re.findall(r'results\.get\(\s*"([a-z_]+)"', src))
    assert read and read <= set(ALL_CATEGORIES), sorted(read - set(ALL_CATEGORIES))


def test_every_highlight_names_the_values_it_covers():
    """A block without values covers its whole category for the reader
    (EXT-99): every block must pass items=."""
    src = (Path(__file__).resolve().parents[1] / "services" / "extractor" / "highlights.py").read_text(encoding="utf-8")
    blocks = re.findall(r"\b_add\(\n(.*?)\n\s*\)\n", src, re.S)
    assert len(blocks) > 30
    missing = [b.split("\n")[0].strip() + " " + b.split("\n")[1].strip() for b in blocks if "items=" not in b]
    assert not missing, missing


def test_every_highlight_category_has_an_item_value_branch():
    """The values of a block are read by item_value(category): a category it
    does not know falls back to item["value"], absent from most items."""
    from services.extractor.highlights import compute_highlights
    src = (Path(__file__).resolve().parents[1] / "services" / "extractor" / "highlights.py").read_text(encoding="utf-8")
    categories = set(re.findall(r'_add\(\s*"[A-Z]+",\s*"([a-z_]+)"', src)) - {"outreach", "api_keys_public"}
    # Every category declares its value in the registry.
    from services.extractor.registry import REGISTRY
    assert categories <= set(REGISTRY), sorted(categories - set(REGISTRY))
    assert compute_highlights({}, "example.fr") == []
