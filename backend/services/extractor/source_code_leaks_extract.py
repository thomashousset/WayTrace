"""source_code_leaks: server code a misconfigured server sent as it is.

When the PHP module is off during a migration, or an ``.inc`` file is served
as text, the server returns the source instead of running it, and the Wayback
Machine keeps it: database passwords, include paths, data source names. The
live site was fixed long ago; the archive was not. Read here: PHP, classic ASP
and ASP.NET directives, JSP, ColdFusion tags and server-side includes left
unprocessed.

Code shown on purpose is not a leak: a tutorial escapes it (``&lt;?php``,
which never matches), and code inside ``<textarea>``, ``<xmp>``,
``<script>``, ``<style>``, ``<pre>``, ``<code>`` or ``<blockquote>`` is
skipped: a browser shows ``<%`` as it is, so a tutorial need not escape it. A short ``<?`` tag counts only with a
code token after it, so ``<?xml`` and prose do not. A literal assigned to a
variable named like a password is masked in the snippet kept.
"""
from __future__ import annotations

import bisect
import re

from . import prefilter
from .helpers import update_entity
from .registry import KEY, CategorySpec, Rule

# Where code is shown on purpose: the content of these elements is skipped.
_RAW_ELEMENTS = ("textarea", "xmp", "script", "style", "pre", "code", "blockquote")
# How much code after an opening tag is read, at most.
_MAX_CODE = 2000
_SNIPPET = 300

_PHP_OPEN_RE = re.compile(r"<\?(?:php\b|=|\s)", re.IGNORECASE)
# One token PHP has and prose does not.
_PHP_TOKEN_RE = re.compile(
    r"\$[A-Za-z_]\w{0,60}\s{0,10}(?:=|\[|->)|\b(?:include|require)(?:_once)?\s{0,10}\(?\s{0,10}['\"$]"
    r"|\b(?:mysqli?_(?:connect|query)|new\s{1,10}PDO|define\s{0,10}\(|\$_(?:GET|POST|SERVER|SESSION|COOKIE|REQUEST)\b)"
    r"|\becho\s{1,10}[$'\"]"
)
_PHP_INCLUDE_RE = re.compile(r"\b(?:include|require)(?:_once)?\s{0,10}\(?\s{0,10}['\"]([^'\"\s]{1,200})['\"]")
# A literal given to something named like a secret: "$db_pass = '...'",
# "define('DB_PASSWORD', '...')", the password argument of a connection.
_SECRET_NAME = r"[\w\-]*(?:pass|pwd|secret|token|api_?key|apikey)[\w\-]*"
_ASSIGNED_SECRET_RE = re.compile(
    r"(\$" + _SECRET_NAME + r"\s*=\s*)(['\"])([^'\"\n]{1,200})\2"
    r"|(\bdefine\s*\(\s*['\"]" + _SECRET_NAME + r"['\"]\s*,\s*)(['\"])([^'\"\n]{1,200})\5"
    r"|(\b(?:mysqli?_connect|mysql_pconnect)\s*\(\s*['\"][^'\"\n]{0,120}['\"]\s*,\s*['\"][^'\"\n]{0,120}['\"]\s*,\s*)(['\"])([^'\"\n]{1,200})\8"
    r"|(\bnew\s+PDO\s*\(\s*['\"][^'\"\n]{0,300}['\"]\s*,\s*['\"][^'\"\n]{0,120}['\"]\s*,\s*)(['\"])([^'\"\n]{1,200})\11",
    re.IGNORECASE,
)

_ASP_DIRECTIVE_RE = re.compile(r"<%@\s*(?:Language\s*=|Page\b|Import\b|Control\b|Master\b|page\b|taglib\b|include\b)",
                               re.IGNORECASE)
_JSP_DIRECTIVE_MARKS = ("taglib", "contenttype=", "pageencoding=", 'import="java', "import='java", 'language="java"')
_ASP_BLOCK_RE = re.compile(
    r"<%[^%]{0,400}?\b(?:Response\.Write|Server\.(?:CreateObject|MapPath)|Request\.(?:QueryString|Form)\b"
    r"|Dim\s+\w+|Set\s+\w+\s*=\s*Server\.)",
    re.IGNORECASE,
)
_JSP_ACTION_RE = re.compile(r"<jsp:(?:include|useBean|forward|setProperty|getProperty)\b", re.IGNORECASE)
_CFML_RE = re.compile(r"<cf(query|set|include|output|mail|file|http|ldap|storedproc|location)\b([^<>]{0,300})>",
                      re.IGNORECASE)
_CF_DATASOURCE_RE = re.compile(r"\bdatasource\s*=\s*[\"']([^\"'<>]{1,80})[\"']", re.IGNORECASE)
_SSI_RE = re.compile(
    r"<!--#\s*(include|exec|echo|config|fsize|flastmod)\s+(virtual|file|cmd|cgi|var|timefmt)\s*=\s*"
    r"\"([^\"]{1,200})\"\s*-->",
    re.IGNORECASE,
)
_SPACES_RE = re.compile(r"\s+")


def _raw_spans(text: str) -> list[tuple[int, int]]:
    """``(start, end)`` of the content of every element that shows code on
    purpose. Two ``str.find`` per element: a regex with a lazy run and a
    back-reference read to the end of the page from each unclosed tag."""
    low = prefilter.lowered(text)
    if len(low) != len(text):
        low = text.lower() if len(text.lower()) == len(text) else text
    spans: list[tuple[int, int]] = []
    for name in _RAW_ELEMENTS:
        opening, closing = f"<{name}", f"</{name}"
        i = low.find(opening)
        while i != -1:
            after = i + len(opening)
            if after < len(low) and (low[after].isalnum() or low[after] in "-_"):
                i = low.find(opening, after)
                continue
            end = low.find(closing, after)
            if end == -1:
                spans.append((i, len(text)))
                break
            spans.append((i, end))
            i = low.find(opening, end)
    # One span per passage: a <code> in a <pre> would hide the <pre> from _inside.
    merged: list[tuple[int, int]] = []
    for start, end in sorted(spans):
        if merged and start < merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def _inside(spans: list[tuple[int, int]], starts: list[int], pos: int) -> bool:
    k = bisect.bisect_right(starts, pos) - 1
    return k >= 0 and spans[k][0] < pos < spans[k][1]


