"""The values the scans have in common (services/value_keys.py, value_index.py):
what is kept and what is not, when two of them are the same, whose scans are
read, and that none of it outlives a scan or holds a secret."""
import asyncio
import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import pytest_asyncio

import db
from config import settings
from services import value_index, value_keys
from services.extractor.registry import REGISTRY
from services.extractor.secret_values import sha8

ROOT = Path(__file__).resolve().parents[2]
SECRET = "AKIAFAKEFAKE0000FAKE"


@pytest_asyncio.fixture
async def base(tmp_path, monkeypatch):
    path = str(tmp_path / "wt.db")
    monkeypatch.setattr(settings, "database_url", path)
    await db.init_db(path)
    yield path
    db._db_path = None


def seen(first="2010-01", last="2014-05", **more):
    return {"first_seen": first, "last_seen": last, "occurrences": 1, **more}


async def save(url_id, domain, results, *, owner=None, index=True, hours_ago=0, days_left=7, meta=None):
    at = datetime.now(timezone.utc) - timedelta(hours=hours_ago)
    await db.save_job(url_id=url_id, domain=domain, client_ip="1.1.1.1", created_at=at, completed_at=at,
                      expires_at=datetime.now(timezone.utc) + timedelta(days=days_left), status="completed",
                      meta=meta or {}, results=results, user_id=owner)
    if index:
        await value_index.index_scan(url_id, results, meta or {})


async def rows(sql="SELECT * FROM scan_values", *args):
    conn = await db.get_db()
    try:
        return [tuple(r) for r in await (await conn.execute(sql, args)).fetchall()]
    finally:
        await conn.close()


def keys(category, **item):
    return {(e.kind, e.norm) for e in value_keys.entries({category: [item]})}


# --- what is kept ----------------------------------------------------------------

def test_every_category_is_kept_or_left_out_for_a_reason():
    """A category added to the registry has to be decided here."""
    kept, left = set(value_keys.READERS), set(value_keys.LEFT_OUT)
    assert not kept & left and kept | left == set(REGISTRY)
    assert all(value_keys.LEFT_OUT.values())


def test_the_document_names_what_the_code_keeps_and_leaves_out():
    text = (ROOT / "docs" / "SCHEMA.md").read_text(encoding="utf-8")
    said = text[text.index("### Values compared between scans"):text.index("## JSON Lines")]
    table, left = said.split("Categories left out:")
    assert set(value_keys.READERS) == {n for n in re.findall(r"`(\w+)`", table) if n in REGISTRY}
    assert set(value_keys.LEFT_OUT) == {n for n in re.findall(r"`(\w+)`", left) if n in REGISTRY} - {"analytics_trackers"}
    kinds = {k for row in re.findall(r"^\| (`\w+`(?:, `\w+`)*) \|", table, re.M) for k in re.findall(r"\w+", row)}
    assert kinds == set(value_index._KIND_ORDER)
    assert f"{value_index.MAX_VALUES} values a scan at most" in (ROOT / "docs" / "ARCHITECTURE.md").read_text(encoding="utf-8")


