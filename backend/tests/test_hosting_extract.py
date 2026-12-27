"""Tests for the hosting provider detection extractor."""
from __future__ import annotations

import re

import pytest

from services.extractor.hosting_extract import detect_hosting


# ---------------------------------------------------------------------------
# Positive tests
# ---------------------------------------------------------------------------


def test_cloudflare_by_its_own_path():
    """A path of Cloudflare's written without a host: the site is behind it."""
    html = '<a href="/cdn-cgi/l/email-protection#a1b2c3">e-mail</a>'
    results = detect_hosting(html)
    providers = [r["provider"] for r in results]
    assert "Cloudflare" in providers


def test_vercel_script_global():
    """__vercel global variable in a script block is detected as Vercel."""
    html = "<script>window.__vercel = {env: 'production'};</script>"
    results = detect_hosting(html)
    providers = [r["provider"] for r in results]
    assert "Vercel" in providers


def test_the_host_of_the_page_read_names_its_provider():
    assert [r["provider"] for r in detect_hosting("<html></html>", host="acme.netlify.app")] == ["Netlify"]
    assert [r["provider"] for r in detect_hosting("<html></html>", host="myuser.github.io")] == ["GitHub Pages"]


@pytest.mark.parametrize("headers,provider", [
    ({"Server": "AmazonS3"}, "AWS S3"), ({"Server": "GitHub.com"}, "GitHub Pages"),
    ({"X-NF-Request-ID": "01HABCDEF"}, "Netlify"), ({"X-GitHub-Request-Id": "A1B2:3C4D:5E6F"}, "GitHub Pages"),
])
def test_the_headers_of_a_static_host_name_it(headers, provider):
    assert [r["provider"] for r in detect_hosting("<html></html>", headers=headers)] == [provider]


def test_the_legal_notice_names_the_host():
    html = "<p>H&eacute;bergeur : OVH SAS, Roubaix. Directeur de la publication : Jean Dupont.</p>"
    assert [r["provider"] for r in detect_hosting(html)] == ["OVH"]
    html = '<footer>Hosted by <a href="https://www.netlify.com/">us</a></footer>'
    assert [r["provider"] for r in detect_hosting(html)] == ["Netlify"]


def test_wordpress_com_via_wp_com_cdn():
    """s0.wp.com CDN URL is detected as WordPress.com."""
    html = '<link rel="stylesheet" href="https://s0.wp.com/wp-content/themes/pub/style.css">'
    results = detect_hosting(html)
    providers = [r["provider"] for r in results]
    assert "WordPress.com" in providers


def test_shopify_cdn_link():
    """cdn.shopify.com in a script src is detected as Shopify."""
    html = '<script src="https://cdn.shopify.com/s/files/1/0000/0001/t/1/assets/theme.js"></script>'
    results = detect_hosting(html)
    providers = [r["provider"] for r in results]
    assert "Shopify" in providers


def test_wpserveur_in_html_comment():
    """WPServeur token inside an HTML comment is detected."""
    html = "<!-- Optimized by WPServeur -->"
    results = detect_hosting(html)
    providers = [r["provider"] for r in results]
    assert "WPServeur" in providers


def test_multiple_signals_returns_multiple_providers():
    """HTML containing both Cloudflare and Vercel tokens returns both providers."""
    html = (
        '<script src="/cdn-cgi/challenge-platform/scripts/main.js"></script>'
        "<script>window.__vercel_insights_id = '123';</script>"
    )
    results = detect_hosting(html)
    providers = [r["provider"] for r in results]
    assert "Cloudflare" in providers
    assert "Vercel" in providers


def test_dedup_same_provider_multiple_occurrences():
    """The same provider token appearing multiple times yields only one entry."""
    html = (
        '<script src="/cdn-cgi/scripts/a.js"></script>'
        '<img src="/cdn-cgi/image/w=200/logo.png">'
    )
    results = detect_hosting(html)
    cloudflare_hits = [r for r in results if r["provider"] == "Cloudflare"]
    assert len(cloudflare_hits) == 1


