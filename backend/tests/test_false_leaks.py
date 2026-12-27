"""Content that is ordinary must not rank as a leak.

Three leak rules fired on pages with nothing to hide: any image served from
S3 ("cloud bucket(s) exposed"), the Chrome user agent "Chrome/127.0.0.0"
("internal IP address(es) leaked"), a blog post titled "Index of ..."
("directory listing exposed", in test_dirlist_precision). Each negative case
here sits next to the positive case that must still pass.
"""
from __future__ import annotations

import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from services.extractor import compute_highlights, extract_all  # noqa: E402

DOMAIN = "example.fr"


def _scan(html: str) -> dict:
    page = {"url": f"https://www.{DOMAIN}/page", "timestamp": "20200115000000",
            "html": html, "response_headers": None}
    return extract_all([page], DOMAIN)


def _levels(results: dict, category: str) -> dict[str, list]:
    return {h["severity"]: h.get("values") for h in compute_highlights(results, DOMAIN)
            if h["category"] == category}


# ---------------------------------------------------------------------------
# Cloud buckets
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("html", [
    '<img src="https://acme-site-assets.s3.amazonaws.com/img/logo.png">',
    '<script src="https://s3.amazonaws.com/static.hotjar.com/h.js"></script>',
    '<link href="https://storage.googleapis.com/acme-fonts/roboto.css">',
    '<img src="https://acmemedia.blob.core.windows.net/images/hero.jpg">',
    # A word that only contains a sensitive one is not it.
    '<img src="https://acme-products.s3.amazonaws.com/dbx-photo.png">',
    # What a page shows is judged by its folder, not by its name.
    '<img src="https://acme-site.s3.amazonaws.com/icons/database.svg">',
    '<img src="https://acme-site.s3.amazonaws.com/uploads/2021/05/private-dining-room.jpg">',
    '<img src="https://acme-site.s3.amazonaws.com/blog/secret-santa-2019.png">',
    '<script src="https://acme-site.s3.amazonaws.com/js/export.js"></script>',
    '<img src="https://acme-site.s3.amazonaws.com/products/logs-wood-fire.jpg">',
])
def test_a_bucket_in_use_is_a_lead(html):
    results = _scan(html)
    assert results["cloud_buckets"]
    levels = _levels(results, "cloud_buckets")
    assert set(levels) == {"PIVOT"}


@pytest.mark.parametrize("html", [
    '<a href="https://acme-site.s3.amazonaws.com/exports/clients-2019.csv">export</a>',
    '<a href="https://acme-site.s3.amazonaws.com/db/prod.sql.gz">dump</a>',
    '<a href="https://acme-backup.s3.eu-west-3.amazonaws.com/site.png">x</a>',
    '<a href="https://acme-site.s3.amazonaws.com/private/plan.pdf">x</a>',
    '<img src="https://acme-site.s3.amazonaws.com/private/passeport.jpg">',
    '<a href="https://acme.s3.amazonaws.com/f.pdf?X-Amz-Algorithm=AWS4-HMAC-SHA256&X-Amz-Signature=0a1b2c">x</a>',
    '<a href="https://acmefiles.blob.core.windows.net/docs/a.pdf?sv=2020-08-04&amp;sig=AbCdEf%3D">x</a>',
    '<a href="https://storage.googleapis.com/acme-dumps/full.tar">x</a>',
])
def test_a_sensitive_object_or_a_signed_url_is_a_leak(html):
    results = _scan(html)
    [item] = results["cloud_buckets"]
    assert _levels(results, "cloud_buckets") == {"LEAK": [item["value"]]}


def test_a_sensitive_object_leaks_and_its_neighbours_stay_leads():
    results = _scan('<img src="https://acme-site.s3.amazonaws.com/logo.png">'
                    '<a href="https://acme-site.s3.amazonaws.com/backup/site.zip">x</a>')
    levels = _levels(results, "cloud_buckets")
    assert levels["LEAK"] == ["acme-site.s3.amazonaws.com/backup/site.zip"]
    assert levels["PIVOT"] == ["acme-site.s3.amazonaws.com/logo.png"]


# ---------------------------------------------------------------------------
# Internal IPs
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("html", [
    # The reduced user agent of Chrome 110+: every version ends in .0.0.0.
    '<script>ua="Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/127.0.0.0 Safari/537.36"</script>',
    "<p>Votre navigateur : Chrome/100.64.0.1</p>",
    "<p>Mac OS X 10.15.7.1</p>",
    "<p>Android 10.0.0.1 update</p>",
    "<p>Article 10.1.2.3 du règlement intérieur</p>",
    "<p>Voir § 10.2.1.4 et chapitre 10.1.1.2.</p>",
    "<p>dimensions 10.50.20.30 cm</p>",
    "<style>.a{margin:10.5.2.1px}</style>",
    '<img src="/img/photo_192.168.1.1.jpg">',
    "<p>Le réseau 127.0.0.0 est réservé.</p>",
])
def test_numbers_that_are_not_addresses(html):
    assert _scan(html)["internal_ips"] == []


@pytest.mark.parametrize("html,ip", [
    ("<p>Serveur de fichiers : 10.20.30.40</p>", "10.20.30.40"),
    ('<a href="http://192.168.1.10/admin/">routeur</a>', "192.168.1.10"),
    ("<!-- proxy 172.16.4.5 -->", "172.16.4.5"),
    ("<pre>upstream app { server 10.0.3.7:8080; }</pre>", "10.0.3.7"),
    ("<p>metadata at 169.254.169.254</p>", "169.254.169.254"),
    ("<p>NAS v. 192.168.0.20</p>", "192.168.0.20"),
])
def test_real_addresses_next_to_them_are_kept(html, ip):
    results = _scan(html)
    assert [i["ip"] for i in results["internal_ips"]] == [ip]
    assert _levels(results, "internal_ips") == {"LEAK": [ip]}


def test_a_loopback_address_is_context_not_a_leak():
    results = _scan("<p>Ouvrez http://127.0.0.1:8000 dans votre navigateur.</p>"
                    "<p>Base sur 10.1.2.3</p>")
    assert _levels(results, "internal_ips") == {"LEAK": ["10.1.2.3"], "CONTEXT": ["127.0.0.1"]}
