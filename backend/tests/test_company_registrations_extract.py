"""company_registrations: numbers of European companies, check digits verified."""
from __future__ import annotations

import pytest

from tests.category_cases import found, values


@pytest.mark.parametrize("html,country,expected", [
    ("Amtsgericht Köln, HRB 41877", "DE", "HRB 41877 Köln"),
    ("eingetragen beim Amtsgericht München unter VR 20417", "DE", "VR 20417 München"),
    ("Registergericht: Amtsgericht Frankfurt am Main<br>Registernummer: HRB 5512 B", "DE", "HRB 5512 B Frankfurt am Main"),
    ("HRB 41877, Amtsgericht Köln", "DE", "HRB 41877 Köln"),
    ("USt-IdNr.: DE 994 120 588", "DE", "DE994120588"),
    ("con C.I.F. B-99412074 y domicilio", "ES", "B99412074"),
    ("NIF: ESB99412074", "ES", "B99412074"),
    ("P. IVA 99941205892", "IT", "IT99941205892"),
    ("Registered in England and Wales No. 9941207", "GB", "09941207"),
    ("Company number: SC994120", "GB", "SC994120"),
])
def test_a_number_and_its_country(html, country, expected):
    item, = found("company_registrations", f"<p>{html}</p>")
    assert (item["country"], item["value"]) == (country, expected)


@pytest.mark.parametrize("html", [
    "USt-IdNr.: DE994120587",                      # a wrong check digit
    "NIF 12345678Z",                               # a person's
    "CIF B99412075", "P. IVA 99941205893",
    "Bestellung DE994120588 im Lager",             # no word for VAT
    "Halle HRB 12, Amtsgericht",                   # no court
    "Company number 00000000",
])
def test_what_is_dropped(html):
    assert values("company_registrations", f"<p>{html}</p>") == []
