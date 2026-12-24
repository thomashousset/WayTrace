"""Highlight rules that said the opposite of what happened.

"Technology change" and "favicon change" fired on a value seen over more
than one month, which is a value that did not change. The admin-path rule
matched /apiculture/ and /authors/; the JavaScript rule matched the public
API paths of Google Maps and Vimeo. Each rule has its firing case and the
neighbouring case that must not fire.
"""
from __future__ import annotations

import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from services.extractor.highlights import compute_highlights  # noqa: E402

DOMAIN = "example.fr"


def _hl(results: dict, category: str) -> list[dict]:
    return [h for h in compute_highlights(results, DOMAIN) if h["category"] == category]


def _seen(first: str, last: str, **extra) -> dict:
    return {"first_seen": first, "last_seen": last, "occurrences": 3, **extra}


# ---------------------------------------------------------------------------
# Changes over time
# ---------------------------------------------------------------------------

def test_a_technology_seen_throughout_is_not_a_change():
    results = {"technologies": [{"technology": "WordPress", **_seen("2017-01", "2022-01")}]}
    assert _hl(results, "technologies") == []


def test_a_technology_that_appears_or_goes_is_a_change():
    results = {"technologies": [
        {"technology": "WordPress", **_seen("2017-01", "2022-01")},
        {"technology": "React", **_seen("2020-05", "2022-01", appeared="proved")},
        {"technology": "jQuery", **_seen("2017-01", "2018-06", presence="removed", presence_at="2019-02-11")},
    ]}
    [h] = _hl(results, "technologies")
    assert h["title"] == "2 technology change(s) over time"
    assert h["values"] == ["React", "jQuery"]
    assert "React (appeared 2020-05)" in h["detail"]
    # Last seen, then read without: it went somewhere in between.
    assert "jQuery (removed between 2018-06 and 2019-02)" in h["detail"]
    assert h["params"]["changes"] == [
        {"technology": "React", "change": "appeared", "month": "2020-05"},
        {"technology": "jQuery", "change": "removed", "month": "2018-06", "by": "2019-02"}]


def test_a_page_read_for_the_first_time_shows_no_change():
    """PHP is first seen a year into the scan, on a page nobody had read
    before: it may have been there all along."""
    results = {"emails": [{"value": "a@example.fr", **_seen("2015-02", "2015-02")}],
               "technologies": [{"technology": "PHP", **_seen("2016-01", "2020-01")}]}
    assert _hl(results, "technologies") == []


def test_one_favicon_seen_for_years_is_not_a_change():
    results = {"favicons": [{"url": "https://www.example.fr/favicon.ico", **_seen("2017-01", "2022-01")}]}
    assert _hl(results, "favicons") == []


def test_one_icon_under_two_urls_is_not_a_change_when_hashed():
    results = {"favicons": [
        {"url": "https://www.example.fr/favicon.ico?v=1", "sha256": "aa", **_seen("2017-01", "2019-01")},
        {"url": "https://www.example.fr/favicon.ico?v=2", "sha256": "aa", **_seen("2019-02", "2022-01")},
    ]}
    assert _hl(results, "favicons") == []


def test_two_different_icons_are_a_change():
    results = {"favicons": [
        {"url": "https://www.example.fr/favicon.ico", "sha256": "aa", **_seen("2017-01", "2019-01")},
        {"url": "https://www.example.fr/favicon.ico", "sha256": "bb", **_seen("2019-02", "2022-01")},
    ]}
    [h] = _hl(results, "favicons")
    assert h["severity"] == "PIVOT"


def test_an_unhashed_icon_replaced_by_another_is_a_change():
    results = {"favicons": [
        {"url": "https://www.example.fr/old.ico", **_seen("2010-01", "2014-01", presence="removed")},
        {"url": "https://www.example.fr/new.png", **_seen("2014-03", "2022-01", appeared="proved")},
    ]}
    [h] = _hl(results, "favicons")
    assert h["values"] == ["https://www.example.fr/old.ico", "https://www.example.fr/new.png"]


# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("path", [
    "/apiculture/miel", "/administration-des-ventes", "/authors/jean", "/login-help-article",
    "/blog/backup-strategies", "/produits/pma-3000", "/environnement", "/testimonials", "/developpement",
])
def test_a_path_that_only_starts_like_a_route_is_nothing(path):
    results = {"endpoints": [{"path": path, **_seen("2020-01", "2020-01")}]}
    assert _hl(results, "endpoints") == []


@pytest.mark.parametrize("path", [
    "/api", "/api/v1/users", "/admin/", "/wp-admin/", "/wp-login.php", "/login", "/auth/callback",
    "/graphql", "/swagger/index.html", "/actuator/health", "/staging/", "/test/", "/cgi-bin/x.cgi",
])
def test_an_admin_or_api_route_is_a_lead(path):
    results = {"endpoints": [{"path": path, **_seen("2020-01", "2020-01")}]}
    assert [(h["severity"], h["values"]) for h in _hl(results, "endpoints")] == [("PIVOT", [path])]


@pytest.mark.parametrize("category,path", [
    ("endpoints", "/.env"), ("endpoints", "/.git/config"), ("endpoints", "/backup.sql"),
    ("endpoints", "/phpmyadmin/"), ("endpoints", "/server-status"), ("endpoints", "/config.php.bak"),
    ("endpoints", "/wp-config.php"), ("endpoints", "/backup/"), ("endpoints", "/id_rsa"),
    ("endpoints", "/logs/error.log"), ("assets", "/backup/site.zip"), ("assets", "/dump.sql.gz"),
])
def test_a_sensitive_file_path_is_a_leak(category, path):
    results = {category: [{"path": path, **_seen("2020-01", "2020-01")}]}
    levels = [(h["severity"], h["values"]) for h in _hl(results, category)]
    assert levels == [("LEAK", [path])]


def test_a_leak_path_is_not_listed_twice():
    results = {"endpoints": [{"path": "/admin/backup.sql", **_seen("2020-01", "2020-01")},
                             {"path": "/admin/users", **_seen("2020-01", "2020-01")}]}
    levels = {h["severity"]: h["values"] for h in _hl(results, "endpoints")}
    assert levels == {"LEAK": ["/admin/backup.sql"], "PIVOT": ["/admin/users"]}


# ---------------------------------------------------------------------------
# URLs in scripts
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("url", [
    "https://maps.googleapis.com/maps/api/js?key=x",
    "https://player.vimeo.com/api/player.js",
    "https://www.youtube.com/iframe_api",
    "https://www.example.fr/apiculture/miel.json",
])
def test_a_public_library_or_a_lookalike_is_not_sensitive(url):
    results = {"js_urls": [{"url": url, **_seen("2020-01", "2020-01")}]}
    assert _hl(results, "js_urls") == []


@pytest.mark.parametrize("url", [
    "https://api.example.fr/api/v2/orders",
    "https://www.example.fr/v2/internal/users",
    "https://staging.partner-app.com/admin/export",
    "https://www.example.fr/graphql",
])
def test_a_route_of_the_target_or_an_unknown_host_is_a_lead(url):
    results = {"js_urls": [{"url": url, **_seen("2020-01", "2020-01")}]}
    assert [h["values"] for h in _hl(results, "js_urls")] == [[url]]
