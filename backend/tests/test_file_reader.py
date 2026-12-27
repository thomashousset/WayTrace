"""What is read in a script, a robots.txt and a sitemap, and what is not made
up from minified code (services/extractor/file_reader.py)."""
from __future__ import annotations

import time

import pytest

from services.extractor import finalize_accum, new_accum, process_page
from tests.fake_secrets import token

D = "acme-atelier.fr"
AWS = "AKIA" + token(16, "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567", "reader")
PASSWORD = token(18, seed="reader")


def read(text: str, kind: str = "script", url: str = f"https://www.{D}/js/app.js", categories=None) -> dict:
    accum = new_accum()
    page = {"html": text, "url": url, "timestamp": "20190501000000", "file": kind}
    process_page(page, D, accum, categories)
    assert "not_the_page" not in page
    return {k: v for k, v in finalize_accum(accum).items() if v}


def values(results: dict, category: str, field: str = "value") -> set:
    return {i[field] for i in results.get(category, ())}


# As a build writes it: one line, short names, no comment but licences.
APP = (
    '/*! acme-ui v2 | (c) Someone Else <author@library-maker.org> | https://library-maker.org/license */'
    '!function(e,t){"use strict";var n={apiUrl:"https://api-int.acme-atelier.fr/v2",key:"' + AWS + '",'
    'password:"' + PASSWORD + '",bucket:"https://acme-backups.s3.amazonaws.com/2019/dump.tgz",'
    'dsn:"postgres://svc:' + PASSWORD + '@10.12.0.8:5432/crm",tz:"/YYYY/MM/DD"};'
    'e.get("/api/v2/orders?limit=5",(function(r){t.push(r)})),e.post(`/api/v2/users/${r.id}/avatar`),'
    'routes=[{path:"/extranet/:client/factures",c:a},{path:"/b",c:b},{path:"*",c:d}];'
    'n.html="<div><span>".concat("</span>","</div>"),n.close="/div",n.re=/^\\/[a-z]+$/gi,'
    'fetch("http://intranet.corp.local/projets/orion/status"),n.mail="ops@acme-atelier.fr",'
    'n.log="C:\\\\inetpub\\\\wwwroot\\\\orion\\\\log",n.uni="\\u00e9\\\\u0a0a-\\\\u0a28",n.old="/backup/site-2018.sql.gz",'
    'n.help="https://reactjs.org/docs/error-decoder.html?invariant=31",n.tel=33142685300,n.id="DEUTDEFF"}(window,[]);'
)


def test_what_a_bundle_says_of_its_site():
    found = read(APP)
    assert values(found, "api_keys") == {AWS}
    assert values(found, "endpoints", "path") >= {"/api/v2/orders", "/extranet/:client/factures"}
    assert any(p.startswith("/api/v2/users") for p in values(found, "endpoints", "path"))
    assert "api-int." + D in values(found, "subdomains")
    assert "http://intranet.corp.local/projets/orion/status" in values(found, "js_urls", "url")
    assert values(found, "emails") == {"ops@" + D}
    assert values(found, "internal_ips", "ip") == {"10.12.0.8"}
    assert "/backup/site-2018.sql.gz" in values(found, "sensitive_paths")
    assert any("inetpub" in v for v in values(found, "server_paths")) and len(found["server_paths"]) == 1
    assert found["cloud_buckets"] and found["connection_strings"] and found["assigned_secrets"]
    # A password is masked here as it is on a page.
    assert PASSWORD not in str(found)


def test_what_a_bundle_does_not_say():
    found = read(APP)
    paths = values(found, "endpoints", "path")
    assert not {"/div", "/b", "/YYYY/MM/DD", "/span"} & paths
    assert "reactjs.org" not in str(found) and "library-maker" not in str(found)
    assert not {"phones", "bank_details", "html_titles", "crypto_addresses", "outgoing_links", "html_comments"} & set(found)


