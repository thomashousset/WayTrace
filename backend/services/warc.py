"""Read one Common Crawl WARC record, fetched on its own by an HTTP range request.

Common Crawl compresses every record as a separate gzip member, so the bytes at
``offset .. offset+length-1`` of a crawl file (both read from the index) are one
complete gzip stream holding exactly one record:

    WARC/1.0                      WARC headers (WARC-Type: response, ...)
    <blank line>
    HTTP/1.1 200                  the HTTP response as the crawler received it
    <headers>
    <blank line>
    <payload>

What the crawler did to the payload depends on the year, and none of it was
checked here against a real record (no request is made to write this code):

  * recent crawls store the payload decoded and rename the headers that
    described the transport encoding, ``Content-Encoding: br`` becoming
    ``X-Crawler-Content-Encoding: br``, next to a fresh ``Content-Length`` (the
    fork this module comes from observed it on CC-MAIN-2026-39);
  * older crawls, up to 2018 or so, are said to store the payload decoded too
    while keeping the original ``Content-Encoding`` and ``Transfer-Encoding``
    unprefixed (general knowledge, not verified). An unprefixed header is
    therefore a claim, not a fact: a body is only de-chunked when it really is
    chunked and only decompressed when it really is compressed, and is left as
    it is otherwise. The fork de-chunked on the header alone, which turned
    every such page into an empty one.

The ``x-crawler-`` prefix is stripped, the way the scraper strips Wayback's
``x-archive-orig-``, so the http_headers extractor sees what the site sent.

A record that is not whole is still read, and says so (``truncated``): the gzip
member ended early (a range cut short), the WARC block is shorter than its
Content-Length, the chunked body stops before its last chunk, the payload is
over the size cap, or the crawler itself cut it (``WARC-Truncated``, which
Common Crawl sets past a payload size limit, 1 MiB historically: general
knowledge). A page missing its end proves nothing about what it lacked, and
the caller keeps it out of any claim of removal.

Every decompression is bounded, so a member built to expand without end stops
at the cap. Pure functions, no I/O: services/cc_fetch.py does the fetch.

Based on the Common Crawl support written by Magnus1990P in his fork (MIT).
"""
from __future__ import annotations

import re
import zlib
from dataclasses import dataclass, field

# Room for the WARC and HTTP header blocks on top of the payload cap.
_HEADER_SLACK = 64 * 1024
_CRAWLER_PREFIX = "x-crawler-"
_BLANK_LINE = re.compile(rb"\r?\n\r?\n")
_HEX_SIZE = re.compile(rb"[0-9A-Fa-f]{1,16}")


class WarcError(ValueError):
    """The bytes are not a readable WARC response record. ``code`` is what
    the page's ``error`` becomes."""

    code = "warc_parse"


class NotAResponse(WarcError):
    """A readable record that holds no page: a revisit (same payload as an
    earlier capture, stored by reference) or another record type."""

    def __init__(self, record_type: str):
        super().__init__(f"not a response record: {record_type or 'missing'}")
        self.record_type = record_type
        self.code = "revisit" if record_type == "revisit" else "warc_type"


@dataclass
class WarcRecord:
    status: int                       # HTTP status the crawler got
    headers: dict[str, str]           # HTTP response headers, lower-cased, de-prefixed
    payload: bytes                    # the body, decoded, at most max_bytes
    target_uri: str = ""              # WARC-Target-URI
    date: str = ""                    # WARC-Date as 14 digits, "" when unreadable
    # None when the record is whole; else why its end is missing: "size" (over
    # the cap), "record" (the bytes stop early), "crawler" (WARC-Truncated).
    truncated: str | None = None
    warc_headers: dict[str, str] = field(default_factory=dict)


def _split_head(data: bytes) -> tuple[bytes, bytes, bool]:
    """(head, rest, found): the block before the first blank line."""
    m = _BLANK_LINE.search(data)
    if m is None:
        return data, b"", False
    return data[: m.start()], data[m.end():], True


def _parse_header_lines(lines: list[bytes]) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    for line in lines:
        name, sep, value = line.decode("latin-1").partition(":")
        if not sep or not name.strip():
            continue
        out.append((name.strip().lower(), value.strip()))
    return out


def _warc_date(value: str) -> str:
    """2024-02-21T05:12:34Z (or with a fraction) as 20240221051234."""
    digits = re.sub(r"[^0-9]", "", value or "")
    return digits[:14] if len(digits) >= 14 else ""


def _line_end(body: bytes, pos: int) -> tuple[int, int]:
    """(end of the line starting at pos, start of the next), or (-1, -1)."""
    eol = body.find(b"\n", pos)
    if eol < 0:
        return -1, -1
    end = eol - 1 if eol > pos and body[eol - 1:eol] == b"\r" else eol
    return end, eol + 1


