"""E-commerce / payment integration detector, with the merchant identifier.

Stripe publishable keys already land in ``api_keys``; this category covers the
*other* checkout stacks and, crucially, the merchant / store id embedded in the
markup (Shopify store number, PayPal hosted-button id, Paddle vendor id,
Gumroad creator, Snipcart public key...). The merchant id is the pivot: the same
id on another domain means the same seller.
"""
from __future__ import annotations

import re

from .helpers import is_cited, update_account
from .patterns import LABEL_EDGE, LABEL_EDGE_ALNUM


_VENDOR_PATTERNS: dict[str, list[re.Pattern]] = {
    "shopify": [
        re.compile(r"cdn\.shopify\.com", re.IGNORECASE),
        re.compile(LABEL_EDGE + r"[a-z0-9-]+\.myshopify\.com\b", re.IGNORECASE),
    ],
    "paypal": [
        re.compile(r"paypal\.com/cgi-bin/webscr", re.IGNORECASE),
        re.compile(r"paypal\.com/donate", re.IGNORECASE),
        re.compile(r"paypal\.com/sdk/js", re.IGNORECASE),
        re.compile(r"\bhosted_button_id\b", re.IGNORECASE),
    ],
    "paddle": [
        re.compile(r"cdn\.paddle\.com", re.IGNORECASE),
        re.compile(r"\bPaddle\.Setup\b"),
    ],
    "gumroad": [
        re.compile(r"\bgumroad\.com\b", re.IGNORECASE),
        re.compile(r"\bgum\.co\b", re.IGNORECASE),
    ],
    "snipcart": [
        re.compile(r"cdn\.snipcart\.com", re.IGNORECASE),
    ],
    "lemonsqueezy": [
        re.compile(r"\.lemonsqueezy\.com", re.IGNORECASE),
    ],
    "chargebee": [
        re.compile(r"\.chargebee\.com", re.IGNORECASE),
    ],
    "square": [
        re.compile(r"\bsq0idp-[A-Za-z0-9_-]{22}\b"),
    ],
}


_ID_PATTERNS: dict[str, re.Pattern] = {
    # Shopify store number: the path digits of the CDN files path, in two
    # groups for the old shops and three for the others (the first two are
    # common to ten thousand shops), or the myshopify handle.
    "shopify": re.compile(
        r"cdn\.shopify\.com/s/files/1/(\d+/\d+(?:/\d+)?)/"
        r"|" + LABEL_EDGE_ALNUM + r"([a-z0-9][a-z0-9-]*)\.myshopify\.com\b",
        re.IGNORECASE,
    ),
    # PayPal hosted-button id (10-17 uppercase alnum). Tolerate the
    # name="hosted_button_id" value="..." form and the JSON hosted_button_id:"..." form.
    "paypal": re.compile(
        r"hosted_button_id[\"'\s:=]*(?:value\s*=\s*)?[\"']?([A-Z0-9]{10,17})\b"
        r"|paypal\.com/sdk/js\?[^\"'\s<>]{0,300}?client-id=([A-Za-z0-9_\-]{40,100})(?![A-Za-z0-9_\-])"
    ),
    # Paddle vendor id (numeric).
    # The options are read up to the next "Paddle.Setup(" at most: repeated
    # with no "}", it was read to the end of the page from each occurrence.
    "paddle": re.compile(r"Paddle\.Setup\(\s*\{(?:(?!Paddle\.Setup\()[^}])*\bvendor\s*:\s*(\d{3,})"),
    # Gumroad creator subdomain or product slug.
    "gumroad": re.compile(
        LABEL_EDGE_ALNUM + r"([a-z0-9][a-z0-9-]*)\.gumroad\.com\b"
        r"|gumroad\.com/l/([a-zA-Z0-9_-]+)",
        re.IGNORECASE,
    ),
    # Snipcart public API key on the store div.
    "snipcart": re.compile(r"data-api-key=[\"']([A-Za-z0-9=_-]{20,})[\"']"),
    # Lemon Squeezy store subdomain.
    "lemonsqueezy": re.compile(LABEL_EDGE_ALNUM + r"([a-z0-9][a-z0-9-]*)\.lemonsqueezy\.com\b", re.IGNORECASE),
    # Chargebee site name, in a hosted page or on the script tag.
    "chargebee": re.compile(LABEL_EDGE_ALNUM + r"([a-z0-9][a-z0-9-]*)\.chargebee\.com\b|data-cb-site=[\"']([a-z0-9-]{3,60})[\"']",
                            re.IGNORECASE),
    # Square application id.
    "square": re.compile(r"\b(sq0idp-[A-Za-z0-9_-]{22})\b"),
}