def test_the_machines_a_script_names_are_read_and_its_prose_is_not():
    found = read(
        '/*! ui | Dr. Jean Morel <jean@library-maker.org> */var c={api:"http://srv-glpi01:8080/rest",db:"sql01.corp.acme.local",'
        'share:"\\\\\\\\srv-files01\\\\compta",re:/\\d+\\w/};window.app.local=1;e.config.settings.local=c;'
        'n.about="Mme Chantal Desmoulières, 12 rue des Forges, 69003 Lyon. Amtsgericht Köln, HRB 41877";'
        'n.cloak="jean (arobase) acme (point) fr"')
    assert {(i["value"].lower(), i["kind"]) for i in found["internal_hosts"]} == {
        ("srv-glpi01", "url"), ("sql01.corp.acme.local", "suffix"), ("srv-files01", "share")}
    # What a reader is told in words is looked for in a page, not in code.
    assert not {"persons", "addresses", "organizations", "company_registrations", "phones", "emails"} & set(found)


@pytest.mark.parametrize("kind,text", [("robots", "Sitemap: http://srv-web01/sitemap.xml"),
                                       ("sitemap", "<urlset><url><loc>http://srv-web01/actus</loc></url></urlset>")])
def test_a_file_made_inside_a_network_names_its_machine(kind, text):
    assert values(read(text, kind), "internal_hosts") == {"srv-web01"}


def test_every_category_is_read_in_a_script_or_left_out_knowingly():
    """A category added later has to be decided here too."""
    from services.extractor import file_reader, registry
    left_out = {
        # They need tags, or the headers of an answer.
        "html_titles", "meta_info", "html_comments", "hidden_fields", "linked_documents", "outgoing_links", "rss_feeds", "favicons",
        "iframe_sources", "external_resources", "csp_sources", "http_headers", "verification_tags", "related_domains", "gravatar_hashes",
        "assets", "sitemaps_and_robots", "directory_listings", "technologies", "hosting",
        # They read digits or capitals by their shape, or what is written for a reader.
        "phones", "french_business_ids", "company_registrations", "bank_details", "crypto_addresses", "persons", "organizations", "addresses",
        # Libraries fill them with themselves.
        "error_messages", "github_repos", "source_code_leaks", "affiliate_ids",
        # Read by finalize.process_page, in any text.
        "jwt_tokens"}
    read_there = set(file_reader._SHARED["script"]) | set(file_reader._OWN["script"])
    assert read_there | left_out == set(registry.names()) and not read_there & left_out


# Pieces libraries are made of: what each of them could pass for.
NOISE = [
    'var e="/",t="//",n="/g",r="/i",o="/>",a="/li",i="/table";',
    'x.replace(/\\/+$/,"/").split("/")[1]||"/index"',
    'Error("https://reactjs.org/docs/error-decoder.html?invariant="+e+" https://fb.me/react-warning-keys")',
    'e.format="/DD/MM/YYYY",e.l="/M/D/YY h:mm"',
    'password:"Mot de passe",passwordConfirm:"Confirmer le mot de passe",token:"token"',
    'n.exports={version:"4.17.21",sha:"5d41402abc4b2a76b9719d911017c592",v:[1,2,3,4],ip:"1.2.3.4"}',
    'var c="ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/=";',
    'new RegExp("[\\\\u0a0a\\\\u0a0f-\\\\u0a10\\\\u0a13-\\\\u0a28]|\\\\xf6\\\\xf8-\\\\xff")',
    'require("lodash@4.17.15"),import("pkg@1.2.3/dist/x.js"),"@babel/runtime@7.12.5"',
    '"M12 2C6.48 2 2 6.48 2 12s4.48 10 10 10 10-4.48 10-10S17.52 2 12 2z"',
    'e.config.local=1,t["app.settings.local"]="x",require("./env.local"),"@pkg/ui.internal",n.a.b.local',
    'if("/dev/null"===e||"/usr/bin/env"===e||"/node_modules/x"===e)return',
    '/** @license MIT https://github.com/zloirock/core-js zloirock@zloirock.ru */',
]


@pytest.mark.parametrize("code", NOISE)
def test_nothing_is_made_up_from_a_library(code):
    assert read(code) == {}


