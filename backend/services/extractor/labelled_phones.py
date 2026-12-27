"""Phone numbers a page introduces as such, in any country's writing.

The pattern that reads numbers anywhere in a text must refuse what has the
shape of a date, a price or a reference, and only knows the French and North
American groupings. "Tel. 02 21 / 47 10-18", "Handy 0152 28817386", "Tlf.: 910
00 01 60" went with the rest. A label just before the number, or a column of a
table headed "Telefon", removes the doubt: what follows is read whole, however
it is grouped, and only its length and what no number looks like are checked.

The number is kept as the page writes it. A national number gets no country
code: the page does not say which.
"""
from __future__ import annotations

import re

from .names_in_text import fold

# Chinese, Japanese and Korean glue the label to the word before it (联系电话,
# 대표전화): no edge on its left.
_LABEL_RE = re.compile(
    r"(?:(?:電話|电话|전화)(?:番号|번호)?|(?<!\w)(?:t[eé]l[eé]?(?:phones?|fono|fon|fax|foon|copie(?:ur)?|f)?|tlf|tfno|tfn|ph"
    r"|phones?|fon|fax|mobile?|mobiltelefon|m[oó]vil|handy|gsm|cell|hotline|whatsapp|portable|rufnummer|durchwahl"
    r"|тел(?:ефоны?)?|факс|τηλ(?:έφωνο)?|هاتف))(?!\w)"
    r"(?:\.|\s{0,2}n[°ºo]\.?)?[^\d+(\n\t]{0,20}[\n\t]?\s{0,2}$", re.IGNORECASE)
_RUN_RE = re.compile(r"\d[\d ./()\-–]{5,40}")
_NUMBER_RE = re.compile(r"[+(]{0,2}\d[\d ./()\-–]{5,40}")
# A column of a table that holds numbers.
_COLUMN_RE = re.compile(
    r"^(?:t[eé]l[eé]?(?:phones?|fono|fon|fax|foon|f)?|phones?|fax|mobile?|m[oó]vil|handy|gsm|cell|portable|telephone number|phone number)\.?$",
    re.IGNORECASE)
_SLASHED_RE = re.compile(r"\d(?<![\w/.\-]\d)(?<![01])\d\d/[2-9]\d\d-\d{4}(?![\w/\-])")
_TWO_NUMBERS_RE = re.compile(r" {1,3}[/\-–] {1,3}")
_DATE_RE = re.compile(r"\d{1,2}[./\-]\d{1,2}[./\-](?:19|20)\d{2}\b|(?:19|20)\d{2}[./\-]\d{1,2}[./\-]\d{1,2}\b")


def _digits(text: str) -> str:
    return re.sub(r"\D", "", text)


def _numbers(run: str, after: str):
    """The numbers of what follows a label: one, or two joined by a slash or a
    dash. ``after`` is the character that ended the run."""
    run = run.rstrip(" ./()-–")
    # "910 000 142 9:00", "0800 123 456 24h": an hour.
    if after and after in ":hH" and " " in run:
        run = run.rpartition(" ")[0].rstrip(" ./()-–")
    pieces = [run]
    if len(_digits(run)) > 13:
        pieces = _TWO_NUMBERS_RE.split(run)
    for piece in pieces:
        # One digit left alone at the end is not of the number.
        piece = re.sub(r"(?<=\d) \d$", "", piece.strip())
        digits = _digits(piece)
        if not 8 <= len(digits) <= 15 or _DATE_RE.search(piece):
            continue
        # A national number starts with its trunk zero, a bracket or, where
        # there is none (Spain, Italy, North America), has nine or ten digits.
        if piece[0] in "+(" or digits[0] == "0" or len(digits) in (9, 10):
            yield piece


def labelled_phones(text: str, tables):
    # From each number back to what introduces it: a page has more words than
    # runs of digits.
    for m in _RUN_RE.finditer(text):
        start = m.start()
        while start > m.start() - 2 and text[start - 1:start] in ("+", "("):
            start -= 1
        if _LABEL_RE.search(text[max(0, start - 45):start]):
            yield from _numbers(text[start:m.end()], text[m.end():m.end() + 1])
    # 804/555-0126: nothing else is written so.
    for m in _SLASHED_RE.finditer(text):
        yield m.group()
    for rows in tables:
        for at, row in enumerate(rows[:3]):
            columns = [i for i, cell in enumerate(row) if _COLUMN_RE.match(fold(cell).strip(" :"))]
            if not columns:
                continue
            for cells in rows[at + 1:]:
                for i in columns:
                    number = _NUMBER_RE.match(cells[i].strip()) if i < len(cells) else None
                    if number:
                        yield from _numbers(number.group(), "")
            break
