"""url_credentials: a user name and password written in a URL, and secrets
passed as URL parameters.

``https://deploy:S3cret@staging.example.com/`` is how a link to a staging
server often carries its basic-auth login; ``git clone https://jdoe:<token>@``
how a token gets into a page. Nothing flagged either: the address came out
as an outgoing link, and the password with it.

The password is never kept. The finding shows the scheme, the user and the
host, the password as ``****`` and the first 8 hex digits of its SHA-256, so
the same password can be seen coming back elsewhere. ``mask_url_passwords``
does the same to every other category's findings (finalize_accum): the
password of a URL is masked wherever the URL shows up, as connection_strings
always masked its own.

A secret given as a parameter (``?access_token=``, ``&api_key=``,
``client_secret=``) is a finding too, its value masked in the finding
(elsewhere it stays as it was: only URL passwords are masked everywhere).
Bare ``key=``, ``token=``, ``code=`` are left out on purpose: mostly CSRF
tokens and application parameters. Signed storage URLs are cloud_buckets'
(they rank as leaks there). Placeholders (``user:password@``, ``${PASS}``,
``{API_KEY}``, ``ACCESS_TOKEN``) are not findings, nor is a key its vendor
means for the page (``pk.``, ``AIza``), which api_keys reads.
"""
from __future__ import annotations

import hashlib
import re
from urllib.parse import unquote

from .connstring_extract import ORACLE_RE, _mask_oracle, _mask_userinfo, _split_userinfo
from .helpers import json_unescaped, update_entity
from .registry import KEY, CategorySpec, Rule
from .secret_values import is_example, is_public

# Schemes whose URLs carry a login. Those of connection_strings (mysql, ftp,
# ldap, smtp...) are its own.
_SCHEMES = frozenset({"http", "https", "ws", "wss", "sftp", "ssh", "git", "svn", "svn+ssh", "rsync", "smb",
                      "imap", "imaps", "pop3", "pop3s", "webdav", "dav", "davs"})
# "://" then an authority holding an "@" before any "/": the only URLs with a
# login. Found from the literal, so a page of plain links costs one scan.
_AUTHORITY_AT_RE = re.compile(r"://[^\s\"'<>/@\\`]{1,300}@")
_SCHEME_BEFORE_RE = re.compile(r"([A-Za-z][A-Za-z0-9+.\-]{0,15})$")
_URL_END_RE = re.compile(r"[\s\"'<>`\\]")
_HOST_RE = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9.\-]{0,251}[A-Za-z0-9])?")
_TRAILING = ".,;:)]}"

_SECRET_PARAM_RE = re.compile(
    r"[?&](?:amp;)?(api[_\-]?key|apikey|access[_\-]?token|auth[_\-]?token|private[_\-]?token|client[_\-]?secret"
    r"|secret[_\-]?key|passw(?:or)?d|pwd|oauth[_\-]?token)=([^&\s\"'<>#]{8,256})",
    re.IGNORECASE,
)
# A placeholder, not a credential.
_PLACEHOLDER_SECRET_RE = re.compile(
    r"^(?:pass(?:word|wd)?|pwd|secret|changeme|token|key|test|demo|example|x{3,}|\*{3,}|\.{3,}|12345?6?"
    r"|(?:your|my)[_\-]?\w*|\w*(?:here|placeholder|example)\w*)$|[{}<>$]|%[sd(]",
    re.IGNORECASE,
)
_PLACEHOLDER_USERS = frozenset({"user", "username", "login", "name", "usr", "foo", "you", "yourname"})
# A weak password is still one: the examples of a documentation are judged on
# the other parameters only.
_PASSWORD_PARAMS = frozenset({"password", "passwd", "pwd"})
# Where a URL holding a parameter starts, looked for back from the parameter.
_URL_START_BACK = 600
_URL_DELIMS = " \t\r\n\"'<>`("
# How far a URL is read. Written one after the other without a space, a page
# of URLs is a single run of characters, and each URL of it was read to the
# end of the run: 208 s for 1 MB of "https://a:b@c.d/". The login is in the
# first few hundred characters, wherever the address ends.
_URL_MAX_CHARS = 2048


