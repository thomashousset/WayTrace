"""Highlight rules that said the opposite of what happened.

"Technology change" and "favicon change" fired on a value seen over more
than one month, which is a value that did not change. The admin-path rule
matched /apiculture/ and /authors/; the JavaScript rule matched the public
API paths of Google Maps and Vimeo. Each rule has its firing case and the
neighbouring case that must not fire.
"""
from __future__ import annotations

import json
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


def _icon(url, first, last, sha256=None, kind="favicon"):
    return {"url": url, "type": kind, **({"sha256": sha256} if sha256 else {}), **_seen(first, last)}


@pytest.mark.parametrize("favicons", [
    # The sizes of one logo, put up together, each its own file.
    [_icon(f"https://www.example.fr/logo-{n}.png", "2021-02", "2023-05", str(n) * 64) for n in (1, 2, 3, 4)],
    # The logo of the pages is no icon of the site.
    [_icon("https://www.example.fr/favicon.ico", "2015-01", "2016-01", "a" * 64),
     _icon("https://www.example.fr/logo.png", "2018-01", "2020-01", "b" * 64, "logo:og-image")],
    # An .ico kept beside a new .svg, and a size added the last month.
    [_icon("https://www.example.fr/favicon.ico", "2015-01", "2021-01", "a" * 64),
     _icon("https://www.example.fr/icon.svg", "2019-01", "2021-01", "b" * 64),
     _icon("https://www.example.fr/icon-512.png", "2021-01", "2021-01", "c" * 64)],
    # One icon read in http, then in https.
    [_icon("http://www.example.fr/favicon.ico", "2015-01", "2015-06"), _icon("https://example.fr/favicon.ico", "2019-01", "2021-01")],
])
def test_icons_served_together_are_no_change(favicons):
    assert _hl({"favicons": favicons}, "favicons") == []


def test_one_replacement_is_one_change_whatever_the_sizes():
    favicons = [_icon("data:image/png;base64,AAAA", "2011-03", "2013-09")]
    favicons += [_icon(f"https://www.example.fr/logo-{n}.png", "2021-02", "2023-05", str(n) * 64) for n in (1, 2, 3)]
    [h] = _hl({"favicons": favicons}, "favicons")
    assert (h["title"], h["params"]["count"]) == ("1 favicon change(s) detected", 1)
    assert h["values"][0] == "data:image/png;base64,AAAA" and len(h["values"]) == 4


def test_a_replacement_within_the_month_is_a_change():
    favicons = [_icon("https://www.example.fr/old.ico", "2019-01", "2020-05", "a" * 64),
                _icon("https://www.example.fr/new.ico", "2020-05", "2021-01", "b" * 64)]
    [h] = _hl({"favicons": favicons}, "favicons")
    assert h["params"]["count"] == 1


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
    ("endpoints", "/config.php.bak"), ("endpoints", "/id_rsa"), ("endpoints", "/index.php.old"),
    ("endpoints", "/index.php.orig"), ("endpoints", "/config.yml"), ("assets", "/backup/site.zip"), ("assets", "/dump.sql.gz"),
])
def test_a_sensitive_file_path_is_a_leak(category, path):
    results = {category: [{"path": path, **_seen("2020-01", "2020-01")}]}
    levels = [(h["severity"], h["values"]) for h in _hl(results, category)]
    assert levels == [("LEAK", [path])]


@pytest.mark.parametrize("path,level", [
    ("/phpmyadmin/", "PIVOT"), ("/server-status", "PIVOT"), ("/logs/error.log", "PIVOT"), ("/phpinfo.php", "PIVOT"),
    ("/.DS_Store", "PIVOT"), ("/adminer.php", "PIVOT"), ("/wp-content/debug.log", "PIVOT"),
    # wp-config.php runs, it is not read; a Keynote is no key; a manifest is context.
    ("/wp-config.php", None), ("/slides/keynote-2019.key", None), ("/config.json", None), ("/composer.json", None),
])
def test_a_linked_file_has_the_level_the_sensitive_files_give_it(path, level):
    """The same link was a leak here and a lead, or nothing, there."""
    from services.extractor.sensitive_paths_extract import classify
    found = classify(path)
    assert (found[1] if found and found[1] != "CONTEXT" else None) == level
    results = {"endpoints": [{"path": path, **_seen("2020-01", "2020-01")}]}
    assert [h["severity"] for h in _hl(results, "endpoints") if h["key"] != "pivot.endpoints.routes"] == ([level] if level else [])