def test_the_routes_of_a_modern_bundle_are_read():
    found = read('fetch(`${r}/internal/roles`);fetch(`${n}/internal/billing/export`);get(`${r.N.apiUrl}/dossiers`);'
                 'm={"/admin/commandes/[id]":[a],"/docs/[[...slug]]":[b]};p=`${prix}/mois`;q=`${w}/auto`;'
                 'u={m:"/mois",j:"/jour",y:"/year",s:"/semaine",t:"/tag",o:"/person"};')
    assert values(found, "endpoints", "path") == {
        "/internal/roles", "/internal/billing/export", "/dossiers", "/admin/commandes/[id]", "/docs/[[...slug]]",
        "/tag", "/person"}


def test_a_script_names_no_scheme_alone_nor_share_buttons_nor_code_as_a_path():
    found = read('a=`https://${x}/y`;s="https://www.facebook.com/sharer/sharer.php?u=";'
                 't="https://twitter.com/intent/tweet?url=";o=`https://api.' + D + '/submit/`;'
                 'f=`file:///${o.replaceAll(`\\`,`/`)}`;')
    assert values(found, "js_urls", "url") == {f"https://api.{D}/submit/"}
    assert "server_paths" not in found


def test_a_script_naming_a_dump_or_an_env_by_its_whole_address_names_a_leak():
    found = read(f'var dump="https://www.{D}/backup/site-2019.sql.gz";fetch("https://api.{D}/.env");'
                 'var env="/.env";var other="https://ailleurs.example/dump.sql";')
    assert values(found, "sensitive_paths") == {"/backup/site-2019.sql.gz", f"api.{D}/.env", "/.env"}


def test_the_author_of_the_site_s_own_script_is_read_in_its_header():
    header = ("/**\n * $Id: scripts.js,v 1.27 2008/11/04 16:22:10 plefevre Exp $\n"
              f" * @author Pierre Lefevre <plefevre@{D}>\n * deploy: ftp://deploy:{PASSWORD}@ftp.{D}/www\n"
              " * @see Someone Else <author@library-maker.example>\n */\nfunction go(){}")
    found = read(header)
    assert "plefevre@" + D in values(found, "emails") and "author@library-maker.example" not in str(found)
    assert PASSWORD not in str(found)


def test_a_robots_gives_its_folders_and_its_sitemaps():
    found = read(
        "User-agent: *\r\nDisallow: /extranet/  # clients\r\nDisallow: /*?s=\r\nDisallow: /archives/*/print\r\nDisallow: /\r\n"
        "Allow: /wp-admin/admin-ajax.php\r\nDisallow: /.git/config\r\nDisallow: /export.csv$\r\n"
        "Disallow: /compte*\r\nDisallow: /wp-*\r\nDisallow: /.*\r\nDisallow: /?q=admin/\r\n"
        f"Sitemap: https://media.{D}/sitemap_index.xml\r\n# webmaster@{D}\r\n",
        "robots", f"https://www.{D}/robots.txt")
    assert {"/extranet", "/archives", "/wp-admin/admin-ajax.php", "/compte"} <= values(found, "endpoints", "path")
    assert not any("*" in p or "$" in p or p == "/" or p.endswith("-") for p in values(found, "endpoints", "path"))
    assert "/.git/config" in values(found, "sensitive_paths")
    assert [i["url"] for i in found["sitemaps_and_robots"]] == [f"https://media.{D}/sitemap_index.xml"]
    assert "media." + D in values(found, "subdomains") and values(found, "emails") == {"webmaster@" + D}


def test_a_sitemap_gives_its_addresses():
    found = read(
        '<?xml version="1.0"?><urlset>'
        f'<url><loc>https://www.{D}/projets/orion</loc></url><url><loc> <![CDATA[https://docs.{D}/bilan-2018.pdf]]></loc></url>'
        f'<url><loc>https://www.{D}/recherche?a=1&amp;b=2</loc></url><url><loc>https://ailleurs.example/x</loc></url></urlset>'
        f'<sitemap><loc>https://www.{D}/post-sitemap2.xml</loc></sitemap>',
        "sitemap", f"https://www.{D}/sitemap.xml")
    assert {"/projets/orion", "/recherche"} <= values(found, "endpoints", "path")
    assert values(found, "linked_documents", "url") == {f"https://docs.{D}/bilan-2018.pdf"}
    assert "docs." + D in values(found, "subdomains") and "ailleurs" not in str(found)
    assert f"https://www.{D}/post-sitemap2.xml" in values(found, "sitemaps_and_robots", "url")


