"""Tests for the analytics_ids extractor."""
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from services.extractor import extract_all


def _run(html: str) -> list[dict]:
    pages = [{
        "html": html,
        "url": "https://example.com/",
        "timestamp": "20220601120000",
    }]
    return extract_all(pages, "example.com")["analytics_ids"]


def _platforms(items: list[dict]) -> set[str]:
    return {it["platform"] for it in items}


def _ids(items: list[dict], platform: str) -> set[str]:
    return {it["id_value"] for it in items if it["platform"] == platform}


# ---------------------------------------------------------------------------
# Positive
# ---------------------------------------------------------------------------


def test_detects_ga4_measurement_id():
    html = (
        '<script async src="https://www.googletagmanager.com/gtag/js?id=G-ABCDE12345"></script>'
    )
    items = _run(html)
    assert "G-ABCDE12345" in _ids(items, "ga4")


def test_detects_universal_analytics():
    html = '<script>ga("create", "UA-12345678-1", "auto");</script>'
    items = _run(html)
    assert "UA-12345678-1" in _ids(items, "ua")


def test_detects_gtm_container():
    html = '<!-- Google Tag Manager --> GTM-ABC1234 <!-- end -->'
    items = _run(html)
    assert "GTM-ABC1234" in _ids(items, "gtm")


def test_detects_hotjar_from_url():
    html = '<script src="https://static.hotjar.com/c/hotjar-1234567.js"></script>'
    items = _run(html)
    assert "1234567" in _ids(items, "hotjar")


def test_detects_matomo_site_id():
    html = '<script>_paq.push(["setSiteId", "42"]); setSiteId( "42" )</script>'
    items = _run(html)
    assert "42" in _ids(items, "matomo")


def test_detects_plausible_script():
    html = (
        '<script defer data-domain="example.com" '
        'src="https://plausible.io/js/plausible.js"></script>'
    )
    items = _run(html)
    assert "example.com" in _ids(items, "plausible")


def test_detects_fathom_site_code():
    html = '<script src="https://cdn.usefathom.com/script.js" data-site="ABCDEFGH" defer></script>'
    items = _run(html)
    assert "ABCDEFGH" in _ids(items, "fathom")


def test_detects_yandex_metrica():
    html = "<script>ym(12345678, 'init', {});</script>"
    items = _run(html)
    assert "12345678" in _ids(items, "yandex_metrica")


# The counters and sharing widgets of before 2015, as a made-up site pasted
# their snippets (audit/v33/work/donnees/cases1.py).
EARLY = """<html><body>
<script>var sc_project=1234567; var sc_invisible=1; var sc_security="a1b2c3d4";</script>
<script src="https://statcounter.com/counter/counter.js"></script>
<script>xtnv = document; xtsd = "https://logs1279"; xtsite = "512345"; xtn2 = "3";</script>
<script src="https://www.xiti.com/hit.xiti?s=512345&s2=3"></script>
<script>var _sf_async_config = { uid: 65432, domain: 'acme-industries.example' };</script>
<script>_qevents.push({ qacct:"p-AbCdEf123456X" });</script>
<script src="//s7.addthis.com/js/300/addthis_widget.js#pubid=ra-5a1b2c3d4e5f6a7b"></script>
<script>var addthis_config = {"pubid":"ra-5a1b2c3d4e5f6a7b"};</script>
<script>var disqus_shortname = 'acmeindustriesblog';</script><script src="//acmeindustriesblog.disqus.com/embed.js"></script>
</body></html>"""


def test_the_counters_and_widgets_of_before_2015_give_their_platform_id_and_page():
    assert {(it["platform"], it["id_value"], it["pivot_url"]) for it in _run(EARLY)} == {
        ("xiti", "512345", ""),
        ("statcounter", "1234567", "https://statcounter.com/p1234567/summary/"),
        ("chartbeat", "65432", ""),
        ("quantcast", "p-AbCdEf123456X", ""),
        ("addthis", "ra-5a1b2c3d4e5f6a7b", ""),
        ("disqus", "acmeindustriesblog", "https://disqus.com/home/forum/acmeindustriesblog/"),
    }