@pytest.mark.parametrize("path", ["/backup/", "/dump", "/sauvegarde/offres", "/archives/site.old"])
def test_a_path_whose_name_only_suggests_is_a_lead(path):
    results = {"endpoints": [{"path": path, **_seen("2020-01", "2020-01")}]}
    [h] = _hl(results, "endpoints")
    assert (h["severity"], h["key"], h["values"]) == ("PIVOT", "pivot.endpoints.telling_names", [path])


@pytest.mark.parametrize("category,path", [
    ("endpoints", "/tag/backup"), ("endpoints", "/category/sauvegarde"), ("endpoints", "/blog/tags/dump/"),
    ("assets", "/downloads/app-2.4.1.zip"), ("assets", "/presse/kit-presse.zip"), ("assets", "/feed.gz"),
    ("assets", "/wp-content/uploads/logo-hd.zip"), ("assets", "/themes/www-acme-theme.zip"),
])
def test_labels_press_material_and_downloads_are_nothing(category, path):
    results = {category: [{"path": path, **_seen("2020-01", "2020-01")}]}
    assert _hl(results, category) == []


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


# ---------------------------------------------------------------------------
# The order of the leaks, and one level per value
# ---------------------------------------------------------------------------

def test_secrets_come_before_files_and_files_before_the_rest():
    results = {
        "assets": [{"path": "/backup/site.zip", **_seen("2020-01", "2020-01")}],
        "endpoints": [{"path": "/.env", **_seen("2020-01", "2020-01")}],
        "internal_ips": [{"ip": "10.45.3.12", **_seen("2020-01", "2020-01")}],
        "linked_documents": [{"url": "/f/mots-de-passe.xlsx", **_seen("2020-01", "2020-01")}],
        "assigned_secrets": [{"value": "DB_PASSWORD=****", **_seen("2020-01", "2020-01")}],
        "api_keys": [{"type": "AWS", "value": "x", "tier": "secret", **_seen("2020-01", "2020-01")}],
        "phones": [{"value": "+33199001234", **_seen("2020-01", "2020-01")}],
    }
    assert [h["category"] for h in compute_highlights(results, DOMAIN)] == [
        "assigned_secrets", "api_keys", "linked_documents", "endpoints", "assets", "internal_ips", "phones"]


def test_a_value_keeps_the_most_serious_level_it_is_given():
    """A row's level is read from the value it shows. Two tokens of one issuer
    are cut to the same text: the harmless one hid the other."""
    shown = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJpc3MiOiJz..."
    results = {"jwt_tokens": [
        {"token": shown, "alg": "HS256", "sensitive_claims": ["role"], **_seen("2020-01", "2020-01")},
        {"token": shown, "alg": "HS256", "sensitive_claims": [], **_seen("2020-01", "2020-01")},
        {"token": "eyJother...", "alg": "HS256", "sensitive_claims": [], **_seen("2020-01", "2020-01")},
    ]}
    assert [(h["severity"], h["values"]) for h in _hl(results, "jwt_tokens")] == [
        ("LEAK", [shown]), ("PIVOT", ["eyJother..."])]


# ---------------------------------------------------------------------------
# Mailboxes, comments and fields that every site has
# ---------------------------------------------------------------------------

def test_a_mailbox_of_a_service_is_generic_and_a_person_s_is_named():
    values = ["vae", "admissions", "scolarite", "inscription", "candidature", "root", "helpdesk", "contact.paris",
              "sales-uk", "press.office", "it-support", "customerservice", "jdupont", "it.rossi", "p.lefebvre"]
    results = {"emails": [{"value": f"{v}@{DOMAIN}", **_seen("2020-01", "2020-01")} for v in values]}
    levels = {h["key"]: h["values"] for h in _hl(results, "emails")}
    assert levels["pivot.emails.named"] == [f"{v}@{DOMAIN}" for v in ("jdupont", "it.rossi", "p.lefebvre")]
    assert len(levels["context.emails.generic"]) == len(values) - 3