def _sha8(secret: str) -> str:
    return hashlib.sha256(secret.encode("utf-8")).hexdigest()[:8]


def _url_at(text: str, scheme_start: int, limit: int = _URL_MAX_CHARS) -> str:
    stop = min(len(text), scheme_start + limit)
    end = _URL_END_RE.search(text, scheme_start, stop)
    return text[scheme_start:end.start() if end else stop].rstrip(_TRAILING)


def _whole_logins(logins: list, i: int, start: int) -> int:
    """How much to read of the URL at ``start``, whose login is ``logins[i]``:
    _URL_MAX_CHARS, less when that would stop inside the login of another URL
    written after it without a space. That one is then read on its own, or
    its password would be left in clear."""
    stop = start + _URL_MAX_CHARS
    for later in logins[i + 1:i + 1 + _URL_MAX_CHARS]:
        if later.start() - 16 >= stop:
            break
        if later.end() > stop:
            return max(logins[i].end(), later.start() - 16) - start
    return _URL_MAX_CHARS


def credentials_in(text: str):
    """``(scheme, user, password, host, port)`` of every URL of ``text``
    that carries a login."""
    for m in _AUTHORITY_AT_RE.finditer(text):
        before = _SCHEME_BEFORE_RE.search(text, max(0, m.start() - 16), m.start())
        if before is None:
            continue
        scheme = before.group(1).lower()
        start = before.start()
        if scheme not in _SCHEMES or (start and (text[start - 1].isalnum() or text[start - 1] in "+.-")):
            continue
        url = _url_at(text, start)
        parts = _split_userinfo(url)
        if parts is None:
            continue
        _head, userinfo, after = parts
        user, colon, password = userinfo.partition(":")
        if not colon or not user or not password:
            continue
        # The URL a regular expression tests: /^https:\/\/[^:]+:[^@]+@host/.
        if any(c in user for c in "[]()^|*"):
            continue
        authority = re.split(r"[/?#]", after, maxsplit=1)[0]
        host, _, port = authority.partition(":")
        if not _HOST_RE.fullmatch(host) or (port and not port.isdigit()):
            continue
        if "." not in host and host.lower() != "localhost":
            continue
        clear = unquote(password)
        if user.lower() in _PLACEHOLDER_USERS or _PLACEHOLDER_SECRET_RE.search(clear):
            continue
        yield scheme, unquote(user), clear, host.lower(), port


def mask_url_passwords(text: str) -> str:
    """``text`` with the password of every URL login in it replaced by
    ``****``, user and host kept. Placeholders are masked too: masking a
    word that was no secret costs nothing."""
    if ":\\" in text:
        text = json_unescaped(text)   # "https:\/\/user:password@host"
    if "@" in text and "jdbc:oracle:" in text.lower():
        text = ORACLE_RE.sub(_mask_oracle, text)   # crm/password@db, without "://"
    if "@" not in text or "://" not in text:
        return text
    # `last`: what is already in `out`. `seen`: read, changed or not.
    out, last, seen = [], 0, 0
    logins = list(_AUTHORITY_AT_RE.finditer(text))
    for i, m in enumerate(logins):
        before = _SCHEME_BEFORE_RE.search(text, max(seen, m.start() - 16), m.start())
        if before is None:
            continue
        start = before.start()
        url = _url_at(text, start, _whole_logins(logins, i, start))
        head, sep, rest = url.partition("://")
        masked = head + sep + "://".join(_mask_userinfo(piece) for piece in rest.split("://"))
        seen = start + len(url)
        if masked != url:
            out.append(text[last:start])
            out.append(masked)
            last = seen
    if not out:
        return text
    out.append(text[last:])
    return "".join(out)


