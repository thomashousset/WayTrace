"""A password found in a page must not come out in clear anywhere it is masked.

Connection strings are the one category that masks what it finds. The mask
stopped at the first ``@`` of the URL, did not know about credentials passed
as parameters, and the email extractor read ``password@host`` out of the very
same string. Every secret here is made up.
"""
from __future__ import annotations

import json
import os
import random
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from services.extractor import compute_highlights, extract_all  # noqa: E402
from services.extractor.connstring_extract import (  # noqa: E402
    _mask_password,
    extract_connection_strings,
)

DOMAIN = "example.fr"


def _scan(html: str) -> dict:
    page = {"url": f"https://www.{DOMAIN}/page", "timestamp": "20200115000000",
            "html": html, "response_headers": None}
    return extract_all([page], DOMAIN)


# ---------------------------------------------------------------------------
# The mask itself
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("raw,masked", [
    # An "@" inside the password: the mask used to stop there and leave the
    # rest ("mysql://root:****@ss:w0rd@db...").
    ("mysql://root:p@ss:w0rd@db.example.fr/prod", "mysql://root:****@db.example.fr/prod"),
    ("postgres://app:a@b@c@pg.example.fr:5432/x", "postgres://app:****@pg.example.fr:5432/x"),
    # A raw "/", "?" or "#" inside the password pushes the "@" out of what a
    # URL parser calls the authority.
    ("mysql://root:pa/ss@db.example.fr:3306/prod", "mysql://root:****@db.example.fr:3306/prod"),
    ("mysql://root:pa?ss@db.example.fr/prod", "mysql://root:****@db.example.fr/prod"),
    ("mysql://root:pa#ss@db.example.fr/prod", "mysql://root:****@db.example.fr/prod"),
    # Password only, and the ordinary case.
    ("redis://:onlypw@cache.example.fr:6379", "redis://:****@cache.example.fr:6379"),
    ("postgres://app:s3cr3tpw@db.internal:5432/prod", "postgres://app:****@db.internal:5432/prod"),
    # Credentials as parameters (JDBC), "&" written as an entity or not.
    ("mysql://db.example.fr:3306/prod?user=root&password=FAKEpw",
     "mysql://db.example.fr:3306/prod?user=root&password=****"),
    ("mysql://db.example.fr/prod?user=root&amp;password=FAKEpw&amp;useSSL=true",
     "mysql://db.example.fr/prod?user=root&amp;password=****&amp;useSSL=true"),
    ("sqlserver://db.example.fr:1433;databaseName=prod;user=sa;password=FAKEpw",
     "sqlserver://db.example.fr:1433;databaseName=prod;user=sa;password=****"),
    ("postgresql://pg.example.fr/prod?sslpassword=FAKEpw&PWD=FAKEpw2",
     "postgresql://pg.example.fr/prod?sslpassword=****&PWD=****"),
    # A URL inside another: both authorities are masked.
    ("mongodb://a:FAKEone@h1.example.fr/x?next=mongodb://b:FAKEtwo@h2.example.fr",
     "mongodb://a:****@h1.example.fr/x?next=mongodb://b:****@h2.example.fr"),
])
def test_every_password_of_the_url_is_masked(raw, masked):
    assert _mask_password(raw) == masked


@pytest.mark.parametrize("raw", [
    # Nothing to hide: these must come out untouched.
    "mysql://u@h.example.fr/db",
    "postgres://db.example.fr:5432/prod",
    "ftp://ftp.example.fr/pub/photo@2x.png",
    "mysql://db.example.fr:3306/prod?email=jean@example.fr",
    "mysql://db.example.fr/prod?user=root&charset=utf8",
])
def test_a_url_without_password_is_left_alone(raw):
    assert _mask_password(raw) == raw


def test_random_passwords_never_survive_the_mask():
    """Any password made of the characters people put in passwords, "@" and
    ":" included."""
    rng = random.Random(20261220)
    alphabet = "abcdefghijkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789@:!$%_-.+*"
    for _ in range(500):
        password = "".join(rng.choice(alphabet) for _ in range(rng.randint(1, 24)))
        scheme = rng.choice(["mysql", "postgres", "mongodb+srv", "redis", "amqp", "ftp"])
        user = rng.choice(["root", "app", "svc-web", ""])
        raw = f"{scheme}://{user}:{password}@db.example.fr:5432/prod"
        assert _mask_password(raw) == f"{scheme}://{user}:****@db.example.fr:5432/prod", raw


# ---------------------------------------------------------------------------
# Credentials passed as parameters are credentials
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("html", [
    "<pre>jdbc:mysql://db.example.fr:3306/prod?user=root&password=FAKEpw77</pre>",
    "<pre>jdbc:sqlserver://db.example.fr:1433;databaseName=prod;user=sa;password=FAKEpw77;</pre>",
    "<pre>jdbc:postgresql://pg.example.fr:5432/prod?user=app&password=FAKEpw77</pre>",
])
def test_jdbc_parameter_credentials_are_masked_and_flagged(html):
    found = extract_connection_strings(html)
    assert len(found) == 1
    assert found[0]["has_credentials"] is True
    assert "FAKEpw77" not in found[0]["value"]

    results = _scan(html)
    leaks = [h for h in compute_highlights(results, DOMAIN)
             if h["severity"] == "LEAK" and h["category"] == "connection_strings"]
    assert len(leaks) == 1


