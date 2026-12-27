"""assigned_secrets: a password or a secret the page gives next to its name.

api_keys knows the formats of the vendors; most secrets have none. What tells
them is what they are given to: ``"JWT_SECRET":"..."`` in the state of a
Next.js page, ``consumerSecret:"cs_..."`` in a script, ``DB_PASSWORD`` in the
environment table of a Laravel, Symfony or phpinfo() page, the third argument
of ``PDO->__construct(...)`` in a stack trace, an ``Authorization: Basic``
header, which is a user and a password in base64. Those given without quotes,
in a configuration file, a print_r or a sentence, are read by clear_secrets.py.

The name is read as words: ``clientSecret`` and ``smtp_pass`` announce a
secret, ``passwordMinLength``, ``resetPassword``, ``secretariat`` and
``csrf_secret_field`` do not. Then the value must read as one
(secret_values.py): labels, templates and the examples of a documentation are
not findings.

The secret is never kept. A finding shows its name and ``****``, and the
first 8 hex digits of its SHA-256, so the same one can be seen coming back.
``mask_secrets`` hides the same values in what other categories quote of the
page (a comment, an error message).
"""
from __future__ import annotations

import base64
import binascii
import html as _html
import re
from typing import Iterator, NamedTuple

from . import clear_secrets, prefilter
from .connstring_extract import mask_connection_strings
from .helpers import update_entity
from .registry import KEY, CategorySpec, Rule
from .secret_values import is_example, is_public, plausible_password, plausible_token, sha8


class Secret(NamedTuple):
    start: int      # where the secret itself is in the text
    end: int
    kind: str       # assigned, environment, dump, setting, text, basic_auth, call_argument
    name: str
    user: str
    shown: str      # the finding, the secret masked
    secret: str
    sure: bool = True   # False: masked where the page is quoted, not a finding


# As long as a password somebody typed: masked wherever it stands on the page,
# a shorter one would take ordinary words with it.
SHORTEST = 5


# --- the name --------------------------------------------------------------

# The word that announces a secret, inside a longer name or alone. Three
# patterns, not one: each begins on few enough literals for the pre-filter to
# jump from one occurrence to the next, ten times faster on a large page.
_ANCHOR_RES = (
    re.compile(r"secret|passwort|passw(?:or)?d|pass|pwd|mdp|motdepasse", re.IGNORECASE),
    re.compile(r"(?:private|encryption|signing)[_\-]?key", re.IGNORECASE),
    re.compile(r"auth[_\-]?token|app[_\-]?key", re.IGNORECASE),
)
_NAME_CHARS = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-")
_MAX_NAME_SIDE = 40
_NAME_TAIL_RE = re.compile(r"[\w\-]{0,40}")
_NAME_WORDS_RE = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+")
_PASSWORD_WORDS = ("pass", "pwd", "mdp", "motdepasse")
# After the word, a name that still names the secret itself: secretAccessKey,
# secret_key_base, DB_PASSWORD_PROD. Anything else names something about it
# (a rule, a label, a field, an address).
_TAIL_WORDS = frozenset("""
    value key access base b64 base64 hash encrypted clear plain prod production live dev staging preprod test
    db sql mysql ftp smtp ldap mail api admin user root
""".split())
# Before it, words that make it a form, a rule or a sentence.
_HEAD_WORDS = frozenset("""
    csrf xsrf nonce form captcha recaptcha turnstile reset forgot forgotten lost confirm confirmation confirmed new old
    current repeat retype verify check min max has is show hide toggle no enable disable require required allow public
    question label error invalid wrong bad input field txt lbl btn placeholder msg message button title text hint help
    strength valid validate change update request send save remember enter set get on handle use with without theme
    postmessage oembed embed
""".split())
# The names that are also the words of a sentence.
_BARE = frozenset(("password", "passwd", "passwort", "pass", "pwd", "mdp", "motdepasse"))
# "dbpass", "ftppwd": these run together with the word; "bypass" does not.
_SHORT_WORD_HEADS = ("db", "ftp", "smtp", "sql", "bdd", "user", "admin", "ldap", "mail", "root", "my", "the")


