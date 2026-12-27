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

from services.extractor import extract_all, finalize_accum, new_accum, process_page  # noqa: E402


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


# --- Google+, Viadeo, Xing, Flickr, GitLab, Bitbucket, npm, Docker Hub, Bluesky ----------

SITE = "acme-industries.example"


def _read(*pages: str) -> dict:
    """One scan of *pages*, a year apart, at one address of SITE."""
    return extract_all([{"url": f"https://www.{SITE}/liens", "timestamp": f"{2012 + i}0601000000", "html": html,
                         "response_headers": None} for i, html in enumerate(pages)], SITE)


def _links(urls) -> str:
    return "".join(f'<a href="{u}">x</a>' for u in urls)


# An old site that links to the networks of its day and of now: (link, platform,
# handle, address of the profile), then the links that are no account here.
ACCOUNTS = [
    ("https://plus.google.com/112345678901234567890/posts", "google_plus", "112345678901234567890",
     "https://plus.google.com/112345678901234567890"),
    ("https://www.viadeo.com/fr/company/acme-industries", "viadeo", "acme-industries",
     "https://www.viadeo.com/fr/company/acme-industries"),
    ("https://www.xing.com/companies/acmeindustriesgmbh", "xing", "acmeindustriesgmbh",
     "https://www.xing.com/companies/acmeindustriesgmbh"),
    ("https://www.flickr.com/photos/12345678@N02/", "flickr", "12345678@N02", "https://www.flickr.com/photos/12345678@N02"),
    ("https://gitlab.com/acme-industries", "gitlab", "acme-industries", "https://gitlab.com/acme-industries"),
    ("https://bitbucket.org/acmeindustries/", "bitbucket", "acmeindustries", "https://bitbucket.org/acmeindustries"),
    ("https://www.npmjs.com/~acmeindustries", "npm", "acmeindustries", "https://www.npmjs.com/~acmeindustries"),
    ("https://hub.docker.com/u/acmeindustries", "docker", "acmeindustries", "https://hub.docker.com/u/acmeindustries"),
    ("https://bsky.app/profile/acme-industries.example", "bluesky", "acme-industries.example",
     "https://bsky.app/profile/acme-industries.example"),
    ("https://vimeo.com/acmeindustries", "vimeo", "acmeindustries", "https://vimeo.com/acmeindustries"),
    ("https://mastodon.social/@acmeindustries", "mastodon", "acmeindustries", "https://mastodon.social/@acmeindustries"),
    ("https://www.threads.net/@acmeindustries", "threads", "acmeindustries", "https://www.threads.net/@acmeindustries"),
    ("https://medium.com/@acmeindustries", "medium", "acmeindustries", "https://medium.com/@acmeindustries"),
    ("https://www.twitch.tv/acmeindustries", "twitch", "acmeindustries", "https://www.twitch.tv/acmeindustries"),
]
NO_ACCOUNT = """
    https://plus.google.com/+AcmeIndustriesSA https://fr.viadeo.com/fr/profile/jean.dupont
    https://www.myspace.com/acmeindustriesband https://www.flickr.com/photos/acmeindustries/
    https://www.dailymotion.com/acmeindustries https://www.slideshare.net/acmeindustries https://issuu.com/acmeindustries
    https://www.scribd.com/user/12345678/acme https://www.blogger.com/profile/01234567890123456789
    http://feeds.feedburner.com/AcmeIndustriesBlog https://acmeindustries.tumblr.com/ https://vk.com/acmeindustries
    https://www.behance.net/acmeindustries https://www.crunchbase.com/organization/acme-industries
    https://fr.trustpilot.com/review/acme-industries.example
    https://www.glassdoor.fr/Pr%C3%A9sentation/Travailler-chez-Acme-EI_IE123456.16,20.htm
    https://profiles.wordpress.org/acmeindustries/ https://stackoverflow.com/users/1234567/acme
    https://www.google.com/maps/d/embed?mid=1AbCdEfGhIjKlMnOpQrStUvWxYz012345
    http://maps.google.com/maps/ms?msid=212345678901234567890.0004a1b2c3d4e5f6a7b8c&amp;msa=0
    https://calendar.google.com/calendar/embed?src=acme.industries.events%40gmail.com&amp;ctz=Europe/Paris
    https://picasaweb.google.com/112345678901234567890/Salon2010
    https://www.google.com/maps/place/Acme/@45.7485,4.8467,17z/data=!4m5!3m4!1s0x47f4ea516ae88797:0x408ab2ae4bb21f0!8m2
""".split()


def test_each_account_of_an_old_site_comes_out_once():
    assert len(ACCOUNTS) + len(NO_ACCOUNT) == 37
    results = _read(_links([a[0] for a in ACCOUNTS] + NO_ACCOUNT))
    assert sorted((p["platform"], p["handle"], p["url"]) for p in results["social_profiles"]) == sorted(
        a[1:] for a in ACCOUNTS)
    # Not a second time among the outgoing links.
    assert not {o["url"] for o in results["outgoing_links"]} & {a[0] for a in ACCOUNTS}