def test_the_signature_of_a_cache_plugin_or_a_template_part_is_no_developer_note():
    comments = ["This website is like a Rocket, isn't it? Performance optimized by WP Rocket. Debug: cached@1234567890",
                "W3 Total Cache used debug: enabled", "Login Modal", "admin menu start", "/.login-box",
                "TODO remove the staging link"]
    results = {"html_comments": [{"comment": c, **_seen("2020-01", "2020-01")} for c in comments]}
    [h] = _hl(results, "html_comments")
    assert (h["key"], h["values"]) == ("pivot.html_comments.notes", ["TODO remove the staging link"])


def test_the_standard_fields_of_a_cms_are_no_lead():
    fields = [("comment_post_ID", "1234"), ("post_type", "product"), ("orderby", "date"), ("_wpcf7_locale", "fr_FR"),
              ("submit", "Envoyer"), ("charset", "utf-8"), ("_wpnonce", "a1b2c3d4e5"), ("client_id", "42")]
    results = {"hidden_fields": [{"name": n, "value": v, **_seen("2020-01", "2020-01")} for n, v in fields]}
    [h] = _hl(results, "hidden_fields")
    assert h["params"]["count"] == 1 and "client_id=42" in h["detail"]


# ---------------------------------------------------------------------------
# What says nothing of the owner
# ---------------------------------------------------------------------------

def test_a_certification_number_is_no_company_identifier():
    results = {"french_business_ids": [
        {"type": "rncp", "value": "RNCP12345", "validated": True, **_seen("2020-01", "2020-01")},
        {"type": "siret", "value": "12345678200010", "validated": True, **_seen("2020-01", "2020-01")}]}
    [h] = _hl(results, "french_business_ids")
    assert h["values"] == ["12345678200010"]


def test_a_matomo_site_number_is_no_lead_of_an_operator():
    results = {"analytics_trackers": [{"type": "matomo", "id": "3", **_seen("2020-01", "2020-01")}]}
    assert _hl(results, "analytics_trackers") == []
    results["analytics_trackers"].append({"type": "GA_Universal", "id": "UA-3812345-1", **_seen("2020-01", "2020-01")})
    [h] = _hl(results, "analytics_trackers")
    assert h["params"]["count"] == 1


def test_the_paths_every_linux_has_are_no_layout_of_the_server():
    from tests.category_cases import scan
    results = scan("<p>Open /etc/apache2/apache2.conf and restart. Logs are in /var/log/nginx/error.log, data in "
                   "/var/lib/mysql/, docs in /usr/share/doc/git/. The site is in /var/www/acme/htdocs/index.php.</p>",
                   domain=DOMAIN)
    assert {"/etc/apache2/apache2.conf", "/var/www/acme/htdocs/index.php"} <= {p["value"] for p in results["server_paths"]}
    [h] = _hl(results, "server_paths")
    assert (h["key"], h["values"]) == ("pivot.server_paths", ["/var/www/acme/htdocs/index.php"])


def test_a_parked_domain_is_said_with_its_period():
    results = {"external_resources": [
        {"value": "script:img.sedoparking.com", "kind": "script", "host": "img.sedoparking.com", **_seen("2009-02", "2011-06")},
        {"value": "image:cdn.dan.com", "kind": "image", "host": "cdn.dan.com", **_seen("2019-01", "2019-01")}]}
    [h] = [h for h in _hl(results, "external_resources") if h["key"] == "pivot.external_resources.parking"]
    assert h["title"] == "Domain for sale or parked, from 2009-02 to 2011-06"
    assert h["params"] == {"from": "2009-02", "to": "2011-06"} and h["values"] == ["script:img.sedoparking.com"]
    # A marketplace a real site loads a button from says nothing of the sort.
    results["external_resources"].pop(0)
    assert not [h for h in _hl(results, "external_resources") if h["key"] == "pivot.external_resources.parking"]


