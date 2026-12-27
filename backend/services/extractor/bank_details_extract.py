"""bank_details: bank account numbers published on a page (IBAN, BIC).

An IBAN on a donation page, an order form or terms of sale: the same account
on two sites is the same beneficiary, and the country and bank code say
where the owner banks. An IBAN is kept only when its country is known, its
length is that country's (cut there: "...890189 SWIFT" must not take
"SWIF") and its mod-97 check holds; capitals only, as banks print them. A BIC
is kept only after the word BIC or SWIFT, with a real country in letters 5
and 6: otherwise any eight capitals ("DOWNLOAD") would pass. The account of a
private person is personal data: off unless the instance turns on the
personal-data categories.
"""
from __future__ import annotations

import re

from .helpers import update_entity
from .registry import KEY, CategorySpec, Rule

IBAN_LENGTH = {
    "AD": 24, "AE": 23, "AL": 28, "AT": 20, "BA": 20, "BE": 16, "BG": 22, "BH": 22, "BR": 29, "CH": 21, "CI": 28,
    "CY": 28, "CZ": 24, "DE": 22, "DK": 18, "DZ": 26, "EE": 20, "ES": 24, "FI": 18, "FO": 18, "FR": 27, "GB": 22,
    "GE": 22, "GI": 23, "GL": 18, "GR": 27, "HR": 21, "HU": 28, "IE": 22, "IL": 23, "IS": 26, "IT": 27, "KW": 30,
    "LB": 28, "LI": 21, "LT": 20, "LU": 20, "LV": 21, "MA": 28, "MC": 27, "MD": 24, "ME": 22, "MK": 19, "MT": 31,
    "MU": 30, "NL": 18, "NO": 15, "PL": 28, "PT": 25, "QA": 29, "RO": 24, "RS": 22, "SA": 24, "SE": 24, "SI": 19,
    "SK": 24, "SM": 27, "SN": 28, "TN": 24, "TR": 26, "UA": 29, "VG": 24, "XK": 20,
}
# Where the bank code sits in the BBAN, per country (most common layouts).
_BANK_CODE = {"FR": 5, "DE": 8, "GB": 4, "NL": 4, "BE": 3, "ES": 4, "IT": 6, "CH": 5, "LU": 3, "MC": 5, "AT": 5}
_IBAN_RE = re.compile(r"(?<![A-Za-z0-9])([A-Z]{2}\d{2}(?:[  \-]?[A-Z0-9]{4}){2,7}(?:[  \-]?[A-Z0-9]{1,4})?)"
                      r"(?![A-Za-z0-9])")
_SEPARATORS_RE = re.compile(r"[  \-]")
_BIC_RE = re.compile(r"\b(?:BIC|SWIFT)\b[^A-Za-z0-9]{0,20}(?:code|n[°o]\.?)?[^A-Za-z0-9]{0,10}"
                     r"([A-Z]{4}[A-Z]{2}[A-Z0-9]{2}(?:[A-Z0-9]{3})?)(?![A-Za-z0-9])", re.IGNORECASE)
_COUNTRIES = frozenset(IBAN_LENGTH) | frozenset("AU CA CN HK IN JP MX NZ RU SG US ZA".split())


def _mod97(text: str) -> int:
    return int("".join(str(int(c, 36)) for c in text)) % 97


def valid_iban(compact: str) -> str | None:
    """The IBAN ``compact`` starts with, cut to its country's length, when
    its check holds; None otherwise."""
    length = IBAN_LENGTH.get(compact[:2])
    if not length or len(compact) < length:
        return None
    iban = compact[:length]
    return iban if _mod97(iban[4:] + iban[:4]) == 1 else None


def extract_bank_details(ctx) -> None:
    store = ctx.accum["bank_details"]
    for m in _IBAN_RE.finditer(ctx.raw_text):
        iban = valid_iban(_SEPARATORS_RE.sub("", m.group(1)))
        if iban is None:
            continue
        country = iban[:2]
        info = {"value": iban, "kind": "iban", "country": country}
        if country in _BANK_CODE:
            info["bank_code"] = iban[4:4 + _BANK_CODE[country]]
        update_entity(store, iban, ctx.month, info)
    for m in _BIC_RE.finditer(ctx.raw_text):
        bic = m.group(1)
        if not bic.isupper() or bic[4:6] not in _COUNTRIES:
            continue
        update_entity(store, bic, ctx.month, {"value": bic, "kind": "bic", "country": bic[4:6]})


CATEGORY = CategorySpec(
    name="bank_details", level="PIVOT", group="identity",
    label={"en": "Bank details", "fr": "Coordonnées bancaires"},
    description={
        "en": "Bank account numbers published on pages: IBANs with a valid check digit, BICs written after BIC or "
              "SWIFT. The same account on two domains points to the same beneficiary. Off unless this instance "
              "collects personal data.",
        "fr": "Numéros de comptes bancaires publiés dans les pages : IBAN dont la clé de contrôle est valide, BIC "
              "écrits après BIC ou SWIFT. Le même compte sur deux domaines désigne le même bénéficiaire. "
              "Désactivée, sauf si cette instance collecte les données personnelles.",
    },
    fields=(("value", KEY), ("kind", ""), ("country", "")),
    value=("value",),
    extract=extract_bank_details,
    personal=True,
    rules=(
        Rule("PIVOT", "{count} bank account number(s) (IBAN, BIC)",
             "The same account elsewhere is the same beneficiary; the bank code names the bank",
             key="pivot.bank_details"),
    ),
    other_fields="`bank_code`",
)
