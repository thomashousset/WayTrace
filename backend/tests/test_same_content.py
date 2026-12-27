"""A scan handed its captures asks for one capture of each content.

The scope page sends the captures it chose, copies included: a page unchanged
for years was downloaded once per capture. The index that page read is in the
cache and tells which are the same bytes; the others count as read, at their
date (services/same_content.py). Same pipeline tests as test_presence_proved:
only the index and the HTTP session are stood in for, and every request is
counted.
"""
from __future__ import annotations

import json
from collections import Counter

import pytest

from models import ScanConfig
from routers import scan as scan_module
from services.same_content import content_of, download, numbered, one_of_each, page_of
from tests.fake_archive import FakeResponse
from tests.node_page import FRONTEND, PAGE, needs_node, run_node
from tests.test_presence_proved import D, JANE, OTHER, W, YEARS, _jane, _said, cap, scan  # noqa: F401 (fixture)

GONE = FakeResponse(404)


def _asked(sent: list[str]) -> list[str]:
    return sorted(url.split("/web/", 1)[1][:8] for url in sent)


# --- one request per content -------------------------------------------------------

def test_the_copies_are_not_asked_for_and_count_at_their_date(scan):  # noqa: F811
    results, job, sent = scan([*YEARS, OTHER], selected=[*YEARS, OTHER])
    jane, meta = _jane(results), job["meta"]
    assert len(sent) == 2
    assert (jane["first_seen"], jane["last_seen"], jane["occurrences"]) == ("2012-06", "2024-06", 13)
    assert _said(jane) == ("present", "2024-06-01")
    # What was asked for, what was not and why, and what the archive holds.
    assert meta["snapshots_analyzed"] == meta["pages_attempted"] == meta["pages_scraped"] == 2
    assert meta["pages_deduped"] == meta["pages_same_content"] == 12
    assert meta["total_snapshots_found"] == 14 and meta["truncated"] is False


def test_the_report_is_the_one_that_reading_every_copy_gives(scan):  # noqa: F811
    caps = [*YEARS[:5], cap("20170701", W + "/contact", "refonte"), *YEARS[6:9],
            cap("20210101", W + "/equipe", JANE + " bob.martin@acme-atelier.fr"),
            cap("20220101", W + "/equipe", JANE + " bob.martin@acme-atelier.fr"),
            cap("20230101", W + "/equipe", "plus personne"), OTHER]
    once, job, few = scan(caps, selected=caps)
    every, _, many = scan(caps, selected=caps, depth="max")
    assert len(many) == len(caps) and len(few) == 5 and job["meta"]["pages_deduped"] == 8
    assert json.dumps(once["emails"], sort_keys=True) == json.dumps(every["emails"], sort_keys=True)
    assert len(once["emails"]) == 2


def test_without_an_index_every_capture_is_asked_for(scan):  # noqa: F811
    _, job, sent = scan(YEARS, selected=YEARS, cached=False)
    assert len(sent) == 13 and job["meta"]["pages_deduped"] == 0
    assert job["meta"]["total_snapshots_found"] is None


@pytest.mark.parametrize("config", [{"depth": "max"}, {"smart_dedup": False}])
def test_a_scan_asked_for_every_capture_reads_them_all(scan, config):  # noqa: F811
    _, job, sent = scan(YEARS, selected=YEARS, **config)
    assert len(sent) == 13 and job["meta"]["pages_deduped"] == 0


def test_an_index_that_cannot_be_read_costs_nothing_but_the_saving(monkeypatch):
    async def broken(_domain):
        raise OSError("disk")
    monkeypatch.setattr(scan_module, "cached_index", broken)
    import asyncio
    chosen = [{"timestamp": "20120101000000", "url": W + "/"}]
    assert asyncio.run(scan_module._one_of_each(D, ScanConfig(), chosen)) == (chosen, [], None)


# --- a capture the archive does not give ---------------------------------------------

def test_the_next_copy_is_asked_for_when_one_is_not_given(scan):  # noqa: F811
    lost = [dict(YEARS[0], _answer=GONE), dict(YEARS[1], _answer=GONE), *YEARS[2:5]]
    results, job, sent = scan([*lost, OTHER], selected=[*lost, OTHER])
    jane, meta = _jane(results), job["meta"]
    assert _asked(sent) == ["20120601", "20130601", "20140601", "20240610"]
    # The two that were not given have the content of the third: seen then too.
    assert jane["first_seen"] == "2012-06" and jane["occurrences"] == 5
    assert (meta["snapshots_analyzed"], meta["pages_scraped"], meta["pages_failed"]) == (4, 2, 2)
    assert meta["pages_deduped"] == 2 and meta["truncated"] is False