def test_two_sales_years_apart_are_two_periods():
    """The site lived between them: its pages of then are not the seller's."""
    results = {"external_resources": [
        {"value": "script:img.sedoparking.com", "kind": "script", "host": "img.sedoparking.com", **_seen("2009-02", "2011-06")},
        {"value": "script:www.bodis.com", "kind": "script", "host": "www.bodis.com", **_seen("2019-04", "2022-03")},
        {"value": "script:cdn.bodiscdn.com", "kind": "script", "host": "cdn.bodiscdn.com", **_seen("2022-03", "2022-09")}]}
    found = [(h["params"], h["values"]) for h in _hl(results, "external_resources")
             if h["key"] == "pivot.external_resources.parking"]
    assert found == [({"from": "2009-02", "to": "2011-06"}, ["script:img.sedoparking.com"]),
                     ({"from": "2019-04", "to": "2022-09"}, ["script:www.bodis.com", "script:cdn.bodiscdn.com"])]
    [tip] = {h["pivot_tip"] for h in _hl(results, "external_resources") if h["key"] == "pivot.external_resources.parking"}
    assert "period" not in tip


def test_only_a_cms_component_with_its_version_is_counted_as_one():
    results = {"cms_components": [
        {"value": "wordpress plugin elementor 3.25.10", "slug": "elementor", "version": "3.25.10", **_seen("2020-01", "2020-01")},
        {"value": "wordpress plugin elementor", "slug": "elementor", "version": "", **_seen("2020-01", "2020-01")},
        {"value": "wordpress theme twentytwenty", "slug": "twentytwenty", "version": "", **_seen("2020-01", "2020-01")}]}
    by_key = {h["key"]: (h["severity"], h["title"], h["values"]) for h in _hl(results, "cms_components")}
    assert by_key == {
        "pivot.cms_components": ("PIVOT", "1 CMS component version(s)", ["wordpress plugin elementor 3.25.10"]),
        "context.cms_components": ("CONTEXT", "2 CMS component(s) without a version",
                                   ["wordpress plugin elementor", "wordpress theme twentytwenty"])}


# ---------------------------------------------------------------------------
# What a site cites is not its own
# ---------------------------------------------------------------------------

def test_a_domain_cited_or_allowed_is_not_the_owner_s():
    """A policy that lets a payment page receive the forms, a federation the
    site is a member of, its page in a directory: none is a domain of its own."""
    from tests.category_cases import scan
    ld = {"@type": "Organization", "memberOf": {"url": "https://www.chamber.example/"},
          "sameAs": ["https://www.directory.example/pros/acme", "https://www.acme-group.example/"]}
    html = (f'<link rel="canonical" href="https://www.acme-shop.example/">'
            f'<script type="application/ld+json">{json.dumps(ld)}</script>')
    results = scan(html, {"content-security-policy": "form-action https://pay.provider.example"}, domain=DOMAIN)
    by_key = {h["key"]: h["values"] for h in _hl(results, "related_domains")}
    assert by_key["pivot.related_domains"] == ["canonical: www.acme-shop.example", "jsonld_sameAs: www.acme-group.example"]


def test_a_domain_cited_or_allowed_has_its_own_line():
    """As the scans that read them hold them: declared, by their relation."""
    def found(relation, domain, url):
        return {"value": f"{relation}: {domain}", "relation": relation, "domain": domain, "evidence_url": url,
                "strength": "weak" if relation == "js_redirect" else "declared", **_seen("2020-01", "2020-01")}
    results = {"related_domains": [
        found("canonical", "www.acme-shop.example", "https://www.acme-shop.example/"),
        found("js_redirect", "new-brand.example", "https://new-brand.example/"),
        found("csp_form_action", "pay.provider.example", "https://pay.provider.example"),
        found("jsonld_memberOf", "www.chamber.example", "https://www.chamber.example/"),
        found("jsonld_sameAs", "www.directory.example", "https://www.directory.example/pros/acme")]}
    by_key = {h["key"]: h["values"] for h in _hl(results, "related_domains")}
    assert by_key == {"pivot.related_domains": ["canonical: www.acme-shop.example"],
                      "context.related_domains.redirects": ["js_redirect: new-brand.example"],
                      "context.related_domains.cited": ["csp_form_action: pay.provider.example",
                                                        "jsonld_memberOf: www.chamber.example",
                                                        "jsonld_sameAs: www.directory.example"]}


