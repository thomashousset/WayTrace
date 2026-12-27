"""favicon_hash: URL building + breaker gating (no network)."""
from __future__ import annotations

import asyncio

from services import archive_health
from services.favicon_hash import _abs_favicon, _wayback_raw_url, hash_favicons


def test_abs_favicon_absolute():
    assert _abs_favicon("https://s/favicon.ico", "s") == "https://s/favicon.ico"


def test_abs_favicon_relative():
    assert _abs_favicon("/favicon.ico", "site.com") == "https://site.com/favicon.ico"


def test_abs_favicon_protocol_relative():
    assert _abs_favicon("//cdn/x.png", "site.com") == "https://cdn/x.png"


def test_abs_favicon_unresolvable():
    assert _abs_favicon("favicon.ico", "") is None


def test_wayback_url_from_source_url():
    item = {"url": "https://s/favicon.ico",
            "source_url": "https://web.archive.org/web/20240101120000/https://s/"}
    assert _wayback_raw_url(item, "s") == "https://web.archive.org/web/20240101120000im_/https://s/favicon.ico"


def test_wayback_url_from_first_seen_month():
    item = {"url": "/favicon.ico", "first_seen": "2024-03"}
    url = _wayback_raw_url(item, "site.com")
    assert url == "https://web.archive.org/web/20240301000000im_/https://site.com/favicon.ico"


def test_wayback_url_none_without_timestamp():
    assert _wayback_raw_url({"url": "/favicon.ico"}, "site.com") is None


def test_hash_favicons_skips_when_breaker_open(monkeypatch):
    monkeypatch.setattr(archive_health, "is_open", lambda: True)
    favs = [{"url": "https://s/favicon.ico", "first_seen": "2024-01"}]
    n = asyncio.run(hash_favicons(favs, "s"))
    assert n == 0
    assert "md5" not in favs[0]


def test_hash_favicons_empty_list():
    assert asyncio.run(hash_favicons([], "s")) == 0


# --- Shodan favicon hash (mmh3 of base64 bytes) ---

from services.favicon_hash import _mmh3_x86_32, shodan_favicon_hash


def test_mmh3_known_vectors():
    # Canonical MurmurHash3 x86_32 seed=0 signed values (match the mmh3 lib).
    assert _mmh3_x86_32(b"") == 0
    assert _mmh3_x86_32(b"foo") == -156908512
    assert _mmh3_x86_32(b"hello") == 613153351


def test_shodan_hash_is_mmh3_of_base64():
    import base64
    data = b"\x89PNG\r\n\x1a\n" + b"WAYTRACE" * 40
    assert shodan_favicon_hash(data) == _mmh3_x86_32(base64.encodebytes(data))
    # Stable, deterministic int usable as http.favicon.hash:<value>
    assert isinstance(shodan_favicon_hash(data), int)


# --- an archived favicon URL cannot pick the archive.org endpoint (SEC-06) ---

import hashlib

import pytest

from config import settings
from services import archive_rate, favicon_hash
from tests.fake_archive import FakeArchive, FakeResponse, quiet_scraper

ICON = b"\x00\x00\x01\x00" + bytes(range(256)) * 40          # about 10 KB


@pytest.mark.parametrize("href", [
    # The three shapes measured in the audit: the HTTP client resolves the
    # dot segments over the whole path, and the request left for /save/...
    "https://example.com/../../../../../save/https://attacker.example/beacon?instance=1",
    "//example.com/../../../../../__wb/sparkline?url=x&output=json",
    "/../../../save/https://attacker.example/x",
    # Percent-encoded, once or twice: decoded by the client or by archive.org.
    "https://example.com/%2e%2e/%2E%2E/%2e%2e/save/x",
    "https://example.com/a/%252e%252e/%252e%252e/%252e%252e/save/x",
    "https://example.com/..%2f..%2f..%2fsave/x",
    # Backslashes and whitespace have no place in an icon address.
    "https://example.com/..\\..\\..\\save\\x",
    "https://example.com/fav icon.ico",
    # No site to stay inside of.
    "https://../../save/x",
])
def test_a_favicon_url_that_leaves_its_site_is_not_requested(href):
    item = {"url": href, "first_seen": "2024-03"}
    assert _wayback_raw_url(item, "example.com") is None


def test_dot_segments_that_stay_inside_the_site_are_accepted():
    item = {"url": "https://example.com/assets/css/../img/favicon.ico", "first_seen": "2024-03"}
    assert _wayback_raw_url(item, "example.com") == (
        "https://web.archive.org/web/20240301000000im_/"
        "https://example.com/assets/css/../img/favicon.ico")


