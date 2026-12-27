"""Tests for the french_business_ids extractor."""
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from services.extractor import extract_all
from services.extractor.french_business_ids_extract import extract_french_business_ids


def _run(html: str) -> list[dict]:
    pages = [{
        "html": html,
        "url": "https://example.com/",
        "timestamp": "20220601120000",
    }]
    return extract_all(pages, "example.com")["french_business_ids"]


def _types(items: list[dict]) -> set[str]:
    return {it["type"] for it in items}


# All SIREN/SIRET values below pass the INSEE Luhn checksum and are not
# placeholder-shaped (>2 distinct digits, no short-period tiling).
#   552081317, 542051180, 732829320, 444608442  -> valid SIREN
#   54205118000066, 73282932000074              -> valid SIRET


# ---------------------------------------------------------------------------
# Positive
# ---------------------------------------------------------------------------


def test_detects_siren_with_french_separators():
    # French group separators qualify without a *near* keyword, but the page
    # must contain some French legal vocabulary (real SIRENs always do).
    html = "<footer>Mentions légales - raison sociale</footer><p>552 081 317</p>"
    items = _run(html)
    assert any(it["type"] == "siren" and it["value"] == "552081317" for it in items)


def test_ignores_separated_run_on_non_french_page():
    # A 3/3/3-grouped Luhn-passing number on an English page (a reference /
    # order number) is not a SIREN: no French legal term anywhere.
    html = "<p>Reference number 325 437 259 ships worldwide.</p>"
    items = _run(html)
    assert all(it["type"] not in ("siren", "siret") for it in items)


def test_detects_siren_bare_with_french_context_keyword():
    # Bare contiguous run only qualifies with an FR keyword in the near-window.
    html = "<p>SIREN 542051180</p>"
    items = _run(html)
    assert any(it["type"] == "siren" and it["value"] == "542051180" for it in items)


def test_detects_siret_with_french_separators():
    html = "<p>Siège social - SIRET 542 051 180 00066</p>"
    items = _run(html)
    siret = next(it for it in items if it["type"] == "siret")
    assert siret["value"] == "54205118000066"
    assert siret["validated"] is True


def test_detects_siret_bare_with_context():
    html = "<p>Notre SIRET : 73282932000074</p>"
    items = _run(html)
    assert any(it["type"] == "siret" and it["value"] == "73282932000074" for it in items)
    # A captured 14-digit SIRET must not also surface as a 9-digit SIREN.
    assert not any(it["type"] == "siren" for it in items)


def test_detects_tva_fr_number():
    html = "<p>TVA FR03552081317</p>"
    items = _run(html)
    tva = next(it for it in items if it["type"] == "tva_fr")
    assert tva["value"] == "FR03552081317"


def test_detects_rcs_with_city_and_siren():
    html = "<p>RCS Paris 552 081 317</p>"
    items = _run(html)
    rcs = next(it for it in items if it["type"] == "rcs")
    assert rcs["city"] == "Paris"
    assert rcs["siren"] == "552081317"
    assert rcs["validated"] is True


def test_detects_qualiopi_certification():
    html = "<p>Certifié Qualiopi 22FOR01234</p>"
    items = _run(html)
    assert any(it["type"] == "qualiopi" and it["value"] == "22FOR01234" for it in items)


def test_detects_rncp_bare_token():
    html = "<p>Titre RNCP34826 reconnu par l'État</p>"
    items = _run(html)
    rncp = next(it for it in items if it["type"] == "rncp")
    assert rncp["value"] == "RNCP34826"
    assert rncp["pivot_url"] == "https://www.francecompetences.fr/recherche/rncp/34826/"


def test_detects_rncp_registry_url_validated():
    html = '<a href="https://www.francecompetences.fr/recherche/rncp/34826/">fiche</a>'
    items = _run(html)
    rncp = next(it for it in items if it["type"] == "rncp")
    assert rncp["value"] == "RNCP34826"
    assert rncp["validated"] is True


# ---------------------------------------------------------------------------
# False positives
# ---------------------------------------------------------------------------


def test_ignores_bare_luhn_passer_without_separator_or_context():
    # 552081317 passes Luhn but has no FR separator and no nearby keyword.
    html = "<p>Reference number 552081317 was processed.</p>"
    assert _run(html) == []