@pytest.mark.parametrize("category,item", [
    ("job_boards", {"platform": "lever", "slug": "acme"}),
    ("bug_bounty_programs", {"platform": "hackerone", "handle": "acme"}),
    ("email_marketing", {"platform": "mailchimp", "account_id": "a1b2c3"}),
    ("support_chat", {"vendor": "crisp", "tenant_id": "0f0f0f0f"}),
    ("payment_processors", {"processor": "shopify", "merchant_id": "acme-shop"}),
    ("captcha_providers", {"provider": "hcaptcha", "sitekey": "a1b2c3d4-0000-4000-8000-a1b2c3d4e5f6"}),
    ("affiliate_ids", {"network": "amazon", "affiliate_id": "acme-21"}),
])
def test_an_account_the_page_only_cites_is_no_lead(category, item):
    own = {**item, **_seen("2020-01", "2020-01")}
    cited = {**own, "cited": True}
    assert [h["severity"] for h in _hl({category: [own]}, category)] == ["PIVOT"]
    assert [h for h in _hl({category: [cited]}, category) if h["severity"] == "PIVOT"] == []


# ---------------------------------------------------------------------------
# Titles and tips that said more than the finding
# ---------------------------------------------------------------------------

def test_the_adsense_detail_writes_the_id_once():
    results = {"adsense_ids": [{"type": "adsense_publisher", "id": "ca-pub-1234567890123456", **_seen("2020-01", "2020-01")}]}
    [h] = _hl(results, "adsense_ids")
    assert h["detail"] == "ca-pub-1234567890123456"
    assert "unless the host or the site builder" in h["pivot_tip"]


def test_an_address_read_in_the_text_is_not_said_to_be_structured_data():
    results = {"addresses": [{"street": "12 rue de l'Église", "postal_code": "30000", "city": "Nîmes", **_seen("1999-03", "1999-03")}],
               "organizations": [{"name": "Acme SARL", **_seen("1999-03", "1999-03")}]}
    titles = {h["key"]: h["title"] for h in compute_highlights(results, DOMAIN)}
    assert titles["pivot.addresses"] == "1 postal address(es)"
    assert titles["pivot.organizations"] == "1 organisation(s) named by the site"


def test_a_personal_address_may_be_a_visitor_s():
    results = {"emails": [{"value": "jerome.visiteur@gmail.com", **_seen("2000-03", "2000-03")}]}
    [h] = _hl(results, "emails")
    assert "a visitor's" in h["pivot_tip"] and "often" not in h["pivot_tip"]


def test_profiles_and_links_have_no_line_at_the_level_never_put_forward():
    results = {"social_profiles": [{"platform": "twitter", "handle": "acme", "url": "https://twitter.com/acme", **_seen("2020-01", "2020-01")}],
               "outgoing_links": [{"url": "https://partner.example/", "category": "other", **_seen("2020-01", "2020-01")}]}
    assert {h["severity"] for h in compute_highlights(results, DOMAIN)} == {"PIVOT"}


def test_an_address_of_an_example_is_no_lead():
    results = {"crypto_addresses": [
        {"type": "btc", "address": "1A1zP1eP5QGefi2DMPTfTL5SLmv7DivfNa", **_seen("2020-01", "2020-01")},
        {"type": "btc", "address": "bc1qw508d6qejxtdg4y5r3zarvary0c5xw7kv8f3t4", **_seen("2020-01", "2020-01")},
        {"type": "eth", "address": "0x5aAeb6053F3E94C9b9A09f33669435E7Ef1BeAed", **_seen("2020-01", "2020-01")},
        {"type": "eth", "address": "0x000000000000000000000000000000000000dEaD", **_seen("2020-01", "2020-01")}]}
    assert _hl(results, "crypto_addresses") == []
    results["crypto_addresses"].append({"type": "eth", "address": "0x52908400098527886E0F7030069857D2E4169EE7", **_seen("2020-01", "2020-01")})
    [h] = _hl(results, "crypto_addresses")
    assert h["params"]["count"] == 1


def test_an_address_given_as_an_example_is_said_so():
    results = {"internal_ips": [{"ip": "10.0.1.42", "example": True, **_seen("2020-01", "2020-01")}]}
    [h] = _hl(results, "internal_ips")
    assert (h["severity"], h["title"]) == ("CONTEXT", "1 default address(es) or address(es) given as an example")
