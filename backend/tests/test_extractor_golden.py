"""What the categories find, held against a record taken before a refactor.

The category registry (services/extractor/registry.py) changed how the 48
categories are declared: who runs them, in which order, how a finding is
finalized, which value a row shows, which level the catalogue gives. None of
that may change a result. The record below was computed with the code as it
was before the registry, over three sets of pages:

* the synthetic corpus (tests/extractor_corpus.py), read as one scan, page
  after page, then finalized and ranked as the server does;
* the page of each category contract (tests/test_category_contract.py), the
  one that fills the category and the one that must not, each alone;
* every decoy (tests/extractor_decoys.py), each alone.

Each category, and the highlights of each category, has its own digest: a
later change that means to alter one category (a new guard, a value masked)
updates that line and says why in its commit, and every other line keeps
proving the rest did not move. Categories created after the record have no
line: they are not held here. The digests include the order of the findings
and of their fields, since a stored report keeps both.
"""
from __future__ import annotations

import hashlib
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from services.extractor import compute_highlights, finalize  # noqa: E402
from services.extractor.finalize import merge_analytics_ids  # noqa: E402
from tests import extractor_corpus  # noqa: E402
from tests.extractor_decoys import DECOYS  # noqa: E402
from tests.test_category_contract import CONTRACT  # noqa: E402

DOMAIN = extractor_corpus.DOMAIN
HEADERS = {
    "server": "nginx/1.18.0", "x-powered-by": "PHP/7.4.33", "x-served-by": "cache-fra19156-FRA",
    "content-security-policy": f"default-src 'self' https://cdn.{DOMAIN} https://api.{DOMAIN}",
}


def _report(pages: list[dict], domain: str) -> dict:
    """The results of one scan of ``pages``, as routers/scan.py builds them."""
    accum = finalize.new_accum()
    finalize.mine_subdomains(pages, domain, accum, None)
    seq: dict[str, int] = {}
    for page in pages:
        finalize.process_page(page, domain, accum, None, seq)
    results = finalize.finalize_accum(accum)
    merge_analytics_ids(results)
    results["highlights"] = compute_highlights(results, domain)
    return results


def _corpus() -> dict:
    pages = extractor_corpus.build(scale=0.1)
    pages["hostile"] = extractor_corpus.hostile_page(scale=0.05)
    return _report([
        {"html": html, "url": f"https://www.{DOMAIN}/{name}", "timestamp": f"2023041{i % 10}101500",
         "response_headers": HEADERS}
        for i, (name, html) in enumerate(sorted(pages.items()))
    ], DOMAIN)


def _alone(html: str, headers: dict | None, domain: str = "example.fr") -> dict:
    if not html.startswith("<html"):
        html = f"<html><body>{html}</body></html>"
    return _report([{"url": f"https://www.{domain}/backup/", "timestamp": "20200115000000",
                     "html": html, "response_headers": headers}], domain)


def _held() -> set[str]:
    return {k for k in GOLDEN if ":" not in k and k != "order"}


def _runs() -> list[dict]:
    # The pages of the record only: a contract or a decoy added for a later
    # category is not part of it (decoys are appended, never inserted).
    held = _held()
    runs = [_corpus()]
    for category in sorted(CONTRACT):
        if held and category not in held:
            continue
        for page in CONTRACT[category]:
            html, headers = page if isinstance(page, tuple) else (page, None)
            runs.append(_alone(html, headers))
    for decoy in DECOYS[:DECOYS_AT_RECORD or None]:
        runs.append(_alone(decoy["html"], decoy.get("headers")))
    return runs


