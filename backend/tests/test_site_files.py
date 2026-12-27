"""The scripts, robots.txt and sitemaps of a site, read in place of pages.

The first rule is that archive.org is asked for no more than by an ordinary
scan of the same selection: every request of the real pipeline is counted
here, with the option and without, on archives drawn at random and on ones
that fail. Then what is chosen, and what a report says of a value a file gave.
"""
from __future__ import annotations

import asyncio
import json
import random

import pytest

from models import JobCreate, ScanConfig
from routers import scan as scan_module
from routers.site_files import files_of_scan
from config import settings
from services import cdx, site_files
from tests.fake_archive import FakeResponse
from tests.fake_secrets import token
from tests.test_presence_proved import D, W, _said, cap, scan  # noqa: F401 (fixture)

JS = "application/javascript"


def file(day: str, path: str, body: str, mime: str = JS, host: str = W, status: int = 200, digest: str | None = None) -> dict:
    answer = FakeResponse(status, {"Content-Type": mime}, body.encode())
    return cap(day, host + path, f"{path}{body}", mime=mime, answer=answer, digest=digest)


def pages(n: int, first: int = 2012) -> list[dict]:
    return [cap(f"{first + i % 10}{1 + i % 12:02d}{1 + i % 28:02d}", f"{W}/page-{i}", f"page {i}") for i in range(n)]


def of(results: dict, category: str, value: str, field: str = "value") -> dict:
    found = [i for i in results[category] if i.get(field) == value]
    assert len(found) == 1, (value, results[category])
    return found[0]


def paths(sent: list[str]) -> list[str]:
    return [url.split("id_/", 1)[1].split("/", 3)[3] for url in sent]


# --- never one request more ----------------------------------------------------------

def _archive_at_random(rng: random.Random) -> list[dict]:
    caps = []
    for i in range(rng.randrange(1, 60)):
        day = f"{rng.randrange(2005, 2025)}{rng.randrange(1, 13):02d}{rng.randrange(1, 29):02d}"
        answer = rng.choice([None, None, None, FakeResponse(404), FakeResponse(503), FakeResponse(500)])
        caps.append(cap(day, f"{W}/p{rng.randrange(20)}", f"v{rng.randrange(4)}", answer=answer))
    for i in range(rng.randrange(0, 60)):
        day = f"{rng.randrange(2005, 2025)}{rng.randrange(1, 13):02d}{rng.randrange(1, 29):02d}"
        status = rng.choice([200, 200, 404, 429, 500, 503, 302])
        path = rng.choice(["/robots.txt", "/sitemap.xml", "/app.js", "/js/config.js", f"/c{i}.js", "/ads.txt",
                           "/.well-known/security.txt"])
        c = file(day, path, f"var v={rng.randrange(9)}", mime=JS, status=status)
        c["mimetype"] = {"/sitemap.xml": "text/xml"}.get(path, "text/plain" if path.endswith(".txt") else JS)
        if status == 302:
            # The archive sends to the nearest capture it has.
            c["_answer"].headers["Location"] = f"https://web.archive.org/web/{c['timestamp']}id_/{c['url']}?elsewhere"
        caps.append(c)
    return list({(c["timestamp"], c["url"]): c for c in caps}.values())