def test_a_sitemap_in_text_gives_its_addresses():
    found = read(f"https://www.{D}/projets/orion\r\nhttps://www.{D}/docs/bilan-2018.pdf\n\nhttps://ailleurs.example/x\n",
                 "sitemap", f"https://www.{D}/sitemap.txt")
    assert values(found, "endpoints", "path") >= {"/projets/orion"}
    assert values(found, "linked_documents", "url") == {f"https://www.{D}/docs/bilan-2018.pdf"}


def test_only_the_categories_asked_for_are_read():
    assert set(read(APP, categories={"emails"})) == {"emails"}


@pytest.mark.parametrize("piece", ['"/', '/*!', '"/a?', "/* ", "<loc>", "Disallow: ", "sitemap: https://", "`/a${", '"/a:/b', "\\\\u0a0a", "file://${",
                                   "`${a}/b[", "/** @x@", "https://a\n",
                                   "Contact: mailto:a", "\nContact: https://a", "\ngoogle.com, pub-1234567890", "\nOWNERDOMAIN=a.", "\na.b, c"])
@pytest.mark.parametrize("kind", ["script", "robots", "sitemap", "security", "ads"])
def test_hostile_text_is_read_in_bounded_time(piece, kind):
    start = time.perf_counter()
    read((piece * 400_000)[:400_000], kind)
    assert time.perf_counter() - start < 6


# --- security.txt and ads.txt ----------------------------------------------------------

FPR = token(40, "0123456789ABCDEF", "security-key")
OWN_PUB = token(16, "0123456789", "ads-own")
_DASHES = "-" * 5


def _security_txt(signed: bool) -> str:
    fields = (f"# Pour le reste : jean.martin@{D}\n"
              f"Contact: mailto:securite@{D}?subject=faille\n"
              "Contact: https://hackerone.com/acme-atelier\n"
              "Contact: tel:+33-1-00-00-00-00\n"
              "Expires: 2021-12-31T22:59:00.000Z\n"
              f"Encryption: openpgp4fpr:{FPR}\n"
              f"Canonical: https://www.{D}/.well-known/security.txt\n"
              "Canonical: https://www.groupe-acme.example/.well-known/security.txt\n"
              "Canonical: https://acme-boutique.example/.well-known/security.txt\n"
              "Policy: https://hackerone.com/acme-atelier\n"
              "Hiring: https://jobs.lever.co/acme-atelier\n")
    if not signed:
        return fields
    # A signer escapes the lines that begin with a dash; some escape them all.
    return (f"{_DASHES}BEGIN PGP SIGNED MESSAGE{_DASHES}\nHash: SHA512\n\n" + fields.replace("Hiring:", "- Hiring:")
            + f"{_DASHES}BEGIN PGP SIGNATURE{_DASHES}\nComment: Contact: mailto:signer@other.example\n\n"
            + token(64, seed="signature") + f"\n={token(4, seed='crc')}\n{_DASHES}END PGP SIGNATURE{_DASHES}\n")


@pytest.mark.parametrize("signed", [False, True])
def test_a_security_txt_gives_its_contact_its_programme_its_key_and_its_other_domains(signed):
    found = read(_security_txt(signed), "security", f"https://www.{D}/.well-known/security.txt")
    assert values(found, "emails") == {f"securite@{D}"}
    assert values(found, "bug_bounty_programs", "pivot_url") == {"https://hackerone.com/acme-atelier"}
    assert values(found, "pgp_keys", "identifier") == {FPR}
    assert {(i["value"], i["strength"]) for i in found["related_domains"]} == {
        ("security_canonical: www.groupe-acme.example", "declared"), ("security_canonical: acme-boutique.example", "declared")}
    assert values(found, "job_boards", "pivot_url") == {"https://jobs.lever.co/acme-atelier"}
    [own] = found["sitemaps_and_robots"]
    assert (own["url"], own["kind"], own["expires"]) == (f"https://www.{D}/.well-known/security.txt", "security", "2021-12-31")
    assert all(i["read_in"] == ["security"] and not i.get("cited") for items in found.values() for i in items)
    assert not {"phones", "endpoints", "persons"} & set(found)