def _digest(value) -> str:
    text = json.dumps(value, ensure_ascii=False, default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def current() -> dict[str, str]:
    """``category`` and ``highlights:category`` -> digest, over every run."""
    runs = _runs()
    held = _held()
    out: dict[str, str] = {}
    categories = [c for c in runs[0] if c != "highlights" and (not held or c in held)]
    for category in categories:
        out[category] = _digest([run.get(category) for run in runs])
    highlight_categories = sorted({h["category"] for run in runs for h in run["highlights"]})
    for category in highlight_categories:
        # The key and params of a highlight came after the record: what it
        # holds is the rest, unchanged (tests/test_highlight_keys.py checks them).
        out[f"highlights:{category}"] = _digest(
            [[{k: v for k, v in h.items() if k not in ("key", "params")}
              for h in run["highlights"] if h["category"] == category] for run in runs])
    out["order"] = _digest(categories)
    return out


# Computed at f0521fa, before the registry. A line changes only with a
# commit that says which result it changes and why.
DECOYS_AT_RECORD = 65
GOLDEN = {
    "addresses": "1d055e6331d94b18",
    "adsense_ids": "116f9f2389a7c785",
    "analytics_ids": "d1967c48514127e4",
    "analytics_trackers": "1d8341f76d8abf43",
    "api_keys": "470cf7649c8ef8a5",
    "assets": "0bc932eafe545909",
    "auth_providers": "24a12d539bcba391",
    "bug_bounty_programs": "d4ffca4925ec2b8b",
    "captcha_providers": "94596a6c91393627",
    "cdn_accounts": "148b16f999286b8b",
    "cloud_buckets": "4e62bedb79af2d6f",
    "connection_strings": "47c7908f095fae8f",
    "cookie_consent": "c3a711ecf8e05735",
    "crypto_addresses": "0d5cc4e6ce66e7c9",
    "directory_listings": "d102bd91ba090ae4",
    "email_marketing": "98bd7dc83b98522e",
    "emails": "017039c31ff0872e",
    "endpoints": "8666d89a71c2c667",
    "favicons": "a8315b45635faaa1",
    "french_business_ids": "58ab1504e99e129f",
    "github_repos": "df8a66f515cf6133",
    "hidden_fields": "8f804178ee2699fd",
    "highlights:addresses": "5e5e7bc481303743",
    "highlights:adsense_ids": "7275facb0f13be8c",
    "highlights:analytics_trackers": "eef35b4f2e836319",
    "highlights:api_keys": "d53d8932c6c58dd9",
    "highlights:api_keys_public": "37f66ac018a368d1",
    "highlights:assets": None,  # an archive is a leak by its name: none left in these pages
    "highlights:auth_providers": "770da5fa6613f09e",
    "highlights:bug_bounty_programs": "8cd4f7c3f9e1d840",
    "highlights:captcha_providers": "45a3e84ab95eb6eb",
    "highlights:cdn_accounts": "210d844c13529960",
    "highlights:cloud_buckets": "181e9aa94796df27",
    "highlights:connection_strings": "85a80b700b2ab140",
    "highlights:cookie_consent": "34d257b43f6969b1",
    "highlights:crypto_addresses": "cc29b7134b5d4012",
    "highlights:directory_listings": "1ca19bf73252229d",
    "highlights:email_marketing": "9b32183e703db2a3",
    "highlights:emails": "0871139a4b929e15",
    "highlights:endpoints": "edd57865a06cff8e",  # "linked": nothing here proves the archive holds them
    "highlights:french_business_ids": "de0099bfc86c8d67",
    "highlights:github_repos": "8fa4295a816bdc5d",
    "highlights:hidden_fields": "c7ec09b786e4488c",
    "highlights:hosting": "9990b06236f2413f",
    "highlights:html_comments": "98907af93f2fdd5e",
    "highlights:html_titles": "bd6d09dea5a44907",
    "highlights:http_headers": "7c09328486278e84",
    "highlights:iframe_sources": "95c750b7ecbd90cc",
    "highlights:internal_ips": "aa07c9b2b512bec2",
    "highlights:job_boards": "93f7a302d1b40938",
    "highlights:js_urls": "d3ea1f2936194a61",
    "highlights:jwt_tokens": "faaa8c17cd05280d",
    "highlights:linked_documents": "9617bb552523157d",  # a telling name (exports/2023.csv) is a lead
    "highlights:mobile_apps": "0730c5559aa471f6",
    "highlights:organizations": "eecdafe3e2a41e1c",
    "highlights:outreach": "53b614ed17967b69",
    "highlights:payment_processors": "1ae1bfb08d49c383",
    "highlights:persons": "bab53ee06e5c3d25",
    "highlights:pgp_keys": "822c19ca87bedb7a",
    "highlights:phones": "39b0b20a27e3eb52",
    "highlights:rss_feeds": "26ead6c4067126da",
    "highlights:sitemaps_and_robots": "ec8795b6fd1e17fd",
    "highlights:social_profiles": "cb54e72a4ef81857",
    "highlights:status_pages": "f87d11ef6a4cfa3c",
    "highlights:subdomains": "01018a9d04962bb9",
    "highlights:support_chat": "fc45a8bc78bff7d5",
    "highlights:verification_tags": "1214931b583e3957",
    "hosting": "0949d956a52a7529",
    "html_comments": "6501a53452636ef7",
    "html_titles": "5da7aca42f9ca045",
    "http_headers": "4f9671befefd20f1",
    "iframe_sources": "35cb2556122fdbe0",
    "internal_ips": "1b92060f3c456170",
    "job_boards": "c3b465e0e65b895d",
    "js_urls": "2b3d00608fe295b2",
    "jwt_tokens": "d3276b4a97bc1648",
    "linked_documents": "2f077257599c8eed",
    "meta_info": "29700a56fb417fdc",
    "mobile_apps": "31a136731f75bcec",
    "order": "84be4548918d0173",
    "organizations": "35a8cbd75ba92f60",
    "outgoing_links": "b333d84d9473286a",  # the password of a URL login masked (url_credentials)
    "payment_processors": "2d42df41e333d7ea",
    "persons": "a08732cbb452788e",
    "pgp_keys": "7bac740b899b336d",
    "phones": "bdec77dc9036cda6",
    "rss_feeds": "378d6a9325444039",
    "sitemaps_and_robots": "80224ac15083cb13",
    "social_profiles": "f33105459f559c3a",
    "status_pages": "dc422fb16fd1472a",
    "subdomains": "d894bd57ad100d48",
    "support_chat": "7a9a3d2c313ed996",
    "technologies": "145f7c6a494e58f2",
    "verification_tags": "2ffdb423ccf9ec95",
}


@pytest.fixture(scope="module")
def digests() -> dict[str, str]:
    return current()


@pytest.mark.parametrize("key", sorted(GOLDEN))
def test_the_results_are_those_of_the_record(key, digests):
    assert digests.get(key) == GOLDEN[key], key


def test_the_record_covers_every_category_it_was_taken_for(digests):
    assert len([k for k in GOLDEN if ":" not in k and k != "order"]) == 48