# Subdomains that belong to the vendor, not a merchant.
_NON_MERCHANT = {
    "www", "cdn", "assets", "static", "app", "api", "js", "checkout",
    "store", "my", "gumroad",
    # The picture Shopify shows when a product has none, on every shop.
    "0533/2089",
}

# The groups of a pattern that read a host name, which has no case:
# ACME.myshopify.com and acme.myshopify.com are one shop.
_HOST_GROUPS = {"shopify": (2,), "gumroad": (1,), "lemonsqueezy": (1,), "chargebee": (1, 2)}

# The button of Gumroad and Lemon Squeezy is a link that their script turns
# into a checkout: with the script on the page, the link is the site's shop.
_BUTTON_SCRIPTS = {
    "gumroad": re.compile(r"gumroad\.com/js/gumroad(?:-embed)?\.js", re.IGNORECASE),
    "lemonsqueezy": re.compile(r"lemonsqueezy\.com/(?:js/)?lemon\.js", re.IGNORECASE),
}

_LABELS = {
    "shopify": "Shopify",
    "paypal": "PayPal",
    "paddle": "Paddle",
    "gumroad": "Gumroad",
    "snipcart": "Snipcart",
    "lemonsqueezy": "Lemon Squeezy",
    "chargebee": "Chargebee",
    "square": "Square",
}

_PORTALS = {
    "shopify": "https://www.shopify.com/",
    "paypal": "https://www.paypal.com/",
    "paddle": "https://www.paddle.com/",
    "gumroad": "https://gumroad.com/",
    "snipcart": "https://snipcart.com/",
    "lemonsqueezy": "https://www.lemonsqueezy.com/",
    "chargebee": "https://www.chargebee.com/",
    "square": "https://squareup.com/",
}


def _pivot_for(processor: str, merchant_id: str) -> str:
    if not merchant_id:
        return _PORTALS.get(processor, "")
    if processor == "shopify" and "/" not in merchant_id and not merchant_id.isdigit():
        return f"https://{merchant_id}.myshopify.com/"
    if processor == "lemonsqueezy":
        return f"https://{merchant_id}.lemonsqueezy.com/"
    if processor == "chargebee":
        return f"https://{merchant_id}.chargebee.com/"
    if processor == "gumroad" and "/" not in merchant_id:
        return f"https://{merchant_id}.gumroad.com/"
    return _PORTALS.get(processor, "")


def _capture_ids(processor: str, raw_text: str, domain: str | None = "") -> dict[str, bool]:
    """Every merchant id of *processor* in the page, and whether the page only
    cites it. Only the first was read, and none when it was a host of the
    vendor: a merchant linked to before the site's own took its place."""
    out: dict[str, bool] = {}
    rx = _ID_PATTERNS.get(processor)
    button = _BUTTON_SCRIPTS.get(processor)
    loaded = bool(button and button.search(raw_text))
    for m in rx.finditer(raw_text) if rx else ():
        merchant = next((g for g in m.groups() if g), "")
        if m.lastindex in _HOST_GROUPS.get(processor, ()):
            merchant = merchant.lower()
        if not merchant or merchant.lower() in _NON_MERCHANT or out.get(merchant) is False:
            continue
        # A PayPal button names no one: it is most often the site's, in a
        # link too.
        out[merchant] = processor != "paypal" and not loaded and is_cited(raw_text, m.start(), merchant, domain)
    return out


def extract_payment_processors(raw_text: str, month: str, accum: dict, domain: str | None = "") -> None:
    """Populate ``accum['payment_processors']`` with detected checkout stacks."""
    for processor, patterns in _VENDOR_PATTERNS.items():
        if not any(rx.search(raw_text) for rx in patterns):
            continue
        for merchant_id, cited in (_capture_ids(processor, raw_text, domain) or {"": False}).items():
            update_account(
                accum["payment_processors"],
                f"{processor}:{merchant_id}" if merchant_id else processor,
                month,
                {
                    "processor": processor,
                    "label": _LABELS.get(processor, processor),
                    "merchant_id": merchant_id,
                    "pivot_url": _pivot_for(processor, merchant_id),
                },
                cited,
            )