def test_once_merged_each_is_a_tracker_named_after_its_service():
    from services.extractor.finalize import merge_analytics_ids
    pages = [{"html": EARLY, "url": "https://www.acme-industries.example/", "timestamp": "20120601120000"}]
    results = extract_all(pages, "acme-industries.example")
    merge_analytics_ids(results)
    assert {(it["type"], it["id"], it.get("platform")) for it in results["analytics_trackers"]} == {
        ("Xiti", "512345", "xiti"), ("StatCounter", "1234567", "statcounter"), ("Chartbeat", "65432", "chartbeat"),
        ("Quantcast", "p-AbCdEf123456X", "quantcast"), ("AddThis", "ra-5a1b2c3d4e5f6a7b", "addthis"),
        ("Disqus", "acmeindustriesblog", "disqus")}


@pytest.mark.parametrize("html,platform,ident", [
    # The image of a 2008 Xiti tag, and a hit whose site number is not first.
    ('<noscript><img src="http://logc5.xiti.com/hit.xiti?s=123456&s2=&p=&di=&"></noscript>', "xiti", "123456"),
    ('<img src="https://logs1279.xiti.com/hit.xiti?s2=3&amp;s=512345&amp;p=accueil">', "xiti", "512345"),
    ('<noscript><img src="//c.statcounter.com/7654321/0/a1b2c3d4/1/" alt=""></noscript>', "statcounter", "7654321"),
    ('<img src="https://c.statcounter.com/t.php?sc_project=7654321&java=0">', "statcounter", "7654321"),
    ("<script>var _sf_async_config = _sf_async_config || {}; _sf_async_config.uid = 54321;</script>", "chartbeat", "54321"),
    ('<script>_qacct="p-0a1B2c3D4e5F6"; quantserve();</script>', "quantcast", "p-0a1B2c3D4e5F6"),
    ("<script>var addthis_config = {data_track_clickback: true, pubid: 'ra-0a1b2c3d4e5f6a7b'};</script>", "addthis", "ra-0a1b2c3d4e5f6a7b"),
    ('<script>var addthis_pub="acmeblog";</script>', "addthis", "acmeblog"),
    ('<script src="//acme-blog.disqus.com/embed.js" async></script>', "disqus", "acme-blog"),
    ('<script src="http://acme-blog.disqus.com/count.js"></script>', "disqus", "acme-blog"),
])
def test_each_form_of_their_snippets_is_read(html, platform, ident):
    assert ident in _ids(_run(html), platform)


# ---------------------------------------------------------------------------
# Negative
# ---------------------------------------------------------------------------


def test_ignores_empty_page():
    assert _run("<html><body>hello</body></html>") == []


def test_rejects_placeholder_gtm():
    html = "<!-- docs example: GTM-XXXXXX -->"
    items = _run(html)
    assert "gtm" not in _platforms(items)


def test_plausible_without_data_domain_not_emitted():
    html = '<script src="https://plausible.io/js/plausible.js"></script>'
    items = _run(html)
    assert "plausible" not in _platforms(items)


def test_fathom_rejects_lowercase():
    html = '<script data-site="abcdefgh"></script>'
    items = _run(html)
    assert "fathom" not in _platforms(items)


def test_ga4_short_id_rejected():
    # GA4 needs exactly 10 alphanumerics after "G-".
    html = "text G-SHORT here"
    items = _run(html)
    assert "ga4" not in _platforms(items)


def test_no_false_match_on_generic_hex():
    html = "<p>commit abc123def456 ...</p>"
    items = _run(html)
    assert items == []


def test_a_word_after_g_dash_is_no_ga4_id():
    assert _ids(_run("<h2>Disque G-TECHNOLOGY 4 To</h2>"), "ga4") == set()
    assert _ids(_run("<script>gtag('config', 'G-ABCDEFGHIJ');</script>"), "ga4") == {"G-ABCDEFGHIJ"}
