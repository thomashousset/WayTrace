"""Numbers introduced as phones, whatever their grouping."""
from __future__ import annotations

import re

import pytest

from tests.category_cases import found


def _numbers(html):
    return {re.sub(r"\D", "", i["normalized"]) for i in found("phones", html)}


@pytest.mark.parametrize("html,expected", [
    ("Telefon: 02 21 / 47 10-18", {"0221471018"}),
    ("Tel. 089/99998-120, vorstand", {"08999998120"}),
    ("Handy 0152 28817386", {"015228817386"}),
    ("Mobil: +49 (0)172 / 99 25 904", {"491729925904"}),
    ("Tlf.: 910 00 01 60 | Fax 910 00 01 61", {"910000160", "910000161"}),
    ("Tel.: (0221) 47 10 02 - 30", {"022147100230"}),
    ("Office 804/555-0126", {"8045550126"}),
    ("Teléfono: 910 000 142 / 910 000 143", {"910000142", "910000143"}),
    ("<table><tr><td>Phone</td><td>x</td></tr><tr><td>212-555-0118 x4</td><td>y</td></tr></table>", {"2125550118"}),
])
def test_a_label_settles_it(html, expected):
    assert _numbers(html) == expected


# A label in another script; in Chinese and Korean glued to the word before.
@pytest.mark.parametrize("html,expected", [
    ("Тел.: +7 (49231) 2-01-23", {"74923120123"}),
    ("联系电话：010-55550123", {"01055550123"}),
    ("대표전화: 02-555-0123", {"025550123"}),
    ("Τηλ.: 210 555 0123", {"2105550123"}),
])
def test_a_label_in_another_script_settles_it(html, expected):
    assert _numbers(html) == expected


def test_no_country_is_claimed_for_a_national_number():
    item, = found("phones", "<p>Telefon: 02 21 / 47 10-18</p>")
    assert item["value"] == "0221471018"


def test_a_french_number_keeps_the_form_it_had():
    item, = found("phones", "<p>Tél. : 01 42 68 53 00</p>")
    assert (item["value"], item["raw"]) == ("+33142685300", "01 42 68 53 00")


@pytest.mark.parametrize("html", [
    "Tel : du 12/03/2021 au 15/03/2021", "Mobile first since 2012 2013", "Téléphone 1234 poste 12",
    "Phone 0123456789", "Réf. 01-02-03-04-05", "Phone ratio 1/804/555-0126", "Hotline 9:00 - 18:00",
])
def test_what_no_number_looks_like(html):
    assert _numbers(html) == set()


@pytest.mark.parametrize("html,expected", [
    ("text +1 (646) 555-0177.", {"16465550177"}),
    ("Call (212) 555-0119. Then wait.", {"2125550119"}),
])
def test_a_number_that_ends_a_sentence_is_whole(html, expected):
    assert _numbers(html) == expected
