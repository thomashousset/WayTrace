"""What a page or a script writes inside a JSON string reads as it would
plain: "\\/" (PHP's json_encode, the settings of WordPress), "\\u002F" (the
state of a Nuxt page), a JSON held in a string, "\\n" before a name.

Read as they were, the escapes lost routes, files and secrets, made up host
names and mailboxes ("nwww.", "u002fapi."), gave the password of a URL as an
email address, and said "removed" of a value only written differently.
"""
from __future__ import annotations

import json

import pytest

from services.extractor import extract_all, finalize_accum, new_accum, process_page
from tests.category_cases import scan

D = "acme-shop.example"
PASSWORD = "Tilleul2019x"
LOGIN = f"https:\\/\\/deploy:{PASSWORD}@staging.{D}\\/api\\/"


@pytest.mark.parametrize("html", [
    f'<!-- {{"api":"{LOGIN}"}} -->',
    f'<form><input type="hidden" name="cfg" value=\'{{"api":"{LOGIN}"}}\'></form>',
    f'<div data-cfg=\'{{"api":"{LOGIN}"}}\'>x</div>',
    f'<div data-cfg="{{&quot;api&quot;:&quot;{LOGIN}&quot;}}">x</div>',
    f'<script>var c={{"api":"https:\\u002F\\u002Fdeploy:{PASSWORD}@staging.{D}\\u002Fapi"}}</script>',
    f'<script>var c=JSON.parse("{{\\"api\\":\\"https:\\\\\\/\\\\\\/deploy:{PASSWORD}@staging.{D}\\\\\\/api\\\\\\/\\"}}")</script>',
    f'<pre>{{"api":"{LOGIN}"}}</pre>',
])
def test_a_url_login_written_in_json_is_found_and_masked(html):
    results = scan(html, domain=D)
    assert [i["value"] for i in results["url_credentials"]] == [f"https://deploy:****@staging.{D}"]
    assert results["emails"] == []
    assert PASSWORD not in json.dumps(results) and PASSWORD.lower() not in json.dumps(results)


def test_a_regular_expression_is_no_login():
    assert scan("<script>var re=/^https:\\/\\/[^:]+:[^@]+@github.com/;</script>")["url_credentials"] == []


def test_the_escapes_of_a_string_make_no_name():
    ld = json.dumps({"@type": "LocalBusiness", "description": f"Plomberie\nboutique.{D}\r\ncontact@{D}"})
    nuxt = (f'window.__NUXT__={{config:{{apiUrl:"https:\\u002F\\u002Fapi.{D}",'
            f'media:"https:\\x2F\\x2Fmedia.{D}\\x2Fa.png"}}}}')
    results = scan(f'<script type="application/ld+json">{ld}</script><script>{nuxt}</script>', domain=D)
    assert sorted(i["value"] for i in results["subdomains"]) == [f"api.{D}", f"boutique.{D}", f"media.{D}"]
    assert [i["value"] for i in results["emails"]] == [f"contact@{D}"]


# What WordPress writes with wp_localize_script, as PHP's json_encode escapes it.
_PLAIN = ('{"ajaxurl":"https://api.' + D + '/v2/orders","login":"/connexion-pro","dump":"/backup/base-2019.sql.gz",'
          '"root":"/var/www/vhosts/' + D + '/httpdocs/wp","dsn":"postgres://svc:Zk8vQ2pLr7@db1.' + D + '/crm"}')
_ESCAPED = _PLAIN.replace("/", "\\/")


def _found(results: dict) -> dict:
    return {"js_urls": [i["url"] for i in results["js_urls"]],
            "endpoints": sorted(i["path"] for i in results["endpoints"] if i.get("path")),
            "sensitive_paths": [i["value"] for i in results["sensitive_paths"]],
            "server_paths": [i["value"] for i in results["server_paths"]],
            "connection_strings": [i["value"] for i in results["connection_strings"]]}


def test_a_script_escaped_by_php_says_what_it_says_plain():
    plain = scan(f"<script>var acme={_PLAIN};</script>", domain=D)
    escaped = scan(f"<script>var acme={_ESCAPED};</script>", domain=D)
    assert _found(escaped) == _found(plain)
    assert _found(escaped)["sensitive_paths"] == ["/backup/base-2019.sql.gz"]
    assert _found(escaped)["connection_strings"] == [f"postgres://svc:****@db1.{D}/crm"]
    assert "Zk8vQ2pLr7" not in json.dumps(escaped) and "zk8vq2plr7" not in json.dumps(escaped)


def _dates(results: dict) -> dict:
    return {cat: [(i[field], i["first_seen"], i["last_seen"]) for i in results[cat]]
            for cat, field in (("js_urls", "url"), ("sensitive_paths", "value"))}


def test_written_plain_then_escaped_a_value_is_still_there():
    expected = {"js_urls": [(f"https://api.{D}/v2/orders", "2013-01", "2022-01")],
                "sensitive_paths": [("/backup/base-2019.sql.gz", "2013-01", "2022-01")]}
    pages = [{"html": f"<html><body><script>var acme={js};</script></body></html>", "url": f"https://www.{D}/",
              "timestamp": ts, "response_headers": None}
             for js, ts in ((_PLAIN, "20130101000000"), (_ESCAPED, "20220101000000"))]
    assert _dates(extract_all(pages, D)) == expected
    accum = new_accum()
    for js, ts in ((_PLAIN, "20130101000000"), (_ESCAPED, "20220101000000")):
        process_page({"html": f"var acme={js};", "url": f"https://www.{D}/js/front.js", "timestamp": ts,
                      "file": "script"}, D, accum, None)
    assert _dates(finalize_accum(accum)) == expected
