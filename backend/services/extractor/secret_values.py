"""Is this text a secret, or an example of one?

Shared by the categories that read a password next to what announces it
(assigned_secrets, connection_strings, html_comments). A format that proves
itself (``AKIA...``, ``sk_live_...``) is api_keys' business; here the value has
no format, so it is judged: ``changeme``, ``votre_mot_de_passe``,
``my-secret-pw``, ``********`` and ``{{ token }}`` are what documentation and
templates write, ``txtPassword`` and ``user.password`` are names in a program,
``Forgot?`` is a label. A wrong LEAK costs more than a missed weak password:
when nothing tells, the answer is no.
"""
from __future__ import annotations

import hashlib
import re

# Written where a value should be, whatever is around it.
_TEMPLATE_RE = re.compile(
    r"x{4}|\*{2}|\.{3}|…|•{2}|[<>]|\{\{|\}\}|\$\{|\$\(|%\(|%[sd]\b|^[\[({].*[\])}]$|^[$%@:]\w+$|^&", re.IGNORECASE)
# The words examples are made of. A value that is nothing else is one:
# my-secret-pw, YourStrongPassword, mot_de_passe, password1.
_EXAMPLE_WORDS_RE = re.compile(
    r"pass(?:word|wort|wd|phrase)?s?|pwd?|mdp|mots?[_\-]?(?:de|2)[_\-]?passe|kennwort|contrase[nñ]a|senha"
    r"|wachtwoord|secrets?|tokens?|keys?|example|exemple|sample|dummy|placeholder|change|changez|replace|insert"
    r"|enter|your|votre|mein|mon|my|this|here|ici|it|me|strong|secure|safe|weak|top|super|very|long|random|string|value|valeur|hidden|filtered"
    r"|redacted|removed|masked|undefined|null|none|empty|vide|todo|test|demo|admin|root|user(?:name)?|guest|login|foo|bar"
    r"|baz|toto|txt|input|field|champ|label|form|the|some|text|default|database|db|api|client|app|auth|access|private",
    re.IGNORECASE)
_COUNTING_RE = re.compile(r"0?123456?7?8?9?0?|abc(?:def)?(?:123)?|0{4,}|1{4,}", re.IGNORECASE)
# S3cur3P@ss, t0p-Secret: the same words, dressed up.
_LEET = str.maketrans("013457@$", "oleastas")
# "MotsDePasseDifferents", "PasswordTooShort2": a message about passwords.
_ABOUT_PASSWORDS_RE = re.compile(r"password|passwort|mots?[_\-]?(?:de|2)[_\-]?passe|contrase[nñ]a|wachtwoord", re.IGNORECASE)
# What is left of a value once those words are gone, to be more than a suffix.
_MIN_LEFT = 4
_ALNUM_RE = re.compile(r"[^\W_]")

# Names and paths, not values.
_IDENTIFIER_RE = re.compile(
    r"^(?:[a-z]+(?:[_\-][a-z]+)+\d{0,2}"                   # forgot-password, field_name2
    r"|[A-Za-z_$][\w$]*(?:\.[A-Za-z_$][\w$]*)+(?:\(\))?"  # user.password, form.pwd.value
    r"|[A-Za-z]+(?:\(\)|\[\]))$")
_PATH_RE = re.compile(r"[/#.~]|(?:https?|data|file|var|function|rgba?)[:(]|\w{1,20}://", re.IGNORECASE)
_PATTERN_RE = re.compile(r"\^|\(\?|\\[dwsb]|\[[a-z0-9]-[a-z0-9]|\]\{|\.\*"
                         r"|(?:^|\|)(?:required|nullable|sometimes|confirmed|(?:min|max):\d+)(?:\||$)")  # 'required|min:8'
_EMAIL_RE = re.compile(r"[\w.+\-]{1,64}@[\w\-]{1,64}(?:\.[\w\-]{1,63}){1,5}")
_TECH_WORDS = frozenset("html5 css3 utf8 utf-8 es5 es6 php4 php5 php7 php8 md5 sha1 sha256 sha512 base64 bcrypt pbkdf2 "
                        "argon2 argon2id ssha w3c oauth2 http2 ipv4 ipv6 python3 mysql5 win32 x64 x86_64 2fa mp3 mp4 "
                        "h1 h2 h3 varchar(255) char(32) varchar(50) varchar(100)".split())
_SPECIALS = frozenset("!@#$%^&*+=?~€£§|µ")


_THE_VERY_WORD = frozenset("""
    password passwd passwort pass pwd mdp motdepasse mot_de_passe mot-de-passe secret token key changeme change_me
    change-me your-password your_password yourpassword mypassword my_password db_password dbpassword
""".split())