def test_a_content_nobody_gives_costs_what_it_did(scan):  # noqa: F811
    lost = [dict(c, _answer=GONE) for c in YEARS[:4]]
    results, job, sent = scan([*lost, OTHER], selected=[*lost, OTHER])
    assert len(sent) == 5 and results["emails"] == []
    assert job["meta"]["pages_failed"] == 4 and job["meta"]["pages_deduped"] == 0


@pytest.mark.parametrize("error,stats,rounds", [("http_404", {}, 3), ("blocked", {}, 1), ("abandoned", {}, 1),
                                                ("unreachable", {}, 1),   # this machine's DNS or network
                                                ("excluded", {}, 1), ("http_404", {"budget_exhausted": True}, 1)])
def test_nothing_more_is_asked_for_once_the_archive_refuses_or_time_is_up(error, stats, rounds):
    import asyncio
    calls = []

    async def scrape(snapshots, _job, on_page=None, stats=None, deadline=None, already=0):
        calls.append([s["timestamp"] for s in snapshots])
        stats.update({"requests": len(snapshots), "budget_exhausted": False}, **more)
        return [{**s, "html": None, "error": error} for s in snapshots]
    more, group = stats, [{"timestamp": f"{y}0101000000", "url": W + "/"} for y in (2012, 2013, 2014)]
    asked, said = [group[0]], {}
    pages = asyncio.run(download(scrape, asked, [group], "job", stats=said))
    assert len(calls) == rounds and len(pages) == len(asked) == said["requests"] == rounds


def test_a_second_round_counts_on_from_the_first(monkeypatch):
    """Each round of the download published its own count: "9/9" was
    followed by "1/1", and the list of scans went back from 100 %."""
    import asyncio

    from services import scraper
    from tests.fake_archive import FakeArchive, quiet_scraper, run_virtual

    rounds = []

    async def scrape(snapshots, _job, on_page=None, stats=None, deadline=None, already=0):
        rounds.append((already, len(snapshots)))
        stats.update({"requests": len(snapshots), "budget_exhausted": False})
        return [{**s, "html": None, "error": "http_404"} for s in snapshots]
    group = [{"timestamp": f"{y}0101000000", "url": W + "/"} for y in (2012, 2013, 2014)]
    other = {"timestamp": "20150101000000", "url": W + "/autre"}
    asyncio.run(download(scrape, [group[0], other], [group], "job", stats={}))
    assert rounds == [(0, 2), (2, 1), (3, 1)]

    steps = []

    class Store:
        async def update_job(self, _id, **fields):
            steps.append(fields.get("step"))
    quiet_scraper(monkeypatch)
    monkeypatch.setattr(scraper, "store", Store())
    FakeArchive(lambda n, url: GONE).install(monkeypatch, scraper)

    async def main(_loop):
        await scraper.scrape_snapshots([group[1]], "job", already=9)
    run_virtual(monkeypatch, main)
    assert steps[-1] == "Scraping page 10/10"


# --- what is the same page ---------------------------------------------------------------

@pytest.mark.parametrize("one,other,same", [
    ("http://www.x.fr:80/a", "http://WWW.x.fr/a", True),            # how old captures write the port
    ("https://x.fr:443/", "https://x.fr", True),
    ("http://x.fr/a", "https://x.fr/a", False),
    ("http://x.fr/a", "http://www.x.fr/a", False),
    ("http://x.fr/", "http://x.fr/index.html", False),
    ("http://x.fr/a", "http://x.fr/a/", False),
    ("http://x.fr/a?id=1", "http://x.fr/a?id=2", False),
    ("http://x.fr:8080/", "http://x.fr/", False),
])
def test_the_same_content_is_that_of_the_same_url(one, other, same):
    assert (page_of(one) == page_of(other)) is same
    assert (content_of(one, "D") == content_of(other, "D")) is same


def test_nothing_is_said_of_a_capture_without_a_digest():
    rows = [{"timestamp": str(n), "url": W + "/", "digest": d} for n, d in enumerate(("A", None, "A", "-", "B", None))]
    assert numbered(rows) == [1, None, 1, None, 2, None]
    asked, groups = one_of_each(rows, {"snapshots": rows})
    assert len(asked) == 5 and [len(g) for g in groups] == [2]