def dechunk(body: bytes) -> tuple[bytes, bool, bool]:
    """Undo HTTP/1.1 chunked transfer coding, when the body really is chunked.

    Returns (body, was_chunked, complete). A body whose first line is not a
    chunk size, or whose first chunk is not followed by the line break the
    coding requires, is not chunked: it comes back unchanged with
    was_chunked False. This is the case of the older crawls, which kept the
    header and stored the body decoded. A chunked body that stops before its
    terminating chunk comes back with what was decoded and complete False."""
    out = bytearray()
    pos = 0
    first = True
    while True:
        end, nxt = _line_end(body, pos)
        if end < 0:
            break
        size_field = body[pos:end].split(b";", 1)[0].strip()
        if not _HEX_SIZE.fullmatch(size_field):
            if first:
                return body, False, True
            break
        size = int(size_field, 16)
        if size == 0:
            return bytes(out), True, True
        chunk = body[nxt:nxt + size]
        after = nxt + size
        if len(chunk) < size:
            if first:
                # A first "chunk" longer than the whole body: not chunked.
                return body, False, True
            out += chunk
            break
        if body[after:after + 2] == b"\r\n":
            after += 2
        elif body[after:after + 1] == b"\n":
            after += 1
        else:
            if first and after < len(body):
                return body, False, True
            # The body stops right after this chunk's data: cut there.
            out += chunk
            first = False
            break
        out += chunk
        pos = after
        first = False
    if first:
        return body, False, True
    return bytes(out), True, False


def _decompress(body: bytes, encoding: str, max_bytes: int) -> tuple[bytes, bool, bool]:
    """Undo a Content-Encoding the body really has. Returns (body, capped,
    complete). A body that does not decompress is taken as already decoded
    and comes back unchanged. Brotli and zstd need libraries this project does
    not ship: such a body is left as it is."""
    wbits = {"gzip": 31, "x-gzip": 31, "deflate": 15}.get(encoding)
    if wbits is None:
        return body, False, True
    for bits in (wbits, -15) if encoding == "deflate" else (wbits,):
        d = zlib.decompressobj(wbits=bits)
        try:
            out = d.decompress(body, max_bytes + 1)
        except zlib.error:
            continue
        capped = len(out) > max_bytes or bool(d.unconsumed_tail)
        return out[:max_bytes], capped, capped or d.eof
    return body, False, True


def parse_warc_record(gz: bytes, max_bytes: int) -> WarcRecord:
    """Read one record from the raw range-request body *gz*.

    Decompression stops at *max_bytes* of payload plus header room, so a
    hostile or broken member cannot expand without bound; the payload is then
    cut at *max_bytes*, like the scraper's own cap. Headers are lower-cased and
    de-prefixed, repeated ones joined with ", ". Raises NotAResponse for a
    revisit or any other non-response record, WarcError when the bytes cannot
    be read as a record at all.
    """
    d = zlib.decompressobj(wbits=31)
    try:
        raw = d.decompress(gz, max_bytes + _HEADER_SLACK)
    except zlib.error as exc:
        raise WarcError(f"not a gzip member: {exc}") from exc
    capped = bool(d.unconsumed_tail)
    # zlib does not complain about a member that stops early: it returns what
    # it could decode. The end of the stream is the only proof it is whole.
    cut_short = not capped and not d.eof
    if not raw.startswith(b"WARC/"):
        raise WarcError("not a WARC record")

    warc_head, block, found = _split_head(raw)
    if not found:
        raise WarcError("WARC headers do not end")
    warc_headers: dict[str, str] = {}
    for name, value in _parse_header_lines(warc_head.split(b"\n")[1:]):
        warc_headers.setdefault(name, value)
    record_type = warc_headers.get("warc-type", "").strip().lower()
    if record_type != "response":
        raise NotAResponse(record_type)
    try:
        declared = int(warc_headers["content-length"])
    except (KeyError, ValueError):
        declared = None
    if declared is not None and declared >= 0:
        if len(block) < declared and not capped:
            cut_short = True
        block = block[:declared]

    http_head, body, found = _split_head(block)
    if not found:
        # The record stops inside its HTTP headers: nothing to read.
        raise WarcError("HTTP headers do not end")
    head_lines = http_head.split(b"\n")
    status_parts = head_lines[0].decode("latin-1").split()
    if len(status_parts) < 2 or not status_parts[0].upper().startswith("HTTP/"):
        raise WarcError("no HTTP status line in the record")
    try:
        status = int(status_parts[1])
    except ValueError as exc:
        raise WarcError(f"bad HTTP status: {status_parts[1]!r}") from exc

    pairs = _parse_header_lines(head_lines[1:])
    plain: dict[str, str] = {}
    for name, value in pairs:
        plain[name] = f"{plain[name]}, {value}" if name in plain else value
    if "chunked" in plain.get("transfer-encoding", "").lower():
        body, was_chunked, complete = dechunk(body)
        if was_chunked and not complete:
            cut_short = True
    encoding = plain.get("content-encoding", "").strip().lower()
    if encoding:
        body, over, complete = _decompress(body, encoding, max_bytes)
        if over:
            capped = True
        elif not complete:
            cut_short = True

    headers: dict[str, str] = {}
    prefixed: dict[str, str] = {}
    for name, value in pairs:
        if name.startswith(_CRAWLER_PREFIX):
            target, key = prefixed, name[len(_CRAWLER_PREFIX):]
        else:
            target, key = headers, name
        target[key] = f"{target[key]}, {value}" if key in target else value
    # What the site sent wins over what the crawler rewrote after decoding.
    headers.update(prefixed)

    if len(body) > max_bytes:
        capped = True
        body = body[:max_bytes]
    truncated = None
    if warc_headers.get("warc-truncated"):
        truncated = "crawler"
    elif cut_short:
        truncated = "record"
    elif capped:
        truncated = "size"
    return WarcRecord(
        status=status, headers=headers, payload=body,
        target_uri=warc_headers.get("warc-target-uri", "").strip().strip("<>"),
        date=_warc_date(warc_headers.get("warc-date", "")),
        truncated=truncated, warc_headers=warc_headers,
    )
