"""No page may cost more than its size.

Two shapes of page did. Tags never closed: the HTML engine looks through every
open element for each new tag. URLs with a login, written one after the other
without a space: each one was read to the end of the run. 1 MB of the first
took 140 s and 1 MB of the second 208 s, in calls no time budget interrupts,
and the scan that met such a page timed out and saved nothing.
"""
import random
import time

import pytest
from selectolax.parser import HTMLParser

from services.page_lines import with_breaks
from services.extractor import finalize_accum, new_accum, process_page
from services.extractor.helpers import MAX_NESTING, limit_nesting
from services.extractor.url_credentials_extract import mask_url_passwords

SHAPES = {
    "open-tags": "<div>",
    "open-tags-and-text": "<div>x ",
    "open-lists": "<ul><li>",
    "open-definitions": "<dl><dd>",
    "self-closed-tags": "<span/>",
    "logins-in-a-row": "https://a:b@c.d/",
    "users-in-a-row": "https://a@c.d/",
    "secrets-in-a-row": "https://c.d/?api_key=abcdef12345&",
    "open-ruby": "<rt>",
    "open-svg-titles": "<svg><title>",
}
# What comes before the tags never closed, so that they are not where they seem.
OPENINGS = {
    "application-shell": ('<div id="root">', "<div>"),      # not_the_page.py parses it too
    "svg-title": ("<svg><title>", "<div>"),
    "svg-title-closed-far-away": ("<svg><title></title></svg><svg><desc><svg></desc><title>", "<div>"),
    "math-style": ("<math><style>", "<div>"),
    "out-of-the-svg": ("<svg><p>", "<div/>"),
}


def _read(html):
    page = {"timestamp": "20200101000000", "url": "http://ex.com/", "html": html, "response_headers": {}}
    accum = new_accum()
    process_page(page, "ex.com", accum, None, {})
    mask_url_passwords(with_breaks(html))
    return accum


def _seconds(html):
    started = time.thread_time()
    _read(html)
    return time.thread_time() - started


@pytest.mark.parametrize("unit", SHAPES.values(), ids=SHAPES.keys())
def test_twice_the_page_takes_about_twice_the_time(unit):
    small, large = ("<html><body>" + unit * (size // len(unit)) for size in (75_000, 300_000))
    # Four times the page: 4 is linear, 16 quadratic. Judged on the ratio,
    # and measured again before failing, as in test_extractor_linearity.
    for attempt in range(3):
        ratio = _seconds(large) / max(_seconds(small), 0.02)
        if ratio < 8:
            return
    pytest.fail(f"{ratio:.1f} times the time for four times the page")


@pytest.mark.parametrize("opening,unit", OPENINGS.values(), ids=OPENINGS.keys())
def test_no_opening_hides_the_tags_never_closed(opening, unit):
    small, large = (opening + unit * (size // len(unit)) for size in (60_000, 240_000))
    for attempt in range(3):
        ratio = _seconds(large) / max(_seconds(small), 0.02)
        if ratio < 8:
            return
    pytest.fail(f"{ratio:.1f} times the time for four times the page")


def test_what_is_written_too_deep_is_still_read():
    html = ("<html><body>" + "<div>" * 5000 + "Contact: deep@ex.com <a href='https://partner.org/x'>link</a> "
            + "<b>" * 2000 + "last@ex.com")
    results = finalize_accum(_read(html), None)
    assert {e["value"] for e in results["emails"]} == {"deep@ex.com", "last@ex.com"}
    assert any("partner.org" in str(link) for link in results["outgoing_links"])
    text = with_breaks(html)
    assert "deep@ex.com link last@ex.com" in text


def _depth(html):
    deepest, stack = 0, [(HTMLParser(html).root, 1)]
    while stack:
        node, level = stack.pop()
        deepest = max(deepest, level)
        stack += [(child, level + 1) for child in node.iter()]
    return deepest


@pytest.mark.parametrize("html", [
    "<div>" * 3000,
    "<div>" * 3000 + "</div>" * 3000,
    "<DIV class='a'>" * 3000 + "</div>" * 100 + "<section>" * 3000,
    "<svg>" + "<g>" * 3000,
    "<!-- <div> -->" + "<div><!-- x --><span>" * 2000,
    "<rt>" * 3000,
    "<template>" + "<form>" * 3000,
    "<svg><title>" + "<div>" * 9000,
    "<svg><title>" * 9000,
], ids=["open", "closed", "mixed", "svg", "comments", "ruby", "template-forms", "svg-title", "svg-titles"])
def test_a_page_is_never_parsed_deeper_than_the_limit(html):
    assert _depth(limit_nesting(html)) <= MAX_NESTING + 10


@pytest.mark.parametrize("html", [
    "<p>one<p>two<li>three" * 2000,
    "<table>" + "<tr><td>a<td>b" * 2000 + "</table>",
    "<div><a href='/x'>x</a><br><img src=a></div>" * 2000,
    "<svg><path d='M0'/><circle r='1'/></svg>" * 2000,
    "<svg>" + "<path d='M0'/>" * 2000 + "</svg>",
    "<script>var a = '" + "<div>" * 2000 + "';</script><p>x</p>",
    "<!-- " + "<div>" * 2000 + " --><p>x</p>",
    "<div title='a > b'>x</div>" * 2000,
    "<ul><li>a<ul><li>b</ul></ul>" * 1000,
    "1 < 2 " * 2000,
    "<svg><title>logo</title><path d='M0'/></svg><script>" + "if(a<b&&c>d)e();" * 2000 + "</script><p>x</p>",
    "<ruby>a<rp>(</rp><rt>b</rt><rp>)</rp></ruby><ruby>a<rt>b<rt>c</ruby>" * 1000,
], ids=["paragraphs", "rows", "blocks", "svg", "one-svg", "script", "comment", "quoted", "lists", "text",
        "svg-then-script", "ruby"])
def test_an_ordinary_page_is_left_exactly_as_it_is(html):
    assert limit_nesting(html) is html


def test_closing_tags_go_with_the_tags_left_out():
    inside = "<i>" * 40 + "x" + "</i>" * 40
    html = "<div>" * MAX_NESTING + inside + "</div>" * MAX_NESTING + "<h1>after</h1>"
    limited = limit_nesting(html)
    assert "<i>" not in limited and "</i>" not in limited
    assert limited.count("<div>") == limited.count("</div>") == MAX_NESTING
    # What follows is back at the top, as in the page.
    assert HTMLParser(limited).css_first("body > h1").text() == "after"


def test_no_password_is_left_in_clear_when_the_reading_of_a_url_stops():
    """A URL is read up to a bound. Whatever falls on it, the login of the
    next one is masked."""
    rnd = random.Random(7)
    for filler in range(1980, 2070):
        text = ("https://a:first99@one.example/" + "x" * filler + "https://user:S3cret99@two.example/"
                + "y" * rnd.randint(0, 30) + "wss://bob:Other77@three.example/")
        masked = mask_url_passwords(text)
        assert "first99" not in masked and "S3cret99" not in masked and "Other77" not in masked, filler
        assert masked.count("****") == 3
        assert masked.replace("****", "") == (text.replace("first99", "").replace("S3cret99", "")
                                              .replace("Other77", ""))