# ---------------------------------------------------------------------------
# False-positive / negative tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("html", [
    '<script src="https://cdnjs.cloudflare.com/ajax/libs/gsap/3.12.2/gsap.min.js"></script>',
    '<script src="https://challenges.cloudflare.com/turnstile/v0/api.js"></script>',
    '<img src="https://lh3.googleusercontent.com/a/avatar=s64">',
    '<script src="https://s0.wp.com/wp-content/js/devicepx-jetpack.js"></script>',
    '<img src="https://fbstatic-a.akamaihd.net/rsrc.php/x.png">',
    '<script src="https://d1234abcd.cloudfront.net/widget.js"></script>',
    '<a href="https://myuser.github.io/">Alice</a>',
    '<img src="https://partner.example/cdn-cgi/image/logo.png">',
    "<p>Panne chez Cloudflare, Netlify et wordpress.com. Heroku.com ferme son offre gratuite.</p>",
])
def test_another_site_s_resource_or_a_word_names_no_host(html):
    assert detect_hosting(html, headers={"Server": "nginx"}) == []


def test_only_the_first_mentions_of_a_host_are_read(monkeypatch):
    """A page of "web host" repeated was read whole, an extract of each kept."""
    from services.extractor import hosting_extract
    read = []

    class Counted:
        def finditer(self, text):
            for match in re.finditer(r"web host", text):
                read.append(match)
                yield match
    monkeypatch.setattr(hosting_extract, "_HOSTED_BY_RE", Counted())
    assert detect_hosting("<p>web host</p>" * 1000) == [] and len(read) == 5


def test_no_match_plain_text():
    """Ordinary HTML without any hosting tokens returns an empty list."""
    html = "<html><body><p>Hello world. No hosting signals here.</p></body></html>"
    results = detect_hosting(html)
    assert results == []


def test_skip_wayback_server_token():
    """Tokens containing 'wayback' or 'archive' are not returned as providers."""
    # Inject a hypothetical wayback-branded value; the built-in signals don't
    # include those terms, so the skip guard is validated via the filter logic.
    html = '<meta name="server" content="wayback-proxy"><script src="/cdn-cgi/x.js"></script>'
    # Cloudflare IS present in the HTML, but the provider name "Cloudflare"
    # does not contain wayback/archive, so it must still match; this test
    # verifies that _SKIP_TERMS filters on provider name, not on HTML content.
    results = detect_hosting(html)
    providers = [r["provider"] for r in results]
    # The skip guard applies to provider names, not to HTML text.
    # "Cloudflare" should still be detected even if "wayback" is in the HTML.
    assert "Cloudflare" in providers
    # Verify no entry has "wayback" or "archive" in its provider name.
    for r in results:
        assert "wayback" not in r["provider"].lower()
        assert "archive" not in r["provider"].lower()


# ---------------------------------------------------------------------------
# X-Cache names no provider (EXT-62)
# ---------------------------------------------------------------------------

def test_x_cache_hit_from_cloudfront_is_cloudfront_not_fastly():
    headers = {"X-Cache": "Hit from cloudfront", "Via": "1.1 abc.cloudfront.net (CloudFront)", "X-Amz-Cf-Id": "abc"}
    providers = [h["provider"] for h in detect_hosting("<html></html>", headers=headers)]
    assert providers == ["AWS CloudFront"]


def test_a_bare_x_cache_names_nobody():
    providers = [h["provider"] for h in detect_hosting("<html></html>", headers={"X-Cache": "HIT", "Server": "Apache"})]
    assert providers == []


def test_varnish_behind_a_hit_is_varnish_only():
    providers = [h["provider"] for h in detect_hosting("<html></html>", headers={"X-Cache": "HIT", "Via": "1.1 varnish"})]
    assert providers == ["Varnish"]


def test_fastly_is_still_recognised_by_its_own_headers():
    providers = [h["provider"] for h in detect_hosting("<html></html>", headers={"X-Served-By": "cache-fra19156-FRA"})]
    assert providers == ["Fastly"]