def mask_strings(value, depth: int = 0):
    """``value`` with every string in it (dict values, list items, nested)
    passed through mask_url_passwords. Returns ``value`` itself when nothing
    changed."""
    if isinstance(value, str):
        return mask_url_passwords(value)
    if depth >= 4:
        return value
    if isinstance(value, dict):
        for key, item in value.items():
            new = mask_strings(item, depth + 1)
            if new is not item:
                value[key] = new
        return value
    if isinstance(value, list):
        for i, item in enumerate(value):
            new = mask_strings(item, depth + 1)
            if new is not item:
                value[i] = new
    return value


def _url_around(text: str, start: int, end: int) -> str:
    lo = max(0, start - _URL_START_BACK)
    cut = max(text.rfind(d, lo, start) for d in _URL_DELIMS)
    most = min(len(text), end + _URL_MAX_CHARS)
    stop = _URL_END_RE.search(text, end, most)
    return text[cut + 1 if cut >= lo else lo:stop.start() if stop else most].rstrip(_TRAILING)


def extract_url_credentials(ctx) -> None:
    text = ctx.raw_text
    store = ctx.accum["url_credentials"]
    for scheme, user, password, host, port in credentials_in(text):
        value = f"{scheme}://{user}:****@{host}{':' + port if port else ''}"
        sha8 = _sha8(password)
        update_entity(store, f"{value}|{sha8}", ctx.month, {
            "value": value, "kind": "basic_auth", "scheme": scheme, "user": user, "host": host,
            "param": "", "secret_sha8": sha8,
        })
    for m in _SECRET_PARAM_RE.finditer(text):
        secret = unquote(m.group(2))
        if _PLACEHOLDER_SECRET_RE.search(secret) or len(set(secret)) < 4:
            continue
        # A key meant for the page (Mapbox pk., Stripe pk_, a browser AIza
        # key) is api_keys' lead; a JWT given as a token is still one here.
        if is_public(secret) and not secret.startswith("eyJ"):
            continue
        if m.group(1).lower() not in _PASSWORD_PARAMS and is_example(secret):
            continue
        url = _url_around(text, m.start(), m.end())
        masked = url.replace(m.group(2), "****")
        sha8 = _sha8(secret)
        host = ""
        if "://" in masked:
            host = re.split(r"[/?#:]", masked.split("://", 1)[1], maxsplit=1)[0].lower()
        update_entity(store, f"{masked}|{sha8}", ctx.month, {
            "value": masked, "kind": "query_secret", "scheme": masked.split("://", 1)[0].lower() if host else "",
            "user": "", "host": host, "param": m.group(1).lower(), "secret_sha8": sha8,
        })


CATEGORY = CategorySpec(
    name="url_credentials", level="LEAK", group="sensitive",
    label={"en": "Credentials in URLs", "fr": "Identifiants dans une URL"},
    description={
        "en": "Logins written in URLs (https://user:password@host) and secrets passed as URL parameters (access_token=, "
              "api_key=, client_secret=). The password is masked here and in every other category; its fingerprint "
              "tells when the same one comes back.",
        "fr": "Identifiants écrits dans des URL (https://utilisateur:motdepasse@hôte) et secrets passés en paramètre "
              "(access_token=, api_key=, client_secret=). Le mot de passe est masqué ici et dans toutes les autres "
              "catégories ; son empreinte montre quand le même revient.",
    },
    fields=(("value", KEY), ("kind", ""), ("scheme", ""), ("user", ""), ("host", ""), ("param", ""),
            ("secret_sha8", "")),
    value=("value",),
    extract=extract_url_credentials,
    rules=(
        Rule("LEAK", "{count} password(s) or token(s) written in URLs",
             "Anyone who read the page could log in: note the host and the period, and change the login if it is yours",
             key="leak.url_credentials"),
    ),
    run_first=True,
)
