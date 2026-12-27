"""Each of the categories has one page that fills it and one that must not,
end to end: extract_all, then finalize_accum, then item_value.

Fourteen categories were only checked by "the key exists": their extractor
was tested alone, never what the report reads of it. A category added to
ALL_CATEGORIES without a case here fails the first test.
"""
from __future__ import annotations

import json
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from services.extractor import compute_highlights, extract_all  # noqa: E402
from services.extractor.finalize import ALL_CATEGORIES  # noqa: E402
from services.extractor.item_values import item_value  # noqa: E402
from tests.fake_secrets import BASE62, BASE64URL, token  # noqa: E402

DOMAIN = "example.fr"
_JWT = ("eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9." + "eyJzdWIiOiJ1c2VyLTQyIiwicm9sZSI6ImVkaXRvciJ9."
        + token(43, BASE64URL, "contract-jwt"))
_LISTING = ("<html><head><title>Index of /backup</title></head><body><h1>Index of /backup</h1><pre>"
            '<a href="/">Parent Directory</a>\n<a href="db.sql.gz">db.sql.gz</a>\n<a href="site.zip">site.zip</a>'
            "</pre></body></html>")
_ORG = {"@context": "https://schema.org", "@type": "Organization", "name": "Acme SAS",
        "address": {"@type": "PostalAddress", "streetAddress": "12 rue de la Paix",
                    "addressLocality": "Paris", "postalCode": "75002"}}


def _ld(obj) -> str:
    return f'<script type="application/ld+json">{json.dumps(obj)}</script>'


