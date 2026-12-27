"""Addresses a page hides from robots and shows to people.

What EMAIL_RE cannot read because the address is never written in one piece:

* words in the place of the signs: "nom (arobase) domaine (point) fr",
  "x AT y DOT com", "name{at}firma.de", "registro(arroba)ayto.es";
* a sign cut off by a tag or a comment: "info<b>@</b>acme.fr",
  "nom<!-- x -->@<!-- x -->acme.fr", or written full width (U+FF20);
* the text written backwards and turned round by the style sheet;
* the two halves in two attributes (data-user, data-domain);
* JavaScript that puts the pieces together: strings, one variable per piece,
  the cloaking script of Joomla.

"look at the dot com" and "find us at acme.com" have the same words. A word
stands for a sign only when the writing shows it was meant to: brackets,
capitals, a language where the word has no other use, or both words at once;
a plain "at" before a plain domain counts only where mail archives write it,
alone between the marks that hold a sender. The last label must be a known
top-level domain.

Every address that comes out here was not found before: none that already was
changes. All the patterns are bounded, and none starts inside a run it could
start before.
"""
from __future__ import annotations

import html as _html
import re
from urllib.parse import unquote

from .helpers import email_matches
from .page_text import holds, page_text
from .patterns import EMAIL_RE

_TLDS = frozenset("""
    com org net io co ai app dev fr de es it uk us ca eu gov edu mil info biz me tv cc be nl pl pt se no fi dk ch at
    cz ro jp cn kr in br mx ar au nz tech cloud xyz site online store shop lu ie gr hu sk si hr bg lt lv ee ru ua tr
    il za ma tn dz sn ci re nc pf mc li is cat eus gal bzh paris berlin int museum coop pro name law
""".split())

_L = r"A-Za-z0-9._%+\-"
_LABEL = r"[A-Za-z0-9](?:[A-Za-z0-9\-]{0,62})"
_AT_WORDS = r"at|@|arobase|arobas|arrobase|arroba|ät|aet|chez|klammeraffe|chiocciola"
_DOT_WORDS = r"dot|\.|point|punto|punkt|ponto"
_AT_BRACKETS = r"\s{0,3}[\[({<]\s{0,2}(?:" + _AT_WORDS + r")\s{0,2}[\])}>]\s{0,3}"
_DOT = (r"(?:\.|\s{0,3}[\[({<]\s{0,2}(?:" + _DOT_WORDS + r")\s{0,2}[\])}>]\s{0,3}"
        r"|\s{1,3}(?:dot|DOT|point|POINT|punto|PUNTO|punkt|PUNKT)\s{1,3})")
_DOMAIN = r"(" + _LABEL + r"(?:" + _DOT + _LABEL + r"){1,4})"

# In brackets, whatever the case of the word.
_BRACKETS_RE = re.compile(r"(?<![" + _L + r"])([" + _L + r"]{1,64})" + _AT_BRACKETS + _DOMAIN, re.IGNORECASE)
# As a word between spaces, or _AT_: capitals, or a word that only names the sign.
_WORD_RE = re.compile(
    r"(?<![" + _L + r"])((?:(?!_AT_)[" + _L + r"]){2,64})"
    r"(?:_AT_|\s{1,3}(?:AT|CHEZ|AROBASE|ARROBA|arobase|arroba)\s{1,3})" + _DOMAIN)
# "x at y dot com": both words, and nothing but them.
_BOTH_WORDS_RE = re.compile(
    r"(?<![" + _L + r"])([" + _L + r"]{2,64})\s{1,3}(?:at\s{1,3}"
    r"(" + _LABEL + r"(?:\." + _LABEL + r"){0,3}\s{1,3}(?:dot|punkt)\s{1,3}[A-Za-z]{2,10})"
    r"|chez\s{1,3}(" + _LABEL + r"(?:\." + _LABEL + r"){0,3}\s{1,3}point\s{1,3}[A-Za-z]{2,10}))(?![\w@])")