def _name_at(text: str, start: int, end: int) -> tuple[str, int, int] | None:
    """The whole name around the anchor found at ``start:end`` and where it
    stands, or None when the name announces no secret."""
    lo = start
    floor = max(0, start - _MAX_NAME_SIDE)
    while lo > floor and text[lo - 1] in _NAME_CHARS:
        lo -= 1
    hi = _NAME_TAIL_RE.match(text, end).end()
    head, word, tail = text[lo:start], text[start:end], text[end:hi]
    # "secretariat", "passwords", "password_hint": the tail starts a word of
    # its own, one that is known, or the name is another word.
    if tail and tail[0].isalpha() and tail[0].isupper() == word[-1].isupper():
        return None
    low = word.lower()
    if head and head[-1].isalpha() and word[0].isupper() == head[-1].isupper():
        # Run together: clientsecret, dbpass, but not bypass nor compass.
        if low in ("pass", "pwd", "mdp") and not head.lower().endswith(_SHORT_WORD_HEADS):
            return None
    if any(w.lower() not in _TAIL_WORDS and not w.isdigit() for w in _NAME_WORDS_RE.findall(tail)):
        return None
    if any(w.lower() in _HEAD_WORDS for w in _NAME_WORDS_RE.findall(head)):
        return None
    return text[lo:hi].strip("-"), lo, hi


def secret_in(name: str, value: str) -> bool:
    """Whether a field of that name, holding that value, holds a secret."""
    return any(_name_at(name, *m.span()) is not None for pattern in _ANCHOR_RES for m in pattern.finditer(name)) \
        and _plausible(name, value, True)


# A capital or a digit next to a character no identifier holds.
_TYPED_RE = re.compile(r"[A-Z0-9][!@#$%^&*+=?~€£§]|[!@#$%^&*+=?~€£§][A-Z0-9]")


def _is_password_name(name: str) -> bool:
    low = name.lower()
    return any(w in low for w in _PASSWORD_WORDS)


def _plausible(name: str, value: str, sure: bool) -> bool:
    if is_public(value):
        return False
    flat = name.lower().replace("_", "").replace("-", "")
    if flat.endswith("appkey"):
        # A Pusher or Firebase "appKey" is public; Laravel's APP_KEY is not,
        # and says so.
        return value.startswith("base64:") and plausible_token(value[7:], 32)
    if flat.endswith("authtoken"):
        return plausible_token(value, 20)
    if _is_password_name(name):
        return plausible_password(value, sure) or plausible_token(value)
    if plausible_token(value):
        return True
    # A secret typed by hand: "Acme2019!". Ten hexadecimal digits are not one
    # (the "secret" of a Flickr photo).
    return len(value) >= 8 and plausible_password(value, sure) and (sure or bool(_TYPED_RE.search(value)))


# --- the value -------------------------------------------------------------

# name: "value", "name":"value", 'name' => 'value', \"name\":\"value\",
# define('NAME', 'value').
_ASSIGNED_RE = re.compile(
    r"(?:\\?[\"']|&quot;|\]){0,3}\s{0,8}(=>|[:=,])\s{0,8}(\\?[\"'`]|&quot;)"
    r"((?:&(?!quot;)|[^\"'`\s<>\\&]){4,400})\2")