def test_an_account_of_these_networks_is_dated_and_can_be_removed():
    results = _read(_links(["https://www.flickr.com/photos/12345678@N02/", "https://gitlab.com/acme-industries"]),
                    "<p>Nouveau site</p>")
    found = {(p["platform"], p["first_seen"], p["last_seen"], p.get("presence"), p.get("presence_at"))
             for p in results["social_profiles"]}
    assert found == {("flickr", "2012-06", "2012-06", "removed", "2013-06-01"),
                     ("gitlab", "2012-06", "2012-06", "removed", "2013-06-01")}


@pytest.mark.parametrize("html,expected", [
    (_links(["https://plus.google.com/u/0/112345678901234567890/about"]),
     ("google_plus", "112345678901234567890", "https://plus.google.com/112345678901234567890")),
    ('<link rel="publisher" href="https://plus.google.com/112345678901234567890">',
     ("google_plus", "112345678901234567890", "https://plus.google.com/112345678901234567890")),
    (_links(["https://fr.viadeo.com/fr/company/acme-industries"]),
     ("viadeo", "acme-industries", "https://fr.viadeo.com/fr/company/acme-industries")),
    (_links(["https://www.flickr.com/people/12345678@N02/"]),
     ("flickr", "12345678@N02", "https://www.flickr.com/photos/12345678@N02")),
    (_links(["https://www.flickr.com/photos/12345678@N02/albums/72157600000000000"]),
     ("flickr", "12345678@N02", "https://www.flickr.com/photos/12345678@N02")),
    (_links(["https://gitlab.com/acme-industries/site/-/tree/main"]),
     ("gitlab", "acme-industries", "https://gitlab.com/acme-industries")),
    (_links(["https://www.npmjs.org/~acmeindustries"]), ("npm", "acmeindustries", "https://www.npmjs.org/~acmeindustries")),
    (_links(["https://www.npmjs.com/org/acme-industries"]),
     ("npm", "acme-industries", "https://www.npmjs.com/org/acme-industries")),
    (_links(["https://hub.docker.com/r/acmeindustries/site"]),
     ("docker", "acmeindustries", "https://hub.docker.com/u/acmeindustries")),
    (_links(["https://registry.hub.docker.com/u/acmeindustries/site/"]),
     ("docker", "acmeindustries", "https://hub.docker.com/u/acmeindustries")),
    (_links(["https://bsky.app/profile/did:plc:abcdefghijklmnopqrstuvwx"]),
     ("bluesky", "did:plc:abcdefghijklmnopqrstuvwx", "https://bsky.app/profile/did:plc:abcdefghijklmnopqrstuvwx")),
    ("<p>Suivez-nous sur bsky.app/profile/acme.bsky.social.</p>",
     ("bluesky", "acme.bsky.social", "https://bsky.app/profile/acme.bsky.social")),
])
def test_the_account_of_these_networks_is_read_in_each_of_its_forms(html, expected):
    assert [(p["platform"], p["handle"], p["url"]) for p in _read(html)["social_profiles"]] == [expected]


def test_a_code_host_named_in_a_script_file_names_the_author_of_a_library():
    accum = new_accum()
    code = ('!function(){var a="https://gitlab.com/libauthor/slider",b="https://www.npmjs.com/~libauthor",'
            'c="https://bitbucket.org/libauthor/carousel",d="https://twitter.com/acme_ind"}();')
    process_page({"html": code, "url": f"https://www.{SITE}/js/app.js", "timestamp": "20190501000000", "file": "script"},
                 SITE, accum, None)
    assert [(p["platform"], p["handle"]) for p in finalize_accum(accum)["social_profiles"]] == [("twitter", "acme_ind")]


@pytest.mark.parametrize("credit", [
    # Openverse and Wikimedia: title, author, source, licence.
    '<p>"<a href="https://www.flickr.com/photos/87654321@N05/5432109876">Sunset</a>" by '
    '<a href="https://www.flickr.com/photos/87654321@N05">J. Martin</a> is licensed under '
    '<a href="https://creativecommons.org/licenses/by/2.0/">CC BY 2.0</a>.</p>',
    # The credit line of a blog of 2013.
    '<small>photo credit: <a href="http://www.flickr.com/photos/87654321@N05/">J. Martin</a> via '
    '<a href="http://photopin.com">photopin</a> <a href="http://creativecommons.org/licenses/by-nc/2.0/">cc</a></small>',
    '<p>Photo : <a href="https://www.flickr.com/people/87654321@N05/">J. Martin</a> (CC BY-SA)</p>',
    '<p>Photo <a href="https://www.flickr.com/photos/87654321@N05/">J. Martin</a>, licence Creative Commons.</p>',
])
def test_the_author_of_a_photo_under_a_licence_is_not_the_site(credit):
    assert _read(credit)["social_profiles"] == []


def test_the_account_of_a_site_is_read_away_from_its_licence():
    html = (_links(["https://www.flickr.com/photos/12345678@N02/"]) + "<p>" + "Nouvelles du club. " * 12 + "</p>"
            '<footer><a rel="license" href="https://creativecommons.org/licenses/by-sa/3.0/">CC BY-SA</a></footer>')
    assert [p["handle"] for p in _read(html)["social_profiles"]] == ["12345678@N02"]


