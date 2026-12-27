"""The files the capture index lists, and what it answers for those a page names.

The index of a scan had copies of a database dump, of a configuration backup
and of an export of the customers that no page linked to: the URL inventory
showed them, no finding did. And ``/.env``, ranked as a leak because a page
named it, had never answered anything but 404. Same pipeline as
test_presence_proved: the real selection, extraction and inventory, and every
request counted.
"""
from __future__ import annotations

import pytest

from services import url_inventory
from services.extractor import compute_highlights
from services.extractor.index_files import IndexFiles
from tests.test_presence_proved import D, W, cap, scan  # noqa: F401 (fixture)

GZIP = "application/gzip"
HOME = cap("20160101", W + "/", "accueil")
DUMP = cap("20110312", W + "/backup/site-2011.sql.gz", mime=GZIP)


def _files(results: dict) -> dict:
    return {i["value"]: i for i in results["sensitive_paths"]}


def _levels(results: dict, category: str = "sensitive_paths") -> dict:
    return {v: h["severity"] for h in compute_highlights(results, D) if h["category"] == category for v in h["values"]}


# --- files no page names -------------------------------------------------------------

def test_a_file_the_index_has_a_copy_of_is_a_finding_and_costs_no_request(scan):  # noqa: F811
    caps = [HOME, DUMP, cap("20120227", W + "/old/wp-config.php.bak", mime="text/plain"),
            cap("20130101", W + "/old/wp-config.php.bak", status="404"),
            cap("20140715", W + "/logs/error.log", mime="text/plain"),
            cap("20160610", W + "/exports/clients-2016.xlsx", mime="application/vnd.ms-excel"),
            cap("20160611", W + "/docs/plaquette-clients.pdf", mime="application/pdf"),
            cap("20160612", W + "/style.css", mime="text/css")]
    results, _, sent = scan(caps)
    assert len(sent) == 1
    files = _files(results)
    assert {v: (f["kind"], f["tier"], f["source"]) for v, f in files.items()} == {
        "/backup/site-2011.sql.gz": ("db_dump", "LEAK", "index"),
        "/old/wp-config.php.bak": ("config_backup", "LEAK", "index"),
        "/exports/clients-2016.xlsx": ("export", "LEAK", "index"),
        "/logs/error.log": ("logs", "PIVOT", "index")}
    dump, conf = files["/backup/site-2011.sql.gz"], files["/old/wp-config.php.bak"]
    copy = f"https://web.archive.org/web/20110312120000/{W}/backup/site-2011.sql.gz"
    assert (dump["index_answer"], dump["copy_at"], dump["copy_url"]) == ("copy", "2011-03-12", copy)
    assert dump["source_url"] == copy and dump["copy_kind"] == "archive" and "pages" not in dump
    assert (dump["first_seen"], dump["last_seen"], dump["occurrences"]) == ("2011-03", "2011-03", 1)
    assert (dump["presence"], dump["presence_at"], dump["proof"]) == ("quiet", "2011-03-12", copy)
    assert (conf["presence"], conf["presence_at"]) == ("page_gone", "2013-01-01")
    assert conf["proof"].startswith("https://web.archive.org/web/20130101")
    assert _levels(results)["/backup/site-2011.sql.gz"] == "LEAK"


def test_a_scan_handed_one_page_has_the_files_of_its_host(scan):  # noqa: F811
    other = cap("20110312", f"https://dev.{D}/dump.sql", mime="text/plain")
    results, _, sent = scan([HOME, DUMP, other], selected=[HOME])
    assert list(_files(results)) == ["/backup/site-2011.sql.gz"] and len(sent) == 1
    # And of the others when they were asked for.
    assert set(_files(scan([HOME, DUMP, other])[0])) == {"/backup/site-2011.sql.gz", f"dev.{D}/dump.sql"}


def test_a_file_outside_what_was_asked_for_is_not_listed(scan):  # noqa: F811
    assert _files(scan([HOME, DUMP], exclude_keywords=["backup"])[0]) == {}
    assert _files(scan([HOME, DUMP], date_from="2015-01")[0]) == {}
    assert _files(scan([HOME, DUMP], categories=["emails"])[0]) == {}


