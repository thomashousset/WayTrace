"""A checksummed crypto address is kept whatever surrounds it.

The context blocklist ("id=", "data-", "hash"... within 60 characters) and
the removal of scripts applied to every chain, checksum or not, so most
real donation addresses were dropped: nearly every element has an id or a
data- attribute nearby.
"""
from __future__ import annotations

import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from services.extractor.crypto_extract import extract_crypto_addresses  # noqa: E402

BTC = "136dJgBD4Gj1PsY6mKkhYszBi95DaKAe35"
ETH_EIP55 = "0x5aAeb6053F3E94C9b9A09f33669435E7Ef1BeAed"


@pytest.mark.parametrize("html", [
    f'<p id="wallet">{BTC}</p>',
    f"<p>Hashrate élevé. Adresse : {BTC}</p>",
    f'<div data-address="{BTC}"></div>',
    f'<script>var donate="{BTC}"</script>',
    f'<a href="https://www.blockchain.com/btc/address/{BTC}">don</a>',
])
def test_a_btc_address_is_kept_in_any_context(html):
    assert [(a["type"], a["address"]) for a in extract_crypto_addresses(html)] == [("btc", BTC)]


def test_an_eip55_address_is_kept_in_a_script():
    found = extract_crypto_addresses(f'<script>var to = "{ETH_EIP55}";</script>')
    assert [(a["type"], a["validation_method"]) for a in found] == [("eth", "eip55")]


@pytest.mark.parametrize("html", [
    # A wrong checksum is still refused, wherever it is.
    '<script>var donate="136dJgBD4Gj1PsY6mKkhYszBi95DaKAe36"</script>',
    "<p>Bitcoin : 136dJgBD4Gj1PsY6mKkhYszBi95DaKAe36</p>",
    # A shape with no checksum keeps its context rules.
    "<p>sha256 0x52908400098527886e0f7030069857d2e4169ee7</p>",
])
def test_what_has_no_checksum_or_a_wrong_one_is_not_kept(html):
    assert extract_crypto_addresses(html) == []
