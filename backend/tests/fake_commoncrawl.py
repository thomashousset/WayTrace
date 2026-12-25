"""Offline stand-ins for Common Crawl, shared by its tests.

  * record(), http(): WARC response records built the way the crawl files
    hold them, one gzip member each. The shapes follow what the fork this
    support comes from observed on CC-MAIN-2026-39 (WARC/1.0 headers, an
    "HTTP/1.1 200 " status line, the transport headers renamed X-Crawler-*);
    the older shapes (unprefixed headers over a decoded body) follow general
    knowledge of the older crawls. None of them was checked against a real
    record: no test, and no line of this support, ever asks Common Crawl.
  * LocalCommonCrawl, an aiohttp server on the loopback interface standing in
    for index.commoncrawl.org and data.commoncrawl.org at once: collinfo.json,
    one CDX index per crawl (page counts and pages), and the crawl files read
    by byte range, each answer scriptable (503 SlowDown, Retry-After, a body
    sent in small pieces, a connection dropped part-way).

Nothing here opens a socket to anything but 127.0.0.1.
"""
from __future__ import annotations

import asyncio
import gzip
import json
import re

from aiohttp import web


def http(body: bytes, headers: list[str] | None = None, status_line: str = "HTTP/1.1 200 ") -> bytes:
    head = status_line + "\r\n" + "".join(h + "\r\n" for h in (headers or [])) + "\r\n"
    return head.encode("latin-1") + body


def record(block: bytes, *, warc_type: str = "response", uri: str = "https://example.com/",
           date: str = "2024-02-21T05:12:34Z", extra: list[str] | None = None,
           declared: int | None = None) -> bytes:
    """One record as one gzip member. `declared` overrides the Content-Length
    of the WARC block (to make a block shorter than it says)."""
    head = (
        "WARC/1.0\r\n"
        f"WARC-Type: {warc_type}\r\n"
        f"WARC-Date: {date}\r\n"
        f"WARC-Target-URI: {uri}\r\n"
        + "".join(h + "\r\n" for h in (extra or []))
        + "Content-Type: application/http; msgtype=response\r\n"
        f"Content-Length: {len(block) if declared is None else declared}\r\n"
        "\r\n"
    ).encode()
    return gzip.compress(head + block + b"\r\n\r\n")


def page_record(url: str, timestamp: str, html: str, *, headers: list[str] | None = None,
                **kw) -> bytes:
    """The record of one HTML capture, dated `timestamp` (14 digits)."""
    date = f"{timestamp[:4]}-{timestamp[4:6]}-{timestamp[6:8]}T{timestamp[8:10]}:{timestamp[10:12]}:{timestamp[12:14]}Z"
    body = html.encode("utf-8")
    hdrs = headers if headers is not None else [
        "Content-Type: text/html; charset=utf-8", "Server: nginx",
        "X-Crawler-Content-Encoding: gzip", f"Content-Length: {len(body)}"]
    return record(http(body, hdrs), uri=url, date=date, **kw)


class CrawlFile:
    """A crawl file: records laid end to end, each found by offset and length."""

    def __init__(self, name: str):
        self.name = name
        self.data = bytearray()

    def add(self, member: bytes) -> tuple[int, int]:
        offset = len(self.data)
        self.data += member
        return offset, len(member)


def filename(crawl: str, n: int = 0) -> str:
    return (f"crawl-data/{crawl}/segments/1707947473347.{n}/warc/"
            f"{crawl}-20240221051234-{n:05d}.warc.gz")


def collinfo(*crawls: tuple[str, str, str]) -> list[dict]:
    """collinfo.json entries, newest first, as (id, from, to)."""
    return [{"id": cid, "name": f"{cid} index", "from": start, "to": end,
             "cdx-api": f"https://index.commoncrawl.org/{cid}-index"}
            for cid, start, end in crawls]