@pytest.mark.parametrize("one,other", [
    (("emails", {"value": "Jane.Doe@Acme.example"}), ("emails", {"value": "jane.doe@acme.example"})),
    (("emails", {"value": "jane@acme.example"}), ("gravatar_hashes", {"value": "0" * 31 + "1", "matched_email": "jane@acme.example"})),
    (("phones", {"normalized": "0199001234", "value": "+33199001234"}), ("phones", {"normalized": "+33 1 99 00 12 34"})),
    (("phones", {"normalized": "0199001234", "value": "+33199001234"}), ("messaging_handles", {"platform": "whatsapp", "handle": "33199001234", "kind": "phone"})),
    (("persons", {"name": "Inès Fontaine"}), ("persons", {"name": "FONTAINE Ines"})),
    (("organizations", {"name": "Acme Industries SA"}), ("organizations", {"name": "ACME Industries"})),
    (("addresses", {"street": "12, rue des Forges", "postal_code": "69007"}), ("addresses", {"street": "12 Rue des Forges", "postal_code": "69007", "city": "Lyon"})),
    (("french_business_ids", {"type": "siret", "value": "12345678200010"}), ("french_business_ids", {"type": "tva_fr", "value": "FR11123456782"})),
    (("french_business_ids", {"type": "siren", "value": "123456782"}), ("french_business_ids", {"type": "rcs", "value": "RCS Lyon 123456782", "siren": "123456782"})),
    (("analytics_trackers", {"type": "GA_Universal", "id": "UA-3812345-1"}), ("analytics_trackers", {"type": "ua", "id": "UA-3812345-12"})),
    (("adsense_ids", {"type": "adsense_publisher", "id": "ca-pub-1234567890123456"}), ("adsense_ids", {"id": "pub-1234567890123456"})),
    (("social_profiles", {"platform": "twitter", "handle": "Acme_Ind", "url": "https://twitter.com/Acme_Ind"}), ("social_profiles", {"platform": "x", "handle": "acme_ind", "url": "http://www.x.com/acme_ind/"})),
    (("social_profiles", {"platform": "github", "handle": "acme-team", "url": "https://github.com/acme-team"}), ("github_repos", {"owner": "Acme-Team", "repo": "site"})),
    (("pgp_keys", {"kind": "fingerprint", "identifier": "0F" * 20}), ("pgp_keys", {"kind": "keyid", "identifier": "0F" * 8})),
    (("api_keys", {"type": "AWS", "value": SECRET}), ("assigned_secrets", {"name": "AWS_KEY", "secret_sha8": sha8(SECRET)})),
    (("microsoft365_tenants", {"kind": "tenant_id", "tenant_id": "0F0F-1"}), ("invite_links", {"platform": "teams", "code": "zz", "tenant_id": "0f0f-1"})),
    (("related_domains", {"domain": "www.acme.example", "strength": "declared"}), ("related_domains", {"domain": "acme.example", "strength": "declared"})),
    (("favicons", {"url": "https://a.example/i.png", "sha256": "ab" * 32}), ("favicons", {"url": "http://b.example/f.ico", "sha256": "AB" * 32})),
])
def test_one_value_written_two_ways_is_one_value(one, other):
    assert keys(one[0], **one[1]) & keys(other[0], **other[1])


