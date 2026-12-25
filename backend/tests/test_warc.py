"""services/warc.py: one Common Crawl record, read out of a byte range.

Taken over from the fork's own tests, with the cases the audit found missing:
a record whose end is missing says so instead of passing for a whole page
(CC-02), and a body the older crawls stored decoded under an unprefixed
"Transfer-Encoding: chunked" is no longer emptied (CC-03).
"""
from __future__ import annotations

import gzip
import random
import zlib

import pytest

from services.warc import NotAResponse, WarcError, dechunk, parse_warc_record
from tests.fake_commoncrawl import http, record

MAX = 10 * 1024 * 1024


def test_reads_status_headers_and_decoded_body():
    body = b"<!doctype html><title>Example Domain</title>"
    gz = record(http(body, [
        "content-type: text/html",
        "server: cloudflare",
        "X-Crawler-content-encoding: br",
        f"Content-Length: {len(body)}",
    ]))
    rec = parse_warc_record(gz, MAX)
    assert rec.status == 200
    assert rec.payload == body
    assert rec.headers["server"] == "cloudflare"
    assert rec.headers["content-type"] == "text/html"
    assert rec.truncated is None


def test_target_uri_and_date_are_read():
    rec = parse_warc_record(record(http(b"<html></html>"), uri="https://www.example.com/a?b=1",
                                   date="2019-07-04T08:09:10Z"), MAX)
    assert rec.target_uri == "https://www.example.com/a?b=1"
    assert rec.date == "20190704080910"


def test_crawler_prefix_is_stripped_and_the_original_value_wins():
    """X-Crawler-Content-Encoding is what the site sent; the payload is already
    decoded, so it must not be decoded a second time."""
    body = b"<html>plain</html>"
    gz = record(http(body, [
        "X-Crawler-Content-Encoding: gzip",
        "X-Crawler-Content-Length: 999",
        f"Content-Length: {len(body)}",
    ]))
    rec = parse_warc_record(gz, MAX)
    assert rec.headers["content-encoding"] == "gzip"
    assert rec.headers["content-length"] == "999"
    assert rec.payload == body


def test_repeated_headers_are_joined_like_the_wayback_ones():
    rec = parse_warc_record(record(http(b"<html></html>", ["Set-Cookie: a=1", "Set-Cookie: b=2"])), MAX)
    assert rec.headers["set-cookie"] == "a=1, b=2"


# --- chunked, the old way and the right way (CC-03) ------------------------------

def test_a_body_really_chunked_is_dechunked():
    chunked = b"6\r\n<html>\r\n7\r\n</html>\r\n0\r\n\r\n"
    rec = parse_warc_record(record(http(chunked, ["Transfer-Encoding: chunked"])), MAX)
    assert rec.payload == b"<html></html>"
    assert rec.truncated is None


def test_a_decoded_body_under_an_unprefixed_chunked_header_is_kept_whole():
    # The fork emptied this page: the first line is not a chunk size, and its
    # de-chunker stopped there "keeping what was decoded", which was nothing.
    body = b"<!DOCTYPE html>\r\n<html><body>contact@example.com</body></html>"
    rec = parse_warc_record(record(http(body, ["Transfer-Encoding: chunked",
                                               "Content-Type: text/html"])), MAX)
    assert rec.payload == body
    assert rec.truncated is None


def test_a_chunked_body_that_stops_early_is_marked():
    chunked = b"6\r\n<html>\r\n20\r\n<body>only part of th"
    rec = parse_warc_record(record(http(chunked, ["Transfer-Encoding: chunked"])), MAX)
    assert rec.payload.startswith(b"<html><body>only part")
    assert rec.truncated == "record"


@pytest.mark.parametrize("body", [
    b"",
    b"<html>",
    b"zz\r\n<html>",                      # not hex
    b"10\r\nshort",                       # first chunk longer than the body
    b"3\r\nabcdefgh",                     # no line break after the first chunk
])
def test_dechunk_leaves_what_is_not_chunked_alone(body):
    assert dechunk(body) == (body, False, True)


def test_dechunk_accepts_bare_line_feeds_and_extensions():
    assert dechunk(b"3;name=x\nabc\n0\n\n") == (b"abc", True, True)


# --- compression -----------------------------------------------------------------

