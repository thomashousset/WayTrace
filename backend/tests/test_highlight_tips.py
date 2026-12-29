"""A highlight says what was found, not what to do with it.

Each one had a column of advice, "Next check": "Rotate it if it is yours",
"consider them compromised, change them", "Cross-check on HIBP, LinkedIn".
Written to the owner of the site, in sentences, they served neither the
analyst nor the pentester, and read like a machine's. The dated fact is
enough: the advice is gone from the rules, the reports, the French
dictionary and the page.
"""
from __future__ import annotations

import ast
import copy
import dataclasses
import re
from pathlib import Path

import pytest

from services.extractor import compute_highlights, extract_all
from services.extractor.registry import Rule
from tests.node_page import needs_node, page
from tests.test_highlight_keys import _PAGE
from tests.test_report_query_language import JOB, _i

ROOT = Path(__file__).resolve().parents[2]
APP = (ROOT / "frontend" / "app.js").read_text(encoding="utf-8")
HIGHLIGHTS_PY = ROOT / "backend" / "services" / "extractor" / "highlights.py"


def test_a_rule_holds_no_advice():
    assert "tip" not in {f.name for f in dataclasses.fields(Rule)}
    add = next(n for n in ast.walk(ast.parse(HIGHLIGHTS_PY.read_text(encoding="utf-8")))
               if isinstance(n, ast.FunctionDef) and n.name == "_add")
    assert [a.arg for a in add.args.args] == ["severity", "category", "title", "detail", "items", "value_category"]


def test_a_report_s_highlights_hold_no_advice():
    results = extract_all([{"url": "https://www.example.fr/", "timestamp": "20200115000000", "html": _PAGE,
                            "response_headers": {"Server": "Apache/2.4.29"}}], "example.fr")
    highlights = compute_highlights(results, "example.fr")
    assert len(highlights) >= 8
    assert not [h for h in highlights if "pivot_tip" in h]


def test_the_page_has_no_column_of_advice():
    assert not re.findall(r"'hl\.[a-z0-9_.]+\.tip':", APP)
    assert "'rp.hl.next'" not in APP and "pivot_tip" not in APP
    marks = APP[APP.index("function report2MarksHTML("):]
    marks = marks[:marks.index("\n}\n")]
    assert "'tip'" not in marks and "mk-d" not in marks


# Advice, emphasis and set phrases a title may not hold.
_SAID_TWICE = re.compile(r"\b(?:exposed|leaked|discovered|detected|signals|referenced|over time|to check"
                         r"|telling|à vérifier|évocateur)\b", re.IGNORECASE)


def test_a_title_says_the_fact_once():
    from services.extractor.highlights import HIGHLIGHT_KEYS
    from services.extractor.registry import REGISTRY
    english = {**HIGHLIGHT_KEYS, **{r.key: r.title for s in REGISTRY.values() if not s.legacy_rules for r in s.rules}}
    french = dict(re.findall(r"\n\s*'hl\.([a-z0-9_.]+)': \"([^\"\n]*)\"", APP[APP.index("const I18N = {"):]))
    assert not {k: v for k, v in english.items() if _SAID_TWICE.search(v)}
    assert not {k: v for k, v in french.items() if k in english and _SAID_TWICE.search(v)}


def test_a_title_named_after_its_category_calls_it_as_the_rail_does():
    """In English the highlight said "Cookie banner" of the category the rail,
    the token and the table call "Cookie consent"; in French, both said
    "Bandeau cookies"."""
    from services.extractor.registry import REGISTRY
    label = REGISTRY["cookie_consent"].label
    found = [{"platform": "Cookiebot", "account_id": "abc", "value": "Cookiebot:abc", "first_seen": "2019-01",
              "last_seen": "2021-03", "occurrences": 2}]
    title = next(h["title"] for h in compute_highlights({"cookie_consent": found}, "example.fr")
                 if h["key"] == "context.cookie_consent")
    french = dict(re.findall(r"\n\s*'hl\.([a-z0-9_.]+)': \"([^\"\n]*)\"", APP[APP.index("const I18N = {"):]))
    assert title == label["en"] + ": Cookiebot"
    assert french["context.cookie_consent"] == label["fr"] + " : {platforms}"


def test_the_english_of_older_reports_is_the_server_s_now():
    """A report made before the titles were reworded still says "exposed":
    the page writes them from their key, as the server writes them now."""
    from services.extractor.highlights import HIGHLIGHT_KEYS
    en = APP[APP.index("const I18N_EN = {"):APP.index("\nconst I18N = {")]
    written = {k: v for k, v in re.findall(r"\n\s*'hl\.([a-z0-9_.]+)': \"([^\"\n]*)\"", en) if not k.startswith("ch.")}
    assert len(written) >= 15
    assert {k: v for k, v in written.items() if HIGHLIGHT_KEYS.get(k) != v} == {}


def _job():
    job = copy.deepcopy(JOB)
    job["results"]["emails"].append(_i("p.durand@a.example", "2011-02", "2019-11"))
    job["results"]["highlights"] = [
        {"severity": "LEAK", "category": "api_keys", "title": "1 secret API key(s) exposed (AWS)", "detail": "AKIA...",
         "pivot_tip": "Rotate it if it is yours", "values": ["AKIAFAKEFAKE0000FAKE"],
         "key": "leak.api_keys.secret", "params": {"count": 1, "types": ["AWS"]}},
        {"severity": "PIVOT", "category": "emails", "title": "2 named mailbox(es) @a.example", "detail": "",
         "values": ["jane@a.example", "p.durand@a.example"], "key": "pivot.emails.named", "params": {"count": 2, "domain": "a.example"}},
        {"severity": "PIVOT", "category": "subdomains", "title": "1 subdomain(s) discovered", "detail": "",
         "key": "pivot.subdomains", "params": {"count": 1}}]
    return job


@needs_node
@pytest.mark.parametrize("lang", ["en", "fr"])
def test_a_highlight_is_a_dated_fact(lang):
    out = page("out.html = page.run('report2MarksHTML()');", _job(), lang)
    heads = re.findall(r'<th scope="col">([^<]*)</th>', out["html"])
    cells = [re.sub(r"<[^>]+>", "", c) for c in re.findall(r'<td class="mk-p t-date">(.*?)</td>', out["html"])]
    if lang == "fr":
        assert heads == ["Niveau", "Fait saillant", "Valeurs", "Période"]
        assert cells == ["2012-09", "2004-03 à 2025-06", "2021-06 à 2021-07"]
    else:
        assert heads == ["Level", "Highlight", "Values", "Period"]
        assert cells == ["2012-09", "2004-03 to 2025-06", "2021-06 to 2021-07"]
        # An older report, written in the words of now.
        assert "1 secret API key (AWS)" in out["html"] and "1 subdomain<" in out["html"]
    assert "Rotate" not in out["html"] and "mk-d" not in out["html"]