# The examples of well-known documentations, as SHA-256 so that no file here
# holds them: the password of HTTP Basic's tutorials (aladdin), the client of
# the OAuth 2.0 RFC, the Secret of Kubernetes' manual, in base64 and in clear,
# the key every Azure Storage emulator has (account devstoreaccount1).
_PUBLISHED_EXAMPLES = frozenset({
    "d9fb92e3bbe65be1f1aad4a82eef4567f7a1ebe2cd110c8049b9698be7a70c88",
    "53f5da0aaa93d64cd5772c554cbf940f0539e689dddbeb8f923eec3f72c02ea9",
    "e9974c507d2a802143f614c878fcbb622a3800e05e6e0d329fee2c5b6b243329",
    "a7b580d711ef2807c7f11d881a1e7ff8a68c7e7d4e7c14e217bc9c522e3678ba",
    "13fe7a38a57c46053ee3a4716358619ff37ebc5674976f1a09fc189be5a3e5dd",
    "0011cc25eb4320717494d2703e8cba85743e71b500283c21c8b88147992f9059",
})


def sha8(secret: str) -> str:
    """The first 8 hex digits of the SHA-256 of a secret: enough to tell the
    same one coming back, not to recover it."""
    return hashlib.sha256(secret.encode("utf-8", "replace")).hexdigest()[:8]


def is_example(value: str) -> bool:
    """A placeholder, a template, a masked value or a published example, not
    a secret."""
    if len(value) < 3 or _TEMPLATE_RE.search(value) or len(set(value)) < 3:
        return True
    if hashlib.sha256(value.encode("utf-8", "replace")).hexdigest() in _PUBLISHED_EXAMPLES:
        return True
    for text in (value, value.translate(_LEET)):
        left = _COUNTING_RE.sub("", _EXAMPLE_WORDS_RE.sub("", text))
        if left != text and len(_ALNUM_RE.findall(left)) < _MIN_LEFT:
            return True
    return _ABOUT_PASSWORDS_RE.search(value) is not None and sum(c.isalpha() for c in left) >= _MIN_LEFT


def is_placeholder(value: str) -> bool:
    """A template (``${DB_PASS}``, ``********``) or the very word."""
    return _TEMPLATE_RE.search(value) is not None or value.lower().strip("_-") in _THE_VERY_WORD


def plausible_password(value: str, sure: bool = False) -> bool:
    """Whether ``value`` reads as a password somebody chose or generated.

    ``sure``: what precedes it leaves no doubt that a password follows (an
    environment variable, the argument of a connection), so a plain
    capitalized word is accepted; elsewhere it takes a digit, or a character
    no word holds."""
    if not 4 <= len(value) <= 200 or any(c.isspace() for c in value) or is_example(value):
        return False
    if (value.lower() in _TECH_WORDS or _IDENTIFIER_RE.match(value) or _PATH_RE.match(value)
            or _PATTERN_RE.search(value) or _EMAIL_RE.fullmatch(value)):
        return False
    letter = any(c.isalpha() for c in value)
    digit = any(c.isdigit() for c in value)
    special = any(c in _SPECIALS for c in value[1:-1])
    if letter and (digit or special):
        return sure or len(value) >= 6
    return sure and len(value) >= 5 and (special or (value != value.lower() and value != value.upper()))


# Secrets a vendor means to be in the page, and the per-visitor secret of a
# Stripe payment ("pi_..._secret_...").
_PUBLIC_VALUE_RE = re.compile(r"pk[_.]|AIza|sb_publishable_|eyJ|sha(?:256|384|512)-|(?:pi|seti|src|cs)_\w{1,120}_secret_")
_TOKEN_RE = re.compile(r"[A-Za-z0-9+/=_\-.~:]+")


def is_public(value: str) -> bool:
    """A value its vendor puts in every page (a publishable key), or one
    another category reads (a JWT)."""
    return _PUBLIC_VALUE_RE.match(value) is not None


def plausible_token(value: str, shortest: int = 16) -> bool:
    """Whether ``value`` reads as a generated secret: long, no spaces, letters
    and digits, no word pattern."""
    from .extract import plausible_secret  # the registry loads this module before extract.py is ready
    if not shortest <= len(value) <= 400 or not _TOKEN_RE.fullmatch(value) or is_public(value):
        return False
    if _IDENTIFIER_RE.match(value) or _PATH_RE.match(value) or is_example(value):
        return False
    return (any(c.isdigit() for c in value) and any(c.isalpha() for c in value) and plausible_secret(value))
