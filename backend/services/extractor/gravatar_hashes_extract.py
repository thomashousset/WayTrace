"""gravatar_hashes: avatar hashes, matched to the addresses the scan found.

``gravatar.com/avatar/<md5>`` is the MD5 of an email address in lowercase
(the SHA-256 in newer links). At the end of the scan each address already
found in ``emails`` is hashed the same way, offline: a hash that matches says
"this avatar is jane.doe@acme.fr", a cryptographic equality, not a guess. An
avatar matched to no extracted address stays an opaque hash: commenters are
third parties, and nothing is done to find who they are. The hashes of the
empty string and of zeros are no one's.
"""
from __future__ import annotations

import hashlib
import re

from .helpers import update_entity
from .registry import KEY, CategorySpec, Rule

_GRAVATAR_RE = re.compile(
    r"(?:gravatar\.com|libravatar\.org)/(?:avatar|userimage)/(?:\d{1,12}/)?([0-9a-f]{64}|[0-9a-f]{32})(?![0-9a-f])",
    re.IGNORECASE,
)
# Nobody's: an empty address, and the avatars WordPress shows by default (a
# commenter who gave no address, the comment of a new site).
_NO_ONE = frozenset({"0" * 32, "0" * 64, hashlib.md5(b"").hexdigest(), hashlib.sha256(b"").hexdigest(),
                     hashlib.md5(b"unknown@gravatar.com").hexdigest(),
                     *(h(b"wapuu@wordpress.example").hexdigest() for h in (hashlib.md5, hashlib.sha256))})


def extract_gravatar_hashes(ctx) -> None:
    store = ctx.accum["gravatar_hashes"]
    for m in _GRAVATAR_RE.finditer(ctx.raw_text):
        digest = m.group(1).lower()
        if digest in _NO_ONE:
            continue
        update_entity(store, digest, ctx.month, {"value": digest, "algo": "sha256" if len(digest) == 64 else "md5"})


def match_emails(accum: dict) -> None:
    """At the end of the scan: name the address behind each hash, when it is
    one of the addresses the scan extracted."""
    hashes = accum.get("gravatar_hashes") or {}
    if not hashes:
        return
    known: dict[str, str] = {}
    for key, entry in (accum.get("emails") or {}).items():
        address = str(entry.get("value", key) if isinstance(entry, dict) else key).strip().lower()
        raw = address.encode("utf-8")
        known.setdefault(hashlib.md5(raw).hexdigest(), address)
        known.setdefault(hashlib.sha256(raw).hexdigest(), address)
    for digest, entry in hashes.items():
        address = known.get(digest)
        if address and isinstance(entry, dict):
            entry["matched_email"] = address


CATEGORY = CategorySpec(
    name="gravatar_hashes", level="PIVOT", group="identity",
    label={"en": "Gravatar hashes", "fr": "Avatars Gravatar"},
    description={
        "en": "Avatar hashes (Gravatar, Libravatar) and, when one is the hash of an address the scan extracted, "
              "that address: an exact match computed offline, never a guess.",
        "fr": "Empreintes d'avatars (Gravatar, Libravatar) et, quand l'une est l'empreinte d'une adresse extraite "
              "par le scan, cette adresse : une correspondance exacte calculée hors ligne, jamais une supposition.",
    },
    fields=(("value", KEY), ("algo", ""), ("matched_email", "")),
    value=("value",),
    extract=extract_gravatar_hashes,
    post=match_emails,
    rules=(
        Rule("PIVOT", "{count} avatar(s) of an address found by the scan",
             "The avatar is that address's: its Gravatar profile may name the person and their other sites",
             where=lambda item: bool(item.get("matched_email")), key="pivot.gravatar_hashes.matched"),
        Rule("CONTEXT", "{count} avatar hash(es)",
             "Opaque until an address is found that hashes to it", where=lambda item: not item.get("matched_email"),
             key="context.gravatar_hashes"),
    ),
)
