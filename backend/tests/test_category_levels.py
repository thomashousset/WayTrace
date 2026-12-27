"""Categories that had no level rule, and the email classes.

Seventeen categories had no rule, so a SIRET, a phone number or a bug
bounty program ranked "Background", like a viewport tag (EXT-94). And a
mailbox was a person's only when its local part held a dot or a hyphen:
jdupont@ was not, service-client@ was (EXT-98).
"""
from __future__ import annotations

import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from services.extractor import compute_highlights, extract_all  # noqa: E402

DOMAIN = "example.fr"


def _levels(html: str) -> dict[str, set[str]]:
    page = {"url": f"https://www.{DOMAIN}/mentions-legales", "timestamp": "20200115000000", "html": html,
            "response_headers": {"Server": "Apache/2.4.29"}}
    out: dict[str, set[str]] = {}
    for h in compute_highlights(extract_all([page], DOMAIN), DOMAIN):
        out.setdefault(h["category"], set()).add(h["severity"])
    return out


@pytest.mark.parametrize("html,category,level", [
    ("<p>Tél : 01 42 68 53 00</p>", "phones", "PIVOT"),
    ("<p>SIRET : 732 829 320 00074</p>", "french_business_ids", "PIVOT"),
    ('<script type="application/ld+json">{"@type":"Organization","name":"Acme SAS","address":'
     '{"@type":"PostalAddress","streetAddress":"12 rue de la Paix","addressLocality":"Paris"}}</script>',
     "organizations", "PIVOT"),
    ('<script type="application/ld+json">{"@type":"Organization","name":"Acme SAS","address":'
     '{"@type":"PostalAddress","streetAddress":"12 rue de la Paix","addressLocality":"Paris"}}</script>',
     "addresses", "PIVOT"),
    ('<a href="https://acmecorp.eu.auth0.com/authorize">x</a>', "auth_providers", "PIVOT"),
    # Named after the site: another company's account a page links to is
    # only cited, and no lead (test_cited_accounts.py).
    ('<a href="https://boards.greenhouse.io/example">x</a>', "job_boards", "PIVOT"),
    ('<a href="https://hackerone.com/example">x</a>', "bug_bounty_programs", "PIVOT"),
    ('<a href="https://twitter.com/AcmeFR">x</a>', "social_profiles", "PIVOT"),
    ('<a href="https://acmecorp.statuspage.io">x</a>', "status_pages", "CONTEXT"),
    ('<iframe src="https://www.youtube.com/embed/abc"></iframe>', "iframe_sources", "CONTEXT"),
    ('<a href="/docs/plaquette.pdf">x</a>', "linked_documents", "CONTEXT"),
    ('<a href="/docs/export-clients-2019.xlsx">x</a>', "linked_documents", "LEAK"),
    ("<!-- TODO remove the staging link -->", "html_comments", "PIVOT"),
    ("<!-- admin password: S3cretFAKE -->", "html_comments", "LEAK"),
    ("<p>x</p>", "http_headers", "CONTEXT"),
])
def test_a_category_that_had_no_rule_has_its_level(html, category, level):
    assert level in _levels(html).get(category, set())


def test_ordinary_comments_and_unvalidated_ids_stay_in_the_background():
    levels = _levels("<!-- main navigation starts here --><p>TVA : FRAB732829320</p>")
    assert "html_comments" not in levels
    assert "french_business_ids" not in levels


@pytest.mark.parametrize("address,title", [
    ("jdupont@example.fr", "named mailbox"),
    ("marie@mail.example.fr", "named mailbox"),
    ("jean.dupont@gmail.com", "personal mailbox"),
    ("contact@example.fr", "generic mailbox"),
    ("service-client@example.fr", "generic mailbox"),
    ("direction2@example.fr", "generic mailbox"),
])
def test_the_email_classes(address, title):
    results = {"emails": [{"value": address, "first_seen": "2020-01", "last_seen": "2020-01", "occurrences": 1}]}
    titles = [h["title"] for h in compute_highlights(results, DOMAIN) if h["category"] == "emails"]
    assert len(titles) == 1 and title in titles[0]


def test_a_third_party_company_address_is_no_lead():
    results = {"emails": [{"value": "sales@partner.org", "first_seen": "2020-01", "last_seen": "2020-01", "occurrences": 1}]}
    assert [h for h in compute_highlights(results, DOMAIN) if h["category"] == "emails"] == []
