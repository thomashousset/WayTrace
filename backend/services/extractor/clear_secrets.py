"""A password a page gives in clear, without quotes around it.

Four ways a page does that, which assigned_secrets does not read by itself:

* what ``print_r`` and ``var_dump`` print: ``[DB_PASSWORD] => ...``;
* a line of a configuration file, served or pasted: ``password: ...``,
  ``aws_secret_access_key = ...``;
* the same after a name that can only be a setting, wherever it stands;
* a sentence or a table: "Mot de passe : ...", "Password: ...".

Far more pages speak of a password than give one: login forms, rules
("Password: 8 characters"), documentation, translations. A value is a finding
only when it cannot be a word (a digit or a sign among its letters), when
nothing goes on after it, and when nothing around says it is an example. One
that may be a password and does not prove it (a plain word or a number, an
example) is ``doubtful``: masked where the page is quoted, never reported.

The cases that set these rules are in tests/secrets_in_clear_cases.py.
Everything is read around one occurrence of the name, within a bounded
distance: the time taken grows with the number of names, not with their
product by the size of the page.
"""
from __future__ import annotations

import html as _html
import re
from bisect import bisect_right
from typing import Callable, NamedTuple

from .comment_credentials import _NOT_A_VALUE
from .secret_values import is_example, is_placeholder, plausible_password


class Given(NamedTuple):
    start: int
    end: int
    secret: str
    sure: bool


# --- words that are not a password -------------------------------------------------

_WORDS = _NOT_A_VALUE | frozenset("""
    array object string str text varchar char bool boolean int integer number float null nil any unknown hash hashed
    plaintext cleartext nullable confirmed default optional mandatory necessary needed must should enter saisir saisissez
    entrer entrez tapez choose choisir choisissez votre your the les une des mon mes vos son nos not non aucun aucune
    login logon log signin sign connexion connecter connectez identifiant username user utilisateur email mail e-mail
    adresse address name nom prenom prénom remember souvenir rester stay keep submit envoyer valider validate ok go send
    continue continuer register inscription inscrire inscrivez create creer créer compte account confirm confirmer
    confirmation repeat retype again show hide afficher masquer display montrer cancel annuler retour back next suivant
    help aide what comment pourquoi why how when where quand wrong incorrect incorrecte invalide expired expiré expire
    changed change changer modifier modifié modify update updated edit strength force faible fort weak strong medium moyen
    good bad excellent secure security securite sécurité policy politique rules regles règles password passwords passwd
    kennwort passwort benutzername benutzer anmelden vergessen usuario usuarios entrar olvidó olvido acceder acceso accedi
    accesso utente senha usuário wachtwoord gebruikersnaam inloggen parola heslo hasło lösenord adgangskode salasana şifre
    access accès acces private privé prive public protected protégé internal interne free gratuit provided fourni
    sent envoyé available disponible sensitive secretstr textfield charfield passwordfield passwordinput env file vault
""".split())
# Between the name and its sign, what makes it speak about the password.
_ABOUT_RE = re.compile(
    r"\b(?:strength|force|hint|indice|polic|politique|r[eè]gle|rule|requirement|length|longueur|min|max|reset|r[eé]init"
    r"|forgot|lost|oubli|perdu|expir|chang|new\b|nouveau|old\b|ancien|confirm|repeat|error|erreur|invalid|incorrect|wrong"
    r"|field|champ|label|generator|g[eé]n[eé]rateur|manager|gestionnaire|protect|prot[eé]g|vergessen|olvid)", re.IGNORECASE)
_EXAMPLE_RE = re.compile(
    r"\b(?:e\.g\.|p\.? ?ex\b|ex\.|ex ?:|examples?|exemples?|beispiel|ejemplo|samples?|d[eé]mo(?:nstration|s)?\b|defaults?|d[eé]faut"
    r"|factory|d'usine|such as|fake|fictif|dummy|placeholder)", re.IGNORECASE)
