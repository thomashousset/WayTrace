"""The URL inventory: every address the capture index lists, dated, and what
became of it, from rows the scan already holds.

The rule that matters most here is the one the report keeps for findings:
"removed" is said only with the capture that shows it. A 404 followed by a
200 is an outage, a redirect from http:// to https:// is the site pointing at
the form that answers, a 403 says nothing.
"""
import os
import random
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest

from services import url_inventory as ui

D = "ex.com"


def _row(ts, url, status="200", mime="text/html", digest="A", **extra):
    return {"timestamp": ts, "url": url, "status": status, "mimetype": mime, "digest": digest, **extra}


def _entries(rows, cap=1000, domain=D, sampling="monthly"):
    inv = ui.build(domain, rows, cap, sampling)
    return inv, {e[ui.COL["key"]]: e for e in inv["entries"]}


def _state(entry):
    return entry[ui.COL["state"]], entry[ui.COL["removed_by"]]


# --- addresses ------------------------------------------------------------------

@pytest.mark.parametrize("url, key", [
    ("http://www.ex.com/a", "ex.com/a"),
    ("https://ex.com/a", "ex.com/a"),
    ("http://WWW.Ex.Com:80/a", "ex.com/a"),
    ("https://ex.com:443/a", "ex.com/a"),
    ("http://ex.com./a", "ex.com/a"),
    ("http://ex.com", "ex.com/"),
    ("http://ex.com:8080/manager", "ex.com:8080/manager"),            # a port is a finding
    ("http://ex.com/a?utm_source=x&id=3&fbclid=y", "ex.com/a?id=3"),
    ("http://ex.com/a?UTM_Medium=x", "ex.com/a"),
    ("http://ex.com/a;jsessionid=ABC123?x=1", "ex.com/a?x=1"),
    ("http://ex.com/a?PHPSESSID=1&ASPSESSIONIDQQ=2", "ex.com/a"),
    ("http://user:pw@www.ex.com/a", "ex.com/a"),
    ("http://blog.ex.com/2019/post", "blog.ex.com/2019/post"),
])
def test_an_address_is_the_url_without_what_does_not_name_the_page(url, key):
    assert ui.address_of(url) == key


def test_what_names_a_different_page_is_kept_apart():
    # Servers are case-sensitive, a trailing slash is another URL, and
    # parameters other than trackers are the page.
    keys = {ui.address_of(u) for u in (
        "http://ex.com/About", "http://ex.com/about", "http://ex.com/about/",
        "http://ex.com/p?id=1", "http://ex.com/p?id=2", "http://ex.com/p?b=1&a=2", "http://ex.com/p?a=2&b=1")}
    assert len(keys) == 7


def test_rows_off_the_domain_or_unreadable_are_counted_not_kept():
    inv, entries = _entries([
        _row("20200101000000", "http://ex.com/a"),
        _row("20200101000000", "http://ex.com.evil.example/a"),
        _row("20200101000000", "http://notex.com/a"),
        _row("2020", "http://ex.com/b"),                      # short timestamp: padded, kept
        _row("garbage", "http://ex.com/c"),
        _row("20200101000000", "http://ex.com:99999/d"),
        _row("20200101000000", "http://ex.com/" + "x" * 3000),
    ])
    assert set(entries) == {"ex.com/a", "ex.com/b"}
    assert inv["summary"]["rows_read"] == 7 and inv["summary"]["rows_skipped"] == 5


# --- states ---------------------------------------------------------------------

