"""related_domains: what the site declares about other domains."""
from __future__ import annotations

import json

import pytest

from services.extractor import extract_all
from tests.category_cases import DOMAIN, found, values


def test_link_meta_frame_declarations():
    page = ('<html><head><link rel="canonical" href="https://www.newbrand.io/page"><link rel="alternate" hreflang="de" '
            'href="https://www.acme.de/"><meta http-equiv="refresh" content="0; url=https://www.newbrand.io/"></head>'
            '<frameset><frame src="http://monsite.free.fr/index.html"></frameset></html>')
    assert set(values("related_domains", page)) == {"canonical: www.newbrand.io", "hreflang: www.acme.de",
                                                     "meta_refresh: www.newbrand.io", "frameset: monsite.free.fr"}


def test_jsonld_organisations_and_same_as():
    data = {"@context": "https://schema.org", "@type": "Organization", "name": "Acme",
            "parentOrganization": {"@type": "Organization", "url": "https://www.acme-group.com/"},
            "sameAs": ["https://twitter.com/acme", "https://www.acme-shop.eu/"]}
    page = f'<script type="application/ld+json">{json.dumps(data)}</script>'
    assert set(values("related_domains", page)) == {"jsonld_parentOrganization: www.acme-group.com",
                                                     "jsonld_sameAs: www.acme-shop.eu"}


def test_headers_cors_and_cookie():
    # The policy names the providers that take the forms and embed the site:
    # csp_sources lists them, they are not the site's.
    items = {i["value"]: i for i in found("related_domains", "<p>x</p>", headers={
        "access-control-allow-origin": "https://app.acme-portal.com",
        "content-security-policy": "frame-ancestors 'self' https://*.acme-partner.net; form-action https://pay.provider.com",
        "set-cookie": "sid=1; Domain=.acme-group.com; Path=/"})}
    assert set(items) == {"cors_origin: app.acme-portal.com", "cookie_domain: acme-group.com"}
    assert all(i["strength"] == "declared" for i in items.values())


def _ld(data: dict) -> str:
    return f'<script type="application/ld+json">{json.dumps(data)}</script>'


@pytest.mark.parametrize("html", [
    # The brand of a product the site sells, even through its sameAs.
    _ld({"@type": "Product", "name": "Shoe", "brand": {"@type": "Brand", "url": "https://www.shoemaker.example/"}}),
    _ld({"@type": "Product", "name": "Shoe", "brand": {"@type": "Brand", "sameAs": "https://www.shoemaker.example/"}}),
    # A federation the site is a member of.
    _ld({"@type": "Organization", "name": "Acme", "memberOf": {"@type": "Organization", "url": "https://www.federation.example/"}}),
    # Its page in a directory.
    _ld({"@type": "Hotel", "name": "Lac", "sameAs": ["https://www.directory.example/pros/07654321",
                                                     "https://www.reviews.example/biz/hotel-du-lac?ref=1"]}),
])
def test_what_the_site_only_cites_is_not_its_own(html):
    assert values("related_domains", html) == []


_FRAMES = '<html><frameset>{}</frameset></html>'


def test_a_frame_of_a_partner_beside_the_sites_own_is_embedded():
    page = _FRAMES.format('<frame src="cadres/menu.html"><frame src="http://www.example.fr/cadres/accueil.html">'
                          '<frame src="http://www.partner.example/bandeau.html">')
    assert values("related_domains", page) == []
    assert values("iframe_sources", page) == ["http://www.partner.example/bandeau.html"]


def test_frames_of_two_other_sites_are_embedded():
    page = _FRAMES.format('<frame src="http://www.ads-a.example/x.html"><frame src="http://www.ads-b.example/y.html">')
    assert values("related_domains", page) == []
    assert len(values("iframe_sources", page)) == 2


def test_one_other_site_in_every_frame_is_domain_masking():
    page = _FRAMES.format('<frame src="http://www.real-site.example/index.html"><frame src="about:blank">')
    assert values("related_domains", page) == ["frameset: www.real-site.example"]
    # Said once, as the site it masks, not as a frame it embeds.
    page = _FRAMES.format('<frame src="https://www.real-site.example/a.html"><frame src="https://www.real-site.example/b.html">')
    assert values("related_domains", page) == ["frameset: www.real-site.example"]
    assert values("iframe_sources", page) == []


def test_two_accounts_on_one_shared_host_are_two_values():
    page = ('<meta http-equiv="refresh" content="0; url=https://sites.google.com/view/club-a/accueil.html">'
            '<link rel="canonical" href="https://sites.google.com/view/club-b">'
            '<link rel="alternate" hreflang="en" href="http://www.univ.example/~dupont/a/b.html">')
    items = {i["value"]: i["domain"] for i in found("related_domains", page)}
    assert items == {"meta_refresh: sites.google.com/view/club-a": "sites.google.com",
                     "canonical: sites.google.com/view/club-b": "sites.google.com",
                     "hreflang: www.univ.example/~dupont": "www.univ.example"}


@pytest.mark.parametrize("first,second,value", [
    ("https://sites.google.com/site/acmeclub/accueil", "https://sites.google.com/site/acmeclub/contact",
     "canonical: sites.google.com/site/acmeclub"),
    ("http://perso.wanadoo.fr/pierre.martin/photos/vacances.htm", "http://perso.wanadoo.fr/pierre.martin/index.htm",
     "canonical: perso.wanadoo.fr/pierre.martin"),
    ("https://www.facebook.com/acmeclub/posts/123456", "https://www.facebook.com/acmeclub",
     "canonical: www.facebook.com/acmeclub"),
])
def test_two_pages_of_one_account_are_one_value(first, second, value):
    pages = [{"url": f"https://www.{DOMAIN}/{i}", "timestamp": "20200115000000", "response_headers": None,
              "html": f'<html><head><link rel="canonical" href="{href}"></head></html>'} for i, href in enumerate((first, second))]
    assert [i["value"] for i in extract_all(pages, DOMAIN)["related_domains"]] == [value]


def test_a_facebook_profile_keeps_its_id():
    assert values("related_domains", '<meta http-equiv="refresh" content="0; url=https://www.facebook.com/profile.php?id=100012345678901">') \
        == ["meta_refresh: www.facebook.com/profile.php?id=100012345678901"]


def test_a_script_redirect_is_weak():
    item, = found("related_domains", '<script>window.location.href = "https://www.newbrand.io/";</script>')
    assert item["relation"] == "js_redirect" and item["strength"] == "weak"


@pytest.mark.parametrize("html", [
    '<link rel="canonical" href="https://www.example.fr/page">',
    '<link rel="alternate" hreflang="en" href="https://en.example.fr/">',
    '<script>if (x) { window.location = "/home"; }</script>',
    '<a href="https://www.other.org/">a plain link is no statement</a>',
    '<script type="application/ld+json">{"sameAs": ["https://www.facebook.com/acme"]}</script>',
    '<link rel="stylesheet" href="https://cdn.other.org/a.css">',
])
def test_the_target_itself_and_plain_links_are_not_related_domains(html):
    assert values("related_domains", html) == []
