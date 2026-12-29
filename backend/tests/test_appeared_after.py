"""Between which two captures a value appeared: the last reading of its page
without it (appeared_after, services/extractor/presence.py) and the first
capture that shows it. Written on the finding, kept in a .waytrace, given by
the CSV and the JSON Lines as an instant and an address, and by the detail of
the finding as a day, beside the first one (tests/test_case_export.py has the
report in Markdown)."""
from __future__ import annotations

import copy
import csv
import gzip
import io
import json
import re

import pytest

from routers.public import _csv_export
from services import scan_archive
from services.export_formats import iter_findings
from services.extractor.captures import spans_of
from services.extractor.presence import _page_key
from tests.node_page import needs_node, page
from tests.test_scan_archive import forge, scanned  # noqa: F401

PAGES = [["20110302101500", "http://www.a.example/contact", None],
         ["20120823080000", "https://www.a.example/contact", None],
         ["20130101000000", "https://www.a.example/", None],
         ["20140601000000", "https://www.a.example/", None]]
RESULTS = {
    "emails": [
        {"value": "jane@a.example", "first_seen": "2012-08", "last_seen": "2013-01", "occurrences": 2, "pages": "2-3",
         "source_page_id": 2, "source_url": "https://web.archive.org/web/20120823080000/https://www.a.example/contact",
         "appeared": "proved", "appeared_after": 1},
        # Read on the first capture of its page: nothing before it.
        {"value": "old@a.example", "first_seen": "2011-03", "last_seen": "2011-03", "occurrences": 1, "pages": "1",
         "source_page_id": 1, "source_url": "https://web.archive.org/web/20110302101500/http://www.a.example/contact"},
        # Its page was read before, and that reading proves nothing (cut short, a screen of an anti-robot service).
        {"value": "bob@a.example", "first_seen": "2014-06", "last_seen": "2014-06", "occurrences": 1, "pages": "4",
         "source_page_id": 4, "source_url": "https://web.archive.org/web/20140601000000/https://www.a.example/"},
    ],
    "highlights": [],
}


def _rows() -> dict[str, dict]:
    text = "".join(_csv_export(json.dumps(RESULTS).encode(), json.dumps(PAGES).encode()))
    return {r["value"]: r for r in csv.DictReader(io.StringIO(text))}


def _lines() -> dict[str, dict]:
    return {r["value"]: r for r in iter_findings({"domain": "a.example", "results": RESULTS, "pages": PAGES})}


# --- the exports ---------------------------------------------------------------------

def test_the_csv_ends_with_the_capture_without_it():
    text = "".join(_csv_export(json.dumps(RESULTS).encode(), json.dumps(PAGES).encode()))
    head = text.splitlines()[0].split(",")
    assert head[:11] == ["category", "value", "first_seen", "last_seen", "occurrences", "source",
                         "last_source", "captures", "presence", "presence_at", "proof"]
    assert head[-2:] == ["absent_before_at", "absent_before_url"]
    jane = _rows()["jane@a.example"]
    assert jane["absent_before_at"] == "2011-03-02T10:15:00Z"
    assert jane["absent_before_url"] == "https://web.archive.org/web/20110302101500/http://www.a.example/contact"
    # Before the first capture that shows it.
    assert jane["absent_before_at"].replace("-", "").replace(":", "").replace("T", "")[:14] < PAGES[1][0]


def test_without_a_proved_appearance_the_cells_are_empty():
    old = _rows()["old@a.example"]
    assert (old["absent_before_at"], old["absent_before_url"]) == ("", "")
    # Nor from a scan that kept no table of its captures.
    text = "".join(_csv_export(json.dumps(RESULTS).encode(), None))
    jane = {r["value"]: r for r in csv.DictReader(io.StringIO(text))}["jane@a.example"]
    assert (jane["absent_before_at"], jane["absent_before_url"]) == ("", "")


@pytest.mark.parametrize("after", [0, len(PAGES) + 1, -1, "1", None])
def test_a_number_that_names_no_capture_gives_nothing(after, monkeypatch):
    monkeypatch.setitem(RESULTS["emails"][0], "appeared_after", after)
    jane = _rows()["jane@a.example"]
    assert (jane["absent_before_at"], jane["absent_before_url"]) == ("", "")
    line = _lines()["jane@a.example"]
    assert (line["absent_before_at"], line["absent_before_url"]) == (None, None)