def test_a_page_answered_200_then_404_is_removed_with_its_proof():
    _inv, e = _entries([
        _row("20150301000000", "http://www.ex.com/equipe"),
        _row("20160301000000", "https://ex.com/equipe"),
        _row("20180201000000", "https://ex.com/equipe", "404"),
        _row("20190101000000", "https://ex.com/equipe", "404"),
        _row("20240101000000", "http://ex.com/", "200"),
    ])
    entry = e["ex.com/equipe"]
    assert _state(entry) == ("removed", "gone")
    assert entry[ui.COL["last_ok"]][0] == 20160301000000
    gone = entry[ui.COL["gone"]]
    assert gone[:2] == [20180201000000, 404]             # the FIRST capture that shows it
    view = ui.entry_view(entry)
    assert view["last_ok"] == "2016-03-01" and view["gone"]["status"] == 404
    assert view["gone"]["capture_url"] == "https://web.archive.org/web/20180201000000/https://ex.com/equipe"
    assert view["last_ok_capture_url"] == "https://web.archive.org/web/20160301000000/https://ex.com/equipe"


def test_an_outage_that_ended_is_not_a_removal():
    _inv, e = _entries([
        _row("20230101000000", "http://ex.com/flap"),
        _row("20230601000000", "http://ex.com/flap", "404"),
        _row("20240101000000", "http://ex.com/flap"),
    ])
    assert _state(e["ex.com/flap"]) == ("live", None)


def test_a_page_that_came_back_and_went_again_is_removed():
    _inv, e = _entries([
        _row("20200101000000", "http://ex.com/x"),
        _row("20200601000000", "http://ex.com/x", "410"),
        _row("20210101000000", "http://ex.com/x"),
        _row("20220101000000", "http://ex.com/x", "404"),
    ])
    entry = e["ex.com/x"]
    assert _state(entry) == ("removed", "gone")
    assert entry[ui.COL["gone"]][0] == 20220101000000
    assert [r[0] for r in entry[ui.COL["statuses"]]] == [200, 410, 200, 404]


def test_an_old_form_of_the_address_that_redirects_is_not_a_removal():
    # https://www answered last; the http:// and bare-host links redirect to it.
    _inv, e = _entries([
        _row("20200101000000", "https://www.ex.com/about"),
        _row("20210101000000", "http://www.ex.com/about", "301"),
        _row("20210301000000", "https://ex.com/about", "302"),
        _row("20210601000000", "http://ex.com/", "200"),
    ])
    assert _state(e["ex.com/about"]) == ("gone_quiet", None)


def test_the_url_that_answered_200_redirecting_is_a_removal_by_redirect():
    _inv, e = _entries([
        _row("20200101000000", "https://ex.com/old"),
        _row("20210101000000", "https://ex.com/old", "301"),
    ])
    assert _state(e["ex.com/old"]) == ("removed", "redirect")


def test_an_answer_that_proves_nothing_carries_no_claim():
    _inv, e = _entries([
        _row("20150101000000", "http://ex.com/admin"),
        _row("20160101000000", "http://ex.com/admin", "403"),
        _row("20170101000000", "http://ex.com/admin", "503"),
        _row("20240101000000", "http://ex.com/", "200"),
    ])
    assert _state(e["ex.com/admin"]) == ("gone_quiet", None)


def test_a_capture_without_a_status_after_the_404_blocks_the_claim():
    # A revisit record repeats an earlier answer without saying which one.
    _inv, e = _entries([
        _row("20150101000000", "http://ex.com/r"),
        _row("20160101000000", "http://ex.com/r", "404"),
        _row("20170101000000", "http://ex.com/r", "-", "warc/revisit"),
    ])
    assert _state(e["ex.com/r"])[0] == "gone_quiet"


def test_an_address_never_answered_200_is_never_ok():
    _inv, e = _entries([_row("20200101000000", "http://ex.com/nope.pdf", "404"),
                        _row("20200201000000", "http://ex.com/docs", "301")])
    assert _state(e["ex.com/nope.pdf"]) == ("never_ok", None)
    assert _state(e["ex.com/docs"]) == ("never_ok", None)
    assert e["ex.com/nope.pdf"][ui.COL["kind"]] == "document"     # what was asked for, not the error page