def test_a_dump_served_as_a_page_is_no_leak(scan):  # noqa: F811
    # The site answers 200 to everything, with its own "not found" page.
    results, _, _ = scan([HOME, cap("20110312", W + "/backup.sql", "Page introuvable")])
    file = _files(results)["/backup.sql"]
    assert (file["copy_kind"], file["tier"]) == ("page", "PIVOT") and _levels(results) == {"/backup.sql": "PIVOT"}


def test_a_leak_the_site_later_answers_with_its_home_page_is_still_a_leak(scan):  # noqa: F811
    """An application that serves its home for every address: /.env and the
    dump answer it in 2021, with its bytes. The archive kept them in 2013."""
    home = cap("20210601", W + "/", "accueil")
    served = [cap("20210601", W + path, "accueil", digest=home["digest"]) for path in ("/.env", "/backup/site.sql")]
    caps = [cap("20130101", W + "/.env", mime="text/plain"), cap("20130101", W + "/backup/site.sql", mime="application/sql"),
            home, *served]
    files = _files(scan(caps)[0])
    for path in ("/.env", "/backup/site.sql"):
        copy = f"https://web.archive.org/web/20130101120000/{W}{path}"
        assert (files[path]["tier"], files[path]["copy_url"], files[path]["last_seen"]) == ("LEAK", copy, "2013-01")
        assert files[path].get("presence") != "present"


def test_a_key_of_no_given_type_then_not_found_is_a_leak_that_went(scan):  # noqa: F811
    caps = [HOME, cap("20130101", W + "/.env", mime="application/octet-stream"),
            cap("20160601", W + "/.env", status="404")]
    env = _files(scan(caps)[0])["/.env"]
    assert (env["tier"], env["copy_kind"], env["presence"], env["presence_at"]) == ("LEAK", "other", "page_gone", "2016-06-01")


def test_a_leak_redirected_since_is_not_said_gone(scan):  # noqa: F811
    """Moved to https, with one capture a month: the index kept the 301s of
    its old address, and not the file at the new one."""
    old = f"http://www.{D}/backup/site.sql"
    copy = f"https://web.archive.org/web/20130101120000/{old}"
    caps = [HOME, cap("20130101", old, mime="application/sql"), *(cap(f"{y}0101", old, status="301") for y in (2016, 2018))]
    dump = _files(scan(caps)[0])["/backup/site.sql"]
    assert (dump["tier"], dump["presence"], dump["presence_at"], dump["proof"]) == ("LEAK", "quiet", "2013-01-01", copy)
    # A 404 after the redirect: gone, since then.
    dump = _files(scan([*caps, cap("20200101", old, status="404")])[0])["/backup/site.sql"]
    assert (dump["presence"], dump["presence_at"]) == ("page_gone", "2020-01-01")


def test_a_named_dump_the_index_only_has_as_a_page_is_no_leak(scan):  # noqa: F811
    caps = [cap("20160101", W + "/debug", '<a href="/backup.sql">b</a>'),
            cap("20150101", W + "/backup.sql", "Page introuvable")]
    file = _files(scan(caps)[0])["/backup.sql"]
    assert (file["index_answer"], file["copy_kind"], file["tier"]) == ("copy", "page", "PIVOT")


def test_the_password_of_an_address_is_masked_in_its_copy(scan):  # noqa: F811
    results, _, _ = scan([HOME, cap("20110312", f"http://admin:hunter2secret@www.{D}/dump.sql", mime="text/plain")])
    assert _files(results)["/dump.sql"]["copy_url"].count("admin:****@") == 1
    assert "hunter2secret" not in repr(results)


# --- addresses a page names -------------------------------------------------------------

NAMED = '<a href="/.env">e</a> <a href="/backup/site-2011.sql.gz">b</a> <a href="/.git/config">g</a>'


def test_an_address_a_page_names_says_what_the_index_answers(scan):  # noqa: F811
    caps = [cap("20160101", W + "/debug", NAMED), DUMP,
            cap("20150101", W + "/.env", status="404"), cap("20190501", W + "/.env", status="403")]
    results, _, sent = scan(caps)
    files = _files(results)
    env, dump, git = files["/.env"], files["/backup/site-2011.sql.gz"], files["/.git/config"]
    assert (env["index_answer"], env["index_codes"]) == ("never_ok", [403, 404]) and "copy_at" not in env
    # Named by a page and held by the archive: one finding, dated by the page.
    assert (dump["source"], dump["first_seen"], dump["copy_at"]) == ("link", "2016-01", "2011-03-12")
    # Of an address the index does not list, nothing.
    assert "index_answer" not in git
    assert _levels(results) == {"/backup/site-2011.sql.gz": "LEAK", "/.git/config": "LEAK", "/.env": "PIVOT"}
    # The same file among the paths of the site.
    endpoint, = [e for e in results["endpoints"] if e["path"] == "/.env"]
    assert endpoint["index_answer"] == "never_ok" and _levels(results, "endpoints")["/.env"] == "PIVOT"
    assert len(sent) == 1


