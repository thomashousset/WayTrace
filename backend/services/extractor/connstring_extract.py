# backend/services/extractor/connstring_extract.py
"""Connection string extraction from HTML content: URLs (mysql://...) and the
"key=value;" strings of ADO.NET, OLE DB and ODBC.

The page of a documentation is full of them (postgres://user:password@
localhost/mydb, mongodb://...@mongodb0.example.com). Those are marked
(``sample``), and are not leaks: ``example`` for a reserved host or a
password nobody has, ``local`` for a login that only works on the machine
itself.
"""
from __future__ import annotations

import re
from urllib.parse import unquote, urlparse

from .patterns import CONNSTRING_RE
from .secret_values import is_example, is_placeholder

_TRAILING_PUNCT = re.compile(r"[.,;:'\")\]}>]+$")

# Credentials passed as parameters instead of in the user:password@ part:
# JDBC writes "?user=root&password=x" (MySQL, PostgreSQL) or
# ";user=sa;password=x" (SQL Server). No left boundary on purpose: it also
# covers sslpassword=, trustStorePassword=, db_pwd=, authToken=.
_PARAM_SECRET_RE = re.compile(
    r"(pass(?:word|wd)?|pwd|secret|token|api_?key|access_?key)=([^&;\s]+)",
    re.IGNORECASE,
)

_LOCAL_HOSTS = {"localhost", "127.0.0.1"}
_LOCAL_HOST_RE = re.compile(r"localhost|127\.\d{1,3}\.\d{1,3}\.\d{1,3}|::1|0\.0\.0\.0|\.|\(local(?:db)?\)|host\.docker\.internal",
                            re.IGNORECASE)
# Hosts reserved for documentation, and the names it gives to a server.
_EXAMPLE_HOST_RE = re.compile(
    r"(?:.{0,200}\.)?ex[ae]mple(?:\.(?:com|net|org|edu))?|.{1,200}\.(?:example|invalid|test)"
    r"|(?:my|your|votre|mon)[\w\-]{0,60}(?:\.[\w.\-]{1,100})?|host(?:name)?|server(?:name|_?address)?|db_?host|ip|address",
    re.IGNORECASE)
_NOBODY = frozenset({"anonymous", "ftp"})
_PLACEHOLDER_USERS = frozenset({"user", "username", "login", "name", "usr", "foo", "dbuser", "db_user", "myuser"})


def _strip_trailing(url: str) -> str:
    return _TRAILING_PUNCT.sub("", url)


def _userinfo_end(rest: str) -> int:
    """Where the ``user:password`` part of *rest* (a URL minus its
    ``scheme://``) ends: the index of its closing ``@``, -1 when there is none.

    It is the LAST ``@`` of the authority: a password may hold one
    (``root:p@ss@db``), and cutting at the first left the rest of the password
    in the masked value. A password written with a raw ``/``, ``?`` or ``#``
    pushes its ``@`` past what a URL parser calls the authority; when what
    follows the first colon is not a port, the userinfo is read up to the last
    ``@`` of the whole string instead (masking too much beats too little).
    """
    cut = len(rest)
    for stop in "/?#":
        i = rest.find(stop)
        if i != -1:
            cut = min(cut, i)
    at = rest.rfind("@", 0, cut)
    if at != -1:
        return at
    _host, colon, port = rest[:cut].partition(":")
    if not colon or not port or port.isdigit():
        return -1
    return rest.rfind("@")


def _split_userinfo(url: str) -> tuple[str, str, str] | None:
    """``(before, userinfo, after)`` around the ``user:password`` part of
    *url*, without its ``@``; None when the URL carries none."""
    scheme, sep, rest = url.partition("://")
    if not sep:
        return None
    at = _userinfo_end(rest)
    if at == -1:
        return None
    return scheme + sep, rest[:at], rest[at + 1:]


def _mask_userinfo(rest: str) -> str:
    at = _userinfo_end(rest)
    if at == -1:
        return rest
    user, colon, _password = rest[:at].partition(":")
    return f"{user}:****{rest[at:]}" if colon else rest


