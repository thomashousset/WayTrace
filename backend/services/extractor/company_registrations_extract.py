"""company_registrations: company numbers of other countries than France.

``french_business_ids`` ties a French site to a company. A German Impressum, a
Spanish aviso legal or an Italian footer state the same thing by law, and it
was not read:

* Germany: the entry of a register (HRA, HRB, PR, GnR, VR) with its court.
  The number means nothing without the court, which is part of the value.
* Spain: the CIF/NIF of a company, its check character verified. The NIF of a
  person (eight digits and a letter) is an identity number and is not read.
* VAT numbers of Germany, Spain, Italy, Belgium, Austria, the Netherlands,
  Portugal, Luxembourg and Poland; the check digits are verified for those
  that can be with certainty (``validated``), the others need the word VAT, or
  its translation, just before.
* United Kingdom: a company number after those words. Switzerland: the UID,
  CHE-123.456.789, its check digit verified.

A number whose check digit is wrong is dropped where the check is certain.
"""
from __future__ import annotations

import re

from .helpers import update_entity
from .page_text import holds, page_text
from .registry import KEY, CategorySpec, Rule

# What follows the court on the same line and is no part of its name:
# "Amtsgericht Traunstein Umsatzsteuer-ID", "AG München Geschäftsführer",
# "Amtsgericht Köln Bankverbindung".
_NOT_THE_COURT = (r"(?!(?:Umsatzsteuer|Steuernummer|Kontakt|Mail|Email|Fax|Telefax|Tel|Telefon|Mobil|Web|Homepage|Impressum"
                  r"|Datenschutz|Hinweis|Vorstand|Inhaber|Sitz)\b"
                  r"|Gesch[äa]ftsf[üu]hr|Verantw|Vertret|Register|Handelsregister|Vereinsregister|Steuer|Ust|Bank|Finanzamt"
                  r"|Internet|Haftung)")
_CITY = (r"[A-ZÄÖÜ][a-zäöüß]{2,30}(?:-[A-ZÄÖÜ][a-zäöüß]{2,30})?(?: (?:am|an der|a\. ?d\.|im|in der|"
         + _NOT_THE_COURT + r"\(?[A-ZÄÖÜ][a-zäöüß]{2,20}\)?)){0,2}")
_KIND = r"(HRA|HRB|GnR|PR|VR)(?<!\w\w\w\w)(?<!\w[PV]R)"
_COURT_FIRST_RE = re.compile(
    r"(?:Amtsgerichts?|AG|Registergericht:?|Handelsregister:?|Vereinsregister:?|Partnerschaftsregister:?)(?: beim| des| Amtsgerichts?| Amtsgericht){0,3}:? "
    r"(" + _CITY + r")[^A-Za-z\d\t]{0,5}(?:[a-z][\w.\- ]{0,30} |Nr\.? |Registernummer:? |Handelsregister:? )?" + _KIND + r"[\s:\-]{0,3}(?:Nr\.? ?)?(\d{1,6})(?: ?([A-Z]))?(?!\w)")
_NUMBER_FIRST_RE = re.compile(
    _KIND + r"[\s:\-]{0,3}(?:Nr\.? ?)?(\d{1,6})(?: ?([A-Z]))?[,;:/ (\n]{1,3}(?:beim |des |am )?(?:Amtsgerichts? |AG |Registergericht:? (?:Amtsgerichts? )?)(" + _CITY + r")")

_VAT_WORDS_RE = re.compile(
    r"\b(?:USt|UID|VAT|TVA|BTW|IVA|NIF|CIF|NIPC|MwSt|P\. ?I(?:VA)?|partita|umsatzsteuer|steuernummer|N\.?I\.?P|contribuinte)", re.IGNORECASE)
_VAT_WINDOW = 90
_VAT_RE = re.compile(r"(DE|ATU|BE|NL|IT|LU|PT|PL|ES)[ .\-]?([0-9A-W][0-9A-J .]{6,13})")
_VAT_SHAPES = {k: re.compile(v) for k, v in {
    "DE": r"\d{9}", "ATU": r"\d{8}", "BE": r"[01]?\d{9}", "NL": r"\d{9}B\d\d", "IT": r"\d{11}", "LU": r"\d{8}", "PT": r"\d{9}",
    "PL": r"\d{10}", "ES": r"[A-HJNP-SUVW]\d{7}[0-9A-J]"}.items()}
_ITALIAN_RE = re.compile(r"\b(?:P\. ?IVA|Partita IVA|P\. ?I\.)[ :.n°]{0,6}(\d{11})(?!\d)", re.IGNORECASE)
_SPANISH_RE = re.compile(r"\b(?:C\. ?I\. ?F|N\. ?I\. ?F|CIF|NIF)\b\.?[ :.\-n°º]{0,6}([A-HJNP-SUVW])[ .\-]?(\d{2}[ .]?\d{3}[ .]?\d{2})[ .\-]?([0-9A-J])(?!\w)",
                         re.IGNORECASE)
_BRITISH_RE = re.compile(
    r"\b(?:company (?:registration )?(?:number|no\.?|reg(?:istration)?\.? no\.?)|registered (?:company )?(?:number|no\.?)"
    r"|registered in (?:England(?: (?:and|&) Wales)?|Scotland|Northern Ireland|Wales)[,.]?(?: (?:company|under|with|number|no\.?|registration)){0,3})"
    r"[ :.#]{0,4}((?:SC|NI|OC|SO)\d{6}|\d{7,8})(?!\d)", re.IGNORECASE)
_SWISS_RE = re.compile(r"(?<!\w)CHE[ \-]?(\d{3})[ .]?(\d{3})[ .]?(\d{3})(?!\d)")