def test_the_json_lines_say_what_the_csv_says():
    rows, lines = _rows(), _lines()
    for value, line in lines.items():
        assert list(line)[-2:] == ["absent_before_at", "absent_before_url"]
        assert (rows[value]["absent_before_at"], rows[value]["absent_before_url"]) == \
            (line["absent_before_at"] or "", line["absent_before_url"] or "")
        # The number is a field of the line, not one of its attributes.
        assert "appeared_after" not in line["attrs"]
    assert lines["jane@a.example"]["absent_before_at"] == "2011-03-02T10:15:00Z"


# --- a scan of the synthetic site, written as a .waytrace ------------------------------

def _records(data: bytes) -> list[dict]:
    return [json.loads(line) for line in gzip.decompress(data).splitlines()]


def _of(records: list[dict]) -> tuple[list, list[dict]]:
    table = [row for r in records if r["record"] == "captures" for row in r["rows"]]
    items = [item for r in records if r["record"] == "findings" for item in r["items"]]
    return table, items


def test_every_proved_appearance_has_its_window_and_only_those(scanned):  # noqa: F811
    _, _, data = scanned
    table, items = _of(_records(data))
    proved = [item for item in items if item.get("appeared") == "proved"]
    assert len(proved) > 50
    assert all("appeared_after" in item for item in proved)
    assert not any("appeared_after" in item for item in items if item.get("appeared") != "proved")
    for item in proved:
        before, first = table[item["appeared_after"] - 1], table[item["source_page_id"] - 1]
        # Earlier, of the same page, and not one of those that show it.
        assert before[0] < first[0] and _page_key(before[1])[1] == _page_key(first[1])[1], item
        assert not any(a <= item["appeared_after"] <= b for a, b in spans_of(item["pages"])), item


def _with_window(records: list[dict]) -> dict:
    return next(item for r in records if r["record"] == "findings" for item in r["items"] if "appeared_after" in item)


def test_a_waytrace_that_carries_it_is_imported_with_it(scanned):  # noqa: F811
    _, _, data = scanned
    found = scan_archive.read(io.BytesIO(data))
    assert found.left_out == 0
    assert sum("appeared_after" in item for items in found.results.values() for item in items) > 50


@pytest.mark.parametrize("value", [0, "past", -1, True, 1.0, "3"])
def test_a_number_that_names_no_capture_of_the_file_is_refused(scanned, value):  # noqa: F811
    _, _, data = scanned

    def edit(records):
        table, _ = _of(records)
        _with_window(records)["appeared_after"] = len(table) + 1 if value == "past" else value
    with pytest.raises(scan_archive.Refused) as refused:
        scan_archive.read(io.BytesIO(forge(data, edit)))
    assert refused.value.code == "invalid"


def test_the_last_capture_of_the_file_is_a_number_it_may_name(scanned):  # noqa: F811
    _, _, data = scanned

    def edit(records):
        table, _ = _of(records)
        _with_window(records)["appeared_after"] = len(table)
    assert scan_archive.read(io.BytesIO(forge(data, edit))).left_out == 0


def test_a_file_that_may_carry_it_has_a_format_the_earlier_versions_do_not_read(scanned):  # noqa: F811
    # They read formats 1 and 2 only: this one is refused as written by a
    # newer version, not as an invalid file.
    _, _, data = scanned
    head = _records(data)[0]
    assert head["record"] == scan_archive.RECORD and head["format"] > 2


@pytest.mark.parametrize("before", [1, 2])
def test_a_file_of_a_format_before_still_opens(scanned, before):  # noqa: F811
    _, _, data = scanned

    def edit(records):
        records[0]["format"] = before
        for item in (i for r in records if r["record"] == "findings" for i in r["items"]):
            item.pop("appeared_after", None)
    assert scan_archive.read(io.BytesIO(forge(data, edit))).left_out == 0


# --- the detail of a finding --------------------------------------------------------------

JOB = {"url_id": "w1", "domain": "a.example", "status": "completed", "created_at": "2026-12-20T05:00:00",
       "completed_at": "2026-12-20T05:18:01Z", "meta": {"snapshots_analyzed": 4, "pages_scraped": 4, "extractor": 3},
       "results": RESULTS, "pages": PAGES}
OPEN = ("const open = (v) => { page.win.__v = v; page.run('openFindingDrawer(_r2.findings.find(f => f.value === __v).id)');"
        " return page.el('fd-body').innerHTML; };\n")
FIRST = re.compile(r"<div><dt>(?:First seen|Première vue)</dt><dd>(.*?)</dd></div>")


