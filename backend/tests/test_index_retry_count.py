"""ARCHIVE_RETRY_COUNT acts on the index requests of the preflight and the scan.

Both queries carried their own retry count (2, then 1 for the fallback) and
the setting was read nowhere on that path: an operator who set it to 0 to be
gentler with archive.org still sent up to five requests for an index that did
not answer. It is now an upper bound: a lower value is obeyed, and a higher
one sends exactly what the defaults send.
"""
import pytest

from config import settings
from routers import scan as scan_mod


async def _counts(monkeypatch, value):
    seen = []

    async def _down(domain, **kw):
        seen.append((kw["collapse"], kw["retries"]))
        raise RuntimeError("CDX API unreachable after 1 attempts: ClientResponseError: 503")

    monkeypatch.setattr(settings, "archive_retry_count", value)
    monkeypatch.setattr(scan_mod, "fetch_cdx_snapshots", _down)
    with pytest.raises(RuntimeError):
        await scan_mod._fetch_index("retry.example.com", cache_fallback=False)
    return seen


@pytest.mark.asyncio
@pytest.mark.parametrize("value, expected", [
    (0, [("timestamp:6", 0), ("urlkey", 0)]),
    (1, [("timestamp:6", 1), ("urlkey", 1)]),
    (2, [("timestamp:6", 2), ("urlkey", 1)]),
])
async def test_a_lower_setting_is_obeyed(monkeypatch, value, expected):
    assert await _counts(monkeypatch, value) == expected


@pytest.mark.asyncio
@pytest.mark.parametrize("value", [3, 10, 1000])
async def test_the_default_and_anything_above_send_what_they_always_sent(monkeypatch, value):
    assert await _counts(monkeypatch, value) == [("timestamp:6", 2), ("urlkey", 1)]


def test_the_default_is_unchanged():
    assert settings.archive_retry_count == 3


def test_a_negative_value_is_read_as_no_retry(monkeypatch):
    monkeypatch.setattr(settings, "archive_retry_count", -4)
    assert scan_mod._index_retries(2) == 0