def test_a_document_never_served_is_no_leak_and_says_it(scan):  # noqa: F811
    links = '<a href="/f/liste-clients.xlsx">a</a><a href="/f/mots-de-passe.pdf">b</a>'
    results, _, _ = scan([cap("20160101", W + "/", links), cap("20160102", W + "/f/liste-clients.xlsx", status="404"),
                          cap("20160102", W + "/f/mots-de-passe.pdf", mime="application/pdf")])
    documents = {d["url"]: d for d in results["linked_documents"]}
    assert documents["/f/liste-clients.xlsx"]["index_answer"] == "never_ok"
    assert documents["/f/mots-de-passe.pdf"]["copy_at"] == "2016-01-02"
    assert _files(results) == {}        # one finding a file
    assert _levels(results, "linked_documents") == {"/f/mots-de-passe.pdf": "LEAK", "/f/liste-clients.xlsx": "PIVOT"}


def test_a_link_from_the_folder_of_a_page_or_from_another_host_leads_where_it_says(scan):  # noqa: F811
    caps = [cap("20160101", f"https://dev.{D}/copies/", '<a href="base.sql">b</a> <a href="/.env">e</a>'),
            cap("20160102", f"https://dev.{D}/copies/base.sql", mime="text/plain"),
            cap("20160102", W + "/.env", status="404")]
    files = _files(scan(caps)[0])
    assert files[f"dev.{D}/copies/base.sql"]["copy_at"] == "2016-01-02"
    # The .env the index knows is that of www.
    assert "index_answer" not in files[f"dev.{D}/.env"] and "/.env" not in files


def test_a_route_on_another_host_says_what_the_index_answers_there(scan):  # noqa: F811
    caps = [cap("20160101", W + "/", f'<a href="https://dev.{D}/admin/">a</a><a href="/admin/">b</a>'),
            cap("20160102", f"https://dev.{D}/admin/", status="404"), cap("20160102", W + "/admin/", "admin")]
    routes = {(e["path"], e.get("host")): e for e in scan(caps)[0]["endpoints"]}
    assert routes["/admin", f"dev.{D}"]["index_answer"] == "never_ok"
    assert "index_answer" not in routes["/admin", None]


# --- subdomains the index alone names -----------------------------------------------

INDEX_ONLY = [cap("20150101", f"https://dev.{D}/", status="301"),
              cap("20170101", f"https://dev.{D}/app.js", mime="application/javascript")]


def _subdomains(results: dict) -> dict:
    return {s["value"]: s for s in results["subdomains"]}


def test_a_subdomain_only_the_index_names_is_listed_with_its_index_dates(scan):  # noqa: F811
    page = cap("20160101", f"https://blog.{D}/", f'<a href="https://shop.{D}/">boutique</a>')
    results, _, sent = scan([HOME, page, *INDEX_ONLY, cap("20180101", f"https://shop.{D}/", status="404")])
    found = _subdomains(results)
    dev = found[f"dev.{D}"]
    assert (dev["index_only"], dev["first_seen"], dev["last_seen"], dev["occurrences"]) == (True, "2015-01", "2017-01", 2)
    assert not {"pages", "presence", "source_url"} & set(dev)
    # And so it stays in a .waytrace file.
    from services import scan_archive_schema
    assert scan_archive_schema.clean_finding("subdomains", dev, 2, lambda _p: None) == dev
    # Named by a page, or a page of its own was read: as it was.
    assert "index_only" not in found[f"shop.{D}"] and "index_only" not in found[f"blog.{D}"]
    assert len(sent) == 2