def test_a_jdbc_url_without_password_is_not_a_leak():
    found = extract_connection_strings("<pre>jdbc:mysql://db.example.fr:3306/prod?useSSL=true</pre>")
    assert [f["has_credentials"] for f in found] == [False]


# ---------------------------------------------------------------------------
# Nowhere else in the report either
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("html", [
    "<pre>mysql://root:S3cretFAKE@db.example.fr:3306/prod</pre>",
    "<pre>mysql://root:p@ssS3cretFAKE@db.example.fr/prod</pre>",
    "<pre>mysql://root:S3cret/FAKE@db.example.fr/prod</pre>",
    "<pre>jdbc:mysql://db.example.fr:3306/prod?user=root&password=S3cretFAKE</pre>",
    "<pre>jdbc:sqlserver://db.example.fr:1433;databaseName=prod;user=sa;password=S3cretFAKE;</pre>",
    "<p>DATABASE_URL=postgres://app:S3cretFAKE@pg.example.fr:5432/prod</p>",
    # Two categories quote the page around what they found: the comment, and
    # the context of an internal address.
    "<!-- redis://:S3cretFAKE@cache.example.fr:6379/0 -->",
    "<!-- old db: mysql://root:p@ssS3cretFAKE@db.example.fr/prod (to remove) -->",
    "<pre>mysql://root:S3cretFAKE@10.20.30.40:3306/prod</pre>",
    "<pre>" + "x" * 60 + " postgres://a-rather-long-service-account-name:S3cretFAKE@192.168.10.20/prod</pre>",
])
def test_the_password_of_a_connection_string_appears_in_no_category(html):
    results = _scan(html)
    assert results["connection_strings"], "the connection string itself must still be found"
    dumped = json.dumps(results).lower()
    assert "s3cret" not in dumped
    assert "fake@" not in dumped


@pytest.mark.parametrize("html", [
    # The password of an http(s) URL used to come out as "s3cretfake@host".
    'var api = "https://admin:S3cretFAKE@intranet.example.fr/api/";',
    '<a href="https://deploy:S3cretFAKE@staging.example.com/">staging</a>',
    "<pre>mysql://root:S3cretFAKE@db.example.fr:3306/prod</pre>",
    "<pre>mysql://root:p@ss:S3cretFAKE@db.example.fr/prod</pre>",
    "<pre>mysql://root:pa/S3cretFAKE@db.example.fr/prod</pre>",
    # User name alone: still the userinfo of a URL, not a mailbox.
    '<a href="ftp://anonymous@ftp.example.fr/pub/">ftp</a>',
])
def test_url_credentials_are_not_an_email_address(html):
    assert _scan(html)["emails"] == []


@pytest.mark.parametrize("html,expected", [
    ('<a href="mailto:jean.dupont@example.fr">x</a>', "jean.dupont@example.fr"),
    # An address in a query string, after the path: not the userinfo.
    ('<a href="https://www.example.fr/contact?to=marie.durand@example.fr">y</a>', "marie.durand@example.fr"),
    ('<a href="https://www.example.fr:8443/u/paul.martin@example.fr">y</a>', "paul.martin@example.fr"),
    # A URL earlier in the sentence does not swallow the address after it.
    ("<p>Voir http://www.example.fr puis luc.bernard@example.fr</p>", "luc.bernard@example.fr"),
    ("<p>https://www.example.fr\nanne.petit@example.fr</p>", "anne.petit@example.fr"),
    # mailto written with slashes: the authority is the mailbox.
    ('<a href="mailto://hugo.roux@example.fr">z</a>', "hugo.roux@example.fr"),
])
def test_real_addresses_next_to_a_url_are_kept(html, expected):
    assert [e["value"] for e in _scan(html)["emails"]] == [expected]


def test_outgoing_link_with_credentials_keeps_its_real_host():
    """The host of https://deploy:pw@staging... used to be read as "deploy"."""
    results = _scan('<a href="https://deploy:S3cretFAKE@staging.partner.com/">x</a>'
                    '<a href="https://deploy:S3cretFAKE@intranet.example.fr/">y</a>')
    links = results["outgoing_links"]
    assert [link["domain"] for link in links] == ["staging.partner.com"]


def test_the_context_of_an_internal_address_keeps_everything_but_the_password():
    results = _scan("<pre>DB=mysql://root:S3cretFAKE@10.20.30.40:3306/prod</pre>")
    assert [i["ip"] for i in results["internal_ips"]] == ["10.20.30.40"]
    assert "mysql://root:****@10.20.30.40:3306/prod" in results["internal_ips"][0]["context"]
    # No userinfo: the context is the page as written.
    plain = _scan("<p>Le serveur de fichiers est sur 10.20.30.41 (bureau)</p>")
    assert "est sur 10.20.30.41 (bureau)" in plain["internal_ips"][0]["context"]


def test_a_comment_keeps_everything_but_the_password():
    results = _scan("<!-- old db: mysql://root:S3cretFAKE@db.example.fr/prod (to remove) -->")
    assert [c["comment"] for c in results["html_comments"]] == [
        "old db: mysql://root:****@db.example.fr/prod (to remove)"]
