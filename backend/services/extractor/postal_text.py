"""Postal addresses and company names written in the text of a page.

Both used to be read in JSON-LD only, which sites have since about 2014: an
archive from before gave none, and it is where the legal notice of a firm that
no longer exists is still to be read.

An address is a street with its number followed by a postcode and a town, in
the order of its country: French, German, Spanish, British, American. A
company is a name with its legal form (SARL, GmbH, S.L., Ltd...), and only near
what a legal notice says (a capital, a register, a company number): elsewhere
the page may be speaking of anybody.

What the page gives for its host or for whoever made it is left out: the same
address is on the pages of all their customers.
"""
from __future__ import annotations

import re
from itertools import islice

from .helpers import update_entity
from .names_in_text import LOW, UP, fold

_W = rf"[{UP}{LOW}][{UP}{LOW}'’.\-]{{0,30}}"
_CAP = rf"[{UP}][{UP}{LOW}'’.]{{1,30}}"
_CITY = rf"([{UP}][{UP}{LOW}'’]{{1,30}}(?:[ \-](?:(?:sur|sous|en|de|du|des|la|le|les|lès|aux?|am|an der|im|in|del|l['’])[ \-])?[{UP}][{UP}{LOW}'’]{{1,30}}){{0,4}}(?: Cedex(?: \d{{1,2}})?)?)"
# Between the street and the postcode: a line, a comma, a dash, a cell.
_GAP = r"[ ,;\n\t\-–—|]{1,5}"

# A word of a street name: also the day and the year of a date, "rue du 8 mai
# 1945", "avenue du 11 novembre 1918".
_STREET_W = rf"(?:{_W}|\d{{1,2}}(?:er)?|(?:1[789]|20)\d{{2}})"
# "10-12 rue Haute": a range of numbers, written without spaces; "02 - 12 rue
# Haute" after a phone is no range.
_FRENCH_RE = re.compile(
    rf"(?<![\w,.])(?<!\d[\-/])(\d{{1,4}}(?:[\-/]\d{{1,4}})?(?:[ ,]{{0,2}}(?:bis|ter|quater|[A-D])\b)?,? (?:(?:rue|avenue|av\.|boulevard|bd\.?|blvd|place|pl\.|chemin|ch\.|impasse|all[ée]es?|quai"
    rf"|route|rte|cours|square|passage|faubourg|fbg|esplanade|rond-point|sentier|voie|ruelle|promenade|villa|cit[ée]|r[ée]sidence|hameau|lotissement"
    rf"|parvis|mail|venelle|traverse|mont[ée]e)(?: {_STREET_W}){{1,8}}|grande?[ \-]rue(?: {_W}){{0,6}})"
    rf"|(?:ZA|ZI|ZAC|Zone (?:artisanale|industrielle)|Lieu-dit|Lieudit)(?: {_W}){{1,6}}){_GAP}"
    rf"(?:(?:BP|CS) ?\d{{1,6}}{_GAP})?(?:F-)?(\d{{5}}) {_CITY}", re.IGNORECASE)
_GERMAN_RE = re.compile(
    rf"(?<![\w.])((?:{_CAP}[ \-]){{0,3}}(?:[{UP}][{LOW}{UP}]{{0,30}}(?:straße|strasse|str\.|weg|platz|allee|gasse|ring|damm|ufer|steig|markt|chaussee)"
    rf"|(?:Am|Im|An der|An den|Auf der|Auf dem|In der|Zum|Zur|Unter den)(?: {_W}){{1,3}}|(?:[{UP}][{LOW}]{{1,20}}[ \-])?(?:Straße|Strasse|Str\.|Weg|Platz|Allee))"
    rf" \d{{1,4}}(?: ?[a-z]\b)?(?:[ \-–]{{1,3}}\d{{1,4}})?){_GAP}(?:DE?-|A-|CH-)?(\d{{4,5}}) {_CITY}")
_SPANISH_RE = re.compile(
    rf"(?<!\w)((?:calle|c/|avenida|avda\.?|av\.|plaza|pza\.?|paseo|p[ºo]\.?|camino|carretera|ctra\.?|ronda|traves[ií]a|glorieta|rambla|pol[ií]gono(?: industrial)?)"
    rf"(?: {_W}){{1,7}},? (?:n[º°.o]{{1,2}} ?|nave )?\d{{1,4}})(?:, [^\n\t,\d]{{0,12}}\d{{0,3}}[^\n\t,\d]{{0,8}}){{0,3}}{_GAP}(?:E-)?(\d{{5}}) {_CITY}", re.IGNORECASE)