# A digit beside letters is no proof for these: sizes, durations, sets of
# characters, types, standards, products, tickets, prices, addresses, calls,
# the names a manual gives to what one must type.
_STANDARD = (
    r"(?:sha|aes|rsa|dsa|md|rc|hmac|bcrypt|scrypt|argon|pbkdf|ntlm|crypt|base|rfc|iso|cve|cwe|wpa|wep|wifi|wi-fi|utf|tls|ssl|ssh|http"
    r"|smtp|imap|pop|oauth|saml|ldap|office|windows|win|word|excel|outlook|iphone|ipad|ios|android|web|php|html|css|ipv|mysql|sql|node"
    r"|python|java|vb|x|v|version|bug|issue|ticket|article|art|chapter|chapitre|page|step|[eé]tape|niveau|level|zone|top)"
    r"[-_ ./#]?v?\d[\d.\-]{0,12}(?:-?[a-z]{1,8})?")
_NOT_ONE_RE = re.compile(
    r"^\d{1,4}(?:[-–/à+]\d{1,4})?\+?(?:car|char|zeichen|digit|chiffre|lett|symb|jour|day|mois|month|an(?:s|n[eé]e)?\b|year|h\b|h\d|min|sec|er\b"
    r"|[eè]me|st\b|nd\b|rd\b|th\b|bit|octet|byte|erreur|x\b)|^\d{1,2}-[a-z]{1,20}$"
    r"|^(?:min|max)(?:i|imum)?\W?\d|(?:min|max)_?-?(?:len|imum|:|=)|required|a-z|A-Z|0-9"
    r"|\w\(|^n[°o]\d|^[€£$]\d"
    r"|^" + _STANDARD + r"(?:[/+,&]" + _STANDARD + r"){0,4}$"
    r"|^(?-i:[A-Z]{1,6})[#\-]\d+(?:-\d+)?$|^(?-i:[A-Z]{2,20}(?:_[A-Z]{1,20}){0,4}_?\d?)$"
    r"|^(?:[\w\-]{1,60}\.){1,5}[a-z]{2,10}(?:[/:]|$)", re.IGNORECASE)
# "MJC2019" is a password, "FAQ2019" and "ISO27001" are not.
_ACRONYM_RE = re.compile(r"[A-Z]{2,5}\d{1,6}")
_JOINED_WORDS_RE = re.compile(r"[^\W\d_]{2,30}(?:[^\w\s][^\W\d_]{2,30}){1,6}[^\w\s]{0,2}")
_WORD_RE = re.compile(r"[^\W\d_]{4,40}")
_SIGNS = frozenset("!@#$%^&*+=?~€£§|µ")


# --- where a value stands ----------------------------------------------------------

_TAG_RE = re.compile(r"<(/?)([a-zA-Z][a-zA-Z0-9]{0,15})(?:[\s/][^<>]{0,300})?>")
_ANY_TAG_RE = re.compile(r"<[^<>]{0,300}>")
_SPACES_RE = re.compile(r"(?:\s|&nbsp;|&#160;){1,40}", re.IGNORECASE)
_BLANKS_RE = re.compile(r"(?:[^\S\r\n]|&nbsp;|&#160;){1,40}", re.IGNORECASE)
_EMPTY_LINE_RE = re.compile(r"\n[^\S\n]{0,40}\n")
_OPENING_RE = re.compile(r"(?:&quot;|&laquo;|&#34;|&#0?39;|[\"'«“‘`]){1,2}", re.IGNORECASE)
_CLOSING_RE = re.compile(r"(?:&quot;|&raquo;|&#34;|&#0?39;|[\"'»”’`)\].,;]){1,4}", re.IGNORECASE)
_VALUE_RE = re.compile(r"(?:&(?!nbsp;|quot;|lt;|gt;|laquo;|raquo;|#160;|#34;|#0?39;)|[^\s<>\"'`«»“”‘’&]){4,400}", re.IGNORECASE)
# "db_password=db_password=...": names stuck together, each read for itself.
_ANOTHER_RE = re.compile(r"(?:pass|secret|key|token|pwd)[\w\-]{0,20}[=:]", re.IGNORECASE)
_QUALIFIER_RE = re.compile(r"[^:=<>\r\n\"'{}\[\]|;,@/]{1,40}")
_INLINE = frozenset(("b", "strong", "em", "i", "u", "span", "font", "label", "code", "small", "big", "tt", "kbd", "samp", "mark"))
# Between a name and its value: the next cell, the next line, never a field.
_BETWEEN = _INLINE | {"td", "th", "tr", "dt", "dd", "br", "p", "div"}
_DUMP_SIGN_RE = re.compile(
    r"(?:\\?[\"']|&quot;)?(?::(?:protected|private|(?:\"|&quot;)?[\w\\]{1,80}(?:\"|&quot;)?:private))?\]\s{0,4}=(?:>|&gt;)", re.IGNORECASE)