def test_ignores_random_nine_digits_failing_luhn():
    # 123456780 does not satisfy the Luhn checksum even with a keyword present.
    html = "<p>SIREN 123456780</p>"
    assert _run(html) == []


def test_ignores_french_phone_number():
    # 10-digit FR phone in 2-digit groups: never a 9/14-digit identifier.
    html = "<p>Appelez-nous au 01 23 45 67 89 du lundi au vendredi.</p>"
    assert _run(html) == []


def test_ignores_bare_fourteen_digit_token_without_context():
    # Valid-Luhn 14-digit run but no separator and no nearby FR keyword.
    html = "<p>transaction 54205118000066 completed</p>"
    assert _run(html) == []


def test_ignores_placeholder_repeated_digit_siren():
    # 111111111 is a placeholder (<=2 distinct digits), rejected despite keyword.
    html = "<p>SIREN 111111111</p>"
    assert _run(html) == []


def test_ignores_periodic_placeholder_siren():
    # 243243243 passes Luhn + distinct-digit test but tiles a 3-digit motif.
    html = "<p>SIREN 243243243</p>"
    assert _run(html) == []


def test_ignores_separated_run_that_fails_luhn():
    # 123 456 789 has FR separators but fails the Luhn checksum.
    html = "<p>123 456 789</p>"
    assert _run(html) == []


def test_ignores_long_numeric_id_in_english_prose():
    # An 11-digit order id is not a 9- or 14-digit identifier; no detection.
    html = "<p>Your order 12345678901 has shipped via courier.</p>"
    assert _run(html) == []


# ---------------------------------------------------------------------------
# VAT key: (12 + 3 x (SIREN mod 97)) mod 97
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("html,value", [
    ("<p>TVA FR44732829320</p>", "FR44732829320"),
    ("<p>TVA : FR 44 732 829 320</p>", "FR44732829320"),
    ("<p>TVA : FR-44-732829320</p>", "FR44732829320"),
    ("<p>N° TVA intracommunautaire FR44.732.829.320</p>", "FR44732829320"),
])
def test_tva_with_the_right_key_is_validated(html, value):
    [tva] = [it for it in extract_french_business_ids(html) if it["type"] == "tva_fr"]
    assert (tva["value"], tva["validated"]) == (value, True)


@pytest.mark.parametrize("html", [
    "<p>TVA FR00732829320</p>",          # wrong key
    "<p>TVA : FR-40-732829320</p>",      # wrong key, dashes
    "<p>code FRAB123456789 ref FR12345678901</p>",   # a letter key with no "TVA", a product code
])
def test_tva_with_a_wrong_key_is_not_reported(html):
    assert [it for it in extract_french_business_ids(html) if it["type"] == "tva_fr"] == []


def test_a_letter_key_is_kept_unvalidated_next_to_the_word():
    [tva] = [it for it in extract_french_business_ids("<p>N° TVA : FRAB732829320</p>") if it["type"] == "tva_fr"]
    assert tva["validated"] is False


# ---------------------------------------------------------------------------
# The coordinates of a drawing
# ---------------------------------------------------------------------------

_OFFICE = "<footer>Siège social : 12 quai de la Gare</footer>"


@pytest.mark.parametrize("drawing", [
    '<svg><path d="M10 4c242 171 254-3 1 2z"/></svg>',
    '<svg><path d="M 8 9 242 171 254 12 4z"/></svg>',
    '<svg><polygon points="750 842 767 12"/></svg>',
    '<svg><path d="' + "M 1 2 " * 1500 + '242 171 254 z"/></svg>',
    "<style>a{background:url(data:image/svg+xml,%3Cpath d='M1 1l242 171 254 3'/%3E)}</style>",
])
def test_the_coordinates_of_a_drawing_are_no_company(drawing):
    assert _run(_OFFICE + drawing) == []


@pytest.mark.parametrize("html", [
    _OFFICE + "<p>552 081 317</p>",
    _OFFICE + "<p>Lyon, <b>552 081 317</b></p>",
    '<meta name="description" content="Siège social à Lyon, une maison fondée en 1950 par des artisans de la région, 552 081 317">',
    '<input value="SIREN 552 081 317">',
])
def test_a_number_the_page_says_is_kept(html):
    assert [i["value"] for i in _run(html)] == ["552081317"]


