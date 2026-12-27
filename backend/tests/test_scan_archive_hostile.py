"""An archive is written by somebody else. Whatever it holds, the import takes
all of it or none of it, in bounded time and memory, and touches nothing that
was there (services/scan_archive.py, scan_archive_schema.py)."""
from __future__ import annotations

import asyncio
import base64
import gzip
import io
import json
import struct
import time
import tracemalloc
import zlib

import pytest

import db
from config import settings
from services import scan_archive, scan_archive_schema as schema
from tests.test_scan_archive import _client, _import, base, forge, scanned  # noqa: F401


def _png(width: int, height: int) -> bytes:
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(b"\0")) + chunk(b"IEND", b""))


def _first(records, kind):
    return next(r for r in records if r["record"] == kind)


def _finding(records, category="emails"):
    return next(r for r in records if r["record"] == "findings" and r["category"] == category)["items"][0]


def _set(kind, **fields):
    return lambda records: _first(records, kind).update(fields)


def _field(name, value, category="emails"):
    return lambda records: _finding(records, category).update({name: value})


def _entry(at, value):
    def edit(records):
        _first(records, "addresses")["rows"][0][at] = value
    return edit


def _icon(**fields):
    def edit(records):
        for r in records:
            if r["record"] == "findings" and r["category"] == "favicons":
                for item in r["items"]:
                    item.pop("image", None)
        records[:] = [r for r in records if r["record"] != "icon"]
        records.insert(-2, {"record": "icon", "n": 0, "type": "image/png", "data": "", **fields})
    return edit


def _b64(data):
    return base64.b64encode(data).decode()


def _deep(n):
    value = "x"
    for _ in range(n):
        value = [value]
    return value