# category -> (page that fills it, page that must leave it empty); a page is
# html, or (html, headers).
CONTRACT = {
    "emails": ('<a href="mailto:jean.dupont@example.fr">x</a>', '<img src="/img/logo@2x.png">'),
    "subdomains": ('<a href="https://blog.example.fr/">blog</a>', '<a href="https://blog.example.frites.com/">x</a>'),
    "api_keys": ("<script>var k='sk_" + "live_" + token(24, BASE62, "contract") + "';</script>",
                 "<pre>sk_" + "live_" + "x" * 24 + "</pre>"),
    "cloud_buckets": ('<img src="https://acme.s3.amazonaws.com/a.png">', "<p>Amazon S3 est un service</p>"),
    "analytics_trackers": ("<script>ga('create','UA-7654321-2','auto');</script>",
                           "<script>gtag('config','GTM-XXXXXX');</script>"),
    "endpoints": ('<a href="/admin/login">admin</a>', '<a href="https://other.org/admin">x</a>'),
    "assets": ('<script src="/js/app.js"></script>', '<script src="https://cdn.other.org/x.js"></script>'),
    "social_profiles": ('<a href="https://twitter.com/AcmeFR">t</a>', '<a href="https://twitter.com/intent/tweet?x=1">t</a>'),
    "technologies": ('<script src="/js/jquery.min.js"></script>', "<p>jQuery est une bibliothèque</p>"),
    "persons": ('<meta name="author" content="Jean Dupont">', '<meta name="author" content="admin">'),
    "phones": ("<p>Tél : 01 42 68 53 00</p>", "<p>Du 01 02 2020 au 03 04 2021</p>"),
    "organizations": (_ld(_ORG), _ld({"@type": "Event", "name": "Salon 2020"})),
    "addresses": (_ld(_ORG), _ld({"@type": "Organization", "name": "Acme", "address": {"@type": "PostalAddress"}})),
    "linked_documents": ('<a href="/docs/rapport.pdf">rapport</a>', '<a href="/download?file=report.pdf">x</a>'),
    "html_comments": ("<!-- TODO: remove the old contact form -->", "<!-- Google Tag Manager -->"),
    "meta_info": ('<meta name="description" content="Acme accompagne les entreprises depuis 2001.">', "<p>x</p>"),
    "html_titles": ("<html><head><title>Acme - Accueil</title></head><body></body></html>", "<p>x</p>"),
    "jwt_tokens": (f"<script>var t='{_JWT}';</script>", "<p>eyJ" + token(20, BASE62, "c") + "</p>"),
    "directory_listings": (_LISTING, "<title>Index of /films - Blog de Jean</title>"),
    "hidden_fields": ('<form><input type="hidden" name="redirect" value="/merci"></form>',
                      '<form><input type="text" name="q" value="abc"></form>'),
    "internal_ips": ("<p>Serveur de fichiers : 10.20.30.40</p>", "<script>ua='Chrome/127.0.0.0'</script>"),
    "adsense_ids": ('<ins data-ad-client="ca-pub-7391846250193847"></ins>', '<ins data-ad-client="ca-pub-123"></ins>'),
    "verification_tags": ('<meta name="google-site-verification" content="' + token(43, BASE62, "gsv") + '">',
                          '<meta name="google-site-verification" content="XXXXXXXXXXXX">'),
    "iframe_sources": ('<iframe src="https://www.youtube.com/embed/abc"></iframe>', '<iframe src="about:blank"></iframe>'),
    "js_urls": ('<script>var apiUrl = "https://api.example.fr/v1/users";</script>',
                '<script>var u = "https://cdnjs.cloudflare.com/ajax/libs/x/1/x.js";</script>'),
    "connection_strings": ("<pre>postgres://app:S3cretFAKE@db.example.fr:5432/prod</pre>",
                           "<pre>mysql://localhost:3306/test</pre>"),
    "crypto_addresses": ("<p>Bitcoin : 136dJgBD4Gj1PsY6mKkhYszBi95DaKAe35</p>",
                         "<p>Bitcoin : 136dJgBD4Gj1PsY6mKkhYszBi95DaKAe36</p>"),
    "favicons": ('<link rel="icon" href="/favicon.ico">', '<link rel="stylesheet" href="/x.css">'),
    "outgoing_links": ('<a href="https://partner.org/">partenaire</a>', '<a href="https://www.example.fr/x">x</a>'),
    # The provider of the script is not that of the site: its legal notice is.
    "hosting": ('<script src="https://acme.netlify.app/x.js"></script><p>Hébergeur : Netlify</p>', "<p>x</p>"),
    "http_headers": (("<p>x</p>", {"Server": "Apache/2.4.29 (Ubuntu)"}), ("<p>x</p>", {})),
    "french_business_ids": ("<p>SIRET : 732 829 320 00074</p>", "<p>SIRET : 123 456 789 00012</p>"),
    "analytics_ids": ("<script>gtag('config','G-7KXQ2PLM3Z');</script>", "<script>gtag('config','G-XXXXXXXXXX');</script>"),
    "cookie_consent": ('<script src="https://consent.cookiebot.com/uc.js"></script>', "<p>Nous utilisons Cookiebot</p>"),
    "rss_feeds": ('<link rel="alternate" type="application/rss+xml" href="/feed/">',
                  '<link rel="alternate" hreflang="en" href="/en/">'),
    "github_repos": ('<a href="https://github.com/acme-fr/outil">code</a>', '<a href="https://github.com/features">x</a>'),
    "sitemaps_and_robots": ('<a href="/sitemap.xml">plan</a>', '<a href="/plan-du-site">plan</a>'),
    "pgp_keys": ("<p>PGP fingerprint: ABCD 1234 EF56 7890 ABCD 1234 EF56 7890 ABCD 1234</p>",
                 "<p>commit f7d4c8e1a3b9f2e5d6c8a0b1e3d5f7c9a1b3d5f7</p>"),
    "bug_bounty_programs": ('<a href="https://hackerone.com/acmecorp">bounty</a>',
                            '<a href="https://hackerone.com/hacktivity">x</a>'),
    "captcha_providers": ('<script src="https://www.google.com/recaptcha/api.js"></script>', "<p>reCAPTCHA protège ce site</p>"),
    "status_pages": ('<a href="https://acmecorp.statuspage.io">état</a>', '<a href="https://www.statuspage.io/">x</a>'),
    "job_boards": ('<a href="https://boards.greenhouse.io/acmecorp">jobs</a>', '<a href="https://www.greenhouse.io/">x</a>'),
    "auth_providers": ('<a href="https://acmecorp.eu.auth0.com/authorize">login</a>', '<a href="https://auth0.com/docs">x</a>'),
    "support_chat": ('<script src="https://client.crisp.chat/l.js"></script>', '<script>FB.init({app_id: "fbapp1234"});</script>'),
    "email_marketing": ('<form action="https://acme.us5.list-manage.com/subscribe/post"></form>', "<p>Mailchimp</p>"),
    "payment_processors": ('<form action="https://www.paypal.com/cgi-bin/webscr"></form>', "<p>Payez avec PayPal</p>"),
    "mobile_apps": ('<a href="https://apps.apple.com/fr/app/acme/id284882215">app</a>',
                    '<a href="https://itunes.apple.com/fr/album/x/id1400000000">album</a>'),
    "cdn_accounts": ('<img src="https://res.cloudinary.com/acme-media/image/upload/x.jpg">',
                     '<a href="https://cloudinary.com/documentation">x</a>'),
    # The categories added with the registry.
    "source_code_leaks": ("<?php $db_pass = 'Tr0ub4dor'; mysql_connect('sql','root',$db_pass); ?>",
                          "<pre>&lt;?php echo $x; ?&gt;</pre>"),
    "url_credentials": ('<a href="https://deploy:S3cr3tPass@staging.other.org/">x</a>',
                        '<a href="https://user:password@staging.other.org/">x</a>'),
    "assigned_secrets": ('<script>var cfg={"clientSecret":"mB7xQ2vLr9TzK4nWc8Yp"};</script>',
                         '<script>var cfg={"clientSecret":"your-client-secret","passwordHint":"8 characters"};</script>'),
    "error_messages": ("<b>Warning</b>: mysql_connect(): Access denied for user 'acme'@'db1' in "
                       "<b>/home/acme/public_html/db.php</b> on line <b>12</b>",
                       "<p>Our store is back on line. No exception.</p>"),
    "server_paths": ("<!-- /home/acmeweb/public_html/inc/db.php -->", '<a href="/home/about/team">x</a>'),
    "sensitive_paths": ('<a href="/backup/site-2019.sql.gz">dump</a>', '<a href="/wp-config.php">x</a>'),
    "cms_components": ('<script src="/wp-content/plugins/revslider/rs.js?ver=4.1.4"></script>',
                       '<a href="/blog/best-wp-content-plugins/">x</a>'),
    "js_libraries": ('<script src="https://ajax.googleapis.com/ajax/libs/jquery/1.7.2/jquery.min.js"></script>',
                     '<script src="/js/jquery.min.js"></script>'),
    "external_resources": ('<script src="https://cdn.vendor.net/widget.js"></script>',
                           '<script src="https://static.example.fr/a.js"></script>'),
    "csp_sources": (("<p>x</p>", {"content-security-policy": "script-src 'self' https://cdn.vendor.io"}),
                    ("<p>x</p>", {"content-security-policy": "script-src 'nonce-abc'"})),
    "related_domains": ('<link rel="canonical" href="https://www.newbrand.io/page">',
                        '<link rel="canonical" href="https://www.example.fr/page">'),
    "microsoft365_tenants": ("<p>admin@acme.onmicrosoft.com</p>", "<p>login.microsoftonline.com/common/oauth2</p>"),
    "baas_configs": ('<script>var c = {authDomain: "acme-prod-1a2b3.firebaseapp.com"};</script>',
                     "<script>var c = {appId: 'my-app'};</script>"),
    "cloud_resource_ids": ('<script src="https://d1a2b3c4d5e6f7.cloudfront.net/x.js"></script>',
                           "<p>cloudfront.net is a CDN</p>"),
    "affiliate_ids": ('<a href="https://www.amazon.fr/dp/B08N5WRWNW?tag=monblog0c-21">x</a>',
                      '<a href="https://www.amazon.fr/dp/B08N5WRWNW?ref=tag-21">x</a>'),
    "gravatar_hashes": ('<img src="https://secure.gravatar.com/avatar/205e460b479e2e5b48aec07710c08d50?s=96">',
                        '<img src="https://gravatar.com/avatar/00000000000000000000000000000000">'),
    "internal_hosts": ('<a href="http://srv-glpi/">i</a> \\\\SRV-FILES\\compta <!-- sql01.corp.acme.local -->', '<a href="http://contact/">c</a><script>window.app.local=1</script>'),
    "company_registrations": ("<p>Amtsgericht Köln, HRB 41877</p>", "<p>USt-IdNr. DE994120587, Halle HRB, Amtsgericht Köln</p>"),
    "usernames": ('<a href="/author/jdupont/">Jean</a>', '<a href="/user/login">login</a>'),
    "bank_details": ("<p>IBAN : FR76 3000 6000 0112 3456 7890 189</p>", "<p>FR76 3000 6000 0112 3456 7890 188</p>"),
    "invite_links": ('<a href="https://chat.whatsapp.com/Abc123Def456Ghi789Jkl0">w</a>',
                     '<a href="https://t.me/acme_official">channel</a>'),
    "messaging_handles": ('<a href="skype:jean.dupont75?call">s</a>', "<p>skype: call us!</p>"),
    "shared_documents": ('<a href="https://trello.com/b/AbCd1234/roadmap">t</a>', '<a href="https://trello.com/pricing">p</a>'),
    "paste_and_file_hosting": ('<a href="https://pastebin.com/Ab12Cd34">p</a>', '<a href="https://pastebin.com/archive">a</a>'),
    "darknet_addresses": ("<p>duckduckgogg42xjoc72x3sjasowoarfbgcmvfimaftt6twagswzczad.onion</p>",
                          "<p>aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaad.onion</p>"),
}


