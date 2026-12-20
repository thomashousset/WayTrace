"""bank_details: checked IBANs, BICs in context, off by default."""
from __future__ import annotations

import pytest

from services.extractor.bank_details_extract import valid_iban
from tests.category_cases import found, values


@pytest.mark.parametrize("html,expected", [
    ("IBAN : FR76 3000 6000 0112 3456 7890 189 - BIC : AGRIFRPP", {"FR7630006000011234567890189", "AGRIFRPP"}),
    ("IBAN DE89370400440532013000 SWIFT DEUTDEFF", {"DE89370400440532013000", "DEUTDEFF"}),
    ("GB82 WEST 1234 5698 7654 32 and NL91ABNA0417164300 and BE68 5390 0754 7034",
     {"GB82WEST12345698765432", "NL91ABNA0417164300", "BE68539007547034"}),
    ("FR1420041010050500013M02606, ES9121000418450200051332, IT60X0542811101000000123456, CH9300762011623852957",
     {"FR1420041010050500013M02606", "ES9121000418450200051332", "IT60X0542811101000000123456", "CH9300762011623852957"}),
    ("Code SWIFT: BNPAFRPPXXX", {"BNPAFRPPXXX"}),
])
def test_bank_details(html, expected):
    assert set(values("bank_details", html)) == expected


def test_the_country_and_bank_code_are_read():
    item, = [i for i in found("bank_details", "IBAN FR76 3000 6000 0112 3456 7890 189") if i["kind"] == "iban"]
    assert item["country"] == "FR" and item["bank_code"] == "30006"


def test_an_iban_is_cut_at_its_country_s_length():
    assert valid_iban("DE89370400440532013000SWIF") == "DE89370400440532013000"


@pytest.mark.parametrize("html", [
    "FR76 3000 6000 0112 3456 7890 188",
    "ref AB12 3456 7890 1234 and SKU FR12ABCD5678EFGH",
    "fr7630006000011234567890189",
    "DOWNLOAD COMPUTER SOFTWARE FRANCAIS",
    "BIC: DOWNLOADX",
])
def test_wrong_checks_and_words_are_not_bank_details(html):
    assert values("bank_details", html) == []