@pytest.mark.parametrize("category,item", [
    # A host, a site builder, the author of a theme: on the pages of all their customers.
    ("emails", {"value": "support@ovh.com"}), ("emails", {"value": "abc@mail.wixpress.com"}),
    ("french_business_ids", {"type": "siret", "value": "42476141900045"}),
    ("social_profiles", {"platform": "facebook", "handle": "wordpress", "url": "https://facebook.com/wordpress"}),
    ("github_repos", {"owner": "jquery", "repo": "jquery"}), ("cloud_resource_ids", {"service": "aws_cloudfront", "resource_id": "d3e54v103j8qbb"}),
    ("favicons", {"url": "https://s.w.org/favicon.ico", "sha256": "ab" * 32}), ("mobile_apps", {"store": "ios", "app_id": "284882215"}),
    # A test value, a factory password, an address nobody holds.
    ("captcha_providers", {"provider": "recaptcha", "sitekey": "6LeIxAcTAAAAAJcZVRqyHh71UMIEGNQ_MXjiZKhI"}),
    ("assigned_secrets", {"name": "DB_PASSWORD", "secret_sha8": sha8("changeme")}),
    ("crypto_addresses", {"address": "0x000000000000000000000000000000000000dEaD"}),
    ("crypto_addresses", {"address": "bc1qw508d6qejxtdg4y5r3zarvary0c5xw7kv8f3t4"}),
    ("crypto_addresses", {"address": "0x5aAeb6053F3E94C9b9A09f33669435E7Ef1BeAed"}),
    ("cloud_resource_ids", {"service": "aws_account", "resource_id": "123456789012"}),
    ("server_paths", {"value": "/home/ubuntu/app/main.py", "os_user": "ubuntu"}), ("usernames", {"value": "monsite"}),
    # The number of the host or of the authority a legal notice names.
    ("phones", {"value": "+33153732222"}), ("phones", {"normalized": "0972101007", "value": "0972101007"}),
    # What a provider writes in the code it gives all its customers.
    ("email_marketing", {"platform": "convertkit", "account_id": "ckjs"}), ("cdn_accounts", {"vendor": "algolia", "account_id": "BH4D9OD16A"}),
    ("cdn_accounts", {"vendor": "wistia", "account_id": "embed-ssl"}), ("status_pages", {"provider": "statuspage.io", "slug": "cdn"}),
    ("status_pages", {"provider": "custom-domain", "slug": "status.forge.example"}), ("job_boards", {"platform": "workable", "slug": "apply"}),
    ("affiliate_ids", {"network": "booking", "affiliate_id": "304142"}), ("gravatar_hashes", {"value": "ad516503a11cd5ca435acc9bb6523536"}),
    ("cloud_buckets", {"bucket": "s3:downloads.mailchimp.com", "value": "s3.amazonaws.com/downloads.mailchimp.com/js/mc-validate.js"}),
    ("cloud_resource_ids", {"service": "aws_cloudfront", "resource_id": "d1bxh8uas1mnw7"}),
    ("favicons", {"url": "https://www.acme.example/misc/favicon.ico", "sha256": "cd" * 32}),
    ("favicons", {"url": "https://acme.example/templates/protostar/favicon.ico", "sha256": "ef" * 32}),
    ("github_repos", {"owner": "linkedin", "repo": "forge-helpers"}), ("emails", {"value": "love@hugedomains.com"}),
    # The service mailbox of a free host, on all its users' pages.
    ("emails", {"value": "webmaster@multimania.com"}),
    # A header that lets a payment page frame the site, a sameAs to the site's page in a directory.
    ("related_domains", {"domain": "www.pay.example", "strength": "declared", "relation": "csp_form_action"}),
    ("related_domains", {"domain": "www.directory.example", "strength": "declared", "relation": "jsonld_sameAs",
                         "evidence_url": "https://www.directory.example/pros/0765"}),
    # An account the page only cites.
    ("job_boards", {"platform": "lever", "slug": "netflix", "cited": True}),
    ("analytics_trackers", {"type": "GTM", "id": "GTM-XXXXXX"}),
    # What names nobody.
    ("persons", {"name": "Admin"}), ("server_paths", {"value": "/home/www/x", "os_user": "www"}), ("server_paths", {"value": "/var/www/html"}),
    ("usernames", {"value": "paul"}), ("french_business_ids", {"type": "rncp", "value": "RNCP12345"}), ("bank_details", {"kind": "bic", "value": "BNPAFRPP"}),
    ("analytics_trackers", {"type": "matomo", "id": "3"}), ("adsense_ids", {"type": "ad_slot", "id": "1234567890"}),
    ("connection_strings", {"type": "mysql", "value": "mysql://acme_app:****@localhost/x"}), ("connection_strings", {"type": "mysql", "value": "mysql://root:****@db.acme.example/x"}),
    ("related_domains", {"domain": "partner.example", "strength": "weak"}), ("addresses", {"street": "Zone industrielle", "postal_code": "69007"}),
    # A category left out, and items of the wrong shape.
    ("endpoints", {"path": "/admin"}), ("internal_ips", {"ip": "192.168.1.1"}), ("emails", {"value": None}), ("phones", {"normalized": ["x"]}),
])
def test_what_ties_no_one_is_not_kept(category, item):
    assert keys(category, **item) == set()


def test_a_national_number_is_not_made_french():
    """Ten digits that start with a zero are a number of Stuttgart as well as of Lyon."""
    assert keys("phones", normalized="0711555010", value="0711555010") == {("phone", "0711555010")}
    assert not keys("phones", normalized="0711555010", value="0711555010") & keys("phones", value="+33711555010")
    # "+33 0 4 78...": the zero dialled inside the country, written after its code all the same.
    assert keys("phones", value="+330478316429") == keys("phones", value="+33478316429") == {("phone", "33478316429")}
    # What is typed is looked for as written and as a French number.
    assert {("phone", "0711555010"), ("phone", "33711555010")} <= set(value_keys.wanted("0711 555010").exact)


