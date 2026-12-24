"""The credential an HTML comment holds, if it holds one.

``<!-- compte de test : admin / mdp : ... -->`` gives a password. ``<!-- mot
de passe oublié -->``, ``<!-- champ password: masqué en CSS -->`` and
``<!-- token: {{ csrf_token }} -->`` only name one: the word used to be
enough to rank them as leaks. A credential here is a word that announces it
and a value that reads as one, in one of four forms:

* ``mdp : Quercus75``, ``Mot de passe de la page : ...``, ``api_key = ...``;
* ``pass Bois2014!``, without a sign, when the value cannot be a word;
* ``identifiants prod : root / Tilleul!92``, a user and a password;
* a plain word or a short code (``mdp : tilleul``), when a login stands in
  the same comment.

The value is masked in what is kept of the comment.
"""
from __future__ import annotations

import re

from .secret_values import is_example, is_public, plausible_password, plausible_token, sha8

_PASSWORD_LABEL = (
    r"(?<![\w\"'=\-.?&])(?:mots?\s{1,3}de\s{1,3}passe|motdepasse|mdp|password|passwd|passwort|kennwort|pass|pwd"
    r"|contrase[nñ]a|senha|wachtwoord)(?![\w\"'\-(])")
_VALUE = r"([\"']?)([^\s\"'<>]{3,100})"
# The label may say what the password is for before its sign: "Mot de passe
# de la page : ...".
_LABELLED_RE = re.compile(_PASSWORD_LABEL + r"[^:=\n<>\"']{0,40}[:=]\s{0,4}" + _VALUE, re.IGNORECASE)
_UNSIGNED_RE = re.compile(_PASSWORD_LABEL + r"\s{1,3}" + _VALUE, re.IGNORECASE)
_PAIR_RE = re.compile(
    r"(?<![\w\"'=\-.?&])(?:identifiants?|logins?|credentials?|acc[eè]s|comptes?|accounts?|ftp|ssh|users?|utilisateurs?"
    r"|zugang(?:sdaten)?|accesos?|usuarios?|utenti|utente)(?![\w\"'\-(])[^:=\n<>\"']{0,40}[:=]\s{0,4}"
    r"([^\s/|,;:\"'<>]{2,64})\s{0,3}[/|]\s{0,3}()([^\s\"'<>]{3,100})", re.IGNORECASE)
_TOKEN_RE = re.compile(
    r"(?<![\w\"'=\-.?&])(?:api[_\-\s]?key|token|secret|cl[eé]\s{1,3}api|client[_\-]?secret|auth[_\-]?token|private[_\-]?key)"
    r"\s{0,4}[:=]\s{0,4}" + _VALUE, re.IGNORECASE)
_LOGIN_RE = re.compile(r"\b(?:login|user(?:name)?|utilisateur|identifiant|compte|account|admin|usuario|benutzer|utente)\b",
                       re.IGNORECASE)
_NEXT_WORD_RE = re.compile(r"\s{1,4}[^\W\d_]{2,}")
_TRAILING = ".,;:)]}"
# What stands after the sign without being a value.
_NOT_A_VALUE = frozenset("""
    required requis obligatoire optional optionnel facultatif hidden masque masqué cache caché field champ input form
    formulaire voir see cf todo reset forgot forgotten oublie oublié perdu lost error erreur invalid invalide minimum
    maximum min max link lien label button bouton begin debut début end fin start visible disabled desactive désactivé
    modal popup page block bloc section row column none vide empty yes non oui true false encrypted crypte crypté chiffre
    chiffré clear clair new nouveau old ancien same idem demander ask unknown inconnu
""".split())


def iter_comments(raw: str):
    """Where it starts and the text of each ``<!-- ... -->``, as
    ``<!--(.*?)-->`` found them.

    Two ``str.find`` instead of the regex: on a page that opens comments and
    never closes them, the regex read to the end of the page from each "<!--"
    (4.5 s for 64 KB). Without a "-->" left, no later comment can close either.
    """
    start = raw.find("<!--")
    while start != -1:
        end = raw.find("-->", start + 4)
        if end == -1:
            return
        yield start, raw[start + 4:end]
        start = raw.find("<!--", end + 3)


def _word_or_code(value: str) -> bool:
    if value.isdigit():
        return 4 <= len(value) <= 12
    return value.isalpha() and len(value) >= 4 and value.lower() not in _NOT_A_VALUE


def _password_at(comment: str, m: re.Match, sure_word: bool) -> tuple[int, int] | None:
    start = m.start(m.lastindex)
    value = m.group(m.lastindex).rstrip(_TRAILING)
    if is_example(value) or is_public(value):
        return None
    end = start + len(value)
    if plausible_password(value):
        # "password: css3 only for..." is caught by the list of technical
        # words; a value that cannot be a word is a value whatever follows.
        return start, end
    if any(c.isdigit() for c in value) and any(c.isalpha() for c in value) and plausible_password(value, True):
        return start, end
    if sure_word and _word_or_code(value) and not _NEXT_WORD_RE.match(comment, end):
        return start, end
    return None


def _spans(comment: str) -> list[tuple[int, int]]:
    """Where the credentials of the comment are."""
    login = _LOGIN_RE.search(comment) is not None
    spans: list[tuple[int, int]] = []
    for pattern, sure_word in ((_LABELLED_RE, login), (_UNSIGNED_RE, False), (_PAIR_RE, False)):
        for m in pattern.finditer(comment):
            span = _password_at(comment, m, sure_word)
            if span is not None:
                spans.append(span)
    for m in _TOKEN_RE.finditer(comment):
        value = m.group(2).rstrip(_TRAILING)
        if is_public(value):
            continue
        if plausible_token(value, 12) or (len(value) >= 8 and plausible_password(value) and not value.islower()):
            spans.append((m.start(2), m.start(2) + len(value)))
    return sorted(spans)


def credentials_of(comment: str) -> list[str]:
    return [comment[start:end] for start, end in _spans(comment)]


def read_comment(comment: str) -> tuple[str, str]:
    """``(comment, fingerprint)``: the comment with its credentials masked,
    and the fingerprint of the first one ("" when it holds none)."""
    spans = _spans(comment)
    if not spans:
        return comment, ""
    out, last = [], 0
    for start, end in spans:
        if start >= last:
            out += (comment[last:start], "****")
            last = end
    return "".join(out) + comment[last:], sha8(comment[spans[0][0]:spans[0][1]])