_STREETS = r"(?:Street|St\.?|Road|Rd\.?|Avenue|Ave\.?|Lane|Ln\.?|Drive|Dr\.?|Boulevard|Blvd\.?|Way|Court|Ct\.?|Place|Pl\.?|Row|Square|Sq\.?|Terrace|Close|Crescent|Quay|Parade|Highway|Hwy\.?|Parkway|Pkwy\.?|Loop|Hill|Gardens|Mews|Grove|Walk)"
_BRITISH_RE = re.compile(
    rf"(?<![\w.,])(\d{{1,4}}[A-Za-z]?,? (?:{_CAP} ){{1,3}}{_STREETS}){_GAP}((?:{_CAP}(?: {_CAP}){{0,2}}{_GAP}){{1,3}})([A-Z]{{1,2}}\d[\dA-Z]? \d[A-Z]{{2}})(?!\w)")
_AMERICAN_RE = re.compile(
    rf"(?<![\w.,])(\d{{1,5}} (?:(?:[NSEW]\.?|{_CAP}) ){{1,4}}{_STREETS}(?:,? (?:Suite|Ste\.?|Apt\.?|Unit|#) ?[\w\-]{{1,6}})?){_GAP}"
    rf"({_CAP}(?: {_CAP}){{0,2}}),? [A-Z]{{2}}\.? (\d{{5}})(?:-\d{{4}})?(?!\d)")

# A postcode and the start of a town, or an American state and its zip code:
# the patterns are tried around those only, on a text that ends shortly after.
_POSTCODE_RE = re.compile(rf"\d(?<!\d\d)\d{{4}}(?!\d)(?: (?=[{UP}])|(?<= [A-Z]{{2}} \d{{5}}))")
_BRITISH_CODE_RE = re.compile(r"[A-Z]{1,2}\d[\dA-Z]? \d[A-Z]{2}(?!\w)")
# Austria and Switzerland have four digits: with A- or CH- in front anywhere,
# alone on a site of theirs.
_PREFIXED_CODE_RE = re.compile(rf"(?:(?<=\bA-)|(?<=\bCH-))\d{{4}}(?!\d)(?= [{UP}])")
_FOUR_DIGIT_CODE_RE = re.compile(rf"(?:(?<=\bA-)|(?<=\bCH-)|(?<![\w\-]))\d{{4}}(?!\d)(?= [{UP}])")
_FOUR_DIGIT_TLDS = ("at", "ch", "li")
_BEFORE, _AFTER = 170, 90
# Of one page: a listing of ten thousand shops keeps the first ones.
_MAX_CODES = 3_000

# Said just before the details of somebody else.
_SOMEONE_ELSE_RE = re.compile(
    r"h[ée]berg(?:eur|ement|é|ée)|hosted by|hosting (?:provider|by)|gehostet|\bhoster|alojamiento|alojad[oa]|r[ée]alis(?:ation|é par)|conception"
    r"|cr[ée]ation du site|d[ée]velopp[ée]e? par|webdesign|web agency|agence web|powered by|desarrollad[oa] por|(?:^|\n)\s{0,3}(?:web ?)?host(?:ing|er)?\s{0,3}(?::|\n)", re.IGNORECASE)
_ELSE_WINDOW = 160
# And what starts a new subject, the site's own again.
_OWN_AGAIN_RE = re.compile(r"[ée]diteur|publication|propri[ée]taire|impressum|titular", re.IGNORECASE)


def _someone_elses(text: str, at: int) -> bool:
    window = text[max(0, at - _ELSE_WINDOW):at]
    said = None
    for said in _SOMEONE_ELSE_RE.finditer(window):
        pass
    return said is not None and not _OWN_AGAIN_RE.search(window, said.end())


def _clean(text: str) -> str:
    return " ".join(text.replace("\n", " ").replace("\t", " ").split()).strip(" ,;-–—|")


def addresses_in_text(text: str, domain: str = ""):
    """``(street, postcode, town)``."""
    seen = set()
    four = _FOUR_DIGIT_CODE_RE if domain.rpartition(".")[2].lower() in _FOUR_DIGIT_TLDS else _PREFIXED_CODE_RE
    for codes, patterns in ((_POSTCODE_RE, ((_FRENCH_RE, 2, 3), (_GERMAN_RE, 2, 3), (_SPANISH_RE, 2, 3), (_AMERICAN_RE, 3, 2))),
                            (_BRITISH_CODE_RE, ((_BRITISH_RE, 3, 2),)), (four, ((_GERMAN_RE, 2, 3),))):
        for near in islice(codes.finditer(text), _MAX_CODES):
            start = max(0, near.start() - _BEFORE)
            window = text[start:near.end() + _AFTER]
            for pattern, code, town in patterns:
                m = next((m for m in pattern.finditer(window)
                          if m.start(code) <= near.start() - start < m.end(code)), None)
                if m is None:
                    continue
                found = (_clean(m.group(1)), m.group(code), _clean(m.group(town)))
                if found not in seen and not _someone_elses(text, start + m.start()):
                    seen.add(found)
                    yield found
                break