# "E-mail : nom @ domaine.fr": blanks around the sign, after a label.
_SPACED_RE = re.compile(
    r"\b(?:e-?mails?|mails?|courriels?|correo|m[ée]l|contact|adresse)\s{0,2}[:=]\s{0,3}([" + _L + r"]{2,64})(?: {1,2}@ {0,2}|@ {1,2})(" + _LABEL
    + r"(?:\." + _LABEL + r"){1,4})", re.IGNORECASE)
# How mail archives write a sender: <A HREF="...">x at y.org</A>, &lt;x at y.org&gt;.
_ARCHIVE_RE = re.compile(
    r"(?:>|&lt;)\s{0,3}([" + _L + r"]{1,64}) at (" + _LABEL + r"(?:\." + _LABEL + r"){1,4})\s{0,3}(?:</[Aa]|&gt;)")
_ARCHIVE_MARK_RE = re.compile(r"pipermail|listinfo|mailman|hypermail|mhonarc|mail-archive|mailto:", re.IGNORECASE)

# "contact arobase acme point fr", "contact AT acme DOT fr": a word that only
# names the sign, or both in capitals, cannot be a sentence ("contact at").
_SIGN_ONLY = ("arobase", "arroba")
_CAPITAL_DOT_RE = re.compile(r"\sDOT\s")

_BRACKET_MARK_RE = re.compile(r"[\[({<]\s{0,2}(?:" + _AT_WORDS + r")\s{0,2}[\])}>]", re.IGNORECASE)
_WORD_MARK_RE = re.compile(r"_AT_|\s(?:AT|CHEZ|AROBASE|ARROBA|arobase|arroba)\s")
# A word put in the address for the reader to take out: jean@NOSPAM.acme.fr.
_TRAP = r"(?:no-?spam|anti-?spam|pas-?de-?spam|sans-?spam|remove-?(?:this|me)|enlever-?(?:ceci|moi|ca)?|retirer-?(?:ceci|moi)?)"
_TRAP_RE = re.compile(rf"(?:(?<=[@.\-_])|^){_TRAP}[.\-_]|[.\-_]{_TRAP}(?=[@.\-_])", re.IGNORECASE)
_BREAK_RE = re.compile(r"[\s\"'<>]")


def unescaped(text: str, start: int, address: str) -> str:
    """The address behind one a mailto: link writes with escapes
    ("%6A%65an@acme.fr", "Jean%20%3Cjean@acme.fr%3E"). Only there: elsewhere
    "a%3Db@host" is part of a link, not of an address."""
    before = text[max(0, start - 80):start]
    link = before.lower().rfind("mailto:")
    if link == -1 or "%" not in before[link:] + address or _BREAK_RE.search(before, link):
        return address
    inside = None
    for inside in email_matches(unquote(before[link + 7:] + address)):
        pass
    return inside.group() if inside else address


def unmasked(address: str) -> str:
    """The address without a word put there to be taken out."""
    if "-" in address or "." in address:
        without = _TRAP_RE.sub("", address, count=1)
        if without != address and EMAIL_RE.fullmatch(without):
            return without
    return address


_AT_SOME_POINT_RE = re.compile(r"\spoint\s{1,3}(?:in|it|is|at|be|me|us|no|de)$", re.IGNORECASE)
_DOT_RE = re.compile(_DOT, re.IGNORECASE)

# Words that stand before "at" in a sentence, and after it.
_NOT_A_MAILBOX = frozenset("""
    a all and are arrive arrived ask available back be begin book buy call chat check click come contact down download
    each early email even event events find follow found free get go good here home hosted if in info-line is it item
    join last late later learn left live located look looking meet meeting more now of offered on only online open or
    order out page posted price published read register right sale see seen set shop site sold start starting stay stop
    store study subscribe team that them there they this time today up us view visit was we week work working write you
""".split())
_NOT_A_DOMAIN = frozenset("a an the this that our your my its their his her any all least last first once www".split())