def test_a_contact_that_is_a_form_and_a_key_that_is_an_address():
    found = read(f"Contact: https://www.{D}/securite/signaler\nEncryption: https://www.{D}/cle-pgp.asc\n"
                 f"Hiring: https://www.{D}/carrieres\nPolicy: https://www.{D}/securite\n",
                 "security", f"https://{D}/security.txt")
    assert [(i["platform"], i["pivot_url"]) for i in found["bug_bounty_programs"]] == [
        ("security.txt", f"https://www.{D}/securite/signaler")]
    assert [(i["kind"], i["identifier"]) for i in found["pgp_keys"]] == [("url", f"https://www.{D}/cle-pgp.asc")]
    assert [(i["platform"], i["pivot_url"]) for i in found["job_boards"]] == [("security.txt", f"https://www.{D}/carrieres")]
    assert "related_domains" not in found


def test_the_file_a_host_serves_for_every_site_is_not_the_site_s():
    url = f"https://www.{D}/.well-known/security.txt"
    found = read("Contact: mailto:abuse@ovh.com\nContact: https://hackerone.com/hebergeur\n"
                 "Canonical: https://www.ovh.com/.well-known/security.txt\n", "security", url)
    assert found["emails"][0]["cited"] is True and found["bug_bounty_programs"][0]["cited"] is True
    assert [(i["domain"], i["strength"]) for i in found["related_domains"]] == [("www.ovh.com", "weak")]
    # One address of the site in it, and it is the site's.
    found = read(f"Contact: mailto:abuse@ovh.com\nContact: mailto:securite@{D}\n", "security", url)
    assert values(found, "emails") == {"abuse@ovh.com", f"securite@{D}"} and not any(i.get("cited") for i in found["emails"])
    found = read("CONTACT=abuse@ovh.com\ngoogle.com, pub-" + OWN_PUB + ", DIRECT\n", "ads", f"https://{D}/ads.txt")
    assert found["emails"][0]["cited"] is True


def read_all(captures: list[dict]) -> dict:
    accum = new_accum()
    for c in captures:
        process_page({"timestamp": "20190501000000", **c}, D, accum, None)
    return {k: v for k, v in finalize_accum(accum).items() if v}


ADS_TXT = (f"# ads.txt {D}\nOWNERDOMAIN=groupe-acme.example\nMANAGERDOMAIN=regie-ouest.example\nCONTACT=pub@{D}\n"
           f"google.com, pub-{OWN_PUB}, DIRECT, f08c47fec0942fa0\nexample-ssp.example, 8841, RESELLER\n")


def test_an_ads_txt_gives_its_accounts_its_owner_and_its_manager():
    found = read_all([{"html": ADS_TXT, "url": f"https://www.{D}/ads.txt", "file": "ads"},
                      {"html": f'<ins class="adsbygoogle" data-ad-client="ca-pub-{OWN_PUB}"></ins>', "url": f"https://www.{D}/",
                       "timestamp": "20190601000000"}])
    [ad] = found["adsense_ids"]
    assert (ad["id"], ad["relationship"], ad["read_in"]) == (f"ca-pub-{OWN_PUB}", "DIRECT", ["page", "ads"])
    assert {(i["relation"], i["domain"], i["strength"]) for i in found["related_domains"]} == {
        ("ads_owner", "groupe-acme.example", "declared"), ("ads_manager", "regie-ouest.example", "weak")}
    assert values(found, "emails") == {f"pub@{D}"}
    assert [(i["kind"], i["sellers"]) for i in found["sitemaps_and_robots"]] == [("ads", 2)]
    from services import value_keys
    keys = {(e.kind, e.norm) for e in value_keys.entries(found)}
    assert ("account", f"pub-{OWN_PUB}") in keys and ("domain", "groupe-acme.example") in keys
    assert not any("regie-ouest" in norm for _, norm in keys)


