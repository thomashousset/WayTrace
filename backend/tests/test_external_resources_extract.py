"""external_resources: other hosts serving code and media, one per kind and host."""
from __future__ import annotations

import pytest

from tests.category_cases import found, values


def test_scripts_styles_and_images_of_other_hosts():
    page = ('<script src="https://cdn.thirdparty-defunct.net/lib/widget.js" integrity="sha384-abc"></script>'
            '<link rel="stylesheet" href="http://static.partner.org/x.css"><script src="/js/app.js"></script>'
            '<script src="https://cdn.example.fr/a.js"></script><img src="//img.adserver.biz/p.gif">'
            '<link rel="preload" href="https://fonts.gstatic.com/s/x.woff2"><video src="https://media.vendor.tv/v.mp4"></video>')
    items = {i["value"]: i for i in found("external_resources", page)}
    assert set(items) == {"script:cdn.thirdparty-defunct.net", "style:static.partner.org", "image:img.adserver.biz",
                          "preload:fonts.gstatic.com", "media:media.vendor.tv"}
    assert items["script:cdn.thirdparty-defunct.net"]["sri"] is True
    assert items["style:static.partner.org"]["insecure"] is True
    assert items["preload:fonts.gstatic.com"]["known_cdn"] is True


def test_one_finding_per_kind_and_host():
    page = "".join(f'<script src="https://cdn.vendor.net/lib-{i}.js"></script>' for i in range(5))
    item, = found("external_resources", page)
    assert item["value"] == "script:cdn.vendor.net" and item["occurrences"] == 1


@pytest.mark.parametrize("html", [
    '<script>var x = 1</script><link rel="canonical" href="https://other.org/"><a href="https://ext.io/">x</a>',
    '<script src="https://static.example.fr/a.js"></script><img src="/logo.png">',
    '<img src="data:image/png;base64,AAAA">',
    '<script src="https://web.archive.org/web/2020/https://www.example.fr/a.js"></script>',
    '<link rel="icon" href="https://cdn.other.org/favicon.ico">',
])
def test_the_target_links_and_inline_data_are_not_resources(html):
    assert values("external_resources", html) == []


def test_a_wayback_rewritten_address_counts_for_its_real_host():
    assert values("external_resources",
                  '<script src="https://web.archive.org/web/20200101000000js_/https://cdn.vendor.net/a.js"></script>') == [
        "script:cdn.vendor.net"]