def test_unprefixed_gzip_body_is_decompressed():
    rec = parse_warc_record(record(http(gzip.compress(b"<html>zipped</html>"),
                                        ["Content-Encoding: gzip"])), MAX)
    assert rec.payload == b"<html>zipped</html>"


def test_an_unprefixed_gzip_header_over_a_decoded_body_keeps_the_body():
    rec = parse_warc_record(record(http(b"<html>already decoded</html>",
                                        ["Content-Encoding: gzip"])), MAX)
    assert rec.payload == b"<html>already decoded</html>"


def test_raw_deflate_is_accepted_for_content_encoding_deflate():
    co = zlib.compressobj(wbits=-15)
    raw = co.compress(b"<html>deflated</html>") + co.flush()
    rec = parse_warc_record(record(http(raw, ["Content-Encoding: deflate"])), MAX)
    assert rec.payload == b"<html>deflated</html>"


def test_an_inner_gzip_bomb_stops_at_the_cap():
    bomb = gzip.compress(b"\0" * (30 * 1024 * 1024))
    rec = parse_warc_record(record(http(bomb, ["Content-Encoding: gzip"])), 4096)
    assert len(rec.payload) == 4096 and rec.truncated == "size"


# --- records that are not pages ---------------------------------------------------

def test_a_revisit_record_is_refused_as_such():
    with pytest.raises(NotAResponse) as caught:
        parse_warc_record(record(b"HTTP/1.1 200 OK\r\n\r\n", warc_type="revisit"), MAX)
    assert caught.value.code == "revisit"


def test_a_request_record_is_refused():
    gz = record(b"GET / HTTP/1.1\r\nHost: example.com\r\n\r\n", warc_type="request")
    with pytest.raises(WarcError, match="not a response record") as caught:
        parse_warc_record(gz, MAX)
    assert caught.value.code == "warc_type"


def test_bytes_that_are_not_gzip_are_refused():
    with pytest.raises(WarcError):
        parse_warc_record(b"<html>this is a whole crawl file, not a record</html>", MAX)


def test_a_gzip_that_is_not_a_warc_record_is_refused():
    with pytest.raises(WarcError, match="not a WARC record"):
        parse_warc_record(gzip.compress(b"hello"), MAX)


def test_a_missing_status_line_is_refused():
    with pytest.raises(WarcError, match="status line"):
        parse_warc_record(record(b"not an http response\r\n\r\nbody"), MAX)


# --- size and truncation (CC-02) ---------------------------------------------------

def test_the_payload_is_capped_and_marked():
    rec = parse_warc_record(record(http(b"x" * 5000)), 1000)
    assert len(rec.payload) == 1000
    assert rec.truncated == "size"


def test_decompression_is_bounded():
    """A member that inflates to 50 MB must stop at the cap, not allocate it."""
    gz = record(http(b"\0" * (50 * 1024 * 1024)))
    assert len(gz) < 200_000
    rec = parse_warc_record(gz, 4096)
    assert rec.status == 200
    assert len(rec.payload) <= 4096
    assert rec.truncated == "size"


def test_a_member_cut_short_is_read_and_marked():
    # Incompressible, so half the gzip stream is half the body, not the headers.
    # The fork's test pinned the opposite: what arrived passed for the page.
    noise = random.Random(1).randbytes(8000)
    body = b"<html>" + noise + b"</html>"
    gz = record(http(body, ["content-type: text/html"]))
    rec = parse_warc_record(gz[: len(gz) // 2], MAX)
    assert rec.status == 200
    assert rec.headers["content-type"] == "text/html"
    assert rec.payload.startswith(b"<html>")
    assert rec.truncated == "record"


def test_a_block_shorter_than_its_content_length_is_marked():
    block = http(b"<html>end is missing")
    rec = parse_warc_record(record(block, declared=len(block) + 500), MAX)
    assert rec.truncated == "record"


def test_the_crawler_truncation_header_is_reported():
    rec = parse_warc_record(record(http(b"<html>" + b"a" * 100), extra=["WARC-Truncated: length"]), MAX)
    assert rec.truncated == "crawler"


def test_a_record_cut_inside_its_http_headers_is_refused():
    gz = record(http(b"<html>x</html>", ["Server: nginx"]))
    raw = zlib.decompress(gz, 31)
    cut = raw[: raw.index(b"Server")]
    with pytest.raises(WarcError):
        parse_warc_record(gzip.compress(cut)[:-8], MAX)
