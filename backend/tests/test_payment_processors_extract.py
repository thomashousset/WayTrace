"""Tests for the payment_processors extractor (checkout stacks + merchant ids)."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from services.extractor import extract_all


def _run(html: str) -> list[dict]:
    pages = [{"html": html, "url": "https://example.com/", "timestamp": "20220601120000"}]
    return extract_all(pages, "example.com")["payment_processors"]


def _find(items: list[dict], processor: str) -> dict | None:
    return next((it for it in items if it["processor"] == processor), None)


# ---------------- Positive ----------------

def test_shopify_store_number():
    html = '<img src="https://cdn.shopify.com/s/files/1/0234/5678/products/tee.jpg">'
    e = _find(_run(html), "shopify")
    assert e is not None
    assert e["merchant_id"] == "0234/5678"


def test_shopify_myshopify_handle():
    html = '<link href="https://acme-store.myshopify.com/cart">'
    e = _find(_run(html), "shopify")
    assert e is not None
    assert e["merchant_id"] == "acme-store"
    assert e["pivot_url"] == "https://acme-store.myshopify.com/"


def test_paypal_hosted_button_id():
    html = '<form action="https://www.paypal.com/cgi-bin/webscr">' \
           '<input type="hidden" name="hosted_button_id" value="ABCD1234EFGH5">'
    e = _find(_run(html), "paypal")
    assert e is not None
    assert e["merchant_id"] == "ABCD1234EFGH5"


def test_paddle_vendor_id():
    html = '<script>Paddle.Setup({ vendor: 12345 });</script>' \
           '<script src="https://cdn.paddle.com/paddle/paddle.js"></script>'
    e = _find(_run(html), "paddle")
    assert e is not None
    assert e["merchant_id"] == "12345"


def test_gumroad_creator_subdomain():
    html = '<a href="https://janedoe.gumroad.com/l/course">Buy</a>'
    e = _find(_run(html), "gumroad")
    assert e is not None
    assert e["merchant_id"] == "janedoe"


def test_snipcart_public_key():
    html = '<div id="snipcart" data-api-key="NmM4ZjE2YjAtYWJjZC00ZWZnLWhpams">' \
           '</div><script src="https://cdn.snipcart.com/themes/v3/snipcart.js"></script>'
    e = _find(_run(html), "snipcart")
    assert e is not None
    assert e["merchant_id"] == "NmM4ZjE2YjAtYWJjZC00ZWZnLWhpams"


def test_lemonsqueezy_store():
    html = '<a href="https://acmeapps.lemonsqueezy.com/checkout">buy</a>'
    e = _find(_run(html), "lemonsqueezy")
    assert e is not None
    assert e["merchant_id"] == "acmeapps"


def test_square_application_id():
    html = '<script>const appId = "sq0idp-AbCdEf012345GhIjKlMnop";</script>'
    e = _find(_run(html), "square")
    assert e is not None
    assert e["merchant_id"] == "sq0idp-AbCdEf012345GhIjKlMnop"


# ---------------- Negative ----------------

def test_shopify_cdn_asset_without_store_path_no_false_id():
    html = '<script src="https://cdn.shopify.com/shopifycloud/checkout.js"></script>'
    e = _find(_run(html), "shopify")
    assert e is not None
    assert e["merchant_id"] == ""


def test_bare_hosted_button_word_ignored():
    html = '<p>Click the hosted_button below.</p>'
    assert _run(html) == []


def test_prose_paypal_mention_ignored():
    html = '<p>We accept PayPal and credit cards at checkout.</p>'
    assert _run(html) == []


def test_gumroad_www_not_merchant():
    html = '<a href="https://www.gumroad.com/pricing">pricing</a>'
    e = _find(_run(html), "gumroad")
    assert e is not None
    assert e["merchant_id"] == ""


def test_word_square_ignored():
    html = '<p>The town square hosts a market. Times Square is busy.</p>'
    assert _run(html) == []


def test_paddle_word_in_prose_ignored():
    html = '<p>Grab a paddle and hit the water. We paddle every weekend.</p>'
    assert _run(html) == []


def _ids(html: str, processor: str) -> list[str]:
    return [it["merchant_id"] for it in _run(html) if it["processor"] == processor]


def test_a_shopify_number_in_three_groups_is_read_whole():
    shop = '<link href="//cdn.shopify.com/s/files/1/0553/0419/2034/t/1/assets/theme.css">'
    assert _ids(shop, "shopify") == ["0553/0419/2034"]
    # The picture shown for a product with none is on every shop.
    assert _ids('<img src="//cdn.shopify.com/s/files/1/0533/2089/files/no-image.png">' + shop, "shopify") == ["0553/0419/2034"]


def test_every_merchant_of_the_page_is_read():
    html = ('<script src="https://assets.lemonsqueezy.com/lemon.js"></script>'
            '<a class="lemonsqueezy-button" href="https://acme.lemonsqueezy.com/checkout/buy/1">Buy</a>'
            '<link href="//cdn.shopify.com/s/files/1/0553/0419/2034/t/1/assets/theme.css">'
            '<script>Shopify.shop = "acme-store.myshopify.com";</script>')
    assert _ids(html, "lemonsqueezy") == ["acme"]
    assert _ids(html, "shopify") == ["0553/0419/2034", "acme-store"]


def test_the_chargebee_site_on_its_script_tag():
    html = '<script src="https://js.chargebee.com/v2/chargebee.js" data-cb-site="acme-test"></script>'
    assert _ids(html, "chargebee") == ["acme-test"]


def test_the_client_id_of_the_paypal_sdk():
    client = "A" * 20 + "b" * 30
    assert _ids(f'<script src="https://www.paypal.com/sdk/js?client-id={client}&currency=EUR"></script>', "paypal") == [client]


def test_a_shop_named_by_its_host_has_no_case():
    html = ('<a href="https://ACME.myshopify.com/">Boutique</a><script>Shopify.shop = "acme.myshopify.com";</script>'
            '<script src="https://assets.lemonsqueezy.com/lemon.js"></script>'
            '<a href="https://Acme.lemonsqueezy.com/checkout">Buy</a><a href="https://acme.lemonsqueezy.com/x">Buy</a>')
    assert _ids(html, "shopify") == ["acme"]
    assert _ids(html, "lemonsqueezy") == ["acme"]