# NAME=value, in an .env file or a command.
_ENV_LINE_RE = re.compile(r"(?:=|:\s)([^\s\"'<>&;,`\\]{4,400})(?![^\s\"'<>;,`&])")
_ENV_NAME_RE = re.compile(r"[A-Z][A-Z0-9]{0,30}(?:_[A-Z0-9]{1,30}){0,8}")
# <add key="NAME" value="value"/>, in a configuration file, and the field of a
# form sent filled in.
_XML_VALUE_RE = re.compile(r"[\"']\s{1,8}value\s{0,3}=\s{0,3}([\"'])([^\"'\s<>]{4,400})\1", re.IGNORECASE)
_XML_NAME_RE = re.compile(r"<(?:add|param|property|setting|entry|env|input)\s[^<>]{0,120}[\"']$", re.IGNORECASE)
# <td>NAME</td><td>"value"</td>: the end of the cell that holds the name...
_CELL_END_RE = re.compile(r"(?:[\"'\]]|&quot;|&#0?39;){0,3}\s{0,20}(?=</(?:td|th|dt|span|b|strong|pre|code)>)", re.IGNORECASE)
# ... then tags, spaces and an opening quote, up to the text of the next one.
_CELL_SKIP_RE = re.compile(r"\s{1,60}|<(/?)([a-z][a-z0-9]{0,15})[^<>]{0,300}>|&quot;|&#0?39;|\"|'", re.IGNORECASE)
# Possessive: nothing the value can hold is what must follow it, so giving
# characters back never finds more, and cost 8 ms on 500 "&" in a row.
_CELL_VALUE_RE = re.compile(r"((?:&(?!quot;|#0?39;|nbsp;)|[^<>\"'\s&]){4,400}+)\s{0,20}(?=<|\"|'|&quot;|&#0?39;)")
_CELLS = frozenset(("td", "th", "dd", "tr"))
_MAX_CELL_STEPS = 24

# The class names a build gives a style: Next.js' CSS Modules
# ("Status_pass__9xK2a") and Vite's ("_pass_12d9k_7"). {pass:"..."} is then
# the table of a stylesheet, not a login.
_CSS_CLASS_RE = re.compile(
    r"[A-Za-z][\w-]{0,60}_(?:secret|pass|password|pwd)__[A-Za-z0-9+_-]{5,8}|_(?:secret|pass|password|pwd)_[A-Za-z0-9]{5}_\d{1,4}")
# "pass" alone is also a ticket, a state, a step: a password when a user or a
# server is given next to it.
_LOGIN_NEAR_RE = re.compile(
    r"(?<![A-Za-z])(?:user(?:name)?|login|host(?:name)?|server|smtp|imap|pop3?|ftp|e?mail|db|database|account|auth)"
    r"(?![a-z])", re.IGNORECASE)
_LOGIN_NEAR = 200

_BASIC_RE = re.compile(
    r"\b[Bb]asic(?:\s|[\"'`+]|%20){1,12}([A-Za-z0-9+/]{8,400}={0,2})(?![A-Za-z0-9+/=])")
# The key of an Azure storage account (64 bytes) or of a Service Bus, Event Hub
# or IoT Hub policy (32 bytes), in base64, as its connection string writes it:
# "...;AccountKey=...==;EndpointSuffix=...", or as a setting.
_AZURE_KEY_RE = re.compile(
    r"(?<![A-Za-z0-9_])((?:Account|SharedAccess)Key)(?:\s{0,3}=\s{0,3}|[\"']?\s{0,3}[:=]\s{0,3}[\"'])"
    r"([A-Za-z0-9+/]{86}==|[A-Za-z0-9+/]{43}=)(?![A-Za-z0-9+/=])", re.IGNORECASE)
_BTOA_RE = re.compile(r"\bbtoa\(\s{0,3}([\"'`])([^\"'`:\s]{1,64}):([^\"'`\s]{1,128})\1\s{0,3}\)")

# A connection opened with its password in the arguments, as a stack trace
# prints it. The parenthesis touches the name: the pre-filter then knows most
# of these by a whole word ("connect", "construct") and reads the page once.
_CALL_RE = re.compile(
    r"\b(?:PDO(?:->|-&gt;|::)__construct|mysqli(?:->|-&gt;|::)(?:__construct|real_connect|mysqli)|mysqli_real_connect"
    r"|mysqli?_p?connect|new (?:PDO|mysqli)|ftp_login|ldap_bind|imap_open|ssh2_auth_password"
    r"|preauthorizeBasic)\(")