@pytest.mark.parametrize("seed", range(12))
def test_no_more_requests_than_an_ordinary_scan(scan, seed, monkeypatch):  # noqa: F811
    # Two whole scans are compared: one that the time limit cuts short asks for
    # less. The refusals of these archives are waited for on a simulated clock.
    monkeypatch.setattr(settings, "scan_timeout_seconds", 10**7)
    rng = random.Random(f"site-files-{seed}")
    caps = _archive_at_random(rng)
    html = [c for c in caps if c["mimetype"] == "text/html"]
    for selected, config in ((None, {}), (None, {"cap": rng.randrange(1, 30)}), (None, {"depth": "max"}),
                             (html, {}), (rng.sample(html, max(1, len(html) // 2)), {})):
        if not html and selected is not None:
            continue
        _, _, ordinary = scan(caps, selected=selected, **config)
        _, job, sent = scan(caps, selected=selected, site_files=True, **config)
        assert len(sent) <= len(ordinary), (seed, config, selected is None)
        # Nor any page an ordinary scan does not read.
        read = {p for p in sent if not site_files.kind_of(p.split("id_/", 1)[1], "")}
        assert {p for p in read if "/p" in p} <= set(ordinary)
        assert job["meta"]["site_files"]["files"] <= job["meta"]["snapshots_analyzed"] // site_files.SHARE


def test_the_files_take_the_place_of_pages(scan):  # noqa: F811
    caps = pages(40) + [file(f"201{i}0101", "/app.js", f"build {i}") for i in range(9)]
    _, job, ordinary = scan(caps)
    assert len(ordinary) == 40 and "site_files" not in job["meta"]
    _, job, sent = scan(caps, site_files=True)
    meta = job["meta"]
    assert len(sent) == 40 and sum(p == "app.js" for p in paths(sent)) == 8
    assert meta["snapshots_analyzed"] == meta["pages_scraped"] == 40
    assert meta["site_files"] == {
        "files": 8, "by_kind": {"script": 8}, "pages_left_out": 8, "candidates": 9, "left_out": {}, "reason": None,
        "read": {"script": 8}, "captures": 8}


def test_the_captures_of_the_table_that_are_files_are_counted(scan):  # noqa: F811
    """The report counted every row of the table as a page read, against an
    index of pages: more captures read than usable ones in the index. The
    copies of a file read count as read, as their rows do."""
    caps = pages(20) + [file(f"201{i}0101", "/app.js", "same build", digest="SAMEJS") for i in range(5)]
    caps += [file("20150101", "/robots.txt", "User-agent: *", mime="text/plain")]
    _, job, _ = scan(caps, site_files=True)
    files = [row for row in job["pages"] if "/page-" not in row[1]]
    assert len(files) == 6 and job["meta"]["site_files"]["captures"] == 6
    assert len(job["pages"]) - job["meta"]["site_files"]["captures"] <= job["meta"]["total_snapshots_found"]


def test_a_file_is_asked_for_once(scan):  # noqa: F811
    caps = pages(10) + [file("20150101", "/app.js", "x", status=503), file("20150101", "/config.js", "x", status=302)]
    caps[-1]["_answer"].headers["Location"] = f"https://web.archive.org/web/20160101000000id_/{W}/config.js"
    _, job, sent = scan(caps, site_files=True)
    assert sorted(p for p in paths(sent) if p.endswith(".js")) == ["app.js", "config.js"] and len(sent) == 10
    assert job["meta"]["pages_failed"] == 2 and job["meta"]["site_files"]["read"] == {}


def test_the_pages_that_leave_are_counted_and_the_period_stays():
    rng = random.Random(4)
    chosen = [{"timestamp": f"{rng.randrange(2004, 2025)}{rng.randrange(1, 13):02d}{rng.randrange(1, 29):02d}000000",
               "url": f"{W}/{rng.choice(['', 'contact', 'blog/a', 'blog/b', f'x{i}'])}"} for i in range(500)]
    for n in (0, 1, 60, 499, 500):
        kept = site_files._without(chosen, n)
        assert len(kept) == 500 - n and all(p in chosen for p in kept)
    kept, whole = site_files._without(chosen, 100), sorted(chosen, key=lambda p: (p["timestamp"], p["url"]))
    assert (kept[0], kept[-1]) == (whole[0], whole[-1])
    # Other captures of the same pages leave, not the only one of a page.
    assert {p["url"] for p in kept} == {p["url"] for p in chosen}


def test_a_page_on_the_disk_does_not_leave_for_a_file():
    chosen = [{"timestamp": f"201{i}0101000000", "url": f"{W}/{i}"} for i in range(10)]
    index = {"snapshots": [], "files": [{"timestamp": f"20150{i}01000000", "url": f"{W}/app.js", "digest": str(i), "mimetype": JS}
                                        for i in range(1, 5)]}
    on_disk = {(p["timestamp"], p["url"]) for p in chosen[:9]}
    choice = site_files.choose(chosen, index, None, free=on_disk)
    assert len(choice.files) == 1 and on_disk == {(p["timestamp"], p["url"]) for p in choice.pages}


def test_nothing_changes_without_the_option(scan):  # noqa: F811
    caps = pages(12) + [file("20150101", "/app.js", 'fetch("/api/v2/orders")')]
    results, job, sent = scan(caps)
    assert not any(p.endswith(".js") for p in paths(sent))
    assert "read_in" not in json.dumps(results)
    assert ScanConfig().site_files is False


# --- the index: the rows it already gives ----------------------------------------------

def test_the_index_keeps_the_files_of_the_answer_it_already_gets():
    rows = [
        {"timestamp": "1", "url": W + "/app.js?v=3", "status": "200", "mimetype": "text/javascript", "digest": "A"},
        {"timestamp": "1", "url": W + "/missing.js", "status": "404", "mimetype": "text/javascript", "digest": "B"},
        {"timestamp": "1", "url": W + "/spa.js", "status": "200", "mimetype": "text/html", "digest": "C"},
        {"timestamp": "1", "url": W + "/robots.txt", "status": "200", "mimetype": "text/plain", "digest": "D"},
        {"timestamp": "1", "url": W + "/post-sitemap2.xml", "status": "200", "mimetype": "application/xml", "digest": "E"},
        {"timestamp": "1", "url": W + "/feed.xml", "status": "200", "mimetype": "text/xml", "digest": "F"},
        {"timestamp": "1", "url": W + "/readme.txt", "status": "200", "mimetype": "text/plain", "digest": "G"},
        {"timestamp": "1", "url": W + "/logo.png", "status": "200", "mimetype": "image/png", "digest": "H"},
        {"timestamp": "1", "url": W + "/app.js", "status": "-", "mimetype": "warc/revisit", "digest": "A"},
    ]
    assert [r["digest"] for r in site_files.rows_of(rows)] == ["A", "D", "E"]
    # The query itself is the one it was: no filter, no other column.
    assert cdx.build_cdx_params(D) == {
        "url": f"*.{D}/*", "output": "json", "fl": "timestamp,original,statuscode,mimetype,digest",
        "showResumeKey": "true", "collapse": "timestamp:6"}


def test_an_index_kept_from_before_is_not_asked_again(scan, monkeypatch):  # noqa: F811
    monkeypatch.setattr(site_files, "rows_of", lambda rows: [])
    caps = pages(10) + [file("20150101", "/app.js", "x")]
    keep = cdx._save_cache_sync

    def older(domain, index, *a):
        index.pop("files")
        keep(domain, index, *a)
    monkeypatch.setattr(cdx, "_save_cache_sync", older)
    _, job, sent = scan(caps, selected=caps[:10], site_files=True)
    assert len(sent) == 10 and job["meta"]["site_files"]["reason"] == "old_index"


# --- which files -----------------------------------------------------------------------

def _choose(rows: list[tuple], room: int = 100, **config) -> site_files.Choice:
    index = {"snapshots": [], "files": [{"timestamp": ts + "01000000", "url": (W + u if u[0] == "/" else u), "digest": d, "mimetype": m}
                                        for ts, u, d, m in rows]}
    chosen = [{"timestamp": f"2015010100{i // 60:02d}{i % 60:02d}", "url": f"{W}/{i}"} for i in range(room * 5)]
    return site_files.choose(chosen, index, ScanConfig(**config))


def test_one_capture_of_each_content_wherever_it_was_served():
    choice = _choose([("201501", "/js/app.js", "A", JS), ("201601", "/js/app.js", "A", JS),
                      ("201701", "/static/app.js?v=9", "A", JS), ("201801", "/js/app.js", "B", JS)])
    assert [f["timestamp"][:6] for f in choice.files] == ["201501", "201801"]
    assert choice.left_out == {"same_content": 2}


@pytest.mark.parametrize("path,why", [
    ("/js/jquery.min.js", "library"), ("/js/jquery-3.6.0.slim.min.js", "library"), ("/bootstrap.bundle.min.js", "library"),
    ("/js/moment-2.10.min.js", "library"), ("/vue.global.prod.js", "library"), ("/react-dom.production.min.js", "library"),
    ("/wp-includes/js/x.js", "vendor"), ("/wp-content/plugins/forms/main.js", "vendor"), ("/static/vendors~main.1a2b3c4d.js", "vendor"),
    ("/js/vendor.bundle.js", "vendor"), ("/js/runtime.8f2a9c1b.js", "vendor"),
    ("/js/jquery-setup.js", None), ("/js/app.js", None), ("/static/js/main.3f2a91bc.chunk.js", None),
    ("/wp-content/themes/acme/js/site.js", None), ("/js/reactor.js", None), ("/js/config.prod.js", None), ("/js/all.js", None),
    # The configuration of the application, not a package.
    ("/runtime-config.js", None), ("/js/runtime-env.js", None), ("/assets/runtime.config.js", None),
    ("/static/vendors~settings.1a2b3c4d.chunk.js", "vendor"), ("/js/npm.param-case.js", "vendor"),
])
def test_what_is_not_the_site_s_is_left_out(path, why):
    choice = _choose([("201501", path, "A", JS)])
    assert dict(choice.left_out) == ({why: 1} if why else {}) and len(choice.files) == (0 if why else 1)
    assert choice.reason == ("none" if why else None)


def test_the_names_that_promise_most_and_the_ends_of_a_file_first():
    rows = [(f"20{y}01", "/js/app.js", f"app{y}", JS) for y in range(10, 20)]
    rows += [(f"20{y}01", f"/js/{y}.8a7f9cde.chunk.js", f"chunk{y}", JS) for y in range(10, 20)]
    rows += [("201501", "/robots.txt", "R", "text/plain"), ("201501", "/js/env.config.js", "C", JS)]
    names = lambda c: [f["url"].rsplit("/", 1)[1] + "@" + f["timestamp"][:4] for f in c.files]  # noqa: E731
    assert sorted(names(_choose(rows, 4))) == ["app.js@2010", "app.js@2019", "env.config.js@2015", "robots.txt@2015"]
    assert not any("chunk" in n for n in names(_choose(rows, 5)))


def test_the_builds_of_a_next_site_are_one_file_and_its_own_code_is_read():
    """Each build writes its manifest in a folder of its own name: twenty-four
    builds were twenty-four files, and _app-<hash>.js was a numbered chunk."""
    rows = [(f"20{10 + b // 12}{1 + b % 12:02d}", f"/_next/static/b{b:02d}x9Kq2LmZ7wP4tR8vYs/_buildManifest.js", f"m{b}", JS)
            for b in range(24)]
    rows += [("201901", "/_next/static/chunks/pages/_app-0a1b2c3d4e5f6a7b.js", "A", JS),
             ("201901", "/_next/static/chunks/731-0a1b2c3d4e5f6a7b.js", "C", JS)]
    names = [f["url"].rsplit("/", 1)[1] for f in _choose(rows, 3).files]
    assert names.count("_buildManifest.js") == 2 and "_app-0a1b2c3d4e5f6a7b.js" in names


def test_the_keywords_and_the_dates_of_the_scan_hold_for_its_files():
    rows = [("201001", "/js/app.js", "A", JS), ("201501", "/js/app.js", "B", JS), ("201501", "/blog/app.js", "C", JS)]
    choice = _choose(rows, date_from="2012-01", exclude_keywords=["blog"])
    assert [f["url"] for f in choice.files] == [W + "/js/app.js"] and choice.candidates == 1


def test_a_host_the_reader_unticked_gives_no_file(scan):  # noqa: F811
    other, cdn = f"https://shop.{D}", f"https://static.{D}"
    caps = pages(20) + [cap("20150101", other + "/", "shop")]
    caps += [file("20150101", "/a.js", "a", host=other), file("20150101", "/b.js", "b", host=cdn), file("19990101", "/c.js", "c")]
    _, job, sent = scan(caps, selected=caps[:20], site_files=True)
    # The host of static files has no page: it was never there to untick.
    assert [p for p in paths(sent) if p.endswith(".js")] == ["b.js"]


@pytest.mark.parametrize("name", ["-a" * 230, "-1" * 230, "sitemap-" * 55, "abc-1def." * 50, "a" * 460, "/vendor" * 60])
def test_a_hostile_name_costs_nothing(name):
    import time
    start = time.perf_counter()
    _choose([("201501", f"/{i}{name}.js", str(i), JS) for i in range(300)])
    assert time.perf_counter() - start < 3


# --- what the scope page is told --------------------------------------------------------

@pytest.mark.parametrize("handed", [True, False])
def test_the_scope_page_is_told_what_the_scan_does(scan, handed):  # noqa: F811
    caps = pages(40) + [file(f"201{i}0101", "/app.js", f"build {i}") for i in range(3, 8)]
    caps += [file("20150101", "/js/jquery.min.js", "jq"), file("20150601", "/robots.txt", "Disallow: /x", "text/plain")]
    caps += [cap("20250101", c["url"], digest=c["digest"]) for c in caps[:5]]
    html = [c for c in caps if c["mimetype"] == "text/html"]
    _, job, sent = scan(caps, selected=html, site_files=True)
    body = {"domain": D, "config": {"site_files": True}}
    if handed:
        body["selected_snapshots"] = [{"timestamp": c["timestamp"], "url": c["url"]} for c in html]
    told = asyncio.run(files_of_scan(JobCreate(**body)))
    meta = job["meta"]["site_files"]
    # What was read is known once the scan is over.
    after = ("read", "captures")
    assert {k: told[k] for k in meta if k not in after} == {k: v for k, v in meta.items() if k not in after}
    assert told["requests"] == len(sent) == 40 and told["pages"] == 34 and told["files"] == 6
    assert told["left_out"] == {"library": 1}
    assert sorted(f["url"].rsplit("/", 1)[1] for f in told["chosen"]) == sorted(p for p in paths(sent) if "." in p)


def test_the_scope_page_is_told_when_nothing_can_be_said(tmp_path, monkeypatch):
    monkeypatch.setattr(cdx, "_CACHE_DIR", tmp_path)
    told = asyncio.run(files_of_scan(JobCreate(domain=D, config={"site_files": True})))
    assert (told["reason"], told["files"], told["requests"]) == ("no_index", 0, 0)


# --- what the report says --------------------------------------------------------------------

KEY = "AKIA" + token(16, "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567", "site-files")


def test_a_value_says_it_comes_from_a_script(scan):  # noqa: F811
    caps = pages(20) + [cap("20180101", W + "/contact", f"ops@{D} other@{D}")]
    caps += [file("20190101", "/js/app.js", f'var c={{k:"{KEY}",u:"https://api-int.{D}/v2",m:"ops@{D}"}};fetch("/api/v2/orders")')]
    results, _, _ = scan(caps, site_files=True)
    key, mail, page_only = of(results, "api_keys", KEY), of(results, "emails", f"ops@{D}"), of(results, "emails", f"other@{D}")
    assert key["read_in"] == ["script"] and key["source_url"].endswith("/js/app.js")
    assert mail["read_in"] == ["page", "script"] and "read_in" not in page_only
    host = of(results, "subdomains", f"api-int.{D}")
    assert host["source"] == "script" and host["read_in"] == ["script"]
    assert of(results, "endpoints", "/api/v2/orders", "path")["read_in"] == ["script"]


def test_a_file_is_a_page_of_its_own(scan):  # noqa: F811
    """What a script lacks says nothing of a page, nor a page of a script; the
    next version of the script is what shows that a value left it."""
    shared, gone = f"team@{D}", f"root@{D}"
    caps = pages(30) + [cap("20180101", W + "/contact", shared), cap("20200101", W + "/contact", "nobody")]
    caps += [file("20190101", "/js/app.js", f'a="{gone}"'), file("20210101", "/js/app.js", "a=1")]
    results, _, _ = scan(caps, site_files=True)
    assert _said(of(results, "emails", shared)) == ("removed", "2020-01-01")
    assert _said(of(results, "emails", gone)) == ("removed", "2021-01-01")


def test_a_later_version_nobody_read_is_said(scan):  # noqa: F811
    def versions(last):
        return pages(10) + [file(f"20{y}0101", "/js/app.js", f'a="root@{D}";v={y}', status=200 if y < 19 else last)
                            for y in range(10, 20)]
    results, job, _ = scan(versions(200), site_files=True)
    assert job["meta"]["site_files"]["files"] == 2 and job["meta"]["site_files"]["candidates"] == 10
    assert _said(of(results, "emails", f"root@{D}"))[0] in ("present", "quiet")      # the last one was read
    results, _, _ = scan(versions(503), site_files=True)
    assert of(results, "emails", f"root@{D}")["presence"] == "unread"


@pytest.mark.parametrize("handed", [False, True])
def test_a_script_served_with_another_query_each_year_is_seen_until_the_last(scan, handed):  # noqa: F811
    """WordPress serves its scripts as app.js?ver=13, then ?ver=14...: the
    same bytes at another address each time. One is read, the index has all."""
    html = pages(40, first=2015)
    body = f'var c={{k:"{KEY}"}};'
    caps = html + [file(f"20{y}0601", f"/js/app.js?ver={y}", body, digest="A" * 32) for y in range(13, 25)]
    # The same bytes on another host are not that script.
    caps += [file("20250101", "/js/app.js?ver=25", body, host=f"https://dev.{D}", digest="A" * 32)]
    results, job, _ = scan(caps, selected=html if handed else None, site_files=True)
    assert job["meta"]["site_files"]["files"] == 1
    key = of(results, "api_keys", KEY)
    # Handed its pages, from 2015: the period asked for.
    assert (key["last_seen"], key["occurrences"]) == ("2024-06", 10 if handed else 12)
    assert _said(key) == ("present", "2024-06-01")


def test_a_value_taken_off_a_page_and_still_in_the_script_is_not_removed(scan):  # noqa: F811
    body = f'var c={{m:"ops@{D}"}};'
    caps = pages(40, first=2015) + [cap("20140101", W + "/contact", f"ops@{D}"), cap("20160101", W + "/contact", "rien")]
    caps += [file(f"20{y}0601", f"/js/app.js?ver={y}", body, digest="A" * 32) for y in range(13, 25)]
    assert _said(of(scan(caps, site_files=True)[0], "emails", f"ops@{D}")) == ("present", "2024-06-01")


def test_a_page_in_place_of_a_script_is_read_as_a_page(scan):  # noqa: F811
    page = f"<!DOCTYPE html><html><head><title>Introuvable</title></head><body>Ecrire a aide@{D}</body></html>"
    results, job, _ = scan(pages(10) + [file("20190101", "/js/app.js", page)], site_files=True)
    assert job["meta"]["site_files"]["read"] == {} and job["meta"]["site_files"]["files"] == 1
    assert "read_in" not in of(results, "emails", f"aide@{D}")


def test_only_the_lines_of_a_robots_are_searchable():
    text = "User-agent: *\r\nDisallow: /extranet/\n# password: Tr0ub4dor&3xyz <b>\n"
    kept = scan_module._searchable_file(text, "robots", set())
    assert kept.splitlines()[:2] == ["User-agent: *", "Disallow: /extranet/"] and "Tr0ub4dor" not in kept
    assert scan_module._searchable_file("var a=1", "script", set()) == ""


def test_a_kept_report_does_not_answer_for_a_scan_that_reads_the_files(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient

    import db
    import main

    async def kept(*_a, **_k):
        return {"url_id": "kept1234"}

    async def queued(*_a, **_k):
        return {"job_id": "j", "url_id": "new12345", "status": "queued", "position": 1, "eta_seconds": 0}
    monkeypatch.setattr(db, "find_recent_scan_for_domain", kept)
    monkeypatch.setattr(scan_module.store, "create_job", queued)
    client = TestClient(main.app, base_url="http://localhost")
    ask = lambda **config: client.post("/api/scan", json={"domain": D, "config": config}).json()  # noqa: E731
    assert ask()["reused"] is True and ask(site_files=True)["url_id"] == "new12345"
    # The preview sends nothing and says what is missing from the request.
    assert client.post("/api/scan/files", json={"domain": D}).status_code == 422


# --- security.txt and ads.txt ------------------------------------------------------------

@pytest.mark.parametrize("path,kind", [
    ("/.well-known/security.txt", "security"), ("/security.txt", "security"), ("/ads.txt", "ads"), ("/app-ads.txt", "ads"),
    ("/.WELL-KNOWN/Security.txt", "security"),
    ("/security.txt.bak", None), ("/.well-known/security.txt.sig", None), ("/blog/ads.txt", None), ("/ads.txt/", None),
    ("/ads.txt.old", None), ("/my-ads.txt", None), ("/.well-known/ads.txt", None),
])
def test_security_txt_and_ads_txt_are_known_at_their_address(path, kind):
    assert site_files.kind_of(W + path + "?v=1", "text/plain") == kind
    rows = [{"timestamp": "1", "url": W + path, "status": "200", "mimetype": mime, "digest": mime}
            for mime in ("text/plain", "unk", "text/html", "application/json", "image/png")]
    assert [r["mimetype"] for r in site_files.rows_of(rows)] == (["text/plain", "unk"] if kind else [])


def test_they_come_before_robots_txt_and_the_scripts():
    rows = [(f"20{y}01", "/js/app.js", f"c{y}", JS) for y in range(10, 20)]
    rows += [("201501", "/robots.txt", "R", "text/plain"), ("201601", "/ads.txt", "A", "text/plain"),
             ("201701", "/.well-known/security.txt", "S", "text/plain")]
    kinds = lambda room: sorted(f["kind"] for f in _choose(rows, room).files)  # noqa: E731
    assert (kinds(2), kinds(3), kinds(4)) == (["ads", "security"], ["ads", "robots", "security"],
                                              ["ads", "robots", "script", "security"])


def test_an_index_kept_from_before_they_were_listed_says_so():
    chosen = [{"timestamp": f"201{i}0101000000", "url": f"{W}/{i}"} for i in range(10)]
    old = {"snapshots": [], "files": [{"timestamp": "20150101000000", "url": f"{W}/app.js", "digest": "A", "mimetype": JS}]}
    choice = site_files.choose(chosen, old, None)
    # It still gives what it lists, and is not asked again.
    assert [f["kind"] for f in choice.files] == ["script"]
    assert site_files.unlisted(old) == ["security", "ads"]
    assert site_files.unlisted({"files": site_files.rows_of([{**old["files"][0], "status": "200"}])}) == []
    assert site_files.unlisted({"files": []}) == []
    assert choice.summary()["unlisted"] == ["security", "ads"]


def test_an_archive_keeps_what_the_scan_said_of_them():
    from services import scan_archive_schema as schema
    problems = []
    meta = {"site_files": {"files": 2, "by_kind": {"security": 1, "ads": 1}, "pages_left_out": 2, "candidates": 2,
                           "left_out": {}, "reason": None, "read": {"ads": 1}, "unlisted": ["security"]}}
    assert schema.clean_meta(meta, problems.append) == meta and problems == []
    for wrong in (["security", "security"], ["humans"], [{}], "ads"):
        assert schema.clean_meta({"site_files": {"unlisted": wrong}}, [].append) == {}
    kept = {"value": "security_canonical: groupe-acme.example", "read_in": ["security"]}
    assert schema.clean_finding("related_domains", kept, 1, problems.append) == kept and problems == []