_WORDS = ("amtsgericht", "hra", "hrb", "cif", "c.i.f", "nif", "n.i.f", "ust", "vat", "btw", "iva", "mwst", "register", "company n", "company r",
          "che-", "che ", "partita", "uid", "tva", "nip", "steuer")


def _digits(text: str) -> str:
    return re.sub(r"\D", "", text)


def _german_ok(digits: str) -> bool:
    product = 10
    for c in digits[:8]:
        total = (int(c) + product) % 10 or 10
        product = 2 * total % 11
    return (11 - product) % 10 == int(digits[8]) and digits[0] != "0"


def _spanish_ok(letter: str, seven: str, control: str) -> bool:
    odd = sum(sum(divmod(int(c) * 2, 10)) for c in seven[::2])
    check = -(odd + sum(int(c) for c in seven[1::2])) % 10
    return control in (str(check), "JABCDEFGHI"[check]) and seven != "0" * 7


def _italian_ok(digits: str) -> bool:
    total = sum(int(c) for c in digits[0:10:2]) + sum(sum(divmod(int(c) * 2, 10)) for c in digits[1:10:2])
    return -total % 10 == int(digits[10]) and len(set(digits)) > 2


def _belgian_ok(digits: str) -> bool:
    digits = digits.zfill(10)
    return 97 - int(digits[:8]) % 97 == int(digits[8:])


def _swiss_ok(digits: str) -> bool:
    check = -sum(int(c) * w for c, w in zip(digits, (5, 4, 3, 2, 7, 6, 5, 4))) % 11
    return check == int(digits[8])


# Those whose check digit settles it.
_CHECKS = {"DE": _german_ok, "IT": _italian_ok, "BE": _belgian_ok,
           "ES": lambda v: _spanish_ok(v[0], v[1:8], v[8])}


def _record(ctx, country: str, kind: str, value: str, validated: bool) -> None:
    update_entity(ctx.accum["company_registrations"], f"{country}:{value}".lower(), ctx.month,
                  {"value": value, "country": country, "kind": kind, "validated": validated})


def extract_company_registrations(ctx) -> None:
    page = page_text(ctx)
    text, low = page.text, page.low
    if not holds(low, _WORDS):
        return
    german = holds(low, ("amtsgericht", "register", "ag "))
    for m in _COURT_FIRST_RE.finditer(text) if german else ():
        court, kind, number, letter = m.groups()
        _record(ctx, "DE", "register", f"{kind} {number}{' ' + letter if letter else ''} {court}", False)
    for m in _NUMBER_FIRST_RE.finditer(text) if german else ():
        kind, number, letter, court = m.groups()
        _record(ctx, "DE", "register", f"{kind} {number}{' ' + letter if letter else ''} {court}", False)
    for m in _VAT_RE.finditer(text):
        if text[max(0, m.start() - 1):m.start()].isalnum():
            continue
        prefix = m.group(1)
        shape = _VAT_SHAPES[prefix].match(re.sub(r"[ .]", "", m.group(2)))
        if not shape or text[m.end():m.end() + 1].isdigit():
            continue
        number = shape.group()
        country = prefix[:2]
        check = _CHECKS.get(country)
        if check is not None and not check(number):
            continue
        # Nine digits after "DE" pass the check one time in ten by chance.
        if not _VAT_WORDS_RE.search(text, max(0, m.start() - _VAT_WINDOW), m.start()):
            continue
        if country == "ES":
            _record(ctx, "ES", "tax_id", number, True)
        else:
            _record(ctx, country, "vat", prefix + number, check is not None)
    for m in _ITALIAN_RE.finditer(text) if holds(low, ("partita", "p.iva", "p. iva", "p.i.", "p. i.")) else ():
        if _italian_ok(m.group(1)):
            _record(ctx, "IT", "vat", f"IT{m.group(1)}", True)
    for m in _SPANISH_RE.finditer(text) if holds(low, ("cif", "c.i.f", "c. i. f", "nif", "n.i.f", "n. i. f")) else ():
        letter, seven, control = m.group(1).upper(), _digits(m.group(2)), m.group(3).upper()
        if _spanish_ok(letter, seven, control):
            _record(ctx, "ES", "tax_id", f"{letter}{seven}{control}", True)
    for m in _BRITISH_RE.finditer(text) if holds(low, ("company n", "company r", "registered ")) else ():
        number = m.group(1).upper().zfill(8)
        if len(set(number)) > 2:
            _record(ctx, "GB", "register", number, False)
    for m in _SWISS_RE.finditer(text) if "CHE" in text else ():
        digits = "".join(m.groups())
        if _swiss_ok(digits):
            _record(ctx, "CH", "register", f"CHE-{m.group(1)}.{m.group(2)}.{m.group(3)}", True)


CATEGORY = CategorySpec(
    name="company_registrations", level="PIVOT", group="identity",
    label={"en": "Company numbers (Europe)", "fr": "Numéros d'entreprise (Europe)"},
    description={
        "en": "Company numbers of European countries other than France: German registers (HRB and its court), Spanish "
              "CIF, VAT numbers, UK company numbers, Swiss UID. The public register gives the directors and the address.",
        "fr": "Numéros d'entreprise des pays européens autres que la France : registres allemands (HRB et son tribunal), "
              "CIF espagnol, numéros de TVA, numéros britanniques, IDE suisse. Le registre public donne les dirigeants et "
              "l'adresse.",
    },
    fields=(("value", KEY), ("country", ""), ("kind", ""), ("validated", False)),
    value=("value",),
    extract=extract_company_registrations,
    rules=(
        Rule("PIVOT", "{count} company number(s) in a European register",
             "Look the company up in the register of its country: directors, address, former names",
             key="pivot.company_registrations"),
    ),
)
