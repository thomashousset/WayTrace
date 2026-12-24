"""The secrets of a page, to keep them out of whatever quotes it.

Each category masks the secrets it knows how to read: assigned_secrets those
given next to their name, html_comments the credential of a comment,
hidden_fields the field named for a password. The same characters can stand
somewhere else on the page, in the text the page index keeps or around an
address of the internal network, with nothing beside them to tell what they
are. ``secrets_of`` lists them all, once.
"""
from __future__ import annotations

import html as _html
import re

from .assigned_secrets_extract import SHORTEST, Secret, find_all, mask_at, secret_in, without  # noqa: F401
from .comment_credentials import credentials_of, iter_comments

# Read in a comment before looking for what it says (extract._COMMENT_READ).
_COMMENT_READ = 100_000
_INPUT_RE = re.compile(r"<input\b[^<>]{1,4000}>", re.IGNORECASE)
_ATTRIBUTE_RE = re.compile(r"\b(name|value)\s{0,3}=\s{0,3}(?:\"([^\"]{1,400})\"|'([^']{1,400})'|([^\s\"'<>]{1,400}))", re.IGNORECASE)


def hide_secrets(text: str, met: set[str] | None = None) -> tuple[str, list[str]]:
    """The HTML ``text``, every secret given next to its name masked where it
    stands, and secrets_of(text). What may be a secret and proves nothing is
    masked there too, where the lines and the cells of the page still show
    that nothing follows it, and is not in the list: it can be a plain word.
    ``met`` is given both."""
    given = find_all(text)
    secrets = secrets_of(text, given)
    if met is not None:
        met.update(secrets)
        met.update(s.secret for s in given)
    return mask_at(text, given), secrets


def secrets_of(text: str, given: list[Secret] | None = None) -> list[str]:
    """Every secret of the HTML ``text``, the longest first."""
    found = {s.secret for s in (find_all(text) if given is None else given) if s.sure}
    for _start, comment in iter_comments(text):
        found.update(credentials_of(comment[:_COMMENT_READ]))
    for tag in _INPUT_RE.finditer(text):
        fields = {m.group(1).lower(): _html.unescape(m.group(2) or m.group(3) or m.group(4))
                  for m in _ATTRIBUTE_RE.finditer(tag.group(0))}
        if "name" in fields and "value" in fields and secret_in(fields["name"], fields["value"]):
            found.add(fields["value"])
    return sorted((s for s in found if len(s) >= SHORTEST), key=lambda s: (-len(s), s))
