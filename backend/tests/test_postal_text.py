"""Postal addresses and company names read in the text."""
from __future__ import annotations

import pytest

from tests.category_cases import found


@pytest.mark.parametrize("html,street,code,town", [
    ("6 bis, impasse des Tisserands - 12100 Millau", "6 bis, impasse des Tisserands", "12100", "Millau"),
    ("ZA de la Plaine<br>82100 Castelsarrasin", "ZA de la Plaine", "82100", "Castelsarrasin"),
    ("Deichstraße 14 a<br>20459 Hamburg", "Deichstraße 14 a", "20459", "Hamburg"),
    ("Am Alten Sägewerk 7, D-50825 Köln", "Am Alten Sägewerk 7", "50825", "Köln"),
    ("Calle Velarde, 9, 3º izda., 48009 Bilbao", "Calle Velarde, 9", "48009", "Bilbao"),
    ("8 Quayside Row<br>Salford<br>M50 3AB", "8 Quayside Row", "M50 3AB", "Salford"),
    ("3310 Old Ferry Rd., Hanover, VA 23069", "3310 Old Ferry Rd.", "23069", "Hanover"),
])
def test_an_address_of_each_country(html, street, code, town):
    item, = found("addresses", f"<p>{html}</p>")
    assert (item["street"], item["postal_code"], item["city"]) == (street, code, town)


def test_the_text_and_the_json_ld_say_one_address():
    ld = ('<script type="application/ld+json">{"@type":"Organization","name":"Acme","address":{"@type":"PostalAddress",'
          '"streetAddress":"12 rue de la Paix","postalCode":"75002","addressLocality":"Paris","addressCountry":"FR"}}</script>')
    item, = found("addresses", ld + "<p>12, rue de la Paix 75002 PARIS</p>")
    assert item["country"] == "FR"


@pytest.mark.parametrize("html,name", [
    ("Laines du Ferradou SARL au capital de 8 000 €", "Laines du Ferradou SARL"),
    ("Impressum<br>Tischlerei Oberkamp GmbH<br>Köln", "Tischlerei Oberkamp GmbH"),
    ("SARL Castagnol Frères - Siret 299 886 150 00018", "SARL Castagnol Frères"),
    ("Aviso legal: ARIZMENDI Y ASOCIADOS, S.L.P., con NIF B99550824", "ARIZMENDI Y ASOCIADOS, S.L.P."),
])
def test_a_company_in_a_legal_notice(html, name):
    assert [i["name"] for i in found("organizations", f"<p>{html}</p>")] == [name]


@pytest.mark.parametrize("html", [
    "Nous avons travaillé avec Dupont SA et Martin SARL.",
    "Mentions légales. Hébergeur : Hébergis SAS, 2 quai du Transit, 59100 Roubaix",
    "Publication director\nA. B.\nHost\nHébergis SAS\n2 quai du Transit, 59100 Roubaix, Trade register: RCS Lille",
    "Commande 12345 Paris, 4 rue",
])
def test_nobody_or_somebody_else(html):
    html = "<p>" + html.replace("\n", "</p><p>") + "</p>"
    assert found("organizations", html) == [] and found("addresses", html) == []