def test_a_subdomain_of_the_index_is_listed_within_what_was_asked(scan):  # noqa: F811
    assert _subdomains(scan([HOME, *INDEX_ONLY], date_from="2016-01")[0])[f"dev.{D}"]["first_seen"] == "2017-01"
    assert f"dev.{D}" not in _subdomains(scan([HOME, *INDEX_ONLY], exclude_keywords=["dev."])[0])
    assert _subdomains(scan([HOME, *INDEX_ONLY], selected=[HOME])[0])[f"dev.{D}"]["index_only"] is True
    assert scan([HOME, *INDEX_ONLY], categories=["emails"])[0]["subdomains"] == []
    assert f"www.{D}" not in _subdomains(scan([HOME, cap("20170101", f"https://www.www.{D}/", status="301")])[0])


@pytest.mark.parametrize("since,until,seen", [
    ("2016-01", "2016-12", ("2016-06", "2016-06", 1)), ("2016-01", "2017-12", ("2016-06", "2017-06", 2)),
])
def test_a_subdomain_of_the_index_has_the_dates_of_its_captures_within_those_asked(scan, since, until, seen):  # noqa: F811
    """Its captures across the dates asked for are one run of answers in the
    inventory: its ends are not its dates there."""
    dev = [cap(f"{year}0601", f"https://dev.{D}/", "dev") for year in (2015, 2016, 2017)]
    found = _subdomains(scan([HOME, *dev], selected=[HOME], date_from=since, date_to=until)[0])[f"dev.{D}"]
    assert (found["index_only"], found["first_seen"], found["last_seen"], found["occurrences"]) == (True, *seen)


def _inventory(rows, sampling="monthly") -> dict:
    return url_inventory.build(D, rows, 5_000, sampling)


def _row(day: str, path: str, status="200", mime="text/plain") -> dict:
    return {"timestamp": day + "000000", "url": W + path, "status": status, "mimetype": mime, "digest": day + path}


@pytest.mark.parametrize("rows,sampling", [
    ([_row("20150101", "/.env", "404"), _row("20160101", "/.env", "-", "warc/revisit")], "monthly"),
    ([_row("20150101", "/.env", "404")], "one_per_address"),
])
def test_never_200_is_not_claimed_when_the_index_cannot_tell(rows, sampling):
    assert IndexFiles(_inventory(rows, sampling)).of_address(f"{D}/.env") == {}


def test_a_path_is_never_served_only_if_no_host_served_it():
    rows = [_row("20150101", "/a.sql", "404"), _row("20150101", "/b.sql", "404"),
            {**_row("20150101", "/b.sql"), "url": f"https://dev.{D}/b.sql"}]
    index = IndexFiles(_inventory(rows))
    assert index.of_path("/a.sql") == {"index_answer": "never_ok", "index_codes": [404]}
    assert index.of_path("/b.sql") == {} == index.of_path("/c.sql")


def test_past_a_thousand_files_the_leaks_stay_and_the_others_are_counted(scan, monkeypatch):  # noqa: F811
    from services.extractor import index_files
    monkeypatch.setattr(index_files, "MAX_FILES", 3)
    caps = [HOME, DUMP, *(cap(f"201{n}0101", W + f"/logs/{n}.log", mime="text/plain") for n in range(6))]
    results, job, _ = scan(caps)
    assert list(sorted(_files(results))) == ["/backup/site-2011.sql.gz", "/logs/4.log", "/logs/5.log"]
    assert job["meta"]["extraction"]["dropped_values"] == {"sensitive_paths": 4}


# --- one reading of a name -----------------------------------------------------------------

@pytest.mark.parametrize("path,rule", [
    ("/bakery-menu.zip", None), ("/themes/www-acme-theme.zip", None), ("/presse/kit-presse-site.zip", None),
    ("/docs/temoignages-clients.xlsx", None), ("/downloads/acme-backup-2.4.1.zip", None),
    ("/www-2016-03.zip", "backup_archive"), ("/copias/copia-seguridad-web-2017.zip", "backup_archive"),
    ("/f/liste-mots-de-passe.pdf", "export"), ("/confidentiel/plan.pdf", "export"),
    ("/f/Kundenliste.xls", "export"), ("/f/audit-interne.pdf", None), ("/wp-content/plugins/backup/readme.txt", None),
])
def test_the_inventory_reads_a_name_as_the_report_does(path, rule):
    assert url_inventory.sensitive_of(path) == rule