def _masked(code: str) -> tuple[str, bool]:
    found = False

    def repl(m: re.Match) -> str:
        nonlocal found
        found = True
        for head in (1, 4, 7, 10):
            if m.group(head) is not None:
                quote = m.group(head + 1)
                return f"{m.group(head)}{quote}****{quote}"
        return m.group(0)  # pragma: no cover - one of the four always matched

    return _ASSIGNED_SECRET_RE.sub(repl, code), found


def _snippet(code: str) -> str:
    return _SPACES_RE.sub(" ", code).strip()[:_SNIPPET]


def _record(ctx, language: str, snippet: str, extra: dict) -> None:
    value = f"{language}: {snippet[:120]}"
    update_entity(ctx.accum["source_code_leaks"], value, ctx.month,
                  {"value": value, "language": language, "snippet": snippet, **extra})


def extract_source_code_leaks(ctx) -> None:
    text = ctx.raw_text
    spans = _raw_spans(text)
    starts = [s for s, _ in spans]

    for m in _PHP_OPEN_RE.finditer(text):
        if _inside(spans, starts, m.start()):
            continue
        end = text.find("?>", m.end(), m.end() + _MAX_CODE)
        code = text[m.end():end if end != -1 else m.end() + _MAX_CODE]
        if not _PHP_TOKEN_RE.search(code):
            continue
        masked, secret = _masked(code)
        includes = list(dict.fromkeys(_PHP_INCLUDE_RE.findall(code)))[:10]
        _record(ctx, "php", _snippet(masked), {"has_credentials": secret, "included_files": includes})

    for m in _ASP_DIRECTIVE_RE.finditer(text):
        if _inside(spans, starts, m.start()):
            continue
        end = text.find("%>", m.end(), m.end() + 300)
        if end == -1:
            continue
        directive = text[m.start():end + 2]
        low = directive.lower()
        language = "jsp" if any(mark in low for mark in _JSP_DIRECTIVE_MARKS) else "asp"
        _record(ctx, language, _snippet(directive), {"has_credentials": False})
    for m in _ASP_BLOCK_RE.finditer(text):
        if _inside(spans, starts, m.start()):
            continue
        end = text.find("%>", m.start(), m.start() + _MAX_CODE)
        code = text[m.start():end + 2 if end != -1 else m.start() + _MAX_CODE]
        masked, secret = _masked(code)
        _record(ctx, "asp", _snippet(masked), {"has_credentials": secret})
    for m in _JSP_ACTION_RE.finditer(text):
        if _inside(spans, starts, m.start()):
            continue
        end = text.find(">", m.end(), m.end() + 300)
        _record(ctx, "jsp", _snippet(text[m.start():end + 1 if end != -1 else m.end()]), {"has_credentials": False})

    for m in _CFML_RE.finditer(text):
        if _inside(spans, starts, m.start()):
            continue
        datasource = _CF_DATASOURCE_RE.search(m.group(2))
        masked, secret = _masked(m.group(0))
        extra = {"has_credentials": secret or "password=" in m.group(2).lower()}
        if datasource:
            extra["datasource"] = datasource.group(1)
        _record(ctx, "cfml", _snippet(masked), extra)

    for m in _SSI_RE.finditer(text):
        if _inside(spans, starts, m.start()):
            continue
        directive = m.group(1).lower()
        _record(ctx, "ssi", f"{directive} {m.group(2).lower()}=\"{m.group(3)}\"",
                {"has_credentials": False, "ssi_directive": directive, "ssi_target": m.group(3)})


def _is_leak(item: dict) -> bool:
    # A server-side include names a file, not a secret; an exec runs a command.
    return item.get("language") != "ssi" or item.get("ssi_directive") == "exec"


CATEGORY = CategorySpec(
    name="source_code_leaks", level="LEAK", group="sensitive",
    label={"en": "Unprocessed server code", "fr": "Code serveur non exécuté"},
    description={
        "en": "Server code the archived page shows instead of running it (PHP, ASP, JSP, ColdFusion, server-side includes): "
              "database credentials, include paths, data sources. Passwords assigned in the code are masked.",
        "fr": "Code serveur que la page archivée affiche au lieu de l'exécuter (PHP, ASP, JSP, ColdFusion, inclusions côté "
              "serveur) : identifiants de base, chemins d'inclusion, sources de données. Les mots de passe affectés dans "
              "le code sont masqués.",
    },
    fields=(("value", KEY), ("language", ""), ("snippet", ""), ("has_credentials", False)),
    value=("value",),
    extract=extract_source_code_leaks,
    rules=(
        Rule("LEAK", "{count} block(s) of server code served unprocessed",
             "The server sent its source instead of running it: the archived copy shows its credentials, paths "
             "and data sources", where=_is_leak,
             key="leak.source_code_leaks"),
        Rule("PIVOT", "{count} server-side include(s) left unprocessed",
             "Each names a file on the server; its path shows the layout of the site",
             where=lambda item: not _is_leak(item), key="pivot.source_code_leaks.includes"),
    ),
    run_first=True,
    other_fields="`included_files`, `datasource`, `ssi_directive`, `ssi_target`",
)