def test_the_other_form_of_a_page_gives_the_address_of_its_own_icon(scan):  # noqa: F811
    icon = '<link rel="icon" href="/favicon.ico">'
    caps = [cap(f"{y}0101", f"{form}/", icon) for form in (f"http://{D}", W) for y in (2012, 2013, 2014)]
    results, _, sent = scan(caps, selected=caps)
    assert len(sent) == 2
    # One icon at one address, with www. or without, in http or https
    # (extract._cat_favicons): seen on the six captures.
    icon, = results["favicons"]
    assert icon["occurrences"] == 6 and icon["url"] in (f"http://{D}/favicon.ico", f"{W}/favicon.ico")


def test_the_captures_asked_for_are_spread_over_the_years():
    rows = [{"timestamp": f"{y}0601000000", "url": f"{W}/p{n}", "digest": f"D{n}"} for n in range(24) for y in range(2012, 2024)]
    asked, _ = one_of_each(rows, {"snapshots": rows})
    assert len(asked) == 24 and asked == sorted(asked, key=lambda s: s["timestamp"])
    assert set(Counter(s["timestamp"][:4] for s in asked).values()) == {2}


# --- the headers are not in the digest ------------------------------------------------------

def test_the_headers_of_a_page_are_not_lent_to_its_copies(scan):  # noqa: F811
    def served(day, server):
        answer = FakeResponse(200, {"Content-Type": "text/html", "x-archive-orig-server": server},
                              f"<html><body><p>{JANE}</p></body></html>".encode())
        return cap(day, W + "/contact", JANE, answer=answer)
    caps = [served("20120601", "Apache/2.2"), served("20180601", "nginx/1.14"), served("20240601", "nginx/1.24"), OTHER]
    results, job, sent = scan(caps)
    assert len(sent) == 2 and _jane(results)["occurrences"] == 3
    apache, = [h for h in results["http_headers"] if h["value"] == "Apache/2.2"]
    # Seen the day it was read, and nothing is known of it since.
    assert (apache["first_seen"], apache["last_seen"], apache["pages"]) == ("2012-06", "2012-06", "1")
    assert _said(apache) == ("unread", "2012-06-01") and apache["unread"] == 2


# --- what the scope page announces ------------------------------------------------------------

def _preflight() -> dict:
    rows = [{k: v for k, v in c.items() if k[0] != "_"} for c in (*YEARS, OTHER)]
    return scan_module._assemble_preflight(rows, D).model_dump()


def test_the_preflight_numbers_the_contents():
    contents = {s["timestamp"][:4] + g["path"]: s["content"] for g in _preflight()["path_groups"] for s in g["snapshots"]}
    assert contents.pop("2024/actu") not in contents.values() and len(set(contents.values())) == 1


@needs_node
def test_the_estimate_counts_the_pages_asked_for_and_says_what_is_left_out():
    out = run_node(f"""
const page = require({json.dumps(str(PAGE))}).load({json.dumps(str(FRONTEND / "app.js"))}, {{}});
page.win.__pre = {json.dumps(_preflight())};
page.run("_scopePathGroups = __pre.path_groups; scopeCheckedSubs = new Set(__pre.subdomain_groups.map(g => g.subdomain));");
page.run("scopeDensityIdx = SCOPE_STANDARD; _renderScopeDepths = () => {{}}; _scopeCatState = null; updateScopeEstimate();");
const sent = page.run("_scopeAssembleSelected()");
const at = (n, rate) => {{ page.run("_lastArc = {{ rate_per_minute: " + rate + " }}"); return page.run("_scopeEta(" + n + ")"); }};
page.done({{ text: page.text('scope-estimate'), sent: JSON.parse(JSON.stringify(sent)), asked: sent.asked,
  eta: [at(750, 75), at(750, 20)] }});
""")
    # The whole selection goes to the server, which leaves the copies out.
    assert len(out["sent"]) == 14 and set(out["sent"][0]) == {"timestamp", "url"}
    assert out["asked"] == 2 and out["text"].startswith("2 pages")
    assert "12 more captures are identical" in out["text"]
    # One request a page, at the pace the instance keeps to.
    assert out["eta"] == ["10 to 26 min", "38 min to 1 h 34"]
