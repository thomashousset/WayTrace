"""related_domains: what the site declares about other domains."""
from __future__ import annotations

import json

import pytest

from tests.category_cases import found, values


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


def test_headers_cors_csp_cookie():
    items = {i["value"]: i for i in found("related_domains", "<p>x</p>", headers={
        "access-control-allow-origin": "https://app.acme-portal.com",
        "content-security-policy": "frame-ancestors 'self' https://*.acme-partner.net; form-action https://pay.provider.com",
        "set-cookie": "sid=1; Domain=.acme-group.com; Path=/"})}
    assert set(items) == {"cors_origin: app.acme-portal.com", "csp_frame_ancestors: acme-partner.net",
                          "csp_form_action: pay.provider.com", "cookie_domain: acme-group.com"}
    assert all(i["strength"] == "declared" for i in items.values())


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
