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


def test_a_robots_gives_its_folders_and_its_sitemaps():
    found = read(
        "User-agent: *\r\nDisallow: /extranet/  # clients\r\nDisallow: /*?s=\r\nDisallow: /archives/*/print\r\nDisallow: /\r\n"
        "Allow: /wp-admin/admin-ajax.php\r\nDisallow: /.git/config\r\nDisallow: /export.csv$\r\n"
        f"Sitemap: https://media.{D}/sitemap_index.xml\r\n# webmaster@{D}\r\n",
        "robots", f"https://www.{D}/robots.txt")
    assert {"/extranet", "/archives", "/wp-admin/admin-ajax.php"} <= values(found, "endpoints", "path")
    assert not any("*" in p or "$" in p or p == "/" for p in values(found, "endpoints", "path"))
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


def test_only_the_categories_asked_for_are_read():
    assert set(read(APP, categories={"emails"})) == {"emails"}


@pytest.mark.parametrize("piece", ['"/', '/*!', '"/a?', "/* ", "<loc>", "Disallow: ", "sitemap: https://", "`/a${", '"/a:/b', "\\\\u0a0a", "file://${"])
@pytest.mark.parametrize("kind", ["script", "robots", "sitemap"])
def test_hostile_text_is_read_in_bounded_time(piece, kind):
    start = time.perf_counter()
    read((piece * 400_000)[:400_000], kind)
    assert time.perf_counter() - start < 6
