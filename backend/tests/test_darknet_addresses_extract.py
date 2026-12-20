"""darknet_addresses: onion v3 checked, declarations told apart."""
from __future__ import annotations

import pytest

from tests.category_cases import found, values

TOR = "2gzyxa5ihm7nsggfxnu52rck2vv4rvmdlkiu3zzui5du4xyclen53wid"
DDG = "duckduckgogg42xjoc72x3sjasowoarfbgcmvfimaftt6twagswzczad"


def test_two_real_v3_addresses():
    items = found("darknet_addresses", f"http://{TOR}.onion/ and {DDG}.onion")
    assert {(i["value"], i["network"], i["validated"]) for i in items} == {
        (f"{TOR}.onion", "onion_v3", True), (f"{DDG}.onion", "onion_v3", True)}


def test_a_declared_hidden_service():
    item, = found("darknet_addresses", "<p>x</p>", headers={"onion-location": f"http://{TOR}.onion/"})
    assert item["relation"] == "declared"
    meta, = found("darknet_addresses", f'<meta http-equiv="onion-location" content="http://{DDG}.onion/">')
    assert meta["relation"] == "declared"


@pytest.mark.parametrize("html,expected", [
    ("old v2 http://expyuzz4wqqyqhjn.onion/", {"expyuzz4wqqyqhjn.onion"}),
    ("magnet:?xt=urn:btih:c12fe1c06bba254a9dc9f519b335aa7c1367a88a&dn=x",
     {"magnet:btih:c12fe1c06bba254a9dc9f519b335aa7c1367a88a"}),
    ("ipfs://QmYwAPJzv5CZsnA625s3Xf2nemtYgPpHdWEz79ojWnPbdG", {"ipfs:QmYwAPJzv5CZsnA625s3Xf2nemtYgPpHdWEz79ojWnPbdG"}),
    ("http://stats.i2p/ for the network", {"stats.i2p"}),
])
def test_other_networks(html, expected):
    assert set(values("darknet_addresses", html)) == expected


@pytest.mark.parametrize("html", [
    "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaad.onion",
    "french-onion-soup.onion.recipes myonion",
    "abcdefghijklmnop.onion.example.com",
    "<p>Tor uses .onion addresses.</p>",
    "magnet:?dn=nothing",
])
def test_no_address(html):
    assert values("darknet_addresses", html) == []