_DUMP_STRING_RE = re.compile(r"\s{0,40}string\(\d{1,4}\)\s{0,3}(\"|&quot;)", re.IGNORECASE)
_LOGIN_RE = re.compile(
    r"\b(?:login|log|user(?:[ _]?(?:name|id))?|[\w.]{0,30}_user(?:name)?|identifiant|utilisateur|compte|account|benutzer(?:name)?|usuario|utente"
    r"|(?:[\w.]{0,30}_)?host(?:name)?|h[oô]te|server|serveur|ftp|port|meeting id)\s{0,3}(?:[:=]|=>)\s{0,3}([^\s:=]{2,80})(?!\s{0,2}[:=])", re.IGNORECASE)
# A parameter of an address, a variable, a template, a quoted name.
_NOT_BEFORE = ("?", "&", "$", "%", "{", "@", "/", ":", "'", '"', "`")
_AFTER = 160
_BEFORE = 240


def _skip(text: str, pos: int, tags, spaces: re.Pattern, steps: int) -> int | None:
    """Past the spaces and the tags of ``tags``; None on another tag."""
    for _ in range(steps):
        m = spaces.match(text, pos)
        if m is not None and _EMPTY_LINE_RE.search(m.group(0)):
            return None
        if m is None:
            m = _TAG_RE.match(text, pos)
            if m is None:
                return pos
            if m.group(2).lower() not in tags:
                return None
        pos = m.end()
    return None


def _value_at(text: str, pos: int) -> tuple[int, int, str] | None:
    """The characters that stand together at ``pos``, without the punctuation
    of the sentence they end."""
    opening = _OPENING_RE.match(text, pos)
    if opening is not None:
        pos = opening.end()
        spaces = _BLANKS_RE.match(text, pos)
        pos = spaces.end() if spaces is not None else pos
    m = _VALUE_RE.match(text, pos)
    if m is None:
        return None
    raw = m.group(0).rstrip(".,;:)]}")
    if _ANOTHER_RE.search(raw):
        return None
    return (pos, pos + len(raw), _html.unescape(raw)) if len(raw) >= 4 else None


def _ends(text: str, pos: int) -> bool:
    """Nothing goes on after the value: the line, the cell or the sentence
    stops there, or another item of the same list begins."""
    closing = _CLOSING_RE.match(text, pos)
    if closing is not None:
        pos = closing.end()
        if closing.group(0)[-1] in ".,;)":
            return True
    for _ in range(8):
        m = _BLANKS_RE.match(text, pos)
        if m is None:
            m = _TAG_RE.match(text, pos)
            if m is None:
                break
            if m.group(2).lower() not in _INLINE:
                return True
        pos = m.end()
        closing = _CLOSING_RE.match(text, pos)
        if closing is not None:
            return True
    if pos >= len(text) or text[pos] in "\r\n/|#([-–—•·<\\":
        return True
    return _LOGIN_RE.match(text, pos) is not None


def _plain(text: str, lo: int, hi: int) -> str:
    return _html.unescape(_ANY_TAG_RE.sub(" ", text[max(0, lo):hi]))


