"""Social profiles: what is not a profile, and the right address of one.

Pages produced handles "2008" (the xmlns:fb namespace), "people", "policy.php",
"v2.8", "l.php", "AcmeFR." (sentence punctuation), "icon" and "logo.png"
(an asset folder named after the platform), Reddit "r" and "user", Twitch
"directory". YouTube channel links were rebuilt without /channel/, a
LinkedIn school as a person, and one Twitter account was two profiles.
"""
from __future__ import annotations

import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from services.extractor import extract_all  # noqa: E402


def _profiles(html: str) -> list[tuple[str, str, str]]:
    page = {"url": "https://www.example.fr/", "timestamp": "20150101000000", "html": html, "response_headers": None}
    results = extract_all([page], "example.fr")
    return sorted((p["platform"], p["handle"], p["url"]) for p in results["social_profiles"])


@pytest.mark.parametrize("html", [
    '<html xmlns:fb="http://www.facebook.com/2008/fbml"><body></body></html>',
    '<a href="https://www.facebook.com/people/Jean-Dupont/100012345">a</a>',
    '<a href="https://www.facebook.com/policy.php">b</a>',
    '<a href="https://www.facebook.com/hashtag/acme">c</a>',
    '<a href="https://www.facebook.com/v2.8/dialog/oauth">d</a>',
    '<a href="https://l.facebook.com/l.php?u=x">e</a>',
    '<img src="/assets/twitter.com/icon.svg">',
    '<img src="/img/facebook.com/logo.png">',
    '<a href="https://github.com/site/terms">f</a>',
    '<a href="https://twitch.tv/directory">g</a>',
    '<a href="https://www.reddit.com/search?q=acme">h</a>',
])
def test_what_is_not_a_profile(html):
    assert _profiles(html) == []


@pytest.mark.parametrize("html,expected", [
    ("<p>Suivez https://www.facebook.com/AcmeFR. Merci</p>",
     [("facebook", "AcmeFR", "https://facebook.com/AcmeFR")]),
    ('<a href="https://www.reddit.com/r/acme/">r</a>',
     [("reddit", "r/acme", "https://www.reddit.com/r/acme/")]),
    ('<a href="https://www.reddit.com/user/jdupont">u</a>',
     [("reddit", "u/jdupont", "https://www.reddit.com/user/jdupont")]),
    ('<a href="https://mastodon.social/@acme">m</a>',
     [("mastodon", "acme", "https://mastodon.social/@acme")]),
    ('<a href="https://www.twitch.tv/acmelive">t</a>',
     [("twitch", "acmelive", "https://www.twitch.tv/acmelive")]),
    ('<a href="https://youtube.com/channel/UCa1b2c3d4e5f6g7h8i9j0kl">y</a>',
     [("youtube", "UCa1b2c3d4e5f6g7h8i9j0kl", "https://youtube.com/channel/UCa1b2c3d4e5f6g7h8i9j0kl")]),
    ('<a href="https://youtube.com/user/acmeold">y</a>', [("youtube", "acmeold", "https://youtube.com/user/acmeold")]),
    ('<a href="https://www.youtube.com/@AcmeFR">y</a>', [("youtube", "AcmeFR", "https://youtube.com/@AcmeFR")]),
    ('<a href="https://linkedin.com/school/universite-lyon/">l</a>',
     [("linkedin", "universite-lyon", "https://linkedin.com/school/universite-lyon")]),
    ('<a href="https://linkedin.com/pub/jean-dupont/1a/2b/3c">l</a>',
     [("linkedin", "jean-dupont", "https://linkedin.com/pub/jean-dupont/1a/2b/3c")]),
    ('<a href="https://www.facebook.com/AcmeFR">f</a>', [("facebook", "AcmeFR", "https://facebook.com/AcmeFR")]),
])
def test_a_profile_has_its_own_handle_and_address(html, expected):
    assert _profiles(html) == expected


def test_one_account_on_twitter_and_x_is_one_profile():
    found = _profiles('<a href="https://twitter.com/AcmeFR">t</a><a href="https://x.com/acmefr">x</a>')
    assert found == [("twitter", "AcmeFR", "https://twitter.com/AcmeFR")]


def test_the_x_link_of_a_known_profile_is_not_also_an_outgoing_link():
    page = {"url": "https://www.example.fr/", "timestamp": "20150101000000", "response_headers": None,
            "html": '<a href="https://twitter.com/AcmeFR">t</a><a href="https://x.com/acmefr">x</a>'}
    results = extract_all([page], "example.fr")
    assert results["outgoing_links"] == []