def _address(local: str, domain: str, strict: bool) -> str | None:
    labels = [x.strip() for x in _DOT_RE.sub(".", domain).split(".")]
    # "acme.fr.Pour": what a sentence glued on goes.
    while len(labels) > 1 and labels[-1].lower() not in _TLDS:
        labels.pop()
    if len(labels) < 2 or labels[0].lower() in _NOT_A_DOMAIN:
        return None
    # "asynchronously (at) some point in the future".
    if _AT_SOME_POINT_RE.search(domain):
        return None
    local = local.strip(".-")
    if strict and local.lower() in _NOT_A_MAILBOX:
        return None
    found = f"{local}@{'.'.join(labels)}"
    return found if EMAIL_RE.fullmatch(found) else None


# ---------------------------------------------------------------------------
# JavaScript
# ---------------------------------------------------------------------------

_JOIN_RE = re.compile(r"(?<!\\)(?:'\s{0,20}\+\s{0,20}'|\"\s{0,20}\+\s{0,20}\")")
_CONCAT_AT_RE = re.compile(r"@|&#0{0,3}64;|&#[xX]0{0,3}40;|\\x40|\\u0040|%40")
# name = 'text'; name = name + 'text'; name += 'text'
_ASSIGN_RE = re.compile(
    r"(?<![\w$.])([A-Za-z_$][\w$]{0,40})\s{0,5}(\+?=)\s{0,5}(?:([A-Za-z_$][\w$]{0,40})\s{0,5}\+\s{0,5})?"
    r"(?:'([^'\\\n<>]{0,200})'|\"([^\"\\\n<>]{0,200})\")")
_TERM = r"(?:[A-Za-z_$][\w$]{0,40}|'[^'\\\n<>]{0,100}'|\"[^\"\\\n<>]{0,100}\")"
# user + '@' + host + '.fr'
_SUM_RE = re.compile(r"(?<![\w$.'\"])(" + _TERM + r")\s{0,5}\+\s{0,5}(?:'@'|\"@\"|'&#64;'|\"&#64;\")"
                     r"\s{0,5}\+\s{0,5}(" + _TERM + r"(?:\s{0,5}\+\s{0,5}" + _TERM + r"){0,4})")
# ['jean', 'acme.fr'].join('@')
_ARRAY_RE = re.compile(r"\[\s{0,3}(" + _TERM + r")\s{0,3},\s{0,3}(" + _TERM + r")\s{0,3}\]\s{0,3}\.join\(\s{0,3}(?:'@'|\"@\")\s{0,3}\)")
_PART_RE = re.compile(_TERM)
_LOOSE_AT_RE = re.compile(r"@['\"]|['\"]@")
_SCRIPT_MARK_RE = re.compile(r"['\"]\s{0,5}\+|\+=\s{0,5}['\"]|\.join\(")
# A bundle is not a script somebody wrote to hide an address, and there is
# nothing to gain in following its variables.
_MAX_SCRIPT = 100_000


def _in_script(script: str, is_password):
    if not _CONCAT_AT_RE.search(script) or not _SCRIPT_MARK_RE.search(script):
        return
    joined = _html.unescape(_JOIN_RE.sub("", script))
    for m in email_matches(joined):
        # Only what the concatenation hid; and not the tail of a word.
        if m.group() not in script and not is_password(joined, m.start(), m.group()):
            yield m.group()
    # No string of the script begins or ends with the sign: nothing is put
    # together around it.
    if not _LOOSE_AT_RE.search(joined):
        return
    values: dict[str, str] = {}
    for m in _ASSIGN_RE.finditer(joined):
        name, sign, first, one, two = m.groups()
        text = one if one is not None else two
        if sign == "+=" or first == name:
            text = (values.get(name, "") + text)[:400]
        elif first:
            text = (values.get(first, "") + text)[:400]
        values[name] = text
        if "@" in text and EMAIL_RE.fullmatch(text) and text not in script:
            yield text
    for m in (*_SUM_RE.finditer(joined), *_ARRAY_RE.finditer(joined)):
        known = [part[1:-1] if part[0] in "'\"" else values.get(part, "")
                 for part in [m.group(1), *_PART_RE.findall(m.group(2))]]
        address = f"{known[0]}@{''.join(known[1:])}"
        found = EMAIL_RE.match(address)
        if known[0] and found and found.start() == 0:
            yield found.group()


# ---------------------------------------------------------------------------
# Markup
# ---------------------------------------------------------------------------