def _beside_a_login(text: str, start: int, end: int) -> bool:
    """A user or a server is given near this value."""
    return any(m.group(1).strip("'\"()[]*.,;").lower() not in _WORDS and "<" not in m.group(1)
               for part in (_plain(text, start - _BEFORE, start), _plain(text, end, end + _AFTER))
               for m in _LOGIN_RE.finditer(part))


def _in_a_tag(text: str, pos: int) -> bool:
    floor = max(0, pos - 400)
    return text.rfind("<", floor, pos) > text.rfind(">", floor, pos)


def _in_a_comment(text: str, pos: int) -> bool:
    floor = max(0, pos - 2000)
    return text.rfind("<!--", floor, pos) > text.rfind("-->", floor, pos)


class Page:
    """A text, and where its scripts are, looked for once and if need be."""

    def __init__(self, text: str) -> None:
        self.text = text
        self._code: list[tuple[int, int]] | None = None

    def in_code(self, pos: int) -> bool:
        if self._code is None:
            from .extract import _code_spans    # the registry loads this module before extract.py is ready
            self._code = _code_spans(self.text) if "<" in self.text else []
        i = bisect_right(self._code, (pos, len(self.text)))
        return bool(i) and pos < self._code[i - 1][1]


# --- the value itself --------------------------------------------------------------

def _is_one(value: str) -> bool:
    """It cannot be a word, a size, a type or the name of something."""
    return plausible_password(value) and not _NOT_ONE_RE.search(value) and not _JOINED_WORDS_RE.fullmatch(value)


def may_be_one(value: str) -> bool:
    """A plain word that is not of a form or of a documentation, a number."""
    if value.isdigit():
        return 4 <= len(value) <= 8     # past that, a telephone
    if _WORD_RE.fullmatch(value) or _JOINED_WORDS_RE.fullmatch(value):
        return not any(w.lower() in _WORDS for w in re.findall(r"[^\W\d_]+", value)) and not is_example(value)
    return False


Judge = Callable[[str, bool], bool]


def dumped(page: Page, at: int, judge: Judge, certain: bool) -> Given | None:
    """``[NAME] => value``, the name ending at ``at``. ``judge(value, sure)``
    is assigned_secrets' for that name, ``certain`` when it is that of an
    environment variable."""
    text = page.text
    sign = _DUMP_SIGN_RE.match(text, at)
    if sign is None:
        return None
    string = _DUMP_STRING_RE.match(text, sign.end())
    if string is not None:
        found = _VALUE_RE.match(text, string.end())
        if found is None or not text.startswith(string.group(1), found.end()):
            return None
        start, end, value = found.start(), found.end(), _html.unescape(found.group(0))
    else:
        blanks = _BLANKS_RE.match(text, sign.end())
        found = _value_at(text, blanks.end() if blanks is not None else sign.end())
        if found is None or not _ends(text, found[1]):
            return None
        start, end, value = found
    if value.lower() in _WORDS:
        return None
    if judge(value, certain) and not _NOT_ONE_RE.search(value):
        return Given(start, end, value, True)
    # What a program printed is what it held, "changeme" included.
    return Given(start, end, value, False) if not is_placeholder(value) else None


def setting(page: Page, lo: int, at: int, judge: Judge, password: bool) -> Given | None:
    """``name: value`` or ``name = value`` to the end of the line, the name
    standing at ``lo:at`` and leaving no doubt of what it names."""
    text = page.text
    if text[lo - 1:lo] in _NOT_BEFORE or page.in_code(lo) or _in_a_tag(text, lo):
        return None
    sign = _skip(text, at, _INLINE, _BLANKS_RE, 6)
    if sign is None or text[sign:sign + 1] not in (":", "=") or text[sign + 1:sign + 2] in (":", "=", ">", "/"):
        return None
    pos = _skip(text, sign + 1, _INLINE, _BLANKS_RE, 6)
    found = _value_at(text, pos) if pos is not None else None
    # "--db-password=value" of a command: what follows is its next argument.
    stuck = text[sign:sign + 1] == "=" and pos == sign + 1
    if found is None or not (stuck or _ends(text, found[1])):
        return None
    start, end, value = found
    if value.lower() in _WORDS:
        return None
    if judge(value, False) and not _NOT_ONE_RE.search(value):
        return Given(start, end, value, True)
    return Given(start, end, value, False) if password and may_be_one(value) and _ends(text, end) else None


