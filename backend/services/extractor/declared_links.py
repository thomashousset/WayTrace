"""What a page itself gives as one person's: an address, an account, an
employer.

Two places where a page says it, and none where it is guessed:

* the JSON-LD ``Person`` that carries a name: its ``email``, ``telephone``,
  ``sameAs``, ``url``, ``jobTitle`` and ``worksFor`` go to the ``declared``
  field of that name in ``persons``;
* the text of a ``mailto:`` link: ``<a href="mailto:p.lefebvre@...">Pierre
  Lefebvre</a>`` gives the address under that name, kept in the ``named``
  field of the address in ``emails``.

A name and an address on the same page, even in the same block, are
neighbours: nothing is written of them here.
"""
from __future__ import annotations

import re
import unicodedata
from urllib.parse import unquote

from .helpers import is_email_excluded, jsonld_texts, national_phone_key, normalize_phone, page_links, phone_display
from .names_in_text import as_name, fold
from .patterns import EMAIL_RE

KEPT = 10            # of each kind, for one name or one address
TEXT_MAX = 160
URL_MAX = 300
# While the scan runs: the names met on the links of an address.
_NAMES = "_named"
_NAMES_MAX = 50


def _letters(text: str) -> str:
    """Lower case, letters and digits only, without accents."""
    plain = unicodedata.normalize("NFKD", text).lower()
    return "".join(c for c in plain if c.isascii() and c.isalnum())


def _add(entry: dict, kind: str, value: str) -> None:
    kept = entry.setdefault("declared", {}).setdefault(kind, [])
    if value not in kept and len(kept) < KEPT:
        kept.append(value)


def _web_address(value: str) -> str:
    """``value`` when it is the address of something under a site, not of the
    site: the ``url`` of an author is often the home page."""
    if len(value) > URL_MAX or not re.match(r"https?://[^/\s@]+/[^\s]", value):
        return ""
    return value


def note_person(entry: dict, node: dict, domain: str = "") -> None:
    """What the JSON-LD ``node`` of a person says beside the name, on a page
    of ``domain``."""
    for value in jsonld_texts(node.get("email"))[:KEPT]:
        address = re.sub(r"^mailto:", "", value, flags=re.IGNORECASE).strip().lower()
        if len(address) <= 254 and EMAIL_RE.fullmatch(address) and not is_email_excluded(address):
            _add(entry, "email", address)
    for value in jsonld_texts(node.get("telephone"))[:KEPT]:
        normalized = normalize_phone(value)
        digits = re.sub(r"\D", "", normalized)
        if 7 <= len(digits) <= 15:
            _add(entry, "phone", phone_display(national_phone_key(digits, value, domain), normalized))
    for key in ("sameAs", "url"):
        for value in jsonld_texts(node.get(key))[:KEPT]:
            address = _web_address(value)
            if address:
                _add(entry, "url", address)
    for key, kind in (("jobTitle", "job"), ("worksFor", "org")):
        for value in jsonld_texts(node.get(key))[:KEPT]:
            if 1 < len(value) <= TEXT_MAX:
                _add(entry, kind, value)


def note_mail_links(ctx) -> None:
    """The names on the ``mailto:`` links of a page, for the addresses found."""
    if not ctx.accum["emails"]:
        return
    from .persons_extract import _is_valid_person, _looks_like_name
    store = ctx.accum["emails"]
    for tag, url, node in page_links(ctx):
        if tag not in ("a", "area") or url[:7].lower() != "mailto:":
            continue
        entry = store.get(unquote(url[7:].split("?")[0]).strip().lower())
        if entry is None:
            continue
        name = " ".join((node.text() or "")[:200].split())
        # "Dr. Anna Müller, MBA" is the Anna Müller the text of the page names.
        name = as_name(name.split(",")[0]) or name
        if len(name) > 60 or not _looks_like_name(name) or not _is_valid_person(name, ctx.domain):
            continue
        # "Nous contacter", "Write to us": a name has capitals.
        words = name.split()
        if not (words[0][0].isupper() and words[-1][0].isupper()):
            continue
        names = entry.setdefault(_NAMES, [])
        if name not in names and len(names) < _NAMES_MAX:
            names.append(name)


def settle_names(accum: dict) -> None:
    """At the end of the scan: a link text is kept as a name when the scan
    found that person, whatever the order and the case of the words, and is
    then written as in ``persons``; or when it can be a name and the address is
    made of its last word. "Contact Presse" is neither."""
    found = {frozenset(fold(entry["name"]).split()): entry["name"]
             for entry in reversed((accum.get("persons") or {}).values()) if entry.get("name")}
    for address, entry in (accum.get("emails") or {}).items():
        names = entry.pop(_NAMES, None) if isinstance(entry, dict) else None
        if not names:
            continue
        local = _letters(address.split("@", 1)[0])
        kept = []
        for name in names:
            last = _letters(name.split()[-1])
            known = found.get(frozenset(fold(name).split()))
            if known or (len(last) >= 3 and last in local and local != last and as_name(name)):
                kept.append(known or name)
        if kept:
            entry["named"] = list(dict.fromkeys(kept))[:KEPT]