def test_live_means_answered_200_in_the_last_twelve_months_of_the_domain():
    inv, e = _entries([
        _row("20250615000000", "http://ex.com/"),                   # the domain's latest capture
        _row("20240701000000", "http://ex.com/recent"),             # first month of the window
        _row("20240630235959", "http://ex.com/older"),              # the month before
    ])
    assert inv["summary"]["recent_since"] == "2024-07" and inv["summary"]["index_last"] == "2025-06"
    assert _state(e["ex.com/recent"])[0] == "live"
    assert _state(e["ex.com/older"])[0] == "gone_quiet"


def test_the_order_rows_arrive_in_does_not_change_anything():
    rows = [
        _row("20150301000000", "http://www.ex.com/equipe", digest="A"),
        _row("20160301000000", "https://ex.com/equipe", digest="B"),
        _row("20180201000000", "https://ex.com/equipe", "404", digest="C"),
        _row("20200101000000", "http://ex.com/flap"),
        _row("20210101000000", "http://ex.com/flap", "404"),
        _row("20220101000000", "http://ex.com/flap"),
        _row("20220101000000", "http://ex.com/a.pdf", mime="application/pdf"),
    ]
    shuffled = list(rows)
    random.Random(3).shuffle(shuffled)
    first, second = ui.build(D, rows, 100), ui.build(D, shuffled, 100)
    assert first["entries"] == second["entries"] and first["summary"] == second["summary"]
    # Nothing random and no clock in it: the offline capture tool photographs
    # the same screens on every run.
    assert ui.build_packed(D, rows, 100) == ui.build_packed(D, shuffled, 100)


def test_one_capture_per_address_says_so():
    inv = ui.build(D, [_row("20200101000000", "http://ex.com/")], 10, ui.sampling_of("urlkey"))
    assert inv["summary"]["sampling"] == "one_per_address"
    assert ui.sampling_of("timestamp:6") == "monthly"


# --- what each address carries -------------------------------------------------

def test_an_entry_counts_captures_versions_forms_and_statuses():
    rows = [_row(f"2019{m:02d}01000000", "http://www.ex.com/p", digest=d)
            for m, d in ((1, "A"), (2, "A"), (3, "B"), (4, "A"), (5, "C"))]
    rows.append(_row("20190601000000", "https://ex.com/p", "301", digest="-"))
    rows.append(_row("20190701000000", "http://www.ex.com/p", length="5120"))
    _inv, e = _entries(rows)
    v = ui.entry_view(e["ex.com/p"])
    assert v["captures"] == 7 and v["versions"] == 3
    assert v["codes"] == [200, 301]
    assert [(s["status"], s["captures"]) for s in v["statuses"]] == [(200, 5), (301, 1), (200, 1)]
    assert v["size"] == 5120
    assert v["first_seen"] == "2019-01-01" and v["last_seen"] == "2019-07-01"
    assert v["url"] == "http://www.ex.com/p"
    assert v["first_capture_url"] == "https://web.archive.org/web/20190101000000/http://www.ex.com/p"
    assert v["mimetypes"] == ["text/html"]


def test_long_status_histories_keep_their_latest_runs():
    rows = [_row(f"{2000 + i // 12}{i % 12 + 1:02d}01000000", "http://ex.com/f",
                 "200" if i % 2 else "503") for i in range(100)]
    _inv, e = _entries(rows)
    entry = e["ex.com/f"]
    assert len(entry[ui.COL["statuses"]]) == ui.MAX_RUNS
    assert entry[ui.COL["elided"]] == 100 - ui.MAX_RUNS
    assert entry[ui.COL["statuses"]][-1][2] == int(rows[-1]["timestamp"])    # the latest are kept
    assert entry[ui.COL["captures"]] == 100