# "passe" in "mot de passe", "passcode": found by "pass", completed here.
_FRENCH_RE = re.compile(r"(?<![^\W_])mot(?:\s|&nbsp;|&#160;|-){1,3}de(?:\s|&nbsp;|&#160;|-){1,3}$", re.IGNORECASE)
_LABEL_END_RE = re.compile(r"(?:e|code)?(?![\w\-])", re.IGNORECASE)


def is_a_line(text: str, at: int, value: int) -> bool:
    """``password=value`` rather than "Password: value"."""
    return "=" in _ANY_TAG_RE.sub("", text[at:value])


# Said in other languages. No code calls a variable that: only read in a text.
FOREIGN_RE = re.compile(r"(?<![\w\-.$?&#@/%])(?:kennwort|contrase(?:[nñ]|&ntilde;)a|senha|wachtwoord)(?![\w\-])", re.IGNORECASE)


def label(text: str, start: int, end: int) -> tuple[int, int] | None:
    """Where the words "mot de passe", "passcode" or "password" are, given
    that "pass", "password"... was read at ``start:end``."""
    m = _LABEL_END_RE.match(text, end)
    if m is None:
        return None
    if m.group(0).lower() == "e":
        before = _FRENCH_RE.search(text, max(0, start - 30), start)
        return (before.start(), m.end()) if before is not None else None
    if start and (text[start - 1].isalnum() or text[start - 1] in "_-.$?&#@/%{['\""):
        return None
    return start, m.end()


def said(page: Page, lo: int, hi: int) -> Given | None:
    """"Password: value", the word standing at ``lo:hi``."""
    text = page.text
    if text[lo - 1:lo] in _NOT_BEFORE:
        return None
    pos, qualifier = hi, ""
    for _ in range(8):
        m = _TAG_RE.match(text, pos)
        if m is not None:
            if m.group(2).lower() not in _INLINE:
                return None
        elif (m := _SPACES_RE.match(text, pos)) is not None:
            qualifier += " "
        else:
            m = _QUALIFIER_RE.match(text, pos)
            if m is None:
                break
            qualifier += m.group(0)
        pos = m.end()
    sign = text[pos:pos + 1]
    qualifier = _html.unescape(qualifier).strip()
    if sign not in (":", "=") or not sign or sign == "=" and qualifier or text[pos + 1:pos + 2] in (":", "=", ">"):
        return None
    if len(qualifier) > 60 or _ABOUT_RE.search(qualifier):
        return None
    pos = _skip(text, pos + 1, _BETWEEN, _SPACES_RE, 10)
    found = _value_at(text, pos) if pos is not None else None
    if found is None:
        return None
    start, end, value = found
    if value.lower() in _WORDS:
        return None
    one = _is_one(value)
    if not one and not may_be_one(value):
        return None
    if _in_a_tag(text, lo) or page.in_code(lo) or _in_a_comment(text, lo):
        return None
    ends = _ends(text, end)
    ticket = text[lo:hi].lower() == "pass"      # a pass is also bought, and a test passes
    if ticket and not _beside_a_login(text, lo, end):
        return None
    if one:
        example = _ACRONYM_RE.fullmatch(value) or _EXAMPLE_RE.search(_plain(text, lo - 80, lo) + " " + qualifier) or _EXAMPLE_RE.search(_plain(text, end, end + 30))
        if ends and not example:
            return Given(start, end, value, True)
        return Given(start, end, value, False) if ends or any(c in _SIGNS for c in value[1:-1]) else None
    if ends and (value.isdigit() or plausible_password(value) or _beside_a_login(text, lo, end)):
        return Given(start, end, value, False)
    return None
