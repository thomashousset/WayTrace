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
    "highlights:addresses": "f490ed827736c6a1",
    "highlights:adsense_ids": "c3de75a7c907cad2",
    "highlights:analytics_trackers": "023fe304d7bdf312",
    "highlights:api_keys": "79556f9921251160",
    "highlights:api_keys_public": "37f66ac018a368d1",
    "highlights:assets": "be58cc051720cb84",  # the files a listing of /backup/ links to, read from where it is
    "highlights:auth_providers": "6dd54f3e4abceed5",
    "highlights:bug_bounty_programs": "d35839872def66a8",
    "highlights:captcha_providers": "45a3e84ab95eb6eb",
    "highlights:cdn_accounts": "210d844c13529960",
    "highlights:cloud_buckets": "99f3f34133bb68e2",
    "highlights:connection_strings": "00258c64583fd1df",
    "highlights:cookie_consent": "34d257b43f6969b1",
    "highlights:crypto_addresses": "cc29b7134b5d4012",
    "highlights:directory_listings": "ab19e483eaf742b3",
    "highlights:email_marketing": "9b32183e703db2a3",
    "highlights:emails": "0871139a4b929e15",
    "highlights:endpoints": "f97995fa7ad67f28",  # "linked": nothing here proves the archive holds them
    "highlights:french_business_ids": "de0099bfc86c8d67",
    "highlights:github_repos": "888648092f63bb75",
    "highlights:hidden_fields": "4a3e6b9f187e7f74",
    "highlights:hosting": "4c54698ec552ee19",
    "highlights:html_comments": "98907af93f2fdd5e",
    "highlights:html_titles": "bd6d09dea5a44907",
    "highlights:http_headers": "36948cfae62175bf",  # what changes on every answer is not kept
    "highlights:iframe_sources": "95c750b7ecbd90cc",
    "highlights:internal_ips": "6c1a8194895028e9",
    "highlights:job_boards": "aae872f8b35de046",
    "highlights:js_urls": "b6cea2104aa9f3b6",
    "highlights:jwt_tokens": "375015b75b231cf9",
    "highlights:linked_documents": "9617bb552523157d",  # a telling name (exports/2023.csv) is a lead
    "highlights:mobile_apps": "0730c5559aa471f6",
    "highlights:organizations": "eb5397d624657ee8",
    "highlights:outreach": None,  # profiles and links have no line at the level never put forward
    "highlights:payment_processors": "1ae1bfb08d49c383",
    "highlights:persons": "5da107e4eaaeaa86",
    "highlights:pgp_keys": "48ffb221e095e41f",
    "highlights:phones": "516099c1f4b4ffd1",
    "highlights:rss_feeds": "26ead6c4067126da",
    "highlights:sitemaps_and_robots": "ec8795b6fd1e17fd",
    "highlights:social_profiles": "da373d77447706b0",
    "highlights:status_pages": "f87d11ef6a4cfa3c",
    "highlights:subdomains": "0fae731defd33162",
    "highlights:support_chat": "fc45a8bc78bff7d5",
    "highlights:verification_tags": "1214931b583e3957",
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
    "technologies": "7ccc6284bca5f56e",  # no version: each is one of cms_components, dated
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
