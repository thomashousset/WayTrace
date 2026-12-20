"""Addresses whose "@" is written as an escape, and Cloudflare's link form.

mailto:jean%40example.fr, {"email": "jean\\u0040example.fr"}, the
Cloudflare-protected link (/cdn-cgi/l/email-protection#...) and
data-cfemail in single quotes gave no address (EXT-12).
"""
from __future__ import annotations

import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from services.extractor import extract_all  # noqa: E402


def _cf(email: str, key: int = 0x2F) -> str:
    return f"{key:02x}" + "".join(f"{ord(c) ^ key:02x}" for c in email)


def _emails(html: str) -> list[str]:
    page = {"url": "https://www.example.fr/", "timestamp": "20200101000000", "html": html, "response_headers": None}
    return sorted(e["value"] for e in extract_all([page], "example.fr")["emails"])


@pytest.mark.parametrize("html", [
    '<a href="mailto:jean.dupont%40example.fr">x</a>',
    '<a href="mailto:jean.dupont%40example%2Efr">x</a>',
    '<script>var c = {"email":"jean.dupont\\u0040example.fr"};</script>',
    "<script>var e = 'jean.dupont\\x40example.fr';</script>",
    f'<a href="/cdn-cgi/l/email-protection#{_cf("jean.dupont@example.fr")}">mail</a>',
    f"<span data-cfemail='{_cf('jean.dupont@example.fr')}'>[email protected]</span>",
])
def test_an_encoded_address_is_read(html):
    assert _emails(html) == ["jean.dupont@example.fr"]


@pytest.mark.parametrize("html", [
    # The password of URL credentials, encoded or not, is still no address.
    '<a href="https://deploy:S3cret%40FAKE@staging.example.fr/">x</a>',
    '<a href="https://www.example.fr/search?q=100%40home">x</a>',
])
def test_an_escape_does_not_make_a_mailbox_out_of_something_else(html):
    assert not [e for e in _emails(html) if "fake" in e or "home" in e]