@pytest.mark.parametrize("mime, path, kind", [
    ("text/html", "/contact", "page"),
    ("application/pdf", "/download.php?id=3", "document"),
    ("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "/x", "document"),
    ("application/vnd.ms-excel", "/x", "document"),
    ("application/zip", "/x", "archive"),
    ("text/css", "/x", "stylesheet"),
    ("application/javascript", "/x", "script"),
    ("image/png", "/x", "image"),
    ("application/json", "/x", "data"),
    ("text/xml", "/sitemap.xml", "data"),
    ("warc/revisit", "/backup.sql", "archive"),
    ("application/octet-stream", "/logo.svg", "image"),
    ("application/octet-stream", "/blob", "page"),
    ("font/woff2", "/f.woff2", "other"),
])
def test_the_kind_is_what_the_archive_served(mime, path, kind):
    assert ui.kind_of(mime, mime, path) == kind


@pytest.mark.parametrize("path, rule", [
    ("/.git/config", "vcs"),
    ("/.svn/entries", "vcs"),
    ("/.env.production", "env"),
    ("/.htpasswd", "env"),
    ("/old/wp-config.php.bak", "config_backup"),
    ("/backup/site-2019.sql.gz", "db_dump"),
    ("/dl/backup_full_2020.zip", "backup_archive"),
    ("/certs/server.key", "key_material"),
    ("/home/.ssh/id_rsa", "env"),
    ("/.DS_Store", "os_artifact"),
    ("/phpinfo.php", "info_page"),
    ("/server-status", "info_page"),
    ("/web.config", "config_file"),
    ("/logs/error.log", "logs"),
    ("/exports/clients-2016.xlsx", "export"),
    ("/files/export_orders.json", "export"),
    ("/index.php~", "backup_file"),
    ("/%2Egit/HEAD", "vcs"),
])
def test_an_obvious_name_is_flagged(path, rule):
    assert ui.sensitive_of(path) == rule


@pytest.mark.parametrize("path", [
    "/slides/keynote-2019.key",          # a presentation, not a key
    "/blog/how-to-backup-your-site/",
    "/assets/app.js",
    "/wp-config.php",                    # it runs, it is not read
    "/catalog.pdf",
    "/",
    "/api/users.json",                   # an API answer, not an export
    "/about",
])
def test_an_ordinary_name_is_not(path):
    assert ui.sensitive_of(path) is None


# --- bounds -------------------------------------------------------------------

def test_past_the_setting_the_least_telling_addresses_are_left_out_and_counted():
    rows = []
    for i in range(30):                                   # plain pages, many captures
        rows += [_row(f"2024{m:02d}01000000", f"http://ex.com/page{i}") for m in range(1, 7)]
    for i in range(10):                                   # images
        rows.append(_row("20240101000000", f"http://ex.com/i{i}.png", mime="image/png"))
    rows.append(_row("20200101000000", "http://ex.com/dump.sql", mime="application/sql"))
    rows += [_row("20200101000000", "http://ex.com/gone"), _row("20210101000000", "http://ex.com/gone", "404")]
    rows.append(_row("20220101000000", "http://ex.com/r.pdf", mime="application/pdf"))
    inv, e = _entries(rows, cap=5)
    s = inv["summary"]
    assert s["addresses"] == 43 and s["kept"] == 5 and s["dropped"] == 38
    # Kept first: the sensitive name, the removal, the document, then the
    # most captured pages.
    assert {"ex.com/dump.sql", "ex.com/gone", "ex.com/r.pdf"} <= set(e)
    assert not any(k.endswith(".png") for k in e)
    # The totals count every address, kept or not.
    assert sum(s["by_state"].values()) == 43 and s["by_kind"]["image"] == 10
    assert list(e) == sorted(e)                           # stored in address order


def test_a_setting_of_zero_keeps_no_address_but_still_counts():
    inv = ui.build(D, [_row("20200101000000", "http://ex.com/a"), _row("20200101000000", "http://ex.com/b")], 0)
    assert inv["entries"] == [] and inv["summary"]["addresses"] == 2 and inv["summary"]["dropped"] == 2


def test_the_summary_has_what_a_histogram_needs():
    inv, _e = _entries([
        _row("20150101000000", "http://ex.com/a"), _row("20170101000000", "http://ex.com/a", "404"),
        _row("20150601000000", "http://ex.com/b"), _row("20160601000000", "http://ex.com/b"),
        _row("20250101000000", "http://ex.com/"),
    ])
    years = {y["year"]: y for y in inv["summary"]["years"]}
    assert list(years) == ["2015", "2016", "2017", "2025"]
    assert years["2015"]["captures"] == 2 and years["2015"]["appeared"] == 2
    assert years["2017"]["removed"] == 1                  # the year of the proving capture
    assert years["2016"]["went_quiet"] == 1
    assert inv["summary"]["most_active_years"][0] == "2015"


def test_pack_and_unpack_give_the_same_inventory():
    inv = ui.build(D, [_row("20200101000000", "http://ex.com/a")], 10)
    assert ui.unpack(ui.pack(inv)) == inv
    with pytest.raises(ValueError):
        ui.unpack(ui.pack({"v": 999, "entries": []}))


# --- what the scan did with each address --------------------------------------

def test_downloaded_and_read_are_told_apart():
    inv = ui.build(D, [_row("20200101000000", "http://ex.com/a"), _row("20200101000000", "http://ex.com/b"),
                       _row("20200101000000", "http://ex.com/c"), _row("20200101000000", "http://ex.com/d")], 10)
    pages = [
        {"url": "http://www.ex.com/a", "timestamp": "20200101000000", "html": ""},           # read
        {"url": "http://ex.com/b", "timestamp": "20200101000000", "html": "", "unextracted": True},
        {"url": "http://ex.com/c", "timestamp": "20200101000000", "html": "",
         "extraction": {"truncated": True}},                                                 # cut short
        {"url": "http://ex.com/d", "timestamp": "20200101000000", "html": None},             # failed
    ]
    ui.attach_pages(inv, pages)
    views = {e[0]: ui.entry_view(e, inv["pages"]) for e in inv["entries"]}
    assert [views[k]["downloaded"] for k in ("ex.com/a", "ex.com/b", "ex.com/c", "ex.com/d")] == \
        [True, True, True, False]
    assert views["ex.com/a"]["read_last"] == "2020-01-01"
    assert views["ex.com/b"]["read_last"] is None and views["ex.com/c"]["read_last"] is None
    assert inv["summary"]["downloaded"] == 3


# --- the listing --------------------------------------------------------------

def _listing():
    rows = [
        _row("20100101000000", "http://ex.com/a"), _row("20120101000000", "http://ex.com/a", "404"),
        _row("20150101000000", "http://ex.com/docs/b.pdf", mime="application/pdf"),
        _row("20160101000000", "http://ex.com/docs/b.pdf", mime="application/pdf"),
        _row("20200101000000", "http://ex.com/.env", "404"),
        _row("20240101000000", "http://ex.com/c"),
    ]
    return ui.build(D, rows, 100)


def test_the_listing_filters_and_sorts():
    inv = _listing()

    def keys(**kw):
        return [e[0] for e in ui.select(inv, **kw)]
    assert keys() == ["ex.com/a", "ex.com/docs/b.pdf", "ex.com/.env", "ex.com/c"]       # first seen
    assert keys(sort="-last_seen")[0] == "ex.com/c"
    assert keys(sort="captures")[-1] in ("ex.com/a", "ex.com/docs/b.pdf")
    assert keys(states={"removed"}) == ["ex.com/a"]
    assert keys(kinds={"document"}) == ["ex.com/docs/b.pdf"]
    assert keys(status=ui.parse_status("404")) == ["ex.com/a", "ex.com/.env"]
    assert keys(status=ui.parse_status("4xx")) == ["ex.com/a", "ex.com/.env"]
    assert keys(q="DOCS") == ["ex.com/docs/b.pdf"]
    assert keys(sensitive=True) == ["ex.com/.env"]
    assert keys(date_from=ui.parse_bound("2016", False), date_to=ui.parse_bound("2020-01", True)) == \
        ["ex.com/docs/b.pdf", "ex.com/.env"]
    with pytest.raises(ValueError):
        ui.parse_bound("2016/01", False)
    with pytest.raises(ValueError):
        ui.parse_status("4x4")