def test_two_accounts_of_one_free_host_are_two_values():
    def redirect(url):
        return keys("related_domains", domain=url.split("/")[2], strength="declared", relation="meta_refresh", evidence_url=url)
    assert redirect("http://perso.wanadoo.fr/pierre.martin/") == {("domain", "perso.wanadoo.fr/pierre.martin")}
    assert not redirect("http://perso.wanadoo.fr/pierre.martin/") & redirect("http://perso.wanadoo.fr/echecs38/")
    assert not redirect("https://www.facebook.com/acmeshop") & redirect("https://www.facebook.com/boulangerie.example")
    assert redirect("http://acme.chez.com/") == {("domain", "acme.chez.com")}
    assert redirect("https://www.acme-shop.example/fr/") == {("domain", "acme-shop.example")}
    # The account is further down on some hosts: a district, a street, a state.
    for one, other in (("http://www.geocities.com/SiliconValley/Lakes/1234/", "http://www.geocities.com/SiliconValley/Park/5678/"),
                       ("http://www.angelfire.com/ca/pierre/", "http://www.angelfire.com/ca/echecs/"),
                       ("http://www.fortunecity.com/lavender/rampart/123/", "http://www.fortunecity.com/lavender/rampart/456/"),
                       ("https://sites.google.com/a/acme.example/intranet/", "https://sites.google.com/a/forge.example/club/"),
                       ("http://pagesperso-orange.fr/pierre.martin/", "http://pagesperso-orange.fr/echecs38/"),
                       ("http://members.aol.com/pierre/", "http://members.aol.com/echecs/"),
                       ("https://www.etsy.com/shop/AcmeCrafts", "https://www.etsy.com/shop/ForgeWorks")):
        assert redirect(one) and not redirect(one) & redirect(other), (one, other)
    # The page at the end, or under the number, is the same account.
    assert redirect("http://www.geocities.com/SiliconValley/Lakes/1234/index.html") == redirect(
        "http://www.geocities.com/SiliconValley/Lakes/1234/photos/") == {("domain", "geocities.com/siliconvalley/lakes/1234")}
    # A name of its own on a network is the account, whatever page follows.
    assert redirect("https://acme.tumblr.com/") == redirect("https://acme.tumblr.com/post/12") == {("domain", "acme.tumblr.com")}
    # A sameAs to a whole domain, a query after it.
    assert keys("related_domains", domain="acme-group.example", strength="declared", relation="jsonld_sameAs",
                evidence_url="https://acme-group.example/?ref=1") == {("domain", "acme-group.example")}
    # Their own accounts at those hosts are theirs.
    assert keys("emails", value="pierre.martin@wanadoo.fr") and keys("status_pages", provider="statuspage.io", slug="acme")


def test_what_only_the_page_of_a_parking_service_shows_is_the_seller_s():
    parked = {"value": "script:img.sedoparking.com", "kind": "script", "host": "img.sedoparking.com", "pages": "4-12"}
    repo = {"owner": "acme-dev", "repo": "site", "pages": "6-12"}
    assert value_keys.entries({"external_resources": [parked], "github_repos": [repo]}) == []
    assert value_keys.entries({"external_resources": [parked], "github_repos": [{**repo, "pages": "6-20"}]})
    # A marketplace a real site shows an image of says nothing of the sort.
    market = {"value": "image:cdn1.dan.com", "kind": "image", "host": "cdn1.dan.com", "pages": "4-12"}
    assert value_keys.entries({"external_resources": [market], "github_repos": [repo]})


def test_a_finding_nothing_can_read_never_costs_the_others():
    found = value_keys.entries({"emails": [None, "text", {"value": {"a": 1}}, {"value": "jane@acme.example"}], "phones": "no list", "highlights": [{}]})
    assert [(e.norm, e.at) for e in found if e.norm == "jane@acme.example"] == [("jane@acme.example", 3)]
    assert value_keys.entries(None) == [] and value_keys.entries({}) == []


def test_two_long_values_with_the_same_beginning_stay_two():
    a, b = (value_keys.bounded("https://x.example/" + "a" * 300 + c) for c in "bc")
    assert a != b and len(a) == len(b) == value_keys.KEY_MAX


