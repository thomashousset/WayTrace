"""affiliate_ids: the beneficiary, only inside a URL of its network."""
from __future__ import annotations

import pytest

from tests.category_cases import values


@pytest.mark.parametrize("html,expected", [
    ('<a href="https://www.amazon.fr/dp/B08N5WRWNW?tag=monblog0c-21&linkCode=ogi">x</a>'
     '<a href="https://www.awin1.com/cread.php?awinmid=1234&awinaffid=567890&clickref=">y</a>',
     {"amazon:monblog0c-21", "awin:567890"}),
    ('<a href="https://www.booking.com/hotel/fr/x.html?aid=1234567&label=a">b</a>'
     '<a href="http://www.anrdoezrs.net/click-7654321-10987654">cj</a><a href="https://acme.pxf.io/c/123456/654321/7890">i</a>',
     {"booking:1234567", "cj:7654321", "impact:123456"}),
    ('<a href="https://www.ebay.fr/itm/1?mkcid=1&amp;campid=5337123456">e</a>', {"ebay:5337123456"}),
    ('<script src="https://s.skimresources.com/js/12345X1234567.skimlinks.js"></script>', {"skimlinks:12345X1234567"}),
    ('<a href="https://themeforest.net/item/x/123?ref=acmedesign">t</a>', {"envato:acmedesign"}),
    ('<a href="https://click.linksynergy.com/deeplink?id=AbCdEfGh1*2&mid=1">r</a>', {"rakuten:AbCdEfGh1*2"}),
])
def test_affiliate_ids(html, expected):
    assert set(values("affiliate_ids", html)) == expected


@pytest.mark.parametrize("html", [
    '<a href="https://www.amazon.fr/dp/B08N5WRWNW?ref=tag-21">x</a> hashtag=summer-21 booking.com/aid',
    '<a href="https://www.example.fr/?tag=monblog0c-21">not amazon</a>',
    '<a href="https://www.booking.com/">booking</a>',
    "<p>Amazon Associates and AWIN are networks.</p>",
    '<a href="https://www.awin1.com/">awin</a>',
])
def test_no_affiliate_id_outside_its_network(html):
    assert values("affiliate_ids", html) == []


def test_the_default_booking_ids_are_nobodys():
    page = ('<a href="https://www.booking.com/hotel/fr/x.html?aid=304142&label=gen173nr">a</a>'
            '<a href="https://www.booking.com/index.html?aid=382821">b</a>')
    assert values("affiliate_ids", page) == []
    assert values("affiliate_ids", '<a href="https://www.booking.com/index.html?aid=1234567">c</a>') == ["booking:1234567"]
