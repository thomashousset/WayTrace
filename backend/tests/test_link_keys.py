"""One finding per address: https, www. and the way a link is written do not
make another one, another folder does."""
from __future__ import annotations

import pytest

from services.extractor import extract_all
from services.extractor.link_keys import link_key, object_key, resolve

DOMAIN = "acme-atelier.fr"
SITE = f"www.{DOMAIN}"
LINKED = ("linked_documents", "outgoing_links", "iframe_sources", "rss_feeds", "meta_info", "cloud_buckets", "js_urls",
          "favicons")
# The canonical address of another page: that of the page itself says nothing more.
BEFORE = ('<link rel="canonical" href="http://www.acme-atelier.fr/accueil">'
          '<meta property="og:url" content="http://www.acme-atelier.fr/accueil">'
          '<link rel="alternate" type="application/rss+xml" href="http://www.acme-atelier.fr/feed/">'
          '<a href="/docs/tarifs.pdf">t</a><a href="http://partenaire-bois.fr">p</a><a href="http://www.ademe.fr/guide">g</a>'
          '<iframe src="http://www.youtube.com/embed/dQw4w9WgXcQ"></iframe>'
          '<img src="http://acme-files.s3.amazonaws.com/logo.png"><script>var u="http://api.acme-atelier.fr/v1/stock"</script>')
AFTER = (BEFORE.replace("http://", "https://").replace('href="/docs', 'href="https://www.acme-atelier.fr/docs')
         .replace('partenaire-bois.fr"', 'www.partenaire-bois.fr/"')
         .replace("acme-files.s3.amazonaws.com/logo", "s3.eu-west-3.amazonaws.com/acme-files/logo"))


def _scan(*pages: tuple[str, str, str]) -> dict:
    return extract_all([{"url": url, "timestamp": ts + "0101000000", "html": f"<html><body>{html}</body></html>",
                         "response_headers": None} for ts, url, html in pages], DOMAIN)


def test_a_move_to_https_removes_nothing():
    results = _scan(("2016", f"http://{SITE}/", BEFORE), ("2024", f"https://{SITE}/", AFTER))
    for category in LINKED:
        items = results[category]
        assert items or category == "favicons", category
        assert [i for i in items if i.get("presence") == "removed"] == [], category
        assert {(i["first_seen"], i["last_seen"]) for i in items} <= {("2016-01", "2024-01")}, category


def test_the_first_writing_is_the_one_shown():
    results = _scan(("2016", f"http://{SITE}/", BEFORE), ("2024", f"https://{SITE}/", AFTER))
    assert results["linked_documents"][0]["url"] == "/docs/tarifs.pdf"
    assert {o["url"] for o in results["outgoing_links"]} >= {"http://partenaire-bois.fr", "http://www.ademe.fr/guide"}


def test_the_same_name_in_two_folders_is_two_documents():
    link = '<a href="bilan.pdf">b</a>'
    results = _scan(("2012", f"https://{SITE}/rh/", link), ("2014", f"https://{SITE}/rh/", "<p>x</p>"),
                    ("2023", f"https://{SITE}/presse/", link))
    docs = {d["address"]: d for d in results["linked_documents"]}
    assert set(docs) == {f"https://{SITE}/rh/bilan.pdf", f"https://{SITE}/presse/bilan.pdf"}
    assert docs[f"https://{SITE}/rh/bilan.pdf"]["presence"] == "removed"
    assert docs[f"https://{SITE}/presse/bilan.pdf"]["presence"] == "present"
    assert {d["url"] for d in docs.values()} == {"bilan.pdf"}


def test_a_base_element_decides_where_a_link_leads():
    results = _scan(("2020", f"https://{SITE}/a/b/", '<base href="/files/"><a href="bilan.pdf">b</a>'))
    assert results["linked_documents"][0]["address"] == f"https://{SITE}/files/bilan.pdf"


def test_a_link_written_twice_on_a_page_counts_once():
    results = _scan(("2020", f"https://{SITE}/", '<a href="http://www.ademe.fr/">a</a><a href="https://ademe.fr/">b</a>'))
    [link] = results["outgoing_links"]
    assert link["occurrences"] == 1


@pytest.mark.parametrize("address,key", [
    ("https://www.Acme.fr/Docs/A.pdf", "acme.fr/Docs/A.pdf"), ("http://acme.fr:80/x?b=1#top", "acme.fr/x?b=1"),
    ("https://acme.fr", "acme.fr/"), ("https://acme.fr?x=1", "acme.fr/?x=1"), ("https://acme.fr:8443/", "acme.fr:8443/"),
    ("https://www2.acme.fr/", "www2.acme.fr/"), ("/docs/a.pdf", "/docs/a.pdf"), ("mailto:a@b.fr", "mailto:a@b.fr"),
])
def test_link_key(address, key):
    assert link_key(address) == key


def test_a_link_that_cannot_be_read_does_not_stop_the_page():
    assert resolve("https://acme.fr/", "http://[::1/x") in ("", "http://[::1/x")
    results = _scan(("2020", f"https://{SITE}/", '<a href="//[bad/x.pdf">a</a><a href="/ok.pdf">b</a>'))
    assert "/ok.pdf" in {d["url"] for d in results["linked_documents"]}


@pytest.mark.parametrize("url,key", [
    ("acme.s3.amazonaws.com/a/b.png", "s3:acme/a/b.png"),
    ("s3.eu-west-3.amazonaws.com/acme/a/b.png", "s3:acme/a/b.png"),
    ("https://s3-eu-west-1.amazonaws.com/acme/a/b.png", "s3:acme/a/b.png"),
    ("storage.googleapis.com/acme/a.png", "gcs:acme/a.png"), ("acme.storage.googleapis.com/a.png", "gcs:acme/a.png"),
    ("acme.blob.core.windows.net/files/a.png", "azure:acme.blob.core.windows.net/files/a.png"),
    # A folder of the bucket named like the bucket is a folder.
    ("acme.s3.amazonaws.com/acme/a.png", "s3:acme/acme/a.png"),
])
def test_object_key(url, key):
    assert object_key(url) == key


def test_two_objects_of_one_bucket_stay_two():
    html = '<img src="https://acme.s3.amazonaws.com/a.png"><img src="https://s3.amazonaws.com/acme/B.png">'
    assert len(_scan(("2020", f"https://{SITE}/", html))["cloud_buckets"]) == 2