# --- secrets ------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_no_secret_is_written_in_the_index(base):
    password = "hunter2-Zx81"
    await save("s1", "a.example", {
        "api_keys": [seen(type="AWS", value=SECRET, tier="secret")],
        "assigned_secrets": [seen(value="DB_PASSWORD=****", name="DB_PASSWORD", secret_sha8=sha8(password))],
        "url_credentials": [seen(value="https://deploy:****@a.example", user="deploy", host="a.example", secret_sha8=sha8(password))],
        "jwt_tokens": [seen(token="eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJqYW5lIn0", secret_sha8="0a1b2c3d")],
        "html_comments": [seen(comment=f"login: jane / {password}", secret_sha8=sha8(password))],
        "hidden_fields": [seen(name="pwd", value=password, secret_sha8=sha8(password))],
        # As a scan made before the extractor masked it would have it.
        "connection_strings": [seen(type="mysql", value=f"mysql://acme_app:{password}@db.a.example/prod")]})
    kept = await rows("SELECT kind, norm, shown FROM scan_values")
    assert {k for k, _, _ in kept} == {"secret", "database"} and len(kept) == 7
    written = json.dumps(kept)
    assert SECRET not in written and password not in written and "eyJ" not in written and "login: jane" not in written
    assert ("secret", sha8(SECRET), f"AWS #{sha8(SECRET)}") in kept
    assert ("database", "acme_app@db.a.example/prod", "mysql://acme_app@db.a.example/prod") in kept
    # Pasted whole it is found, a part of it is not.
    assert (await value_index.search(SECRET, None))["count"] == 1
    assert (await value_index.search(SECRET[:-1], None))["count"] == 0


# --- in a report ---------------------------------------------------------------------

MAIL = {"value": "jane@acme.example"}


@pytest.mark.asyncio
async def test_a_value_of_another_domain_counts_and_one_of_the_same_site_does_not(base):
    results = {"emails": [seen(value="other@acme.example"), seen(**MAIL)]}
    await save("mine", "acme.example", results)
    await save("again", "acme.example", results)
    await save("sub", "blog.acme.example", results)
    assert await value_index.elsewhere("mine", "acme.example", None) == {"values": [], "domains": []}
    await save("other", "partner.example", {"emails": [seen("2011-02", "2013-04", value="Jane@ACME.example", presence="removed", presence_at="2014-01")]})
    # Not a subdomain: a name that ends the same way.
    await save("alike", "notacme.example", {"emails": [seen("2009-01", **MAIL)]})
    found = await value_index.elsewhere("mine", "acme.example", None)
    assert [(v["category"], v["at"], v["domains"]) for v in found["values"]] == [("emails", 1, 2)]
    # The earliest first, each with what is known of it there.
    first, second = found["values"][0]["scans"]
    assert first["domain"] == "notacme.example" and first["presence"] == "in_last_capture"
    assert (second["url_id"], second["at"], second["first_seen"], second["last_seen"], second["presence"], second["presence_at"]) == (
        "other", 0, "2011-02", "2013-04", "removed", "2014-01")
    assert found["domains"] == [{"domain": "notacme.example", "values": 1}, {"domain": "partner.example", "values": 1}]
    # From a subdomain, its own site does not count either.
    assert {s["domain"] for v in (await value_index.elsewhere("sub", "blog.acme.example", None))["values"] for s in v["scans"]} == {
        "partner.example", "notacme.example"}


@pytest.mark.asyncio
async def test_a_domain_scanned_twice_gives_its_latest_scan_that_has_the_value(base):
    await save("mine", "acme.example", {"emails": [seen(**MAIL)]})
    await save("old", "partner.example", {"emails": [seen(**MAIL)]}, hours_ago=9)
    await save("recent", "partner.example", {"emails": [seen(**MAIL)]}, hours_ago=5)
    await save("last", "partner.example", {"emails": [seen(value="nobody@partner.example")]}, hours_ago=1)
    found = await value_index.elsewhere("mine", "acme.example", None)
    assert [s["url_id"] for s in found["values"][0]["scans"]] == ["recent"] and found["values"][0]["domains"] == 1


@pytest.mark.asyncio
async def test_a_value_everybody_has_lists_some_and_counts_all(base, monkeypatch):
    monkeypatch.setattr(value_index, "MAX_DOMAINS", 3)
    for i in range(6):
        await save(f"s{i}", f"site{i}.example", {"emails": [seen(**MAIL)]})
    value = (await value_index.elsewhere("s0", "site0.example", None))["values"][0]
    assert value["domains"] == 5 and len(value["scans"]) == 3


# --- whose scans -----------------------------------------------------------------------