_CALL_ARG_RE = re.compile(
    r"\s{0,8}(?:(?:'|&#0?39;)((?:(?!&#0?39;)[^'\n<>]){0,200})(?:'|&#0?39;)|(?:\"|&quot;)((?:(?!&quot;)[^\"\n<>]){0,200})(?:\"|&quot;)"
    r"|([^,'\"\n<>]{1,80}?))\s{0,8}(,|\))")
# The password is the third text argument, or the second after a connection.
_AFTER_A_CONNECTION = ("ftp_login", "ldap_bind", "ssh2_auth_password")


def _cell_value(text: str, pos: int) -> re.Match | None:
    """The text of the cell after the one that ends at ``pos``."""
    opened = False
    for _ in range(_MAX_CELL_STEPS):
        step = _CELL_SKIP_RE.match(text, pos)
        if step is None:
            return _CELL_VALUE_RE.match(text, pos) if opened else None
        tag = (step.group(2) or "").lower()
        if tag:
            if tag in _CELLS and opened:
                return None     # the cell is empty: this is the next one
            opened = opened or not step.group(1)
        pos = step.end()
    return None


def _in_clear(page: clear_secrets.Page, lo: int, hi: int, name: str, env: bool) -> tuple[str, clear_secrets.Given] | None:
    """The secret given to that name without quotes (clear_secrets.py)."""
    def judge(value: str, sure: bool) -> bool:
        return _plausible(name, value, sure)
    given = clear_secrets.dumped(page, hi, judge, env)
    if given is not None:
        return "dump", given
    if name.lower() in _BARE:
        given = clear_secrets.said(page, lo, hi)
        if given is None:
            return None
        return ("setting" if clear_secrets.is_a_line(page.text, hi, given.start) else "text"), given
    given = clear_secrets.setting(page, lo, hi, judge, _is_password_name(name))
    return ("setting", given) if given is not None else None


def _assigned(text: str) -> Iterator[Secret]:
    done = -1
    page = clear_secrets.Page(text)
    for start, end in sorted(m.span() for pattern in _ANCHOR_RES for m in pattern.finditer(text)):
        if start < done:
            continue
        named = _name_at(text, start, end)
        if named is None:
            words = clear_secrets.label(text, start, end)
            given = clear_secrets.said(page, *words) if words is not None else None
            if given is not None:
                done = given.end
                name = " ".join(_html.unescape(text[words[0]:words[1]]).split())
                yield Secret(given.start, given.end, "text", name, "", f"{name}: ****", given.secret, given.sure)
            continue
        name, lo, hi = named
        env = _ENV_NAME_RE.fullmatch(name) is not None and name not in ("PASS", "SECRET")
        kind = "assigned"
        value = _ASSIGNED_RE.match(text, hi)
        group = 3
        if value is not None and value.group(1) == "," and not env:
            continue        # ['login','password','...'] is a list of names
        if value is None and env and text[lo - 1:lo] not in ("?", "&", "$"):
            value, group, kind = _ENV_LINE_RE.match(text, hi), 1, "environment"
            if value is None:
                cell = _CELL_END_RE.match(text, hi)
                value = _cell_value(text, cell.end()) if cell is not None else None
        if value is None and _XML_NAME_RE.search(text, max(0, lo - 140), lo):
            value, group = _XML_VALUE_RE.match(text, hi), 2
        if value is None:
            clear = _in_clear(page, lo, hi, name, env)
            if clear is not None:
                kind, given = clear
                done = given.end
                shown = f"{name}: ****" if kind == "text" else f"{name}=****"
                yield Secret(given.start, given.end, kind, name, "", shown, given.secret, given.sure)
            continue
        raw = value.group(group)
        secret = _html.unescape(raw).rstrip(".,;") if kind == "environment" else _html.unescape(raw)
        if kind == "assigned" and not env and (
                _CSS_CLASS_RE.fullmatch(secret) or name.lower() == "pass" and text[lo - 1:lo] != "$"
                and not _LOGIN_NEAR_RE.search(text, max(0, lo - _LOGIN_NEAR), hi + _LOGIN_NEAR)):
            continue
        if not _plausible(name, secret, env):
            if env and _is_password_name(name) and clear_secrets.may_be_one(secret):
                yield Secret(value.start(group), value.end(group), kind, name, "", f"{name}=****", secret, False)
            continue
        done = value.end(group)
        yield Secret(value.start(group), done, kind, name, "", f"{name}=****", secret)