REFUSED = {
    # who and when
    "domain with a path": (_set(scan_archive.RECORD, domain="../../etc/passwd"), "invalid"),
    "domain with markup": (_set(scan_archive.RECORD, domain="<img src=x>.example"), "invalid"),
    "domain that is a list": (_set(scan_archive.RECORD, domain=["a.example"]), "invalid"),
    "an id of its own": (_set(scan_archive.RECORD, url_id="AAAAAAAAAAAAAAAAAAAAAAAA"), "invalid"),
    "scan in the future": (_set(scan_archive.RECORD, created_at="2990-01-01T00:00:00Z", completed_at="2990-01-01T00:00:00Z"), "invalid"),
    "scan before it began": (_set(scan_archive.RECORD, created_at="2026-01-02T00:00:00Z", completed_at="2026-01-01T00:00:00Z"), "invalid"),
    "a date that is none": (_set(scan_archive.RECORD, exported_at="2026-02-31T00:00:00Z"), "invalid"),
    "a version with markup": (_set(scan_archive.RECORD, written_by="<b>3</b>"), "invalid"),
    # formats
    "a format to come": (_set(scan_archive.RECORD, format=scan_archive.FORMAT + 1, more={"x": 1}), "newer_format"),
    "a format gone by": (_set(scan_archive.RECORD, format=0), "older_format"),
    "a format that is text": (_set(scan_archive.RECORD, format="1"), "not_an_archive"),
    "a format that is true": (_set(scan_archive.RECORD, format=True), "not_an_archive"),
    # what a scan says of itself
    "marks itself as made here": (lambda r: _first(r, "meta")["meta"].update(imported=None), "invalid"),
    "an unknown field of meta": (lambda r: _first(r, "meta")["meta"].update(__proto__={"x": 1}), "invalid"),
    "a count that is markup": (lambda r: _first(r, "meta")["meta"].update(pages_scraped="<b>3"), "invalid"),
    "a count that is infinite": (lambda r: _first(r, "meta")["meta"].update(scan_duration_seconds=float("inf")), "invalid"),
    "measures nested deep": (lambda r: _first(r, "meta")["meta"].update(archive={"x": _deep(50)}), "invalid"),
    # findings
    "an unknown category": (lambda r: next(x for x in r if x["record"] == "findings").update(category="made_up"), "unknown_category"),
    "highlights of its own": (lambda r: next(x for x in r if x["record"] == "findings").update(category="highlights"), "unknown_category"),
    "an unknown field": (_field("onclick", "alert(1)"), "invalid"),
    "a value that is an object": (_field("value", {"toString": "x"}), "invalid"),
    "a value too long": (_field("value", "a" * 30_000), "invalid"),
    "half a surrogate pair": (_field("value", "\ud800@a.example"), "invalid"),
    "a month that is none": (_field("first_seen", "2015-13"), "invalid"),
    "the year 9999": (_field("last_seen", "9999-12"), "invalid"),
    "the year 0001": (_field("first_seen", "0001-01"), "invalid"),
    "last before first": (lambda r: _finding(r).update(first_seen="2015-02", last_seen="2015-01"), "invalid"),
    "captures that are not there": (_field("pages", "1-999999"), "invalid"),
    "captures without end": (_field("pages", "1-99999999999999999999"), "invalid"),
    "captures backwards": (_field("pages", "9,3"), "invalid"),
    "a negative count": (_field("occurrences", -1), "invalid"),
    "a proof that runs": (_field("proof", "javascript:alert(1)//web.archive.org/web/2015/"), "invalid"),
    "a proof somewhere else": (_field("source_url", "https://web.archive.org.evil.example/web/20150101000000/http://a.example/"), "invalid"),
    "a proof on another host": (_field("source_url", "https://evil.example/https://web.archive.org/web/20150101000000/x"), "invalid"),
    "a pivot that runs": (_field("pivot_url", "JavaScript:alert(1)", "analytics_trackers"), "invalid"),
    "a pivot that is a page": (_field("pivot_url", "data:text/html,<script>1</script>", "analytics_trackers"), "invalid"),
    "an unknown state": (_field("presence", "<b>"), "invalid"),
    # captures and pages
    "a capture that runs": (lambda r: _first(r, "captures")["rows"][0].__setitem__(1, "javascript:alert(1)"), "invalid"),
    "a capture linked elsewhere": (lambda r: _first(r, "captures")["rows"][0].__setitem__(2, "https://evil.example/"), "invalid"),
    "a capture on 31 February": (lambda r: _first(r, "captures")["rows"][0].__setitem__(0, "20150231000000"), "invalid"),
    "captures out of order": (lambda r: _first(r, "captures")["rows"].reverse(), "invalid"),
    "a page too long": (_set("page", text="a" * 50_000), "invalid"),
    "a page that is a file": (_set("page", url="file:///etc/passwd"), "invalid"),
    "more pages than are kept": (lambda r: [x for x in r if x["record"] != "icon"][:-2]
                                 + [dict(_first(r, "page")) for _ in range(700)] + r[-2:], "too_large"),
    # addresses
    "an address that names another": (_entry(1, ["https://evil.example/"]), "invalid"),
    "an address that runs": (_entry(1, ["javascript:alert(1)"]), "invalid"),
    "a state of its own": (_entry(4, "hacked"), "invalid"),
    "a link past the last": (_entry(6, [20150101000000, 9]), "invalid"),
    "a link before the first": (_entry(6, [20150101000000, -1]), "invalid"),
    "a short address": (lambda r: _first(r, "addresses")["rows"][0].pop(), "invalid"),
    "the same address twice": (lambda r: _first(r, "addresses")["rows"].append(_first(r, "addresses")["rows"][0]), "invalid"),
    "a year that is markup": (lambda r: _first(r, "inventory")["summary"]["years"][0].update(year="<b>"), "invalid"),
    # icons
    "an icon that is a script": (_icon(type="image/svg+xml", data=_b64(b"<svg onload=alert(1)>")), "invalid"),
    "an icon that is a page": (_icon(data=_b64(b"<html><script>1</script>")), "invalid"),
    "an icon of the wrong type": (_icon(type="image/gif", data=_b64(_png(16, 16))), "invalid"),
    "an icon of a gigapixel": (_icon(data=_b64(_png(65_000, 65_000))), "invalid"),
    "an icon with no size": (_icon(data=_b64(_png(0, 0))), "invalid"),
    "an icon too heavy": (_icon(data=_b64(_png(16, 16) + b"\0" * 200_000)), "invalid"),
    "an icon numbered as a path": (_icon(n="../../x", data=_b64(_png(16, 16))), "invalid"),
    "an icon that is not base64": (_icon(data="***"), "invalid"),
    "an icon that is not there": (_field("image", 15, "favicons"), "invalid"),
    # the records themselves
    "an unknown record": (lambda r: r.insert(2, {"record": "sql", "run": "DROP TABLE jobs"}), "invalid"),
    "a record out of place": (lambda r: r.insert(2, r.pop(-3)), "invalid"),
    "a second header": (lambda r: r.insert(1, dict(r[0])), "invalid"),
    "a second meta": (lambda r: r.insert(1, dict(r[1])), "invalid"),
    "a record too many": (lambda r: r.append({"record": "page"}), "damaged"),
    "no end": (lambda r: r.pop() and None, "damaged"),
    "totals that lie": (lambda r: _first(r, "totals").update(forged=True, counts={"findings": 0}), "damaged"),
}


