"""PGP / GPG public-key material extractor.

Surfaces handled:
  1. Armored key blocks (PUBLIC and PRIVATE).
  2. Human-printed fingerprints (40 hex: contiguous, grouped in 4s or 8s).
  3. Key IDs (0x + 8 or 16 hex), only when PGP context is nearby.
  4. Keyserver references (keys.openpgp.org, /pks/lookup, ...).
  5. keybase.io/<username> references.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import re

from selectolax.parser import HTMLParser

from .helpers import update_entity, url_runs

_PGP_BEGIN_RE = re.compile(r"-----BEGIN PGP (PUBLIC|PRIVATE) KEY BLOCK-----")


def _pgp_blocks(text: str):
    """``(kind, body)`` of each armored block, from its BEGIN line to the first
    END line of the same kind.

    One regex did this (BEGIN, ``(.*?)``, END with a back-reference); on BEGIN
    lines repeated without an END it read to the end of the page from each
    one. Once a kind has no END left, its later BEGIN lines are skipped.
    """
    unclosed: set[str] = set()
    begin = _PGP_BEGIN_RE.search(text)
    while begin is not None:
        kind = begin.group(1)
        end = -1
        if kind not in unclosed:
            marker = f"-----END PGP {kind} KEY BLOCK-----"
            end = text.find(marker, begin.end())
            if end == -1:
                unclosed.add(kind)
        if end == -1:
            begin = _PGP_BEGIN_RE.search(text, begin.start() + 1)
            continue
        yield kind, text[begin.end():end]
        begin = _PGP_BEGIN_RE.search(text, end + len(marker))

# A fingerprint is 40 hex: as one run, or grouped 10x4 / 5x8 with any run of
# whitespace between groups (covers the double-space gpg prints in the middle).
_WS = "[ \t ]+"
_FP_CONTIGUOUS_RE = re.compile(r"(?<![A-Fa-f0-9])[A-Fa-f0-9]{40}(?![A-Fa-f0-9])")
_FP_GROUPED4_RE = re.compile(
    r"(?<![A-Fa-f0-9])(?:[A-Fa-f0-9]{4}" + _WS + r"){9}[A-Fa-f0-9]{4}(?![A-Fa-f0-9])"
)
_FP_GROUPED8_RE = re.compile(
    r"(?<![A-Fa-f0-9])(?:[A-Fa-f0-9]{8}" + _WS + r"){4}[A-Fa-f0-9]{8}(?![A-Fa-f0-9])"
)

# Key IDs: long (64-bit, 16 hex) and short (32-bit, 8 hex). Gated by context.
_KEYID_RE = re.compile(r"0x([A-Fa-f0-9]{16}|[A-Fa-f0-9]{8})(?![A-Fa-f0-9])")

# Keyserver references: known hosts, or any /pks/lookup endpoint. Two small
# patterns and _keyserver_urls() instead of one regex: its second branch,
# https?://[^\s\"'<>]*/pks/lookup[^\s\"'<>]*, read a run of nested URLs to
# its end from each "https://" in it (5.6 s for 128 KB).
_KEYSERVER_HOST_RE = re.compile(
    r"https?://(?:[a-z0-9.\-]*\.)?"
    r"(?:keys\.openpgp\.org|pgp\.mit\.edu|keyserver\.ubuntu\.com|keys\.gnupg\.net|"
    r"pgp\.surf(?:net)?\.nl|sks-keyservers\.net|pgpkeys\.eu|keys\.mailvelope\.com)",
    re.IGNORECASE,
)
_PKS_LOOKUP_RE = re.compile(r"/pks/lookup", re.IGNORECASE)


def _keyserver_urls(text: str):
    """One URL per run of URL characters, up to the end of the run: its first
    URL when a /pks/lookup follows, else the first one on a known keyserver."""
    # Nearly every page stops here: neither a lookup path nor a keyserver.
    if not (_PKS_LOOKUP_RE.search(text) or _KEYSERVER_HOST_RE.search(text)):
        return
    for start, scheme_end, end in url_runs(text):
        if _PKS_LOOKUP_RE.search(text, scheme_end, end):
            yield text[start:end]
            continue
        host = _KEYSERVER_HOST_RE.search(text, start, end)
        if host is not None:
            yield text[host.start():end]

_KEYBASE_RE = re.compile(r"keybase\.io/([a-z0-9_]{2,40})", re.IGNORECASE)

# Placeholder fingerprints (all-zero, all-F, repeated patterns) get dropped.
_PLACEHOLDER_HEX = {"0" * 40, "f" * 40, "deadbeef" * 5}

# Reserved keybase path slugs that are not user accounts.
_KEYBASE_RESERVED = {
    "docs", "blog", "legal", "privacy", "about", "download",
    "popular-teams", "pricing", "_", "team", "kb",
}

# Context windows (chars) scanned around a match for keyword gating.
_CTX = 48
_POS_KW = (
    "pgp", "gpg", "openpgp", "gnupg", "fingerprint", "keyid", "key id",
    "public key", "keyserver", "keybase",
)
# A contiguous 40-hex run is also the shape of a SHA-1 / git object id; skip
# it when the surrounding text screams "hash" rather than "key".
_NEG_KW = (
    "sha", "commit", "git ", " git", "checksum", "integrity", "digest",
    "etag", "subresource", "sri-", "content-hash", "blob",
)
# The first digits of a Windows error code (HRESULT, NTSTATUS, stop code):
# "Error 0x80070005 while reading the public key" names no key.
_WINDOWS_ERRORS = ("8000", "8004", "8007", "8009", "800A", "800B", "8013", "8024", "C000", "0000")


def _clean_fp(raw: str) -> str:
    return re.sub(r"\s+", "", raw).upper()


def _pivot_fingerprint(fp: str) -> str:
    # The whole fingerprint. The link used to carry its first 16 digits as a
    # key ID; the long key ID of a version 4 key is its LAST 16, so the search
    # found nothing.
    return f"https://keys.openpgp.org/search?q={fp}"


# Tags a CMS wrapped the lines of a block in (<br>, <p>).
_ARMOR_TAG_RE = re.compile(r"<[^<>]{0,200}>")


def _armor_payload(body: str) -> str:
    """The base64 of an armored block: no tags, no armor headers ("Version:
    GnuPG v2", "Comment: ..."), no checksum line, no whitespace."""
    kept = []
    for line in _ARMOR_TAG_RE.sub("\n", body).splitlines():
        line = "".join(line.split())
        # Base64 holds no colon, so a line with one is a header; the CRC-24
        # line is the only one that opens on "=".
        if not line or ":" in line or line.startswith("="):
            continue
        kept.append(line)
    return "".join(kept)


def _v4_fingerprint(payload: str) -> str | None:
    """Fingerprint of the key a PUBLIC block opens on, when it is a version 4
    key: SHA-1 over 0x99, the two-byte length and the public-key packet
    (RFC 4880, 12.2). None for anything else (another version, a block cut
    short, text that is not base64)."""
    try:
        data = base64.b64decode(payload + "=" * (-len(payload) % 4))
    except (binascii.Error, ValueError):
        return None
    if len(data) < 8 or not data[0] & 0x80:
        return None
    first = data[0]
    if first & 0x40:                      # new packet format
        tag, length, start = first & 0x3F, data[1], 2
        if length >= 224:
            if length != 255:
                return None               # partial lengths: not a key packet
            length, start = int.from_bytes(data[2:6], "big"), 6
        elif length >= 192:
            length, start = ((length - 192) << 8) + data[2] + 192, 3
    else:                                 # old packet format
        tag, size = (first >> 2) & 0x0F, (1, 2, 4, 0)[first & 0x03]
        if not size:
            return None
        length, start = int.from_bytes(data[1:1 + size], "big"), 1 + size
    packet = data[start:start + length]
    if tag != 6 or len(packet) != length or length > 0xFFFF or packet[:1] != b"\x04":
        return None
    digest = hashlib.sha1(b"\x99" + length.to_bytes(2, "big") + packet)  # noqa: S324 - the format's own hash
    return digest.hexdigest().upper()


def _window(low: str, start: int, end: int) -> str:
    return low[max(0, start - _CTX):end + _CTX]


def _is_real_fp(fp: str) -> bool:
    if fp.lower() in _PLACEHOLDER_HEX:
        return False
    # Reject clearly patterned strings (e.g. ABABAB...) with too few symbols.
    return len(set(fp)) >= 4


def extract_pgp_keys(tree: HTMLParser, raw_text: str, month: str, accum: dict) -> None:
    """Populate ``accum['pgp_keys']`` with detected PGP material."""
    low = raw_text.lower()
    store = accum["pgp_keys"]

    # 1. Armored key blocks (public + private).
    for kind, body in _pgp_blocks(raw_text):
        armor = kind.lower()  # "public" / "private"
        payload = _armor_payload(body)
        if len(payload) < 20:
            continue
        # The identifier used to be the first 16 characters of the block,
        # armor headers included: "Version:GnuPGv2m" for every key GnuPG 2
        # exported, so two different keys were one finding. A public key is
        # now named by its real fingerprint when the block opens on a version
        # 4 key, anything else by a digest of its base64. Never by the key
        # material itself: a private block is a secret.
        fingerprint = _v4_fingerprint(payload) if armor == "public" else None
        identifier = fingerprint or "sha256:" + hashlib.sha256(payload.encode("utf-8", "replace")).hexdigest()[:16]
        info = {
            "kind": "block",
            "armor": armor,
            "identifier": identifier,
            "pivot_url": _pivot_fingerprint(fingerprint) if fingerprint else "",
        }
        if fingerprint:
            info["key_id"] = fingerprint[-16:]
        update_entity(store, f"block:{armor}:{identifier}", month, info)

    # A contiguous fingerprint and a key ID are only kept next to a PGP word:
    # on a page that holds none of these words, the two scans find nothing.
    pgp_words = any(k in low for k in _POS_KW)

    # 2. Fingerprints (contiguous + grouped). Dedupe per page by normalized fp.
    seen_fp: set[str] = set()
    for rx in (_FP_GROUPED4_RE, _FP_GROUPED8_RE, _FP_CONTIGUOUS_RE):
        contiguous = rx is _FP_CONTIGUOUS_RE
        if contiguous and not pgp_words:
            continue
        for m in rx.finditer(raw_text):
            fp = _clean_fp(m.group(0))
            if fp in seen_fp or not _is_real_fp(fp):
                continue
            # Contiguous 40-hex runs are also the shape of SHA-1 / git object
            # ids / asset (SRI) hashes, which vastly outnumber real PGP
            # fingerprints in archived HTML. Drop on explicit hash context AND
            # require explicit PGP context to keep one (grouped fingerprints,
            # handled by the other regexes, stay context-free since only PGP
            # fingerprints are ever printed in 4- or 8-char groups).
            if contiguous:
                win = _window(low, m.start(), m.end())
                if any(k in win for k in _NEG_KW):
                    continue
                if not any(k in win for k in _POS_KW):
                    continue
            seen_fp.add(fp)
            update_entity(
                store, f"fingerprint:{fp}", month,
                {
                    "kind": "fingerprint",
                    "identifier": fp,
                    "key_id": fp[-16:],
                    "pivot_url": _pivot_fingerprint(fp),
                },
            )

    # 3. Key IDs (0x...), only with PGP context nearby (else far too noisy).
    for m in _KEYID_RE.finditer(raw_text) if pgp_words else ():
        if not any(k in _window(low, m.start(), m.end()) for k in _POS_KW):
            continue
        kid = m.group(1).upper()
        if (kid.lower() in {"0" * len(kid), "f" * len(kid)} or len(set(kid)) < 3
                or len(kid) == 8 and kid.startswith(_WINDOWS_ERRORS)):
            continue
        update_entity(
            store, f"keyid:0x{kid}", month,
            {
                "kind": "keyid",
                "identifier": f"0x{kid}",
                "pivot_url": f"https://keys.openpgp.org/search?q=0x{kid}",
            },
        )

    # 4. Keyserver references.
    for found in _keyserver_urls(raw_text):
        url = found.rstrip(".,);\"'")
        update_entity(
            store, f"keyserver:{url.lower()}", month,
            {"kind": "keyserver", "identifier": url, "pivot_url": url},
        )

    # 5. Keybase username references.
    for m in _KEYBASE_RE.finditer(raw_text):
        username = m.group(1).lower()
        if username in _KEYBASE_RESERVED:
            continue
        update_entity(
            store, f"keybase:{username}", month,
            {
                "kind": "keybase",
                "identifier": username,
                "pivot_url": f"https://keybase.io/{username}",
            },
        )