def _mask_password(url: str) -> str:
    """Replace every password of the URL with ``****``: the one of each
    ``user:password@`` part, and those passed as parameters."""
    head, sep, rest = url.partition("://")
    if sep:
        # One URL may carry another (a redirect, a replica list): each
        # "scheme://" opens an authority of its own.
        url = head + sep + "://".join(_mask_userinfo(piece) for piece in rest.split("://"))
    return _PARAM_SECRET_RE.sub(r"\1=****", url)


# Oracle's thin and OCI drivers write the login before the host, without
# "://": jdbc:oracle:thin:crm/password@db.example.com:1521:ORCL.
ORACLE_RE = re.compile(
    r"(?<![\w.\-])jdbc:oracle:(?:thin|oci8?):([A-Za-z0-9_$#.\-]{1,60})/([^\s\"'<>@/`]{1,120})@(?://)?"
    r"([A-Za-z0-9][A-Za-z0-9.\-]{0,252})([^\s\"'<>`]{0,200})", re.IGNORECASE)


def _mask_oracle(m: re.Match) -> str:
    return m.group(0)[:m.start(2) - m.start()] + "****" + m.group(0)[m.end(2) - m.start():]


def mask_connection_strings(text: str) -> str:
    """*text* with the password of every connection string in it masked.

    For the categories that quote a piece of the page next to what they found
    (an HTML comment, the context of an internal address): the string that
    connection_strings shows masked must not be readable in clear one category
    further down.
    """
    text = CONNSTRING_RE.sub(lambda m: _mask_password(m.group(0)), text)
    return ORACLE_RE.sub(_mask_oracle, text)


def _is_local_no_creds(parsed) -> bool:
    host = (parsed.hostname or "").lower()
    return host in _LOCAL_HOSTS and not parsed.password and not parsed.username


def _sample(host: str, user: str, passwords: list[str]) -> str:
    """"example", "local" or "": whether the string is one of a
    documentation, or opens only on the machine itself."""
    if _EXAMPLE_HOST_RE.fullmatch(host):
        return "example"
    if not passwords:
        return "example" if user.lower() in _NOBODY else ""
    local = _LOCAL_HOST_RE.fullmatch(host) is not None
    if local or "." not in host or user.lower() in _PLACEHOLDER_USERS:
        # A host of the documentation's own network ("db", "rabbitmq"):
        # postgres:postgres, guest:guest, root:s3cret are what it is
        # installed with.
        if all(is_example(p) or p.lower() == user.lower() for p in passwords):
            return "example"
    elif all(is_placeholder(p) for p in passwords):
        # A real host: only a word that stands for a password makes it one.
        return "example"
    return "local" if local else ""


def _host_of(url: str) -> str:
    """The host of a URL, whatever its password holds."""
    parts = _split_userinfo(url)
    authority = parts[2] if parts is not None else url.partition("://")[2]
    return re.split(r"[/?#;,]", authority, maxsplit=1)[0].rsplit(":", 1)[0].strip("[]")


def _passwords_of(url: str) -> tuple[str, list[str]]:
    user, found = "", []
    parts = _split_userinfo(url)
    if parts is not None:
        user, colon, password = parts[1].partition(":")
        if colon:
            found.append(unquote(password))
    return unquote(user), found + [m.group(2) for m in _PARAM_SECRET_RE.finditer(url)]


# "Data Source=SQL01;Initial Catalog=crm;User ID=sa;Password=...": what the
# keys of such a string say, and where the text that holds it ends.
_KEYED_START_RE = re.compile(
    r"(?<![\w.\-])(?:data source|server|provider|driver|network address|addr(?:ess)?)\s{0,3}=", re.IGNORECASE)
_KEYED_END_RE = re.compile(r"[\"'`<>\r\n&]")
_KEYED_MAX = 600
_KEYED_BACK = 200
_SERVER_KEYS = frozenset({"data source", "server", "address", "addr", "network address"})
_CATALOG_KEYS = frozenset({"initial catalog", "database", "attachdbfilename"})
_USER_KEYS = frozenset({"user id", "uid", "user", "username", "user name"})
_PASSWORD_KEYS = frozenset({"password", "pwd"})
_TRUSTED_KEYS = frozenset({"integrated security", "trusted_connection"})
_LEADING_KEYS = _CATALOG_KEYS | _USER_KEYS | _PASSWORD_KEYS | _TRUSTED_KEYS


