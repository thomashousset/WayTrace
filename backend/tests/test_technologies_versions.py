"""Technologies give the versions no other category gives, each dated.

The category named WordPress, jQuery, Apache... without a version: the
versions were scattered over CMS components, JavaScript libraries, HTTP
headers and meta tags, and version:* found neither Apache, nor PHP, nor
nginx, nor FrontPage, the versions a pentester checks first. A version of the
headers or of the generator tag is now one more finding of its technology,
keyed by it, so the first page read no longer gives its version to the whole
period. Those of a CMS and of a library stay in their own category: written
here too, version:* listed each of them twice.
"""
import pytest

from services.extractor import ALL_CATEGORIES, extract_all
from services.extractor.highlights import compute_highlights
from services.extractor.item_values import item_value
from tests.fake_archive import FakeResponse
from tests.test_presence_proved import JANE, OTHER, W, cap, scan  # noqa: F401 (the fixture)


def _page(ts, head="", body="", headers=None):
    return {"html": f"<html><head>{head}</head><body>{body}</body></html>", "url": "https://acme.example/",
            "timestamp": ts, "response_headers": headers}


def _versions(*pages):
    res = extract_all(list(pages), "acme.example")
    return {(t["technology"], t["version"]): (t["first_seen"], t["last_seen"])
            for t in res["technologies"] if t.get("version")}


def test_the_headers_give_the_versions_of_the_server():
    got = _versions(
        _page("20100301000000", headers={"Server": "Apache/2.2.3 (Debian) mod_ssl/2.2.3 OpenSSL/0.9.8g",
                                         "X-Powered-By": "PHP/5.2.6-1+lenny16"}),
        _page("20140301000000", headers={"server": "Apache/2.2.22 (Debian)", "x-powered-by": "PHP/5.4.45, ASP.NET",
                                         "x-aspnet-version": "4.0.30319"}),
    )
    assert got == {
        ("Apache", "2.2.3"): ("2010-03", "2010-03"), ("mod_ssl", "2.2.3"): ("2010-03", "2010-03"),
        ("OpenSSL", "0.9.8g"): ("2010-03", "2010-03"), ("PHP", "5.2.6-1+lenny16"): ("2010-03", "2010-03"),
        ("Apache", "2.2.22"): ("2014-03", "2014-03"), ("PHP", "5.4.45"): ("2014-03", "2014-03"),
        ("ASP.NET", "4.0.30319"): ("2014-03", "2014-03"),
    }


@pytest.mark.parametrize("joined", ["PleskLin, PHP/5.6.40", "ASP.NET, PHP/5.6.40", "Apache, PHP/5.6.40"])
def test_two_headers_of_one_name_each_give_their_version(joined):
    # The scraper joins them with a comma: what follows it is a name again.
    assert _versions(_page("20140301000000", headers={"x-powered-by": joined})) == {("PHP", "5.6.40"): ("2014-03", "2014-03")}


def test_a_version_of_the_server_is_not_lent_to_the_copies_of_its_page(scan):  # noqa: F811
    # The same page in 2012, 2018 and 2024, three servers: only the first one
    # is downloaded, and the others have its body, not its headers.
    def served(day, server):
        answer = FakeResponse(200, {"Content-Type": "text/html", "x-archive-orig-server": server},
                              f"<html><body><p>{JANE}</p></body></html>".encode())
        return cap(day, W + "/contact", JANE, answer=answer)
    results, _, sent = scan([served("20120601", "Apache/2.2"), served("20180601", "nginx/1.14"),
                             served("20240601", "nginx/1.24"), OTHER])
    assert len(sent) == 2
    header, = [h for h in results["http_headers"] if h["value"] == "Apache/2.2"]
    tech, = [t for t in results["technologies"] if t["technology"] == "Apache"]
    assert tech["source"] == "header:server"
    assert [tech[k] for k in ("first_seen", "last_seen", "occurrences", "presence")] == [
        header[k] for k in ("first_seen", "last_seen", "occurrences", "presence")] == ["2012-06", "2012-06", 1, "unread"]