# The French typography: a hard space between the groups.
@pytest.mark.parametrize("html,found", [
    ("<p>SIRET : 512&nbsp;340&nbsp;084&nbsp;00015</p>", ("siret", "51234008400015")),
    ("<p>SIREN : 512&#160;340&#160;084</p>", ("siren", "512340084")),
    ("<p>SIREN : 512 340 084</p>", ("siren", "512340084")),
    ("<p>SIREN : 512 340 084</p>", ("siren", "512340084")),
    ("<p>RCS Nantes 512&nbsp;340&nbsp;084</p>", ("rcs", "RCS Nantes 512340084")),
    ("<p>TVA FR71&nbsp;512&nbsp;340&nbsp;084</p>", ("tva_fr", "FR71512340084")),
])
def test_a_number_written_with_hard_spaces_is_read(html, found):
    assert [(it["type"], it["value"]) for it in _run(html)] == [found]


# The number before the register, and the words around the town.
@pytest.mark.parametrize("html,value", [
    ("<p>Acme SAS au capital de 40 000 € – 512 340 084 RCS Nantes</p>", "RCS Nantes 512340084"),
    ("<p>512340084 RCS Nantes</p>", "RCS Nantes 512340084"),
    ("<p>SAS au capital de 10 000 €, 512.340.084 R.C.S. NANTES</p>", "RCS NANTES 512340084"),
    ("<p>RCS Nantes n° 512 340 084</p>", "RCS Nantes 512340084"),
    ("<p>RCS Nantes : 512 340 084</p>", "RCS Nantes 512340084"),
    ("<p>RCS de Nantes n° 512 340 084</p>", "RCS Nantes 512340084"),
    ("<p>Acme SARL, 512 340 084 RCS Nantes Siège : 3 rue Haute</p>", "RCS Nantes 512340084"),
    ("<p>Acme SAS, 512 340 084 RCS Nantes Code APE 6201Z</p>", "RCS Nantes 512340084"),
    ("<p>512.340.084 R.C.S. NANTES TVA non applicable</p>", "RCS NANTES 512340084"),
    ("<p>Acme, 512 340 084 RCS Nantes Directeur de la publication : Jean Dupont</p>", "RCS Nantes 512340084"),
    ("<p>Acme, 512 340 084 RCS Nantes Capital 1000 €</p><p>RCS Nantes 512 340 084</p>", "RCS Nantes 512340084"),
])
def test_the_register_and_its_number_in_any_order(html, value):
    assert [(it["type"], it["value"]) for it in _run(html)] == [("rcs", value)]


def test_the_words_of_the_register_are_a_context():
    found = _run("<p>Société inscrite au registre du commerce de Nantes sous le numéro 512340084</p>")
    assert [(it["type"], it["value"]) for it in found] == [("siren", "512340084")]


@pytest.mark.parametrize("html", [
    "<p>512 340 085 RCS Nantes</p>",                                   # a wrong key
    "<p>The RCS Universal Profile replaces SMS. Reference 512 340 084.</p>",
    "<p>Reference 512 340 084 RCS messaging</p>",
])
def test_rcs_alone_opens_nothing(html):
    assert _run(html) == []


_HOST_NOTICE = ("<p>Site hébergé par OVH SAS, SIRET 424 761 419 00045, RCS Lille Métropole 424 761 419,"
                " TVA FR22424761419</p>")


def _run_on(html: str, domain: str) -> list[tuple[str, str]]:
    page = {"html": html, "url": f"https://www.{domain}/", "timestamp": "20220601120000"}
    return [(it["type"], it["value"]) for it in extract_all([page], domain)["french_business_ids"]]


def test_the_numbers_of_the_host_are_not_the_sites():
    assert _run_on(_HOST_NOTICE, "association.example") == []
    page = _HOST_NOTICE + "<p>Acme SARL, SIREN 512 340 084</p>"
    assert _run_on(page, "association.example") == [("siren", "512340084")]


def test_on_the_hosts_own_site_they_are_its_own():
    assert ("siret", "42476141900045") in _run_on(_HOST_NOTICE, "ovh.example")


def test_only_the_name_of_the_site_makes_it_the_hosts():
    # Not a subdomain, nor an extension the host sells (.ovh, .online).
    assert _run_on(_HOST_NOTICE, "ovh.association.example") == []