def _first(job: dict, lang: str) -> dict[str, tuple[str, list[str], str]]:
    """value -> (text of its "First seen" line, the links of that line, the whole detail)."""
    out = page(OPEN + "out = Object.fromEntries(['jane@a.example', 'old@a.example', 'bob@a.example'].map(v => [v, open(v)]));",
               job, lang)
    lines = {v: FIRST.search(html).group(1) for v, html in out.items()}
    return {v: (re.sub(r"<[^>]+>", "", line), re.findall(r'href="([^"]+)"', line), out[v]) for v, line in lines.items()}


@needs_node
@pytest.mark.parametrize("lang,absent,first", [("en", "not there yet on", "earliest capture read of this page"),
                                               ("fr", "pas encore là le", "plus ancienne capture lue de cette page")])
def test_the_detail_gives_the_day_before_and_opens_both_captures(lang, absent, first):
    said = _first(JOB, lang)
    text, links, html = said["jane@a.example"]
    assert text == f"2012-08-23 · {absent} 2011-03-02"
    assert links == ["https://web.archive.org/web/20120823080000/https://www.a.example/contact",
                     "https://web.archive.org/web/20110302101500/http://www.a.example/contact"]
    # The number is no note of the finding.
    assert "appeared_after" not in html and "Appeared after" not in html
    # The first capture of its page: nothing was read before.
    assert said["old@a.example"][:2] == (f"2011-03-02 · {first}",
                                         ["https://web.archive.org/web/20110302101500/http://www.a.example/contact"])
    # Its page was read before: what came before it is not known, nothing is said.
    assert said["bob@a.example"][:2] == ("2014-06-01", ["https://web.archive.org/web/20140601000000/https://www.a.example/"])


@needs_node
@pytest.mark.parametrize("extractor", [None, 2])
def test_the_detail_of_a_scan_without_the_number_is_as_it_was(extractor):
    old = copy.deepcopy(JOB)
    old["meta"].pop("extractor")
    if extractor is not None:
        old["meta"]["extractor"] = extractor
    for item in old["results"]["emails"]:
        item.pop("appeared_after", None)
    said = _first(old, "en")
    assert [said[v][0] for v in ("jane@a.example", "old@a.example", "bob@a.example")] == ["2012-08-23", "2011-03-02", "2014-06-01"]
    assert len(said["jane@a.example"][1]) == 1


@needs_node
def test_a_scan_that_proves_no_appearance_still_says_a_first_reading():
    # The scan itself says which extraction made it, not another of its values.
    none = copy.deepcopy(JOB)
    for item in none["results"]["emails"]:
        item.pop("appeared", None)
        item.pop("appeared_after", None)
    said = _first(none, "en")
    assert said["old@a.example"][0] == "2011-03-02 · earliest capture read of this page"
    # jane's page was read in 2011, before the capture that shows her.
    assert said["jane@a.example"][0] == "2012-08-23"


def _after(earlier: str) -> dict:
    """jane first seen on /contact in 2012, `earlier` read in 2010; old on the
    first capture of the home page, bob proved to have appeared on its second."""
    pages = [["20100101000000", earlier, None], ["20120101000000", "https://www.a.example/contact", None],
             ["20130101000000", "https://www.a.example/", None], ["20140101000000", "https://www.a.example/", None]]

    def item(value: str, n: int, **more) -> dict:
        day = f"{pages[n - 1][0][:4]}-01"
        return {"value": value, "first_seen": day, "last_seen": day, "occurrences": 1, "pages": str(n), "source_page_id": n, **more}
    return {**JOB, "pages": pages, "results": {"emails": [
        item("jane@a.example", 2), item("old@a.example", 3), item("bob@a.example", 4, appeared="proved", appeared_after=3)],
        "highlights": []}}


@needs_node
@pytest.mark.parametrize("earlier", ["http://www.a.example/contact;jsessionid=AB12CD", "http://a.example/contact?utm_source=letter",
                                     "http://www.a.example./contact/", "http://www.a.example:80/contact;phpsessid=x"])
def test_an_earlier_reading_under_another_form_of_the_address_is_one(earlier):
    # One page for the Judge (services/url_inventory.address_of), the bare
    # host being that of www. when it admits it: what came before is not
    # known, as for bob above, and nothing is said.
    assert _page_key(earlier)[1] == _page_key("https://www.a.example/contact")[1]
    said = _first(_after(earlier), "en")
    assert said["jane@a.example"][0] == "2012-01-01"
    assert said["bob@a.example"][0] == "2014-01-01 · not there yet on 2013-01-01"


@needs_node
def test_an_earlier_reading_of_another_page_is_not_one():
    assert _first(_after("http://www.a.example/contact-us"), "en")["jane@a.example"][0] == \
        "2012-01-01 · earliest capture read of this page"