_FORMS_AFTER = (r"(?:SARL|S\.A\.R\.L\.|SASU|SAS|S\.A\.S\.|EURL|SCI|SNC|SCOP|SELARL|GmbH(?: & Co\. ?(?:KG|OHG))?|mbH|AG|KG|OHG|e\. ?K\.|UG(?: \(haftungsbeschränkt\))?|eG"
                r"|S\. ?L\. ?U\.|S\. ?L\. ?P\.|S\. ?L\.|S\. ?A\. ?U\.|S\. ?A\.|SLU|SL|S\.r\.l\.|S\.p\.A\.|SRL|Srl|B\.V\.|BV|N\.V\.|NV|Ltd\.?|Limited|LLP|PLC|plc|LLC|L\.L\.C\."
                r"|Inc\.?|Corp\.?|SA)")
_LINK_WORD = r"(?:&|et|de|du|des|la|le|les|d['’]|y|und|e|and|of|the|für|del|en)"
_COMPANY_RE = re.compile(
    rf"(?<![\w&'’.\-])([{UP}][{UP}{LOW}\d'’&.\-]{{1,30}}(?: (?:{_LINK_WORD}|[{UP}\d][{UP}{LOW}\d'’&.\-]{{0,30}})){{0,6}}),? ({_FORMS_AFTER})(?![\w])")
_FORM_FIRST_RE = re.compile(
    rf"(?<![\w&'’.\-])((?:SARL|SASU|SAS|EURL|SCI|SNC|SCOP|SELARL)(?: (?:{_LINK_WORD} )?[{UP}\d][{UP}{LOW}\d'’&.\-]{{0,30}}){{1,5}})(?![\w])")
# What a legal notice says, in lower case, each a word of its own.
_LEGAL_WORDS = (
    "au capital", "siret", "siren", "rcs", "r.c.s", "hra", "hrb", "amtsgericht", "handelsregister", "impressum", "ust-id", "ust.-id", "ustid",
    "registro mercantil", "cif", "c.i.f", "nif", "n.i.f", "razón social", "razon social", "company number", "company no", "company registration",
    "registered in", "registered office", "registered number", "partita iva", "p.iva", "kvk", "mentions légales", "aviso legal", "raison sociale")
_LEGAL_WINDOW = 400


def _legal_marks(low: str) -> list[int]:
    marks = []
    for word in _LEGAL_WORDS:
        at = low.find(word)
        while at != -1:
            end = at + len(word)
            if not (low[at - 1:at] if at else "").isalnum() and not low[end:end + 1].isalpha():
                marks.append(at)
            at = low.find(word, end)
    return sorted(marks)


def companies_in_text(text: str, low: str):
    """``(name, legal form)``."""
    marks = _legal_marks(low)
    if not marks:
        return
    seen = set()
    at_mark = 0
    found = [(m.start(), f"{m.group(1)}{m.group(0)[len(m.group(1)):]}", m.group(2)) for m in _COMPANY_RE.finditer(text)]
    found += [(m.start(), m.group(1), m.group(1).split()[0]) for m in _FORM_FIRST_RE.finditer(text)]
    for at, name, form in sorted(found):
        while at_mark < len(marks) and marks[at_mark] < at - _LEGAL_WINDOW:
            at_mark += 1
        if at_mark == len(marks):
            return
        if marks[at_mark] > at + _LEGAL_WINDOW or _someone_elses(text, at):
            continue
        name = _clean(name)
        words = fold(name)
        # "RCS Paris SA", "Capital SA": the form of a sentence, not of a name.
        if words in seen or words.split()[0] in ("rcs", "capital", "siret", "siren", "tva", "ust", "amtsgericht", "une", "la", "the", "die", "der", "eine"):
            continue
        seen.add(words)
        yield name, form


def _same(entries: dict, fields: tuple[str, ...], wanted: tuple[str, ...]) -> str | None:
    """The key of the finding that already says this, from the JSON-LD of this
    page or of another."""
    for key, entry in entries.items() if len(entries) <= 500 else ():
        if tuple(_plain(entry.get(f)) for f in fields) == wanted:
            return key
    return None


def _plain(text) -> str:
    return " ".join(re.findall(r"\w+", fold(str(text or ""))))


def extract_postal_text(page, month: str, accum: dict, categories: set[str] | None, domain: str = "") -> None:
    text, low = page.text, page.low
    if categories is None or "addresses" in categories:
        store = accum.setdefault("addresses", {})
        for street, code, town in addresses_in_text(text, domain):
            # The address as the page writes it; the key alone is in lower case.
            value = f"{street}, {code}, {town}"
            key = _same(store, ("street", "postal_code"), (_plain(street), _plain(code))) or value.lower()
            update_entity(store, key, month, {"value": value, "street": street, "city": town, "postal_code": code, "country": ""})
    if categories is None or "organizations" in categories:
        store = accum.setdefault("organizations", {})
        for name, form in companies_in_text(text, low):
            update_entity(store, _same(store, ("name",), (_plain(name),)) or name.lower(), month, {"name": name, "type": form})