_USER_ATTRS = ("data-user", "data-name", "data-local", "data-mailbox", "data-account", "data-login", "data-u")
_HOST_ATTRS = ("data-domain", "data-host", "data-server", "data-d")
_HALVES_MARK_RE = re.compile(r"\bdata-(?:domain|host|server|d)\s{0,3}=", re.IGNORECASE)
_BACKWARDS_RE = re.compile(r"bidi-override", re.IGNORECASE)


def _from_halves(ctx):
    for attr in _HOST_ATTRS:
        for node in ctx.tree.css(f"[{attr}]"):
            attrs = node.attributes
            host = (attrs.get(attr) or "").strip()
            tld = (attrs.get("data-tld") or attrs.get("data-ext") or "").strip(". ")
            user = next((attrs[a] for a in _USER_ATTRS if attrs.get(a)), "").strip()
            address = f"{user}@{host}{'.' + tld if tld else ''}"
            if user and len(address) < 320 and EMAIL_RE.fullmatch(address):
                yield address


def backwards(ctx) -> set[str]:
    """The addresses the page writes from right to left, in lower case."""
    return {a.lower() for a in _backwards(ctx)} if _BACKWARDS_RE.search(ctx.raw_text) else set()


def _backwards(ctx):
    for node in ctx.tree.css('[style*="bidi-override"], [style*="BIDI-OVERRIDE"]'):
        text = (node.text() or "").strip()
        if len(text) < 320 and "rtl" in (node.attributes.get("style") or "").lower():
            for m in EMAIL_RE.finditer(text[::-1]):
                yield m.group()


def masked_emails(ctx, known: set[str], is_password):
    """Each address the page hides, as it reads. ``known``: those already
    found, in lower case. ``is_password(text, start, address)``: the text at
    that place is the ``user:password@`` of a URL, not a mailbox."""
    raw = ctx.raw_text
    if _HALVES_MARK_RE.search(raw):
        yield from _from_halves(ctx)
    for node in ctx.tree.css("script") if _SCRIPT_MARK_RE.search(raw) else ():
        script = node.text() or ""
        if len(script) <= _MAX_SCRIPT:
            yield from _in_script(script, is_password)
    if " at " in raw and _ARCHIVE_MARK_RE.search(raw):
        for m in _ARCHIVE_RE.finditer(raw):
            found = _address(m.group(1), m.group(2), True)
            if found:
                yield found

    mirrors = {a[::-1] for a in backwards(ctx)}
    page = page_text(ctx)
    text, low = page.text, page.low
    if "＠" in text:
        text = text.replace("＠", "@").replace("．", ".")
    if "@" in text:
        # A sign cut off by a tag. Two texts that touch on screen ("E-mail"
        # and the address after it) would make a longer address of a known one.
        for m in email_matches(text):
            address = m.group().lower()
            if address not in known and address not in mirrors and not is_password(text, m.start(), m.group()) and not _holds_one(address, known):
                yield address
        if " @" in text or "@ " in text:
            for m in _SPACED_RE.finditer(text):
                found = _address(m.group(1), m.group(2), False)
                if found:
                    yield found
    if _BRACKET_MARK_RE.search(text):
        for m in _BRACKETS_RE.finditer(text):
            found = _address(m.group(1), m.group(2), False)
            if found:
                yield found
    if _WORD_MARK_RE.search(text):
        for m in _WORD_RE.finditer(text):
            strict = (text[m.end(1):m.start(2)].strip().lower() not in _SIGN_ONLY
                      and not _CAPITAL_DOT_RE.search(m.group(2)))
            found = _address(m.group(1), m.group(2), strict)
            if found:
                yield found
    if holds(low, (" dot ", " point ", " punkt ")) and holds(low, (" at ", " chez ")):
        for m in _BOTH_WORDS_RE.finditer(text):
            found = _address(m.group(1), m.group(2) or m.group(3), True)
            if found:
                yield found


def _holds_one(address: str, known: set[str]) -> bool:
    """A known address glued to the word before or after it."""
    local, _, host = address.partition("@")
    return any(local.endswith(a) and host.startswith(b)
               for a, _, b in (k.partition("@") for k in known if "@" in k))