def _said_elsewhere(text: str) -> Iterator[Secret]:
    page = clear_secrets.Page(text)
    for m in clear_secrets.FOREIGN_RE.finditer(text):
        given = clear_secrets.said(page, *m.span())
        if given is not None:
            name = _html.unescape(m.group(0))
            yield Secret(given.start, given.end, "text", name, "", f"{name}: ****", given.secret, given.sure)


def _basic(text: str) -> Iterator[Secret]:
    for m in _BASIC_RE.finditer(text):
        encoded = m.group(1)
        if len(encoded) % 4:
            continue
        try:
            clear = base64.b64decode(encoded, validate=True).decode("utf-8")
        except (binascii.Error, ValueError):
            continue
        user, colon, password = clear.partition(":")
        if not colon or not clear.isprintable() or any(c.isspace() for c in clear):
            continue
        yield from _login(m.start(1), m.end(1), user, password)
    for m in _BTOA_RE.finditer(text):
        yield from _login(m.start(3), m.end(3), m.group(2), m.group(3))


def _azure_keys(text: str) -> Iterator[Secret]:
    for m in _AZURE_KEY_RE.finditer(text):
        if plausible_token(m.group(2), 40):
            yield Secret(m.start(2), m.end(2), "setting", m.group(1), "", f"{m.group(1)}=****", m.group(2))


def _login(start: int, end: int, user: str, password: str) -> Iterator[Secret]:
    if not password:
        # The key of an API given as the user, with no password.
        if plausible_token(user):
            yield Secret(start, end, "basic_auth", "Authorization", "", "Authorization: Basic ****", user)
        return
    # demo:demo, user:password, admin:admin: what a documentation writes.
    if is_example(password) or user == password:
        return
    yield Secret(start, end, "basic_auth", "Authorization", user, f"Authorization: Basic {user}:****", password)


def _call_arguments(text: str) -> Iterator[Secret]:
    for m in _CALL_RE.finditer(text):
        call = _html.unescape(m.group(0)).rstrip("( ")
        wanted = 2 if call in _AFTER_A_CONNECTION else 3
        pos, strings = m.end(), []
        for _ in range(6):
            arg = _CALL_ARG_RE.match(text, pos)
            if arg is None:
                break
            group = 1 if arg.group(1) is not None else 2 if arg.group(2) is not None else 0
            if group:
                strings.append((arg.start(group), arg.end(group), _html.unescape(arg.group(group))))
            pos = arg.end()
            if len(strings) == wanted or arg.group(4) == ")":
                break
        if len(strings) < wanted:
            continue
        start, end, password = strings[wanted - 1]
        # PHP cuts a long argument and says so: 'Bois!2014-prod-...'.
        password = password.removesuffix("...")
        if not plausible_password(password, True):
            continue
        user = strings[wanted - 2][2]
        yield Secret(start, end, "call_argument", call, user, f"{call}(..., '{user}', '****')", password)


# Texts one of which is in every secret this module can find.
_TRIGGERS = ("secret", "pass", "pwd", "mdp", "private", "auth", "encryption", "signing", "app_key", "basic", "btoa(",
             "pdo", "mysql", "ftp_login", "ldap_bind", "imap_open", "kennwort", "contrase", "senha", "wachtwoord",
             "accountkey", "sharedaccesskey")


def find_all(text: str) -> list[Secret]:
    """Every secret of ``text`` and what may be one (``sure`` is False), in
    the order they stand."""
    found = [*_assigned(text), *_said_elsewhere(text), *_basic(text), *_call_arguments(text), *_azure_keys(text)]
    found.sort(key=lambda s: s.start)
    return found


def find_secrets(text: str) -> list[Secret]:
    """The secrets of ``text``: those that are a finding."""
    return [s for s in find_all(text) if s.sure]


