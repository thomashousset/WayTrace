"""Made-up secrets for the extractor tests.

Nothing here is, or ever was, a real credential: the bodies come out of a
seeded generator, the same on every run. The marker lines and vendor prefixes
are assembled from pieces so that no file of the repository holds a string in
the exact format of a live key (code hosts refuse a push that does).
"""
from __future__ import annotations

import base64
import hashlib
import random
import string

BASE62 = string.ascii_letters + string.digits
BASE64URL = BASE62 + "_-"
HEX = "0123456789abcdef"
UPPER_ALNUM = string.ascii_uppercase + string.digits


def token(length: int, alphabet: str = BASE62, seed: object = 0) -> str:
    """``length`` characters of ``alphabet``, always the same for a ``seed``.
    Mixed enough to look like a generated secret (not a run of one letter)."""
    rng = random.Random(f"waytrace-fake-{seed}-{length}-{alphabet}")
    return "".join(rng.choice(alphabet) for _ in range(length))


def fake_bytes(length: int, seed: object = 0) -> bytes:
    rng = random.Random(f"waytrace-fake-bytes-{seed}-{length}")
    return bytes(rng.randrange(256) for _ in range(length))


def _wrap(b64: str, width: int = 64) -> list[str]:
    return [b64[i:i + width] for i in range(0, len(b64), width)]


def pem_block(label: str = "RSA PRIVATE KEY", seed: object = 0, size: int = 600,
              newline: str = "\n", headers: tuple[str, ...] = ()) -> str:
    """A PEM block of random bytes under *label* (not a usable key)."""
    dashes = "-" * 5
    lines = [f"{dashes}BEGIN {label}{dashes}", *headers]
    if headers:
        lines.append("")
    lines += _wrap(base64.b64encode(fake_bytes(size, seed)).decode("ascii"))
    lines.append(f"{dashes}END {label}{dashes}")
    return newline.join(lines)


def pgp_public_packet(seed: object = 0, size: int = 270) -> bytes:
    """A version 4 public-key packet body filled with random bytes."""
    return b"\x04" + fake_bytes(size, seed)


def pgp_v4_fingerprint(packet: bytes) -> str:
    return hashlib.sha1(b"\x99" + len(packet).to_bytes(2, "big") + packet).hexdigest().upper()  # noqa: S324


def pgp_block(kind: str = "PUBLIC", seed: object = 0, newline: str = "\n",
              headers: tuple[str, ...] = ("Version: GnuPG v2",), new_format: bool = False) -> str:
    """An armored block whose first packet is ``pgp_public_packet(seed)``
    (tag 6) for a PUBLIC block, random bytes under a secret-key tag else."""
    packet = pgp_public_packet(seed)
    if kind == "PUBLIC":
        if new_format:
            # New-format header, two-octet length.
            n = len(packet) - 192
            head = bytes([0xC6, 192 + (n >> 8), n & 0xFF])
        else:
            head = b"\x99" + len(packet).to_bytes(2, "big")
    else:
        head = b"\x95" + len(packet).to_bytes(2, "big")
    b64 = base64.b64encode(head + packet + fake_bytes(120, f"{seed}-uid")).decode("ascii")
    dashes = "-" * 5
    lines = [f"{dashes}BEGIN PGP {kind} KEY BLOCK{dashes}", *headers, ""]
    lines += _wrap(b64)
    lines += ["=" + token(4, BASE62, f"{seed}-crc"), f"{dashes}END PGP {kind} KEY BLOCK{dashes}"]
    return newline.join(lines)
