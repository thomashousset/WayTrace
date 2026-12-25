"""The bucket a URL points into, and the URL itself, as written.

A wrong bucket name is worse than none: it sends the reader to someone
else's storage. The GCS virtual-host form gave the object name as bucket,
Firebase gave "v0", DigitalOcean's CDN kept ".cdn" in the name, and a
placeholder BUCKET_NAME gave "name". The whole URL was lowercased, which
breaks object keys and signatures.
"""
from __future__ import annotations

import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from services.extractor import extract_all  # noqa: E402
from services.extractor.helpers import bucket_key  # noqa: E402


def _buckets(html: str) -> list[dict]:
    page = {"url": "https://www.example.fr/", "timestamp": "20220601120000", "html": html, "response_headers": None}
    return extract_all([page], "example.fr")["cloud_buckets"]


@pytest.mark.parametrize("html,bucket", [
    ('<img src="https://acme-assets.storage.googleapis.com/a.png">', "gcs:acme-assets"),
    ('<img src="https://storage.googleapis.com/acme-assets/a.png">', "gcs:acme-assets"),
    ('<img src="https://storage.cloud.google.com/acme-assets/a.png">', "gcs:acme-assets"),
    ('<img src="https://firebasestorage.googleapis.com/v0/b/acme-app.appspot.com/o/a.png?alt=media">',
     "gcs:acme-app.appspot.com"),
    ('<img src="https://acme-space.fra1.cdn.digitaloceanspaces.com/a.png">', "do:acme-space"),
    ('<img src="https://acme-space.fra1.digitaloceanspaces.com/a.png">', "do:acme-space"),
    ('<img src="https://acme.s3.amazonaws.com/a.png">', "s3:acme"),
])
def test_the_bucket_is_the_right_name(html, bucket):
    assert [b["bucket"] for b in _buckets(html)] == [bucket]


def test_a_placeholder_bucket_name_gives_no_bucket():
    assert _buckets('<pre>https://BUCKET_NAME.s3.amazonaws.com/</pre>') == []
    assert _buckets('<pre>https://my_bucket.s3.amazonaws.com/key</pre>') == []


def test_the_object_key_keeps_its_case_and_two_objects_stay_two():
    found = _buckets('<img src="https://ACME.s3.amazonaws.com/B.png"><img src="https://acme.s3.amazonaws.com/b.png">')
    assert sorted(b["value"] for b in found) == ["acme.s3.amazonaws.com/B.png", "acme.s3.amazonaws.com/b.png"]


def test_a_signature_keeps_its_case():
    url = "https://acme.s3.amazonaws.com/f.pdf?AWSAccessKeyId=x&Signature=FAKEsig%3D&Expires=1"
    [found] = _buckets(f'<a href="{url}">x</a>')
    assert found["value"] == url.split("://", 1)[1]


@pytest.mark.parametrize("html,value", [
    ('{"u":"https:\\/\\/acme.s3.amazonaws.com\\/img\\/a.png"}', "acme.s3.amazonaws.com/img/a.png"),
    ("<p>Voir https://acme.s3.amazonaws.com/doc.pdf). Merci</p>", "acme.s3.amazonaws.com/doc.pdf"),
    ('<a href="https://acme.s3.amazonaws.com/f.pdf?a=1&amp;b=2">x</a>', "acme.s3.amazonaws.com/f.pdf?a=1&b=2"),
])
def test_the_url_is_read_as_the_page_meant_it(html, value):
    [found] = _buckets(html)
    assert found["value"] == value
    assert found["bucket"] == "s3:acme"


def test_cache_busting_parameters_are_one_object():
    found = _buckets('<img src="https://acme.s3.amazonaws.com/b.png?v=1"><img src="https://acme.s3.amazonaws.com/b.png?v=2">')
    assert len(found) == 1
    assert found[0]["occurrences"] == 1          # captures, not images


def test_bucket_key_of_firebase_and_gcs_virtual_hosts():
    assert bucket_key("firebasestorage.googleapis.com/v0/b/acme-app.appspot.com/o/x") == "gcs:acme-app.appspot.com"
    assert bucket_key("acme-assets.storage.googleapis.com/a.png") == "gcs:acme-assets"