@pytest.mark.parametrize("case", REFUSED)
def test_refused_whole(base, case):  # noqa: F811
    url_id, data = base
    edit, code = REFUSED[case]

    async def go():
        conn = await db.get_db()
        before = await (await conn.execute("SELECT * FROM jobs")).fetchall()
        async with _client() as c:
            r = await _import(c, forge(data, edit))
        assert r.status_code == 422, r.text
        assert r.json()["detail"]["error"] == code, r.json()
        # What is shown and logged names a place, not what was in it.
        assert not any(x in r.text for x in ("alert", "<b>", "evil", "passwd"))
        assert [tuple(x) for x in await (await conn.execute("SELECT * FROM jobs")).fetchall()] == [tuple(x) for x in before]
        assert (await (await conn.execute("SELECT COUNT(DISTINCT url_id) FROM scan_pages_range")).fetchone())[0] == 1
        await conn.close()
    asyncio.run(go())


def _read(data: bytes):
    return scan_archive.read(io.BytesIO(data))


def _refusal(data: bytes) -> str:
    with pytest.raises(scan_archive.Refused) as exc:
        _read(data)
    return exc.value.code


def test_what_is_not_an_archive(base):  # noqa: F811
    _, data = base
    plain = gzip.decompress(data)
    for other in (b"", b"\x1f", b"PK\x03\x04", b'{"tool": "WayTrace"}', plain, gzip.compress(b""), gzip.compress(b"\n"),
                  gzip.compress(b'{"tool": "WayTrace", "results": {}}\n'), gzip.compress(b"[1]\n"), b"\x1f\x8b" + b"\0" * 50,
                  gzip.compress("﻿{}\n".encode("utf-16"))):
        assert _refusal(other) in ("not_an_archive", "damaged"), other[:30]