@pytest.mark.asyncio
async def test_nobody_learns_what_is_in_the_scan_of_another(base):
    results = {"emails": [seen(**MAIL)], "api_keys": [seen(type="AWS", value=SECRET)]}
    await save("anon", "anon.example", results)
    await save("one", "one.example", results, owner=1)
    await save("two", "two.example", results, owner=2)
    await save("two-b", "second.example", results, owner=2)
    await save("late", "late.example", results, owner=2, index=False)

    # One scan each, or none: nothing in common with anybody.
    assert await value_index.elsewhere("one", "one.example", 1) == {"values": [], "domains": []}
    assert await value_index.elsewhere("anon", "anon.example", None) == {"values": [], "domains": []}
    # The report of another: as if it were not indexed, whoever asks.
    for asker in (None, 1, value_index.NO_ONE):
        assert await value_index.elsewhere("two", "two.example", asker) is None
    two = await value_index.elsewhere("two", "two.example", 2)
    assert {s["domain"] for v in two["values"] for s in v["scans"]} == {"second.example"}

    async def told(asker, text):
        d = await value_index.search(text, asker)
        return {s["domain"] for v in d["values"] for s in v["scans"]}, d["searched"], d["waiting"]
    for text in ("jane", MAIL["value"], SECRET):
        assert await told(None, text) == ({"anon.example"}, 1, 0)
        assert await told(1, text) == ({"one.example"}, 1, 0)
        assert await told(2, text) == ({"two.example", "second.example"}, 2, 1)
        assert await told(value_index.NO_ONE, text) == (set(), 0, 0)
        assert await told(99, text) == (set(), 0, 0)


def test_every_query_starts_from_the_scans_of_the_owner():
    """A query added to the module without the filter fails here."""
    source = (ROOT / "backend" / "services" / "value_index.py").read_text(encoding="utf-8")
    reading = source[source.index("\n# Reading\n"):]
    for call in re.findall(r"conn\.execute\((.*?)\)\n", reading, re.S):
        assert "{_MINE}" in call or "{_READABLE}" in call, call[:120]


# --- it goes with the scan ----------------------------------------------------------------

@pytest.mark.asyncio
async def test_deleting_a_scan_deletes_its_values(base):
    await save("a", "a.example", {"emails": [seen(**MAIL)]})
    await save("b", "b.example", {"emails": [seen(**MAIL)]})
    assert len(await rows()) == 2
    await db.delete_job("a")
    assert [r[0] for r in await rows("SELECT url_id FROM scan_index")] == ["b"] and len(await rows()) == 1
    assert (await value_index.elsewhere("b", "b.example", None))["values"] == []


@pytest.mark.asyncio
async def test_an_expired_scan_says_nothing_then_its_values_are_swept(base):
    await save("a", "a.example", {"emails": [seen(**MAIL)]})
    await save("gone", "gone.example", {"emails": [seen(**MAIL)]}, days_left=-1)
    assert len(await rows()) == 2
    assert (await value_index.elsewhere("a", "a.example", None))["values"] == []
    assert (await value_index.search("jane", None))["count"] == 1
    assert await db.delete_expired_jobs() == 1
    assert [r[0] for r in await rows("SELECT url_id FROM scan_index")] == ["a"] and len(await rows()) == 1


@pytest.mark.asyncio
async def test_a_scan_deleted_while_it_was_being_read_leaves_nothing(base):
    found, left = value_index.rows_of({"emails": [seen(**MAIL)]}, {})
    assert found and await value_index.write("never-saved", found, left) is False
    assert await rows() == [] and await rows("SELECT * FROM scan_index") == []


# --- bounds ---------------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_past_the_limit_the_values_that_say_the_most_are_kept_and_it_is_said(base, monkeypatch):
    monkeypatch.setattr(value_index, "MAX_VALUES", 4)
    results = {"persons": [seen(name=f"Jane Doe{i}") for i in range(5)], "emails": [seen(value=f"u{i}@a.example", occurrences=i + 1) for i in range(4)],
               "api_keys": [seen(type="AWS", value=SECRET)]}
    await save("a", "a.example", results)
    assert [r[0] for r in await rows("SELECT norm FROM scan_values ORDER BY n")] == [sha8(SECRET), "u3@a.example", "u2@a.example", "u1@a.example"]
    assert await rows("SELECT kept, left_out FROM scan_index") == [(4, 6)]
    assert (await value_index.search("u3@", None))["cut"] == 1


