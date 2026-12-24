"""Phones: the French ways of writing a number, and what is not a number.

The most common French form, 01.42.68.53.00, was dropped (any match with a
dot was taken for a decimal); +33 (0)1 42 68 53 00 came out as 42685300, a
wrong number presented as found; a date after "au" was a phone. Each
negative case sits next to the positive one that must still pass.
"""
from __future__ import annotations

import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from services.extractor import extract_all  # noqa: E402
from services.extractor.helpers import normalize_phone  # noqa: E402


def _phones(html: str) -> list[str]:
    page = {"url": "https://www.example.fr/contact", "timestamp": "20140312000000",
            "html": html, "response_headers": None}
    return [p["value"] for p in extract_all([page], "example.fr", categories=["phones"])["phones"]]


# One number, written every way the French write it.
@pytest.mark.parametrize("html", [
    "<p>Tél : 01 42 68 53 00</p>",
    "<p>Tél : 01.42.68.53.00</p>",
    "<p>Tél : 01.42.68.53.00.</p>",            # end of the sentence
    "<p>Tél : 01-42-68-53-00</p>",
    "<p>Tél : 01/42/68/53/00</p>",
    "<p>Téléphone : 0142685300</p>",
    "<p>+33 1 42 68 53 00</p>",
    "<p>+33 (0)1 42 68 53 00</p>",
    "<p>Tél : +33 (0)1 42 68 53 00</p>",
    "<p>+33(0)142685300</p>",
    "<p>+33142685300</p>",
    "<p>0033 1 42 68 53 00</p>",
    "<p>Standard&nbsp;: 01&nbsp;42&nbsp;68&nbsp;53&nbsp;00</p>",
    "<p>Accueil 01.42 68 53 00</p>",
])
def test_one_french_number_written_every_way(html):
    assert _phones(html) == ["+33142685300"]


def test_the_ways_of_writing_it_are_one_number():
    html = ("<p>Tél : 01.42.68.53.00</p><p>+33 (0)1 42 68 53 00</p><p>0033 1 42 68 53 00</p>"
            "<p>01 42 68 53 00</p>")
    page = {"url": "https://www.example.fr/", "timestamp": "20140312000000", "html": html, "response_headers": None}
    [phone] = extract_all([page], "example.fr", categories=["phones"])["phones"]
    assert phone["value"] == "+33142685300"
    assert phone["occurrences"] == 1          # captures, not mentions


@pytest.mark.parametrize("html,expected", [
    ("<p>Mobile : 06 51 67 37 16</p>", "+33651673716"),
    ("<p>N° Vert 0 800 731 942</p>", "0800731942"),
    ("<p>Hotline : 08 92 70 12 34</p>", "0892701234"),
    ("<p>+44 (0)20 7946 0958</p>", "+442079460958"),
    ("<p>Phone: 800.555.0199</p>", "8005550199"),
    ("<p>+1 (415) 555-0199</p>", "+14155550199"),
    ('<a href="tel:+33%201%2042%2068%2053%2000">appeler</a>', "+33142685300"),
])
def test_other_forms(html, expected):
    assert _phones(html) == [expected]


@pytest.mark.parametrize("html", [
    # A bare ten-digit number and an 08 number need a keyword.
    "<p>Référence 0142685300 du dossier</p>",
    "<p>Random ID 08 57 06 12 35 in a sentence.</p>",
    "<p>Réf. 0 800 731 942</p>",
    # Dates, even after a keyword or "au".
    "<p>Du 01 02 2020 au 03 04 2021</p>",
    "<p>Contact le 12-05-2021</p>",
    "<p>Contact : 2021/05/12</p>",
    "<p>le 01.02.2020 au 03.04.2021</p>",
    # An order number with a year.
    "<p>Contact: commande n° 2023-45-678901</p>",
    # Versions and addresses in dots.
    "<p>version 01.42.68.53.00.1</p>",
    "<p>ip 10.42.68.53</p>",
    # A "+" that is no country code.
    "<p>C+11 14 17 20 standards</p>",
    "<p>Score +10 20 30 40 points</p>",
    # A SIREN after its name.
    "<p>Numéro de SIRET : 732 829 320 00074 RCS Nîmes B 732 829 320</p>",
    # The tail of a number whose area code sits before a slash.
    "<p>Tel.: 030 / 123 45 67</p>",
    # Template numbers.
    "<p>Tél : 01 23 45 67 89</p>",
    "<p>Mobile : 06 12 34 56 78</p>",
    "<p>Mobile users 12 345 67 89 10</p>",
    '<div data-mobile="1234567"></div>',
    # Values of a phone attribute or key that are something else.
    '<script>var c={"tel":"9h00 - 18h00 lundi"}</script>',
    '<script>var c={"phone":"field_5f3c1a9b2e123"}</script>',
    '<script>var c={"telephone":"Contactez-nous au 12345678 poste"}</script>',
])
def test_what_is_not_a_phone(html):
    assert _phones(html) == []


@pytest.mark.parametrize("html,expected", [
    ("<p>Nous joindre au 01 76 40 32 26</p>", "+33176403226"),
    ("<p>SIRET 732 829 320 00074 - Tél. 01 42 68 53 00</p>", "+33142685300"),
    ('<div data-phone="+33 1 42 68 53 00"></div>', "+33142685300"),
    # The extension is not part of the number.
    ('<script>var c={"telephone":"+33 1 42 68 53 00 poste 12"}</script>', "+33142685300"),
])
def test_the_neighbouring_real_numbers_still_pass(html, expected):
    assert _phones(html) == [expected]


@pytest.mark.parametrize("raw,normalized", [
    ("+33 (0)1 42 68 53 00", "+33142685300"),
    ("+33(0)142685300", "+33142685300"),
    ("+44 (0)20 7946 0958", "+442079460958"),
    ("01 42 68 53 00", "0142685300"),
    ("+33 1 42 68 53 00", "+33142685300"),
])
def test_normalize_drops_the_trunk_zero_after_a_country_code(raw, normalized):
    assert normalize_phone(raw) == normalized