def test_a_file_cut_or_changed_is_damaged(base):  # noqa: F811
    _, data = base
    plain = gzip.decompress(data)
    for cut in (len(data) // 3, len(data) - 8, len(data) - 1):
        assert _refusal(data[:cut]) == "damaged"
    assert _refusal(data[:2000] + bytes([data[2000] ^ 1]) + data[2001:]) in ("damaged", "invalid")
    # Right for gzip, and not what was written.
    assert _refusal(gzip.compress(plain.replace(b'"occurrences":1', b'"occurrences":2', 1))) == "damaged"
    assert _refusal(gzip.compress(plain[:-1])) == "damaged"
    assert _refusal(data + b"more") == "damaged"
    assert _refusal(data + data) == "damaged"


def test_a_bomb_costs_little(base):  # noqa: F811
    _, data = base
    head = gzip.decompress(data).split(b"\n")[0] + b"\n"
    meta = b'{"record":"meta","meta":{}}\n'
    one_line = gzip.compress(head + b" " * 300_000_000, 1)
    many_lines = gzip.compress(head + meta + b'{"record":"captures","rows":[]}\n' * 3_000_000, 1)
    padded = gzip.compress(head + meta + (b'{"record":"captures","rows":[]' + b" " * 1_000_000 + b"}\n") * 300, 1)
    assert max(map(len, (one_line, many_lines, padded))) < 5_000_000
    for bomb, codes in ((one_line, ("too_large",)), (many_lines, ("too_large",)), (padded, ("too_large",))):
        tracemalloc.start()
        started = time.monotonic()
        assert _refusal(bomb) in codes
        peak = tracemalloc.get_traced_memory()[1]
        tracemalloc.stop()
        assert peak < 60_000_000, peak
        assert time.monotonic() - started < 20


def test_json_made_to_hurt(base):  # noqa: F811
    _, data = base
    lines = gzip.decompress(data).split(b"\n")
    for line in (b"[" * 3_000_000, b'{"a":' * 700_000, b'{"record":"meta","meta":' + b"[" * 100_000 + b"]" * 100_000 + b"}",
                 b'{"record":"meta","meta":{"pages_scraped":' + b"9" * 3_000_000 + b"}}",
                 b'{"record":"meta","meta":{"pages_scraped":NaN}}', b'{"record":"meta","meta":{"scan_duration_seconds":1e999}}',
                 b'{"record":["meta"]}', b'{"record":{}}', b"\xff\xfe", b"null"):
        assert _refusal(gzip.compress(b"\n".join([lines[0], line, b""]))) == "invalid", line[:40]


def test_no_more_than_one_at_a_time_and_none_where_it_is_off(base, monkeypatch):  # noqa: F811
    from routers import scan_archive as router
    _, data = base

    async def go():
        async with _client() as c:
            async with router._importing:
                assert (await _import(c, data)).json()["detail"]["error"] == "import_busy"
            status = (await c.get("/api/service-status")).json()["service"]
            assert status["scan_import"] is True and status["scan_import_max_bytes"] == scan_archive.MAX_FILE_BYTES
            for name in ("config_panel_enabled", "scan_import_enabled"):
                with monkeypatch.context() as m:
                    m.setattr(settings, name, False)
                    assert (await _import(c, data)).status_code == 404
                    assert (await c.get("/api/service-status")).json()["service"]["scan_import"] is False
            # A page of another site cannot have it done.
            r = await c.post("/api/import", content=data, headers={"Origin": "https://evil.example"})
            assert r.status_code == 403
            # The other routes keep the small limit, and this one has its own.
            r = await c.post("/api/search", content=b"x" * (settings.max_request_body_bytes + 1))
            assert r.status_code == 413
            r = await c.post("/api/import", content=b"x", headers={"Content-Length": str(scan_archive.MAX_FILE_BYTES + 1)})
            assert r.status_code == 413
            assert (await _import(c, b"x" * (settings.max_request_body_bytes + 1))).status_code == 422
    asyncio.run(go())


def test_whoever_may_read_no_scan_may_import_none(base, monkeypatch):  # noqa: F811
    """The owner is said in one place, crossscan._asker."""
    from routers import scan_archive as router
    from services import value_index
    _, data = base

    async def go(owner):
        async def asker(request):
            return owner
        monkeypatch.setattr(router, "_asker", asker)
        async with _client() as c:
            return await _import(c, data)
    assert asyncio.run(go(value_index.NO_ONE)).status_code == 403
    r = asyncio.run(go(7))
    assert asyncio.run(db.get_job_head(r.json()["url_id"]))["user_id"] == 7


def test_the_size_of_an_icon_is_read_in_its_header():
    png = _png(40, 30)
    ico = b"\0\0\x01\0\x01\0" + struct.pack("<BBBBHHII", 16, 16, 0, 0, 1, 32, len(png), 22) + png
    big = _png(30_000, 30_000)
    trap = b"\0\0\x01\0\x01\0" + struct.pack("<BBBBHHII", 16, 16, 0, 0, 1, 32, len(big), 22) + big
    bmp = struct.pack("<IiiHHIIiiII", 40, 32, 64, 1, 32, 0, 0, 0, 0, 0, 0)
    ico_bmp = b"\0\0\x01\0\x01\0" + struct.pack("<BBBBHHII", 32, 32, 0, 0, 1, 32, len(bmp), 22) + bmp
    gif = b"GIF89a" + struct.pack("<HH", 12, 20) + b"\0\0\0;"
    jpeg = b"\xff\xd8\xff\xe0\0\x04ab\xff\xc0\0\x0b\x08" + struct.pack(">HH", 50, 60) + b"\x01\x11\0"
    vp8x = b"RIFF\0\0\0\0WEBPVP8X\x0a\0\0\0" + b"\0\0\0\0" + (99).to_bytes(3, "little") + (49).to_bytes(3, "little")
    for kind, data, side in (("image/png", png, 40), ("image/x-icon", ico, 40), ("image/x-icon", ico_bmp, 32),
                             ("image/gif", gif, 20), ("image/jpeg", jpeg, 60), ("image/webp", vp8x, 100)):
        assert schema.image_side(kind, data) == side, kind
        assert schema.icon_fits(kind, data), kind
    assert not schema.icon_fits("image/x-icon", trap)
    assert not schema.icon_fits("image/png", big)
    assert not schema.icon_fits("image/jpeg", b"\xff\xd8\xff\xe0")


def test_a_case_file_added_by_a_page_is_not_read(base):  # noqa: F811
    _, data = base
    note = json.dumps({"record": "case", "data": {"v": 1, "e": {"abc": {"n": "what I think of them"}}}}).encode()
    case = scan_archive.CASE_HEAD + b"\x01" + struct.pack("<HH", len(note), len(note) ^ 0xFFFF) + note + struct.pack(
        "<II", zlib.crc32(note), len(note))
    assert gzip.decompress(data + case).endswith(note)      # still one gzip file for anybody

    async def go():
        async with _client() as c:
            r = (await _import(c, data + case)).json()
            assert r["case_ignored"] is True
            assert "what I think" not in (await c.get(f"/api/s/{r['url_id']}/export.json")).text
        with open(settings.database_url, "rb") as f:
            assert b"what I think" not in f.read()
    asyncio.run(go())
