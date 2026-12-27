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


def _phones_on(html: str, domain: str) -> list[str]:
    page = {"url": f"https://www.{domain}/contact", "timestamp": "20140312000000",
            "html": html, "response_headers": None}
    return [p["value"] for p in extract_all([page], domain, categories=["phones"])["phones"]]


# Ten digits from a leading 0 is also how Germany, Switzerland, Belgium, the
# Netherlands and Italy write their numbers: +33 only where it can be French.
@pytest.mark.parametrize("html,domain,expected", [
    ("<p>Telefon 0711 555010</p>", "acme.de", "0711555010"),
    ("<p>Tél. 022 555 01 02</p>", "acme.ch", "0225550102"),
    ("<p>Tél. 0475 55 01 02</p>", "acme.be", "0475550102"),
    ("<p>Tel 010-5550123</p>", "acme.nl", "0105550123"),
    ("<p>Tel 06 5550 1234</p>", "acme.it", "0655501234"),
    ("<p>Tél : 07 07 12 34 56</p>", "acme.ci", "0707123456"),
    ("<p>Tél : 01 97 12 34 56</p>", "acme.bj", "0197123456"),
    ('<html lang="de"><a href="tel:0711555010">Anrufen</a></html>', "musterbau.example", "0711555010"),
    ("<p>電話 075-000-1234</p>", "acme.example", "0750001234"),
    ('<script type="application/ld+json">{"@type": "Organization", "name": "Muster",'
     ' "telephone": "0711 555010"}</script>', "acme.de", "0711555010"),
    # A French number keeps it, on a French or a generic domain.
    ('<html lang="fr"><a href="tel:0612345687">Appeler</a></html>', "acme.example", "+33612345687"),
    ("<p>Tél : 02 98 55 01 02</p>", "acme.example", "+33298550102"),
    ("<p>Tél : 02 98 55 01 02</p>", "acme.fr", "+33298550102"),
])
def test_a_national_number_is_french_only_where_it_can_be(html, domain, expected):
    assert _phones_on(html, domain) == [expected]


# The country code in brackets, 00 33 with a space, the trunk (0) alone and a
# freephone number in pairs were cut: the generic pattern kept the tail.
@pytest.mark.parametrize("html,expected", [
    ("<p>Tél : 00 33 2 98 55 01 02</p>", "+33298550102"),
    ("<p>Tél : (+33) 2 98 55 01 02</p>", "+33298550102"),
    ("<p>Tel: (+33)4 78 31 64 29</p>", "+33478316429"),
    ("<p>Tel: (33) 4 78 31 64 29</p>", "+33478316429"),
    ("<p>Tel: (0033) 4 78 31 64 29</p>", "+33478316429"),
    ("<p>Tel: (+33) (0)4 78 31 64 29</p>", "+33478316429"),
    ("<p>Tél. : (0)2 98 55 01 02</p>", "+33298550102"),
    ('<a href="tel:+330478316429">Appeler</a>', "+33478316429"),
    ("<p>N° vert 0 800 55 01 02</p>", "0800550102"),
    ("<p>N° Azur 0 810 55 01 02</p>", "0810550102"),
])
def test_a_french_number_is_read_whole(html, expected):
    assert _phones(html) == [expected]


@pytest.mark.parametrize("html,domain,expected", [
    ("<p>Tél. : +32 (0)2 555 01 02</p>", "acme.be", "+3225550102"),
    ("<p>Tél. : +32 (0)4 75 55 01 02</p>", "acme.be", "+32475550102"),
    ("<p>Tel 0041 (0)22 555 01 02</p>", "acme.ch", "0041225550102"),
    ("<p>Tel 00 41 (0)22 555 01 02</p>", "acme.ch", "0041225550102"),
    # The Mexican (33) is no French prefix.
    ("<p>(33) 3615 1234</p>", "acme.mx", "3336151234"),
])
def test_a_foreign_number_with_its_trunk_zero_is_one_number(html, domain, expected):
    assert _phones_on(html, domain) == [expected]


# What a legal notice, an address, a shop or an archive writes in digits.
@pytest.mark.parametrize("html", [
    "<p>Immatriculée au Registre du Commerce et des Sociétés de Quimper sous le numéro 512 340 084</p>",
    "<p>Contactez-nous. TVA intracommunautaire : FR 71 512 340 084</p>",
    "<p>Contact. Déclaration d'activité enregistrée sous le numéro 53 35 08765 35</p>",
    "<p>Contact</p><p>3 place du 8 mai 1945<br>38100 Grenoble</p>",
    "<p>Contact : Königstraße 12 70173 Stuttgart</p>",
    "<p>Commandez en ligne</p><ul><li>36</li><li>38</li><li>40</li><li>42</li><li>44</li></ul>",
    "<nav>Contact</nav><ul><li>2021</li><li>2020</li><li>2019</li></ul>",
    "<p>Contact : société au capital de 10 069 020 €</p>",
])
def test_a_legal_number_an_address_or_a_list_is_no_phone(html):
    assert _phones(html) == []


@pytest.mark.parametrize("html,expected", [
    ("<p>SIRET 512 340 084 00015 - Brest - +33 2 98 55 01 04</p>", "+33298550104"),
    ("<p>N° TVA FR71512340084, ligne directe +33 2 98 55 01 04</p>", "+33298550104"),
    ("<p>Contact : 612 734 905</p>", "612734905"),
])
def test_the_number_next_to_a_legal_mention_still_passes(html, expected):
    assert _phones(html) == [expected]


# A number written twice on a page is one number, whatever its two forms.
@pytest.mark.parametrize("html,domain", [
    ("<p>Tél : 01 42 68 53 00</p><p>Standard : (0)1 42 68 53 00</p>", "acme.example"),
    ('<html lang="fr"><p>Tél : (0)1 42 68 53 00</p><p>Standard : 01 42 68 53 00</p></html>', "acme.example"),
    ('<html lang="de"><p>Tel 01 42 68 53 00</p><a href="tel:0142685300">Anrufen</a></html>', "acme.example"),
])
def test_one_number_of_a_page_has_one_key(html, domain):
    assert _phones_on(html, domain) == ["+33142685300"]