@pytest.fixture(autouse=True)
def _personal_data_categories_on(monkeypatch):
    """The contract is what a category finds; the setting that keeps the
    personal-data ones off is tested on its own (test_category_registry)."""
    from config import settings
    monkeypatch.setattr(settings, "personal_data_categories", True)


def _scan(page) -> dict:
    html, headers = page if isinstance(page, tuple) else (page, None)
    if not html.startswith("<html"):
        html = f"<html><body>{html}</body></html>"
    return extract_all([{"url": f"https://www.{DOMAIN}/backup/", "timestamp": "20200115000000",
                         "html": html, "response_headers": headers}], DOMAIN)


def test_every_category_has_a_contract():
    assert set(CONTRACT) == set(ALL_CATEGORIES)


@pytest.mark.parametrize("category", ALL_CATEGORIES)
def test_the_category_is_filled_and_reaches_the_report(category):
    results = _scan(CONTRACT[category][0])
    assert set(results) == set(ALL_CATEGORIES)
    items = results[category]
    assert items, f"{category} stayed empty"
    for item in items:
        assert item_value(category, item), item
        assert item["first_seen"] == "2020-01" and item["occurrences"] >= 1
    # The highlights read the result without failing.
    compute_highlights(results, DOMAIN)


@pytest.mark.parametrize("category", ALL_CATEGORIES)
def test_the_category_stays_empty_on_its_near_miss(category):
    items = _scan(CONTRACT[category][1])[category]
    assert items == [], [item_value(category, i) for i in items]