# "Password=...", with or without quotes, in a string quoted from the page.
_KEYED_PASSWORD_RE = re.compile(r"\b((?:password|passwd|pwd)\s{0,3}=\s{0,3}[\"']?)([^;&\"'<>\s]{1,200})", re.IGNORECASE)


def mask_at(text: str, found: list[Secret]) -> str:
    """``text`` with ``****`` where each of these stands."""
    if not found:
        return text
    out, last = [], 0
    for s in found:
        if s.start >= last:
            out += (text[last:s.start], "****")
            last = s.end
    return "".join(out) + text[last:]


def mask_secrets(text: str) -> str:
    """``text`` with every secret in it replaced by ``****``: those of
    find_secrets, what may be one, and the passwords of the connection
    strings. For the categories that quote a piece of the page."""
    text = mask_at(text, find_all(text))
    if "://" in text or "jdbc:" in text.lower():
        text = mask_connection_strings(text)
    return _KEYED_PASSWORD_RE.sub(r"\1****", text)


def without(text: str, secrets) -> str:
    """``text`` with each of these secrets replaced by ``****``."""
    for secret in secrets:
        if secret in text:
            text = text.replace(secret, "****")
    return text


def _in_server_code(text: str, pos: int) -> bool:
    """Inside an unprocessed ``<?php ... ?>`` block, which source_code_leaks
    reports, its passwords masked."""
    floor = max(0, pos - 2000)
    return text.rfind("<?", floor, pos) > text.rfind("?>", floor, pos)


def _has_a_known_format(value: str) -> bool:
    """api_keys has it already (a Stripe, a Google key...)."""
    from .patterns import API_KEY_PATTERNS
    return any(pattern.fullmatch(value) for pattern in API_KEY_PATTERNS.values())


def extract_assigned_secrets(ctx) -> None:
    text = ctx.raw_text
    seen: set[str] = set()
    found = find_secrets(text)
    # For the categories that quote the page, read after this one.
    ctx.cache["secrets"] = sorted({s.secret for s in found if len(s.secret) >= SHORTEST}, key=lambda s: (-len(s), s))
    for s in found:
        key = f"{s.shown}|{sha8(s.secret)}"
        if key in seen or _has_a_known_format(s.secret) or _in_server_code(text, s.start):
            continue
        seen.add(key)
        update_entity(ctx.accum["assigned_secrets"], key, ctx.month, {
            "value": s.shown, "kind": s.kind, "name": s.name, "user": s.user, "secret_sha8": sha8(s.secret),
        })


CATEGORY = CategorySpec(
    name="assigned_secrets", level="LEAK", group="sensitive",
    label={"en": "Passwords and secrets", "fr": "Mots de passe et secrets"},
    description={
        "en": "Passwords and secrets the page gives next to their name: in a script (clientSecret, JWT_SECRET), in "
              "a configuration file or the variables a debug page prints (DB_PASSWORD), in a sentence (Password: "
              "…), in a stack trace, in an Authorization: Basic header. The value is masked; its fingerprint tells "
              "when the same one comes back.",
        "fr": "Mots de passe et secrets que la page donne à côté de leur nom : dans un script (clientSecret, "
              "JWT_SECRET), dans un fichier de configuration ou les variables qu'imprime une page de débogage "
              "(DB_PASSWORD), dans une phrase (Mot de passe : …), dans une trace d'erreur, dans un en-tête "
              "Authorization: Basic. La valeur est masquée ; son empreinte montre quand la même revient.",
    },
    fields=(("value", KEY), ("kind", ""), ("name", ""), ("user", ""), ("secret_sha8", "")),
    value=("value",),
    extract=extract_assigned_secrets,
    rules=(
        Rule("LEAK", "{count} password(s) or secret(s) readable in the pages",
             "Read the archived copy for the value: assume it was seen, change it wherever it is still used",
             key="leak.assigned_secrets"),
    ),
    triggers=_TRIGGERS,
    run_first=True,
)