def _keyed_start(html: str, start: int, floor: int) -> int:
    """Where the string really starts, when the login is written before the
    server ("User ID=sa;Password=...;Data Source=SQL01")."""
    floor = max(floor, start - _KEYED_BACK, 0)
    for stop in _KEYED_END_RE.finditer(html, floor, start):
        floor = stop.end()
    before = html[floor:start].rstrip()
    while before.endswith(";"):
        part = before[:-1].rpartition(";")[2]
        name, equals, _value = part.partition("=")
        words = name.lower().split()
        key = next((k for k in (" ".join(words[-2:]), " ".join(words[-1:])) if k in _LEADING_KEYS), "")
        if not equals or not key:
            break
        keep = len(part) - part.lower().find(key.split()[0])
        before = before[:-1 - keep]
        start = floor + len(before)
        before = before.rstrip()
    return start


def _keyed_strings(html: str):
    """Each "key=value;" connection string: its finding, the password masked."""
    done = -1
    for start in _KEYED_START_RE.finditer(html):
        if start.start() < done:
            continue
        end = _KEYED_END_RE.search(html, start.end(), start.start() + _KEYED_MAX)
        run = html[start.start():end.start() if end else start.start() + _KEYED_MAX]
        if ";" not in run and html[start.start() - 1:start.start()] != ";":
            continue
        run = html[_keyed_start(html, start.start(), done):start.start()] + run
        fields: dict[str, str] = {}
        shown: list[str] = []
        for part in run.split(";"):
            name, equals, value = part.partition("=")
            key = " ".join(name.lower().split())
            if not equals or not key or len(key) > 40:
                break
            value = value.strip()
            if key in _PASSWORD_KEYS:
                value = value.split(None, 1)[0] if value else ""
            fields.setdefault(key, value)
            shown.append(f"{name.strip()}={'****' if key in _PASSWORD_KEYS and value else value[:120]}")
        server = next((fields[k] for k in _SERVER_KEYS if fields.get(k)), "")
        password = next((fields[k] for k in _PASSWORD_KEYS if fields.get(k)), "")
        user = next((fields[k] for k in _USER_KEYS if fields.get(k)), "")
        if not server or not (password or fields.keys() & _TRUSTED_KEYS or (user and fields.keys() & _CATALOG_KEYS)):
            continue
        done = end.start() if end else start.start() + _KEYED_MAX
        found = {
            "type": "oledb" if "provider" in fields else "odbc" if "driver" in fields else "ado.net",
            "value": ";".join(shown),
            "has_credentials": bool(password),
        }
        # "tcp:sql01,1433", "SQL01\\SQLEXPRESS": the host alone.
        host = re.split(r"[,\\]", server.removeprefix("tcp:"), maxsplit=1)[0]
        sample = _sample(host, user, [password]) if password else ""
        if sample:
            found["sample"] = sample
        yield found


def extract_connection_strings(html: str) -> list[dict]:
    seen_raw: set[str] = set()
    results: list[dict] = []

    for match in CONNSTRING_RE.finditer(html):
        raw = _strip_trailing(match.group(0))

        if raw in seen_raw:
            continue
        seen_raw.add(raw)

        try:
            parsed = urlparse(raw)
        except ValueError:
            continue

        param_secret = _PARAM_SECRET_RE.search(raw) is not None
        if _is_local_no_creds(parsed) and not param_secret:
            continue

        has_credentials = bool(
            parsed.username or parsed.password
            or _split_userinfo(raw) is not None
            or param_secret
        )
        proto = parsed.scheme.lower()

        found = {
            "type": proto,
            "value": _mask_password(raw),
            "has_credentials": has_credentials,
        }
        if has_credentials:
            sample = _sample(_host_of(raw), *_passwords_of(raw))
            if sample:
                found["sample"] = sample
        results.append(found)

    for m in ORACLE_RE.finditer(html):
        raw = _strip_trailing(m.group(0))
        if raw in seen_raw:
            continue
        seen_raw.add(raw)
        found = {"type": "oracle", "value": _strip_trailing(_mask_oracle(m)), "has_credentials": True}
        sample = _sample(m.group(3).lower(), m.group(1), [m.group(2)])
        if sample:
            found["sample"] = sample
        results.append(found)

    results.extend(_keyed_strings(html))
    return results