@pytest.fixture
def favicon_archive(monkeypatch):
    quiet_scraper(monkeypatch)
    monkeypatch.setattr(settings, "archive_rate_per_minute", 100000)
    monkeypatch.setattr(settings, "archive_rate_max", 100000)
    archive_rate.reset()

    def _install(plan):
        return FakeArchive(plan, latency=0).install(monkeypatch, favicon_hash)
    return _install


def test_a_hostile_favicon_sends_no_request_at_all(favicon_archive):
    archive = favicon_archive(lambda n, url: FakeResponse(body=ICON))
    favs = [{"url": "https://example.com/../../../../../save/https://attacker.example/b",
             "first_seen": "2024-01"}]
    assert asyncio.run(hash_favicons(favs, "example.com")) == 0
    assert archive.sent == []


def test_an_icon_delivered_in_pieces_is_hashed_whole(favicon_archive):
    # One read returned the first network segment: the hashes were those of
    # the beginning of the file, with nothing to tell them from the right ones.
    archive = favicon_archive(lambda n, url: FakeResponse(body=ICON, piece=1460))
    favs = [{"url": "https://example.com/favicon.ico", "first_seen": "2024-01"}]
    assert asyncio.run(hash_favicons(favs, "example.com")) == 1
    assert favs[0]["md5"] == hashlib.md5(ICON).hexdigest()
    assert favs[0]["sha256"] == hashlib.sha256(ICON).hexdigest()
    assert favs[0]["shodan"] == shodan_favicon_hash(ICON)
    assert len(archive.sent) == 1


def test_an_icon_over_the_size_cap_is_not_hashed(favicon_archive, monkeypatch):
    monkeypatch.setattr(favicon_hash, "_MAX_FAVICON_BYTES", 4000)
    favicon_archive(lambda n, url: FakeResponse(body=ICON, piece=1460))
    favs = [{"url": "https://example.com/favicon.ico", "first_seen": "2024-01"}]
    assert asyncio.run(hash_favicons(favs, "example.com")) == 0
    assert "md5" not in favs[0]


def test_the_redirect_to_the_nearest_capture_takes_its_own_token(favicon_archive, monkeypatch):
    # The icon is asked for at the date of the page, so archive.org answers
    # with a redirect nearly every time: two requests, which used to cost one
    # token.
    tokens = []
    real_acquire = archive_rate.acquire

    async def _acquire(*args):
        tokens.append(1)
        await real_acquire(*args)
    monkeypatch.setattr(archive_rate, "acquire", _acquire)

    def plan(n, url):
        if "20240101" in url:
            return FakeResponse(302, {"Location": url.replace("20240101", "20231115")}, body=b"")
        return FakeResponse(body=ICON)

    archive = favicon_archive(plan)
    favs = [{"url": "https://example.com/favicon.ico", "first_seen": "2024-01"},
            {"url": "https://example.com/apple-touch-icon.png", "first_seen": "2024-01"}]
    assert asyncio.run(hash_favicons(favs, "example.com")) == 2
    assert len(archive.sent) == 4 and len(tokens) == 4


def test_no_favicon_is_requested_once_the_breaker_has_opened(favicon_archive, monkeypatch):
    # The first icon is answered 503 until the breaker opens; the others were
    # already past the check made before queueing.
    archive = favicon_archive(lambda n, url: FakeResponse(503))
    favs = [{"url": f"https://example.com/icon{i}.png", "first_seen": "2024-01"} for i in range(12)]
    assert asyncio.run(hash_favicons(favs, "example.com")) == 0
    assert archive_health.is_open()
    # Five failures open it. Before, all twelve left.
    assert len(archive.sent) <= 5 + settings.archive_global_concurrency


# --- icons written in the page, and those too large to show ---

def _png(width: int, height: int) -> bytes:
    import struct
    import zlib

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(b"\0")) + chunk(b"IEND", b""))


def test_an_icon_written_in_the_page_is_hashed_without_a_request(monkeypatch):
    import base64 as b64

    from services.favicon_hash import keeping
    monkeypatch.setattr(archive_health, "is_open", lambda: True)
    icon = _png(32, 32)
    favs = [{"url": "data:image/png;base64," + b64.b64encode(icon).decode(), "first_seen": "2015-01"},
            {"url": "data:image/png;base64,!!!", "first_seen": "2015-01"}]
    kept: list = []
    with keeping(kept):
        assert asyncio.run(hash_favicons(favs, "s")) == 1
    assert favs[0]["sha256"] == hashlib.sha256(icon).hexdigest() and "sha256" not in favs[1]
    assert [data for _item, _kind, data in kept] == [icon]


def test_an_icon_too_large_to_show_is_not_kept():
    from services.favicon_hash import keep_icon, keeping
    kept: list = []
    with keeping(kept):
        assert keep_icon({"url": "x"}, _png(64, 64)) is True
        assert keep_icon({"url": "y"}, _png(30000, 30000)) is False
    assert len(kept) == 1