class LocalCommonCrawl:
    """Both Common Crawl hosts, on 127.0.0.1.

    `crawls` maps a crawl id to its index rows (dicts as the CDX server sends
    them, offset and length as strings); `files` maps a filename to its bytes.
    `script(kind, n, request)` may return a web.Response to send instead of
    the normal answer for the n-th request of that kind ("collinfo", "count",
    "page", "data"), counted from 1. `piece` is how many bytes a data answer
    is written at a time, with a pause between, so the client reads it in
    several network reads."""

    def __init__(self, crawls: dict[str, list[dict]] | None = None,
                 files: dict[str, bytes] | None = None, info: list[dict] | None = None,
                 rows_per_page: int = 3, piece: int | None = None, script=None):
        self.crawls = crawls or {}
        self.files = files or {}
        self.info = info
        self.rows_per_page = rows_per_page
        self.piece = piece
        self.script = script
        self.requests: list[tuple[str, str]] = []     # (kind, path_qs)
        self.counts = {"collinfo": 0, "count": 0, "page": 0, "data": 0}
        self.in_flight = {"index": 0, "data": 0}
        self.peak = {"index": 0, "data": 0}
        self.user_agents: set[str] = set()

    @property
    def origin(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def _enter(self, lane):
        self.in_flight[lane] += 1
        self.peak[lane] = max(self.peak[lane], self.in_flight[lane])

    async def _scripted(self, kind, request):
        self.counts[kind] += 1
        self.requests.append((kind, request.path_qs))
        self.user_agents.add(request.headers.get("User-Agent", ""))
        if self.script is not None:
            answer = self.script(kind, self.counts[kind], request)
            if asyncio.iscoroutine(answer):
                answer = await answer
            return answer
        return None

    async def collinfo(self, request):
        answer = await self._scripted("collinfo", request)
        if answer is not None:
            return answer
        info = self.info if self.info is not None else collinfo(
            *[(cid, f"{cid[8:12]}-01-01T00:00:00", f"{cid[8:12]}-12-31T00:00:00")
              for cid in sorted(self.crawls, reverse=True)])
        return web.json_response(info)

    async def index(self, request):
        crawl = request.match_info["crawl"]
        kind = "count" if request.query.get("showNumPages") == "true" else "page"
        self._enter("index")
        try:
            await asyncio.sleep(0.001)
            answer = await self._scripted(kind, request)
            if answer is not None:
                return answer
            rows = self.crawls.get(crawl)
            if not rows:
                return web.json_response({"message": f"No Captures found for: {request.query.get('url')}"},
                                         status=404)
            pages = max(1, -(-len(rows) // self.rows_per_page))
            if kind == "count":
                return web.json_response({"pages": pages, "pageSize": 1, "blocks": pages})
            page = int(request.query.get("page", "0"))
            chunk = rows[page * self.rows_per_page:(page + 1) * self.rows_per_page]
            if not chunk:
                return web.Response(status=400, text="page out of range")
            return web.Response(text="\n".join(json.dumps(r) for r in chunk) + "\n",
                                content_type="text/x-ndjson")
        finally:
            self.in_flight["index"] -= 1

    async def data(self, request):
        self._enter("data")
        try:
            answer = await self._scripted("data", request)
            if answer is not None:
                return answer
            name = request.match_info["path"]
            blob = self.files.get(name)
            if blob is None:
                return web.Response(status=404, text="NoSuchKey")
            m = re.fullmatch(r"bytes=(\d+)-(\d+)", request.headers.get("Range", ""))
            if not m:
                return web.Response(status=200, body=b"whole file would be here")
            start, end = int(m.group(1)), int(m.group(2))
            part = bytes(blob[start:end + 1])
            response = web.StreamResponse(status=206, headers={
                "Content-Range": f"bytes {start}-{start + len(part) - 1}/{len(blob)}",
                "Content-Length": str(len(part)),
                "Content-Type": "application/octet-stream"})
            await response.prepare(request)
            step = self.piece or len(part) or 1
            for i in range(0, len(part), step):
                await response.write(part[i:i + step])
                if self.piece:
                    await asyncio.sleep(0.001)
            await response.write_eof()
            return response
        finally:
            self.in_flight["data"] -= 1

    async def __aenter__(self):
        app = web.Application()
        app.add_routes([
            web.get("/collinfo.json", self.collinfo),
            web.get("/{crawl}-index", self.index),
            web.get("/{path:crawl-data/.*}", self.data),
        ])
        self._runner = web.AppRunner(app)
        await self._runner.setup()
        site = web.TCPSite(self._runner, "127.0.0.1", 0)
        await site.start()
        self.port = site._server.sockets[0].getsockname()[1]
        return self

    async def __aexit__(self, *exc):
        await self._runner.cleanup()


def index_row(url: str, timestamp: str, fname: str, offset: int, length: int, *,
              status: str = "200", mime: str = "text/html", digest: str = "SHA1DIGEST") -> dict:
    return {"timestamp": timestamp, "url": url, "status": status, "mime": mime,
            "mime-detected": mime, "digest": digest, "filename": fname,
            "offset": str(offset), "length": str(length)}
