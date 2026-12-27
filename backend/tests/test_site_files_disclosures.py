"""security.txt, ads.txt and app-ads.txt read in place of pages, from end to
end on the fake archive (tests/fake_archive.py): what a scan asks of it, what
the report says of the values they gave, and what its highlights say of them.
"""
from __future__ import annotations

from services import site_files, value_keys
from services.extractor import compute_highlights
from tests.fake_secrets import token
from tests.test_presence_proved import D, W, _said, cap, scan  # noqa: F401 (fixture)
from tests.test_site_files import file, of, pages, paths

PUB = token(16, "0123456789", "disclosures-own")
NETWORK = token(16, "0123456789", "disclosures-network")


def _security(contact: str, year: int) -> str:
    return (f"Contact: mailto:{contact}\nContact: https://hackerone.com/acme-atelier\nExpires: {year + 1}-03-31T00:00:00Z\n"
            f"Canonical: {W}/.well-known/security.txt\nCanonical: https://www.groupe-acme.example/.well-known/security.txt\n")


ADS = (f"OWNERDOMAIN=groupe-acme.example\nMANAGERDOMAIN=regie-ouest.example\n"
       f"google.com, pub-{PUB}, DIRECT, f08c47fec0942fa0\ngoogle.com, pub-{NETWORK}, RESELLER, f08c47fec0942fa0\n"
       "example-ssp.example, 8841, RESELLER\n")


def _archive() -> list[dict]:
    return (pages(40) + [cap("20190601", W + "/", f'<ins data-ad-client="ca-pub-{PUB}"></ins>')]
            + [file("20180101", "/.well-known/security.txt", _security(f"securite@{D}", 2018), "text/plain"),
               file("20210101", "/.well-known/security.txt", _security(f"cert@{D}", 2021), "text/plain"),
               file("20190101", "/ads.txt", ADS, "text/plain")])


def test_they_take_the_place_of_pages_and_the_archive_gets_no_more_requests(scan):  # noqa: F811
    caps = _archive()
    _, job, ordinary = scan(caps)
    assert not any(p.endswith(".txt") for p in paths(ordinary)) and "site_files" not in job["meta"]
    _, job, sent = scan(caps, site_files=True)
    meta = job["meta"]["site_files"]
    assert len(sent) == len(ordinary) and job["meta"]["snapshots_analyzed"] == len(ordinary)
    assert meta["by_kind"] == {"security": 2, "ads": 1} and meta["read"] == {"security": 2, "ads": 1}
    assert sorted(p for p in paths(sent) if p.endswith(".txt")) == [".well-known/security.txt"] * 2 + ["ads.txt"]


def test_each_value_says_the_file_and_the_dates_it_was_read_at(scan):  # noqa: F811
    results, _, _ = scan(_archive(), site_files=True)
    old, new = of(results, "emails", f"securite@{D}"), of(results, "emails", f"cert@{D}")
    assert (old["read_in"], old["first_seen"], old["last_seen"]) == (["security"], "2018-01", "2018-01")
    assert _said(old) == ("removed", "2021-01-01") and new["first_seen"] == "2021-01"
    programme = of(results, "bug_bounty_programs", "https://hackerone.com/acme-atelier", "pivot_url")
    assert (programme["first_seen"], programme["last_seen"], programme["read_in"]) == ("2018-01", "2021-01", ["security"])
    group = of(results, "related_domains", "security_canonical: www.groupe-acme.example")
    assert group["strength"] == "declared" and group["source_url"].endswith("/.well-known/security.txt")
    assert of(results, "sitemaps_and_robots", f"{W}/.well-known/security.txt", "url")["expires"] == "2022-03-31"
    own, network = of(results, "adsense_ids", f"ca-pub-{PUB}", "id"), of(results, "adsense_ids", f"ca-pub-{NETWORK}", "id")
    assert (own["relationship"], own["read_in"]) == ("DIRECT", ["page", "ads"])
    assert (network["relationship"], network["read_in"]) == ("RESELLER", ["ads"])
    # The account of the network ties the site to no other.
    keys = {(e.kind, e.norm) for e in value_keys.entries(results)}
    assert ("account", f"pub-{PUB}") in keys and ("account", f"pub-{NETWORK}") not in keys
    assert of(results, "related_domains", "ads_manager: regie-ouest.example")["strength"] == "weak"


