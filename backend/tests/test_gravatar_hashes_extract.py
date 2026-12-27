"""gravatar_hashes: opaque hashes, named only by an address the scan found."""
from __future__ import annotations

import hashlib

import pytest

from tests.category_cases import found, values


def test_an_avatar_hash_is_found_with_its_algorithm():
    item, = found("gravatar_hashes",
                  '<img src="https://secure.gravatar.com/avatar/205e460b479e2e5b48aec07710c08d50?s=96&d=mm&r=g">')
    assert item["value"] == "205e460b479e2e5b48aec07710c08d50" and item["algo"] == "md5"
    assert item["matched_email"] == ""


def test_the_hash_of_an_address_found_by_the_scan_is_named():
    address = "jean.dupont@example.fr"
    md5 = hashlib.md5(address.encode()).hexdigest()
    sha = hashlib.sha256(address.encode()).hexdigest()
    page = (f'<a href="mailto:{address}">j</a><img src="https://www.gravatar.com/avatar/{md5}?s=80">'
            f'<img src="https://gravatar.com/avatar/{sha}">')
    items = found("gravatar_hashes", page)
    assert {i["matched_email"] for i in items} == {address}


def test_a_hash_of_no_address_found_stays_opaque():
    other = hashlib.md5(b"someone.else@other.org").hexdigest()
    item, = found("gravatar_hashes", f'<a href="mailto:jean@example.fr">j</a><img src="//gravatar.com/avatar/{other}">')
    assert item["matched_email"] == ""


@pytest.mark.parametrize("html", [
    '<img src="//www.gravatar.com/avatar/00000000000000000000000000000000?d=mp">',
    '<img src="https://gravatar.com/avatar/d41d8cd98f00b204e9800998ecf8427e">',
    '<img src="https://gravatar.com/avatar/?d=mp">',
    "<p>Gravatar shows your avatar.</p>",
    '<img src="https://gravatar.com/avatar/205e460b479e2e5b48aec07710c08d5">',
    # The avatars WordPress shows by default, md5 of unknown@gravatar.com and
    # of wapuu@wordpress.example.
    '<img src="https://secure.gravatar.com/avatar/ad516503a11cd5ca435acc9bb6523536?s=48&d=mm">',
    '<img src="https://secure.gravatar.com/avatar/d7a973c7dab26985da5f961be7b74480?s=50">',
])
def test_no_one_s_hash(html):
    assert values("gravatar_hashes", html) == []