# --- when it is written ------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_the_scans_saved_before_are_indexed_beside_the_server_not_at_its_start(base):
    for i in range(3):
        await save(f"s{i}", f"site{i}.example", {"emails": [seen(**MAIL)]}, index=False)
    await save("odd", "odd.example", None, index=False)
    conn = await db.get_db()
    await conn.execute("UPDATE jobs SET results = '{broken' WHERE url_id = 's2'")
    # The base of the version before.
    for table in ("scan_values", "scan_index"):
        await conn.execute(f"DROP TABLE {table}")
    await conn.execute("PRAGMA user_version = 27")
    await conn.commit()
    await conn.close()
    await db.init_db(base)
    assert await rows("SELECT * FROM scan_index") == []           # nothing is read at the start
    assert (await value_index.search("jane", None))["waiting"] == 4

    # Stopped after the first one, it starts again where it was.
    seen_so_far = []

    def _stop(n):
        seen_so_far.append(n)
        raise KeyboardInterrupt
    with pytest.raises(KeyboardInterrupt):
        await value_index.catch_up(0, _stop)
    assert len(await rows("SELECT * FROM scan_index")) == 1
    assert await value_index.catch_up(0) == 3
    # One that cannot be read is done too: it is not tried again every hour.
    assert await value_index.catch_up(0) == 0
    found = await value_index.search("jane", None)
    assert found["count"] == 2 and found["waiting"] == 0 and found["searched"] == 4


@pytest.mark.asyncio
async def test_a_new_version_of_the_keys_reads_every_scan_again(base, monkeypatch):
    await save("a", "a.example", {"emails": [seen(**MAIL)]})
    monkeypatch.setattr(value_index, "VERSION", value_index.VERSION + 1)
    assert await value_index.catch_up(0) == 1 and await value_index.catch_up(0) == 0
    assert len(await rows()) == 1


@pytest.mark.asyncio
async def test_migration_28_can_be_applied_over_itself(base):
    await save("a", "a.example", {"emails": [seen(**MAIL)]})
    conn = await db.get_db()
    await conn.execute("PRAGMA user_version = 27")
    await conn.commit()
    await conn.close()
    await db.init_db(base)
    assert len(await rows()) == 1 and (await rows("PRAGMA user_version"))[0][0] == db.MIGRATIONS[-1][0]


@pytest.fixture
def finishing(monkeypatch):
    import routers.scan as scan_module
    import store as store_module
    fresh = store_module.JobStore()
    monkeypatch.setattr(store_module, "store", fresh)
    monkeypatch.setattr(scan_module, "store", fresh)
    return scan_module, fresh


@pytest.mark.asyncio
async def test_a_scan_that_ends_is_indexed_and_one_that_failed_is_not(base, finishing):
    scan_module, fresh = finishing
    for domain, status in (("done.example", "completed"), ("failed.example", "failed")):
        res = await fresh.create_job(domain, "9.9.9.9")
        await fresh.update_job(res["job_id"], status=status, meta={}, results={"emails": [seen(**MAIL)]})
        await scan_module._persist_and_finish(res["job_id"], 0.0)
    assert await rows("SELECT j.domain FROM scan_index x JOIN jobs j ON j.url_id = x.url_id") == [("done.example",)]


@pytest.mark.asyncio
async def test_an_index_that_cannot_be_written_never_costs_the_scan(base, finishing, monkeypatch):
    scan_module, fresh = finishing

    async def _locked(*a, **k):
        raise RuntimeError("database is locked")
    monkeypatch.setattr(value_index, "write", _locked)
    res = await fresh.create_job("done.example", "9.9.9.9")
    await fresh.update_job(res["job_id"], status="completed", meta={}, results={"emails": [seen(**MAIL)]})
    await scan_module._persist_and_finish(res["job_id"], 0.0)
    assert (await db.get_job_head(res["url_id"]))["status"] == "completed" and await rows() == []
    monkeypatch.undo()
    db._db_path = base
    assert await value_index.catch_up(0) == 1 and len(await rows()) == 1