def test_the_accounts_of_a_network_are_not_the_site_s():
    """An ads.txt managed by a network lists hundreds of accounts: none is the
    site's unless its pages show it."""
    lines = [f"google.com, pub-{token(16, '0123456789', i)}, {'DIRECT' if i == 0 else 'RESELLER'}, f08c47fec0942fa0"
             for i in range(41)] + [f"ssp-{i}.example, {1000 + i}, RESELLER" for i in range(200)]
    found = read("\n".join(lines), "ads", f"https://www.{D}/ads.txt")
    assert len(found["adsense_ids"]) == 41 and all(i["read_in"] == ["ads"] for i in found["adsense_ids"])
    assert found["sitemaps_and_robots"][0]["sellers"] == 241
    from services import value_keys
    from services.extractor import compute_highlights
    assert not [e for e in value_keys.entries(found) if e.category == "adsense_ids"]
    assert not [h for h in compute_highlights(found, D) if h["key"] == "pivot.adsense_ids.publishers"]


def test_an_app_ads_txt_gives_the_admob_account():
    found = read(f"google.com, pub-{OWN_PUB}, RESELLER\n", "ads", f"https://{D}/app-ads.txt")
    assert [(i["type"], i["id"], i["relationship"]) for i in found["adsense_ids"]] == [
        ("admob", f"ca-app-pub-{OWN_PUB}", "RESELLER")]


@pytest.mark.parametrize("text", [
    "google.com, pub-0000000000000000, DIRECT, f08c47fec0942fa0\ngoogle.com, pub-1111111111111111, RESELLER",
    f"# google.com, pub-{OWN_PUB}, DIRECT\nexample-ssp.example, pub-{OWN_PUB}, DIRECT\ngoogle.com, pub-{OWN_PUB}, PARTNER",
])
def test_a_template_a_comment_or_another_network_gives_no_adsense_account(text):
    assert "adsense_ids" not in read(text, "ads", f"https://{D}/ads.txt")


def test_a_page_served_for_an_ads_txt_is_read_as_a_page():
    from services import site_files
    page = {"url": f"https://www.{D}/ads.txt", "html": "<!DOCTYPE html><html><head><title>404</title></head>"
            f"<body>google.com, pub-{OWN_PUB}, DIRECT</body></html>"}
    assert site_files.reader_of(page, {f"{D}/ads.txt": "ads"}) is None
    assert site_files.reader_of({**page, "html": f"google.com, pub-{OWN_PUB}, DIRECT"}, {f"{D}/ads.txt": "ads"}) == "ads"


def test_a_file_without_a_field_is_not_a_security_txt():
    found = read("Not Found\n<p>Contact us</p>", "security", f"https://www.{D}/.well-known/security.txt")
    assert found == {}


def test_an_archive_keeps_what_the_files_add():
    from services import scan_archive_schema as schema
    problems = []
    for category, item in (("adsense_ids", {"id": f"ca-pub-{OWN_PUB}", "relationship": "DIRECT", "read_in": ["ads"]}),
                           ("sitemaps_and_robots", {"url": f"https://{D}/ads.txt", "kind": "ads", "sellers": 241}),
                           ("sitemaps_and_robots", {"url": f"https://{D}/security.txt", "kind": "security", "expires": "2021-12-31"}),
                           ("emails", {"value": "abuse@ovh.com", "cited": True}),
                           ("pgp_keys", {"kind": "url", "identifier": f"https://{D}/cle.asc", "cited": True}),
                           ("bug_bounty_programs", {"platform": "hackerone", "handle": "hebergeur", "cited": True}),
                           ("job_boards", {"platform": "lever", "slug": "hebergeur", "cited": True})):
        assert schema.clean_finding(category, item, 1, problems.append) == item, category
    assert problems == []
    assert schema.clean_finding("sitemaps_and_robots", {"url": f"https://{D}/ads.txt", "sellers": "many"}, 1, problems.append) == {
        "url": f"https://{D}/ads.txt"}
