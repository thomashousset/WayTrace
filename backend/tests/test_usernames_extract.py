"""usernames: the target's own account names, never another site's, and
off unless the setting turns them on."""
from __future__ import annotations

import pytest

from tests.category_cases import found, values


def test_author_slug_home_directory_and_body_class():
    page = ('<html><body class="archive author author-jdupont author-3"><a href="/author/jdupont/">Jean</a>'
            '<a href="https://www.example.fr/~mmartin/cv.html">cv</a><a href="/user/login">login</a>'
            '<a href="https://other.com/author/bob/">b</a></body></html>')
    assert {(i["source"], i["value"]) for i in found("usernames", page)} == {
        ("wp_author", "jdupont"), ("userdir", "mmartin"), ("wp_body_class", "jdupont")}


def test_a_version_control_keyword():
    item, = found("usernames", "<!-- $Id: index.php,v 1.14 2005/03/04 12:01:02 pmartin Exp $ -->")
    assert item["value"] == "pmartin" and item["file"] == "index.php" and item["revision"] == "1.14"
    assert item["date"] == "2005/03/04"


def test_a_member_path_of_the_site():
    assert values("usernames", '<a href="/membres/claire.roux/">c</a>') == ["claire.roux"]


@pytest.mark.parametrize("html", [
    '<a href="/user/login">x</a><a href="/users/sign_in">y</a><a href="/profile/edit">z</a>',
    '<a href="https://other.com/author/bob/">b</a>',
    '<html><body class="author-3"></body></html>',
    '<a href="/author/12345/">numeric</a>',
    "<p>Written by the author jdupont</p>",
])
def test_routes_ids_and_other_sites_are_not_account_names(html):
    assert values("usernames", html) == []


def test_off_unless_the_setting_turns_it_on(monkeypatch):
    from config import settings
    from services.extractor import extract_all
    monkeypatch.setattr(settings, "personal_data_categories", False)
    results = extract_all([{"url": "https://www.example.fr/", "timestamp": "20200101000000",
                            "html": '<a href="/author/jdupont/">J</a><a href="/backup.sql">d</a>'}], "example.fr")
    assert results["usernames"] == [] and results["sensitive_paths"]