@pytest.mark.asyncio
async def test_the_housekeeping_indexes_what_is_left(base, monkeypatch):
    from services import background_tasks
    await save("a", "a.example", {"emails": [seen(**MAIL)]}, index=False)
    task = asyncio.create_task(background_tasks.cleanup_loop())
    try:
        for _ in range(200):
            await asyncio.sleep(0.02)
            if await rows():
                break
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert len(await rows()) == 1


# --- the search ------------------------------------------------------------------------------------

@pytest.mark.asyncio
@pytest.mark.parametrize("text,found", [
    ("jane@acme.example", {"jane@acme.example"}), ("ACME.example", {"jane@acme.example"}), ("mailto:jane@acme.example", set()),
    ("01 99 00 12 34", {"+33199001234"}), ("+33 (0)1 99 00 12 34", {"+33199001234"}), ("0033199001234", {"+33199001234"}), ("99.00.12", {"+33199001234"}),
    ("Martin, Jeanne", {"Jeanne Martin"}), ("martin inconnue", set()),
    ("FR 11 123 456 782", {"12345678200010"}), ("123 456 782", {"12345678200010"}),
    ("UA-3812345-9", {"UA-3812345-1"}), ("https://www.x.com/acme_ind/", {"https://twitter.com/acme_ind"}), ("twitter.com/acme_ind", {"https://twitter.com/acme_ind"}),
    ("ab" * 32, {"https://a.example/favicon.ico"}), ("abab", set()), ("%", set()), ("jane%acme", set()), ("jane_acme", set()), ("' OR 1=1 --", set()),
    # Copied as the report writes it.
    ("RCS Lyon 123 456 782", {"12345678200010"}), ("ca-pub-1234567890123456", {"ca-pub-1234567890123456"}),
    ("Acme Industries SAS", {"Acme Industries"}), ("12, rue des Forges, 69007, Lyon", {"12 rue des Forges, Lyon"}),
    ("https://github.com/acme-team/vitrine", {"https://github.com/acme-team/vitrine"}), ("@acme_ind", {"https://twitter.com/acme_ind"}),
    ("https://fr.linkedin.com/company/acme-ind?locale=fr_FR", {"https://www.linkedin.com/company/acme-ind"}),
])
async def test_a_value_is_found_however_it_is_written(base, text, found):
    await save("a", "a.example", {
        "emails": [seen(**MAIL)], "phones": [seen(raw="01 99 00 12 34", normalized="0199001234", value="+33199001234")], "persons": [seen(name="Jeanne Martin")],
        "french_business_ids": [seen(type="siret", value="12345678200010")], "analytics_trackers": [seen(type="GA_Universal", id="UA-3812345-1")],
        "social_profiles": [seen(platform="twitter", handle="acme_ind", url="https://twitter.com/acme_ind"),
                            seen(platform="linkedin", handle="acme-ind", url="https://www.linkedin.com/company/acme-ind")],
        "adsense_ids": [seen(type="adsense_publisher", id="ca-pub-1234567890123456")], "organizations": [seen(name="Acme Industries")],
        "addresses": [seen(street="12 rue des Forges", postal_code="69007", city="Lyon")],
        "github_repos": [seen(owner="acme-team", repo="vitrine", pivot_url="https://github.com/acme-team/vitrine")],
        "favicons": [seen(url="https://a.example/favicon.ico", sha256="ab" * 32)]})
    assert {v["value"] for v in (await value_index.search(text, None))["values"]} == found


@pytest.mark.asyncio
async def test_the_value_itself_comes_first_and_a_list_cut_short_says_so(base):
    for i in range(3):
        await save(f"s{i}", f"site{i}.example", {"emails": [seen(value=f"{'a' * k}jane@acme.example") for k in range(1, 4)] + ([seen(**MAIL)] if i == 0 else [])}, hours_ago=i)
    whole = await value_index.search("jane@acme.example", None)
    assert [v["value"] for v in whole["values"]][0] == "jane@acme.example" and whole["count"] == 10 and not whole["truncated"]
    # The newest scan first under each value.
    assert [s["url_id"] for s in whole["values"][1]["scans"]] == ["s0", "s1", "s2"]
    cut = await value_index.search("jane", None, limit=4)
    assert cut["truncated"] and cut["count"] == 4 == sum(len(v["scans"]) for v in cut["values"])
