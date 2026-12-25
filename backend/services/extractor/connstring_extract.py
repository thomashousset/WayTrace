# backend/services/extractor/connstring_extract.py
"""Connection string extraction from HTML content."""
from __future__ import annotations

import re
from urllib.parse import urlparse

from .patterns import CONNSTRING_RE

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


def mask_connection_strings(text: str) -> str:
    """*text* with the password of every connection string in it masked.

    For the categories that quote a piece of the page next to what they found
    (an HTML comment, the context of an internal address): the string that
    connection_strings shows masked must not be readable in clear one category
    further down.
    """
    return CONNSTRING_RE.sub(lambda m: _mask_password(m.group(0)), text)


def _is_local_no_creds(parsed) -> bool:
    host = (parsed.hostname or "").lower()
    return host in _LOCAL_HOSTS and not parsed.password and not parsed.username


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

        results.append({
            "type": proto,
            "value": _mask_password(raw),
            "has_credentials": has_credentials,
        })

    return results