@pytest.mark.parametrize("server", [
    "Apache",                                       # no version
    "nginx/",                                       # an empty one
    "Zope/(2.13.29, python 2.7.18, linux2)",        # a comment where the version goes
    "Foo/20210301",                                 # a date
    "Bar/1732813633",                               # a time
    "Baz/latest",
    "GlassFish Server Open Source Edition/3.1.2",   # a name of several words: which ones?
    "W3 Total Cache/0.9.4.1",
    "(Oracle Corporation/1.7)",                     # inside a comment
    "<https://example.org/x>",
])
def test_a_header_gives_no_version_it_does_not_write_as_one(server):
    assert _versions(_page("20140301000000", headers={"server": server, "x-powered-by": server})) == {}


def test_the_generator_gives_the_versions_no_other_category_gives():
    pages = [_page("20040301000000", '<meta name="generator" content="Microsoft FrontPage 6.0">'),
             _page("20150601000000", '<meta name="generator" content="WordPress 4.1">'),
             _page("20160601000000", '<meta name="generator" content="WordPress 4.4; Elementor 3.10.0">')]
    assert _versions(*pages) == {("Microsoft FrontPage", "6.0"): ("2004-03", "2004-03")}
    # Those of a CMS and of its extensions are dated once, in cms_components.
    assert {c["value"] for c in extract_all(pages, "acme.example")["cms_components"]} == {
        "wordpress core wordpress 4.1", "wordpress core wordpress 4.4", "wordpress plugin elementor 3.10.0"}


@pytest.mark.parametrize("generator", ["Blogger (blogspot)", "Hugo 2021-03-01", "Adobe GoLive", "WordPress.com"])
def test_a_generator_without_a_version_gives_none(generator):
    assert _versions(_page("20160601000000", f'<meta name="generator" content="{generator}">')) == {}


def test_the_versions_of_the_scripts_are_those_of_their_libraries_only():
    head = ('<script src="https://ajax.googleapis.com/ajax/libs/jquery/1.11.3/jquery.min.js"></script>'
            '<link rel="stylesheet" href="https://maxcdn.bootstrapcdn.com/bootstrap/3.3.7/css/bootstrap.min.css">'
            '<script src="/wp-includes/js/wp-embed.min.js?ver=4.4.2"></script>')
    res = extract_all([_page("20160601000000", head)], "acme.example")
    assert {t["technology"] for t in res["technologies"]} >= {"jQuery", "Bootstrap", "WordPress"}
    assert [t for t in res["technologies"] if t.get("version")] == []
    assert {j["value"] for j in res["js_libraries"]} == {"jquery@1.11.3", "bootstrap@3.3.7"}


def test_a_technology_keeps_its_whole_period_beside_its_versions():
    res = extract_all([_page("20030601000000", '<meta name="generator" content="Microsoft FrontPage 5.0">'),
                       _page("20040601000000", '<meta name="generator" content="Microsoft FrontPage 6.0">')], "acme.example")
    rows = sorted((t["version"] or "", t["first_seen"], t["last_seen"], item_value("technologies", t))
                  for t in res["technologies"] if t["technology"] == "Microsoft FrontPage")
    # Each its own value: one finding is not taken for another (the case
    # file, the comparison of two scans).
    assert rows == [("", "2003-06", "2004-06", "Microsoft FrontPage"),
                    ("5.0", "2003-06", "2003-06", "Microsoft FrontPage 5.0"),
                    ("6.0", "2004-06", "2004-06", "Microsoft FrontPage 6.0")]


def test_a_new_version_is_not_a_change_of_technology():
    results = {cat: [] for cat in ALL_CATEGORIES}
    results["technologies"] = [
        {"technology": "WordPress", "version": None, "first_seen": "2015-06", "last_seen": "2016-06"},
        {"technology": "WordPress", "version": "4.1", "first_seen": "2015-06", "last_seen": "2015-06",
         "presence": "removed", "presence_at": "2016-06-01"},
        {"technology": "React", "version": None, "first_seen": "2016-01", "last_seen": "2016-06", "appeared": "proved"},
    ]
    changes = [h for h in compute_highlights(results, "acme.example") if h.get("key") == "pivot.technologies.changes"]
    assert [h["values"] for h in changes] == [["React"]]
