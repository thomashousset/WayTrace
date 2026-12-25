"""One page through the whole extractor, for the tests of one category.

``found(category, html)`` is what a scan of that single page reports for the
category (extract_all, then finalize_accum), with the personal-data
categories turned on: their tests are about what they find, not about the
setting that keeps them off (test_category_registry checks that one).
"""
from __future__ import annotations

from services.extractor import extract_all
from services.extractor.item_values import item_value

DOMAIN = "example.fr"


def scan(html: str, headers: dict | None = None, domain: str = DOMAIN, url: str | None = None) -> dict:
    from config import settings
    previous = settings.personal_data_categories
    settings.personal_data_categories = True
    try:
        if not html.lstrip().lower().startswith(("<html", "<!doctype")):
            html = f"<html><body>{html}</body></html>"
        return extract_all([{"url": url or f"https://www.{domain}/page", "timestamp": "20200115000000",
                             "html": html, "response_headers": headers}], domain)
    finally:
        settings.personal_data_categories = previous


def found(category: str, html: str, headers: dict | None = None, domain: str = DOMAIN, url: str | None = None):
    return scan(html, headers, domain, url)[category]


def values(category: str, html: str, headers: dict | None = None, domain: str = DOMAIN, url: str | None = None):
    return [item_value(category, item) for item in found(category, html, headers, domain, url)]
