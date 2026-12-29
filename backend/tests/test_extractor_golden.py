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


# Which captures showed a finding, and what is said from them, came after the
# record: the numbers of the captures are not held here, their count and
# their dates are (tests/test_captures_per_value.py checks the rest).
_FROM_CAPTURES = frozenset({"pages", "source_page_id"})


def _held_fields(value):
    if isinstance(value, dict):
        return {k: _held_fields(v) for k, v in value.items() if k not in _FROM_CAPTURES}
    if isinstance(value, list):
        return [_held_fields(v) for v in value]
    return value


def _digest(value) -> str:
    value = _held_fields(value)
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
    "addresses": "447d5d643138fadf",  # the address in the case the page writes it
    "adsense_ids": "b15498e987141e84",
    "analytics_ids": "d1967c48514127e4",
    "analytics_trackers": "7e902a47e99d2dbf",
    "api_keys": "b258fad7f8b45b75",
    "assets": "8f8251a0dc944f3c",  # a file keeps its host, read from where the page is; a linked document is not one
    "auth_providers": "8b0aa61b302177a2",
    "bug_bounty_programs": "059ba81cd59d1902",
    "captcha_providers": "75362f98d4acc409",
    "cdn_accounts": "0cbeca69214b2f9b",
    "cloud_buckets": "3a116f671800872a",
    "connection_strings": "ef51945ba430de8a",
    "cookie_consent": "3cf4b0f749883901",
    "crypto_addresses": "d516c92abdf0b28b",
    "directory_listings": "d686947cd5554cb0",
    "email_marketing": "ad713ba9b674e426",
    "emails": "dde19fc9d746ea3f",
    "endpoints": "071a332b47409d98",  # a route keeps its host, read from where the page is
    "favicons": "dd125e5703c3cda6",
    "french_business_ids": "bdae5ad012f2ad59",
    "github_repos": "d0cdeee432a45aef",
    "hidden_fields": "7511ca008a5e87e2",
    # 3.4: a highlight gives no advice (no pivot_tip) and its title says the fact once.
    "highlights:addresses": "8c00d0286beef749",
    "highlights:adsense_ids": "cf05a2e83a6242d2",
    "highlights:analytics_trackers": "1d76d7dd9ef588f2",
    "highlights:api_keys": "ea5527d750135ee0",
    "highlights:api_keys_public": "ddae82d2fcb5f8f6",
    "highlights:assets": "5a2f8ec17aef9c2b",  # the files a listing of /backup/ links to, read from where it is
    "highlights:auth_providers": "e38eb3dc0aa9a2d4",
    "highlights:bug_bounty_programs": "a65913fcee15faa9",
    "highlights:captcha_providers": "1701ba77f126e06f",
    "highlights:cdn_accounts": "b407bc4139f4deb3",
    "highlights:cloud_buckets": "2a7d58292bc8b627",
    "highlights:connection_strings": "7da8c13da2262261",
    "highlights:cookie_consent": "8023a7c733ed4b77",
    "highlights:crypto_addresses": "05df17594b86e264",
    "highlights:directory_listings": "3bbf3420e43c5bdd",
    "highlights:email_marketing": "bc36ae726d3dc19a",
    "highlights:emails": "33fa720ebf145f84",
    "highlights:endpoints": "98a4526ee2658e14",  # "linked": nothing here proves the archive holds them
    "highlights:french_business_ids": "1d0d87a55e49ec0b",
    "highlights:github_repos": "ffa3d375c8a9acb8",
    "highlights:hidden_fields": "ae9c8068d7214bc4",
    "highlights:hosting": "ca0d4764f90c84aa",
    "highlights:html_comments": "bca1525a3b90ea8a",
    "highlights:html_titles": "78e58f7e6360e606",
    "highlights:http_headers": "81508d215f92f73e",  # what changes on every answer is not kept
    "highlights:iframe_sources": "577bebf9e1106ed6",
    "highlights:internal_ips": "6d003f4753bd5b09",
    "highlights:job_boards": "3fb6ce44d8487169",
    "highlights:js_urls": "412236fd29045349",
    "highlights:jwt_tokens": "970a7d567eecc73d",
    "highlights:linked_documents": "869649e25e3b6634",  # a telling name (exports/2023.csv) is a lead
    "highlights:mobile_apps": "62b66d52d32d1fec",
    "highlights:organizations": "f2153e17752d7b67",
    "highlights:outreach": None,  # profiles and links have no line at the level never put forward
    "highlights:payment_processors": "45e890ed881b28f5",
    "highlights:persons": "7d823f6a02eec83c",
    "highlights:pgp_keys": "752a32385681c0ef",
    "highlights:phones": "63589e533f52ffe9",
    "highlights:rss_feeds": "f953a028ed7a473c",
    "highlights:sitemaps_and_robots": "657b8fd71f569515",
    "highlights:social_profiles": "d93d731a68e728be",
    "highlights:status_pages": "ab462b2684e9bea1",
    "highlights:subdomains": "a283380154e1e9af",
    "highlights:support_chat": "3847ac641533be41",
    "highlights:verification_tags": "a2d41e6576596062",
    "hosting": "215b7137a4f7518a",  # said by the site, not by a CDN or a page it links to
    "html_comments": "6a50a661104e5599",
    "html_titles": "e52032d2c134c49d",
    "http_headers": "f48c25bbbc1e2f88",  # what changes on every answer is not kept
    "iframe_sources": "685bb22dcc51b170",
    "internal_ips": "24bed71250bac3b3",
    "job_boards": "b13ad5e52bc5806b",  # an account a link only cites is marked cited
    "js_urls": "3b46b5fc8b241f99",
    "jwt_tokens": "c8a0233e331c7813",
    "linked_documents": "5f9c56cf2136e334",
    "meta_info": "393f15ac25870e0a",  # a feed the head lists is not said again
    "mobile_apps": "7ff9ac7507b8cf2c",
    "order": "84be4548918d0173",
    "organizations": "c5a58e6353328fce",  # and the company the legal notice names
    "outgoing_links": "bb52713e464266d5",  # the password of a URL login masked (url_credentials)
    "payment_processors": "8e54c7e92000d0e5",  # every merchant of the page; one a link only cites marked cited; a host has no case
    "persons": "247dcbc848ef3b97",  # what the JSON-LD of a person gives beside the name (declared)
    "pgp_keys": "e3f976910c97df0f",
    "phones": "8dc0e0bc158b6ed4",
    "rss_feeds": "8e8e8055c816afe3",
    "sitemaps_and_robots": "b4fe09bf311f834e",
    "social_profiles": "a4b74ca3a988924e",
    "status_pages": "dd8d62ccb7abb660",  # an account a link only cites is marked cited
    "subdomains": "9afecbc48152af3a",
    "support_chat": "ac9908451377d6c8",
    "technologies": "797592a2b3c56c7b",  # each version a finding of its technology, dated, read from the page or its headers
    "verification_tags": "c2f7515ca0ad6a6f",
}


@pytest.fixture(scope="module")
def digests() -> dict[str, str]:
    return current()


@pytest.mark.parametrize("key", sorted(GOLDEN))
def test_the_results_are_those_of_the_record(key, digests):
    assert digests.get(key) == GOLDEN[key], key


def test_the_record_covers_every_category_it_was_taken_for(digests):
    assert len([k for k in GOLDEN if ":" not in k and k != "order"]) == 48
