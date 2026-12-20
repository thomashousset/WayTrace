"""url_credentials: logins in URLs and secret parameters, the password never
kept, and masked in every other category too."""
from __future__ import annotations

import pytest

from services.extractor.url_credentials_extract import mask_url_passwords
from tests.category_cases import found, scan, values


@pytest.mark.parametrize("html,expected", [
    ('<a href="https://deploy:S3cr3tPass@staging.example.com/admin/">x</a>', "https://deploy:****@staging.example.com"),
    ("<pre>git clone https://jdoe:ghp_" + "abcdef" * 6 + "@github.com/acme/app.git</pre>", "https://jdoe:****@github.com"),
    ('<script>var ws = "wss://svc:Zx9!kq@rt.example.com:8443/feed";</script>', "wss://svc:****@rt.example.com:8443"),
    ('<a href="sftp://backup:Pa%40ss2019@files.acme.fr/">f</a>', "sftp://backup:****@files.acme.fr"),
    ('<a href="https://admin:p@ss@w0rd@intranet.example.fr/">i</a>', "https://admin:****@intranet.example.fr"),
])
def test_a_login_in_a_url_is_found_with_its_password_masked(html, expected):
    items = found("url_credentials", html)
    assert [i["value"] for i in items] == [expected]
    assert items[0]["kind"] == "basic_auth" and len(items[0]["secret_sha8"]) == 8
    for secret in ("S3cr3tPass", "ghp_", "Zx9!kq", "Pa%40ss2019", "Pa@ss2019", "p@ss@w0rd"):
        assert secret not in str(items)


def test_a_secret_parameter_is_found_masked():
    item, = found("url_credentials",
                  '<a href="https://api.acme.fr/download?file=a.pdf&amp;access_token=9f8e7d6c5b4a39281706f5e4d3c2b1a0">d</a>')
    assert item["kind"] == "query_secret" and item["param"] == "access_token" and item["host"] == "api.acme.fr"
    assert "9f8e7d6c5b4a" not in item["value"] and "access_token=****" in item["value"]


def test_the_same_password_on_two_hosts_has_the_same_fingerprint():
    a, b = found("url_credentials", '<a href="https://ops:Kq7!zz31@a.acme.fr/">a</a><a href="https://ops:Kq7!zz31@b.acme.fr/">b</a>')
    assert a["secret_sha8"] == b["secret_sha8"]


@pytest.mark.parametrize("html", [
    'https://user:password@example.com/',
    'https://username:PASSWORD@host.tld and https://USER:${PASS}@host.tld',
    'mailto:jean@example.com and http://example.com:8080/a@b',
    'see http://www.example.com/path:with:colons@2x.png',
    '/api?api_key={API_KEY}&token=abc',
    '/search?q=password=secret&page=2',
    '<a href="https://www.example.com/?pwd=xxxxxxxxxx">x</a>',
    '<a href="mysql://root:S3cretFAKE@db.example.fr/prod">connection strings have theirs</a>',
    'https://jdoe@github.com/acme/app.git',
])
def test_placeholders_and_urls_without_a_password_are_not_found(html):
    assert values("url_credentials", html) == []


def test_the_password_is_masked_in_every_other_category():
    results = scan('<a href="https://deploy:S3cr3tPass@staging.other.org/x">x</a>'
                   '<script>var api = "https://svc:Hunter2Fake@api.example.fr/v1/users";</script>'
                   '<iframe src="https://viewer:Fr4meFAKE@embed.other.net/x"></iframe>'
                   '<!-- old link https://dev:C0mmentFAKE@dev.example.fr/ -->')
    text = str({k: v for k, v in results.items() if k != "url_credentials"})
    for secret in ("S3cr3tPass", "Hunter2Fake", "Fr4meFAKE", "C0mmentFAKE"):
        assert secret not in text, secret
    assert "https://deploy:****@staging.other.org/x" in text


@pytest.mark.parametrize("text,expected", [
    ("go to https://a:b@c.example.fr/x now", "go to https://a:****@c.example.fr/x now"),
    ("https://a@c.example.fr/", "https://a@c.example.fr/"),
    ("no url here, just a@b", "no url here, just a@b"),
    ("x https://u:p@ss@h.fr/?next=https://v:q@i.fr/ y", "x https://u:****@h.fr/?next=https://v:****@i.fr/ y"),
])
def test_mask_url_passwords(text, expected):
    assert mask_url_passwords(text) == expected
