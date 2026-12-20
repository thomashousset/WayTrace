"""A JSON-LD value of an unexpected shape must not cost the rest of the page.

Schema.org lets a property hold a string, a number, a language-tagged value,
a node or a list. The readers called .strip() and len() on whatever came:
"name": {"@value": ...}, "telephone": 33142685300 or a list of streets raised,
and every block after it on the page was lost.
"""
from __future__ import annotations

import json
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from services.extractor import extract_all  # noqa: E402
from services.extractor.helpers import jsonld_text, jsonld_texts  # noqa: E402

FOLLOWING = {"@context": "https://schema.org", "@type": "Organization", "name": "Beta SARL",
             "address": {"@type": "PostalAddress", "streetAddress": "12 rue de la Paix",
                         "addressLocality": "Paris", "postalCode": "75002"}}


def _scan(*blocks) -> dict:
    html = "".join(f'<script type="application/ld+json">{json.dumps(b)}</script>' for b in blocks)
    page = {"url": "https://www.example.fr/", "timestamp": "20200115000000", "html": html, "response_headers": None}
    return extract_all([page], "example.fr")


@pytest.mark.parametrize("first,org", [
    ({"@type": "Organization", "name": {"@value": "Acme", "@language": "fr"}}, "Acme"),
    ({"@type": "Organization", "name": ["Acme", "ACME SA"]}, "Acme"),
    ({"@type": "Organization", "name": "Acme", "telephone": 33142685300}, "Acme"),
    ({"@type": "Organization", "name": "Acme", "telephone": ["+33 1 42 68 53 00", "+33 6 51 67 37 16"]}, "Acme"),
    ({"@type": "Organization", "name": "Acme", "address": {"@type": "PostalAddress",
      "streetAddress": ["1 rue A", "Bât B"], "addressLocality": "Lyon",
      "addressCountry": {"@type": "Country", "name": "FR"}}}, "Acme"),
    ({"@type": "Organization", "name": "Acme", "url": ["https://www.example.fr/"], "logo": {"url": 3}}, "Acme"),
    ({"@type": ["Organization", {"bad": 1}], "name": "Acme"}, "Acme"),
    ({"@type": "Organization", "name": None}, None),
    ({"@type": "Organization", "name": True}, None),
])
def test_the_block_after_an_odd_value_is_still_read(first, org):
    results = _scan(first, FOLLOWING)
    names = [o["name"] for o in results["organizations"]]
    assert "Beta SARL" in names
    if org:
        assert org in names
    assert any(a["city"] == "Paris" for a in results["addresses"])


def test_odd_values_are_read_as_text():
    results = _scan(
        {"@type": "Organization", "name": "Acme", "telephone": 33142685300,
         "address": {"@type": "PostalAddress", "streetAddress": ["1 rue A", "Bât B"],
                     "addressLocality": "Lyon", "addressCountry": {"@type": "Country", "name": "FR"}}},
        {"@type": "Organization", "name": "Gamma", "telephone": ["+33 1 40 20 50 50", "+33 4 78 90 12 13"]},
    )
    assert {p["value"] for p in results["phones"]} == {"+33142685300", "+33140205050", "+33478901213"}
    [lyon] = [a for a in results["addresses"] if a["city"] == "Lyon"]
    assert lyon["street"] == "1 rue A, Bât B"
    assert lyon["country"] == "FR"


def test_a_person_with_a_list_of_names_does_not_lose_the_next_one():
    results = _scan({"@type": "Person", "name": ["Jean Dupont", "J. Dupont"]},
                    {"@type": "Person", "name": "Marie Durand"},
                    {"@type": "Person", "name": {"@value": "Paul Martin"}})
    names = {p["name"] for p in results["persons"]}
    assert {"Jean Dupont", "Marie Durand", "Paul Martin"} <= names


@pytest.mark.parametrize("value,text", [
    ("  Acme ", "Acme"), (33142685300, "33142685300"), (1.5, "1.5"), (True, ""), (None, ""),
    ({"@value": "x"}, "x"), ({"name": "y"}, "y"), ({"other": "z"}, ""),
    ([None, {"name": ""}, "w"], "w"), ([[["deep"]]], "deep"),
])
def test_jsonld_text(value, text):
    assert jsonld_text(value) == text


def test_jsonld_texts_keeps_every_element():
    assert jsonld_texts(["a", 2, None, {"name": "c"}]) == ["a", "2", "c"]
    assert jsonld_texts("solo") == ["solo"]