def test_the_highlights_say_what_the_files_hold(scan):  # noqa: F811
    results, _, _ = scan(_archive(), site_files=True)
    said = {h["key"]: h for h in results["highlights"]}
    security = said["pivot.sitemaps_and_robots.security"]
    # The last given first.
    assert security["params"] == {"contacts": f"cert@{D}, https://hackerone.com/acme-atelier, securite@{D}"}
    assert security["title"] == f"security.txt: contact cert@{D}, https://hackerone.com/acme-atelier, securite@{D}"
    assert security["values"] == [f"{W}/.well-known/security.txt"]
    assert said["pivot.sitemaps_and_robots.ads"]["params"] == {"count": 3}
    assert said["pivot.adsense_ids.publishers"]["values"] == [f"ca-pub-{PUB}"]
    assert "pivot.sitemaps_and_robots.disclosures" not in said
    # The group is a domain of the site's own; the network it sells through is not, nor a redirect.
    assert set(said["pivot.related_domains"]["values"]) == {
        "security_canonical: www.groupe-acme.example", "ads_owner: groupe-acme.example"}
    assert "context.related_domains.redirects" not in said
    assert not any("Fetch" in h["pivot_tip"] for h in said.values() if h["category"] == "sitemaps_and_robots")


def test_the_file_a_host_serves_for_every_site_is_said_nothing_of(scan):  # noqa: F811
    host_s = (f"Contact: mailto:abuse@ovh.com\nContact: https://hackerone.com/hebergeur\nEncryption: openpgp4fpr:{'C0FFEE12' * 5}\n"
              "Canonical: https://www.ovh.com/.well-known/security.txt\n")
    results, _, _ = scan(pages(40) + [file("20200101", "/.well-known/security.txt", host_s, "text/plain")], site_files=True)
    assert of(results, "emails", "abuse@ovh.com")["cited"] is True and results["pgp_keys"][0]["cited"] is True
    said = {h["key"] for h in results["highlights"]}
    assert not {"pivot.sitemaps_and_robots.security", "pivot.sitemaps_and_robots.disclosures", "pivot.pgp_keys",
                "pivot.related_domains"} & said
    # With a contact of the site's beside it, the site's alone is said.
    results, _, _ = scan(pages(40) + [file("20200101", "/.well-known/security.txt", host_s, "text/plain"),
                                      file("20210101", "/security.txt", f"Contact: mailto:cert@{D}\n", "text/plain")],
                         site_files=True)
    said = {h["key"]: h for h in results["highlights"]}
    assert said["pivot.sitemaps_and_robots.security"]["params"] == {"contacts": f"cert@{D}"}


def test_a_file_only_linked_to_is_said_to_be_there():
    results = {"sitemaps_and_robots": [
        {"url": f"{W}/.well-known/security.txt", "kind": "security", "read_in": ["page", "security"]},
        {"url": f"{W}/ads.txt", "kind": "ads"},
        {"url": f"{W}/sitemap.xml", "kind": "sitemap"}],
        "emails": [{"value": f"securite@{D}", "read_in": ["security"]}, {"value": f"info@{D}"}]}
    said = {h["key"]: h for h in compute_highlights(results, D)}
    assert said["pivot.sitemaps_and_robots.disclosures"]["values"] == [f"{W}/ads.txt"]
    assert said["pivot.sitemaps_and_robots.security"]["params"] == {"contacts": f"securite@{D}"}
    # Read, but no contact in it, nor a seller: what is linked is said.
    results["emails"] = []
    results["sitemaps_and_robots"][1].update(read_in=["ads"], sellers=0)
    said = {h["key"]: h for h in compute_highlights(results, D)}
    assert said["pivot.sitemaps_and_robots.disclosures"]["params"] == {"count": 2, "kinds": ["ads", "security"]}
    assert not {"pivot.sitemaps_and_robots.security", "pivot.sitemaps_and_robots.ads"} & set(said)


def test_nothing_changes_without_the_option(scan):  # noqa: F811
    results, job, sent = scan(_archive())
    assert not any(p.endswith(".txt") for p in paths(sent)) and "read_in" not in str(results)
    assert not any(e["value"].startswith(("securite@", "cert@")) for e in results["emails"])
    assert site_files.kind_of(W + "/ads.txt", "text/plain") == "ads"