def test_a_contributor_of_google_maps_is_read_with_the_personal_data_only(monkeypatch):
    from config import settings
    html = _links(["https://www.google.fr/maps/contrib/112345678901234567890/reviews"])
    assert _read(html)["social_profiles"] == []
    monkeypatch.setattr(settings, "personal_data_categories", True)
    assert [(p["platform"], p["handle"], p["url"]) for p in _read(html)["social_profiles"]] == [
        ("google_maps", "112345678901234567890", "https://www.google.com/maps/contrib/112345678901234567890")]


def test_one_account_on_twitter_and_x_is_one_profile():
    found = _profiles('<a href="https://twitter.com/AcmeFR">t</a><a href="https://x.com/acmefr">x</a>')
    assert found == [("twitter", "AcmeFR", "https://twitter.com/AcmeFR")]


def test_the_x_link_of_a_known_profile_is_not_also_an_outgoing_link():
    page = {"url": "https://www.example.fr/", "timestamp": "20150101000000", "response_headers": None,
            "html": '<a href="https://twitter.com/AcmeFR">t</a><a href="https://x.com/acmefr">x</a>'}
    results = extract_all([page], "example.fr")
    assert results["outgoing_links"] == []


# The pages a cookie policy or a widget links to: the platform's own.
@pytest.mark.parametrize("url", [
    "https://help.twitter.com/fr/rules-and-policies/twitter-cookies",
    "https://support.twitter.com/articles/20170514",
    "https://twitter.com/en/privacy",
    "https://twitter.com/personalization",
    "https://x.com/en/tos",
    "https://careers.x.com/en",
    "https://pic.twitter.com/AbCdEf1234",
    "https://help.instagram.com/519522125107875",
    "https://www.instagram.com/legal/privacy/",
    "https://policy.pinterest.com/fr/privacy-policy",
    "https://assets.pinterest.com/js/pinit.js",
    "https://graph.facebook.com/100001234567/picture",
    "https://developers.facebook.com/docs/plugins/",
    "https://business.facebook.com/latest/home",
    "https://www.facebook.com/full_data_use_policy",
    "https://www.facebook.com/privacy/policies/cookies/",
    "https://www.facebook.com/cookies/",
    "https://www.facebook.com/fr_FR/",
    "https://www.facebook.com/fr-fr/",
    "https://x.com/ja/tos",
    "https://www.facebook.com/media/set/?set=a.123",
    "https://newsroom.fb.com/news",
    "https://docs.github.com/en/pages",
    "https://help.github.com/articles/x",
    "https://status.github.com/messages",
    "https://acme-x.com/produits",
    "https://t.me/addstickers/Acme",
    "https://www.reddit.com/policies/privacy-policy",
    "https://www.tumblr.com/privacy",
    "https://vimeo.com/privacy",
    "https://player.vimeo.com/video/123456",
])
def test_a_page_of_the_platform_is_no_profile(url):
    assert _profiles(f'<a href="{url}">lien</a>') == []


def test_the_text_of_an_embedded_tweet_is_no_profile():
    assert _profiles('<a href="https://t.co/x">pic.twitter.com/Gh7KpQ2xLm</a>') == []


@pytest.mark.parametrize("url,handle", [
    # A page with no chosen name, Name-Words-Id, accents included.
    ("https://www.facebook.com/Hotel-du-Lac-Annecy-102345678901234/", "Hotel-du-Lac-Annecy-102345678901234"),
    ("https://www.facebook.com/Boulangerie-Les-Épis-998877665544332/?ref=ts", "Boulangerie-Les-Épis-998877665544332"),
    ("https://www.facebook.com/pg/acmefrance/photos", "acmefrance"),
    ("https://mbasic.facebook.com/acmefrance", "acmefrance"),
    ("https://fr-fr.facebook.com/acmefrance", "acmefrance"),
    ("https://zh-hans.facebook.com/acmefrance", "acmefrance"),
    ("https://www.youtube.com/@acme.tv", "acme.tv"),
    ("https://mobile.twitter.com/acmefr", "acmefr"),
    ("https://gist.github.com/acmedev/1234", "acmedev"),
    ("https://github.com/tj/commander.js", "tj"),
])
def test_the_account_on_a_host_of_the_platform_is_read_whole(url, handle):
    assert [h for _p, h, _u in _profiles(f'<a href="{url}">lien</a>')] == [handle]


# Two letters and a word are an account; a language is written as a locale.
@pytest.mark.parametrize("url,handle", [
    ("https://www.instagram.com/la_cave/", "la_cave"),
    ("https://twitter.com/le_mag", "le_mag"),
    ("https://www.pinterest.com/my-home/", "my-home"),
    ("https://www.facebook.com/mi-casa", "mi-casa"),
    ("https://twitter.com/jb/status/123456", "jb"),
    ("https://www.instagram.com/jb/", "jb"),
])
def test_an_account_that_starts_like_a_language_is_read(url, handle):
    assert [h for _p, h, _u in _profiles(f'<a href="{url}">lien</a>')] == [handle]
