"""CDX on-disk cache: TTL freshness."""
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest

from services import cdx


def test_cache_hit_within_ttl(tmp_path, monkeypatch):
    monkeypatch.setattr(cdx, "_CACHE_DIR", tmp_path)
    cdx._save_cache_sync("ex.com", {"snapshots": [1, 2], "total_found": 2})
    out = cdx._load_cache_sync("ex.com", ttl=3600)
    assert out is not None
    assert out["total_found"] == 2


def test_cache_miss_when_stale(tmp_path, monkeypatch):
    monkeypatch.setattr(cdx, "_CACHE_DIR", tmp_path)
    cdx._save_cache_sync("ex.com", {"snapshots": [1], "total_found": 1})
    # Backdate the stored timestamp beyond the TTL.
    import gzip, json
    p = cdx._cache_path("ex.com")
    with gzip.open(p, "rt", encoding="utf-8") as f:
        data = json.load(f)
    data["cached_at"] = time.time() - 10_000
    with gzip.open(p, "wt", encoding="utf-8") as f:
        json.dump(data, f)
    assert cdx._load_cache_sync("ex.com", ttl=3600) is None


def test_cache_no_ttl_always_hits(tmp_path, monkeypatch):
    monkeypatch.setattr(cdx, "_CACHE_DIR", tmp_path)
    cdx._save_cache_sync("ex.com", {"snapshots": [], "total_found": 0})
    assert cdx._load_cache_sync("ex.com", ttl=None) is not None


def test_saved_result_is_not_mutated(tmp_path, monkeypatch):
    monkeypatch.setattr(cdx, "_CACHE_DIR", tmp_path)
    result = {"snapshots": [], "total_found": 0}
    cdx._save_cache_sync("ex.com", result)
    assert "cached_at" not in result   # only the file carries the timestamp


# --- one file per query shape -------------------------------------------------
# The key was the domain alone: the scan's fallback query (collapse=urlkey, one
# capture per URL) overwrote the normal index, and the scope page was then
# handed that thinner sample for six hours as if it were the usual one.

def test_the_fallback_query_has_its_own_file(tmp_path, monkeypatch):
    monkeypatch.setattr(cdx, "_CACHE_DIR", tmp_path)
    cdx._save_cache_sync("ex.com", {"snapshots": [1, 2, 3], "total_found": 3})
    cdx._save_cache_sync("ex.com", {"snapshots": [9], "total_found": 1}, "urlkey")
    assert cdx._load_cache_sync("ex.com", 3600)["total_found"] == 3
    assert cdx._load_cache_sync("ex.com", 3600, "urlkey")["total_found"] == 1
    # The usual query keeps the file name it always had.
    assert cdx._cache_path("ex.com") == tmp_path / "ex.com.json.gz"
    assert cdx._cache_path("ex.com", "urlkey") == tmp_path / "ex.com~urlkey.json.gz"


def test_a_write_leaves_no_half_written_file(tmp_path, monkeypatch):
    monkeypatch.setattr(cdx, "_CACHE_DIR", tmp_path)
    cdx._save_cache_sync("ex.com", {"snapshots": [1], "total_found": 1})
    assert [p.name for p in tmp_path.iterdir()] == ["ex.com.json.gz"]


def test_a_failed_write_leaves_the_previous_file_whole(tmp_path, monkeypatch):
    monkeypatch.setattr(cdx, "_CACHE_DIR", tmp_path)
    cdx._save_cache_sync("ex.com", {"snapshots": [1], "total_found": 1})
    cdx._save_cache_sync("ex.com", {"snapshots": [object()], "total_found": 1})   # not JSON
    assert cdx._load_cache_sync("ex.com", 3600)["snapshots"] == [1]
    assert [p.name for p in tmp_path.iterdir()] == ["ex.com.json.gz"]


@pytest.mark.parametrize("damage", ["truncated", "garbage-after-header", "not-gzip", "not-an-index"])
def test_a_damaged_file_is_a_miss_and_is_removed(tmp_path, monkeypatch, damage):
    # Measured: a file damaged past its gzip header raised zlib.error, which
    # nothing caught. The read comes before any request, so that domain failed
    # on every look until somebody deleted the file by hand.
    import gzip
    monkeypatch.setattr(cdx, "_CACHE_DIR", tmp_path)
    cdx._save_cache_sync("ex.com", {"snapshots": [{"url": "x" * 5000}], "total_found": 1})
    p = cdx._cache_path("ex.com")
    raw = p.read_bytes()
    if damage == "truncated":
        p.write_bytes(raw[:len(raw) // 2])
    elif damage == "garbage-after-header":
        p.write_bytes(raw[:12] + b"\xff" * (len(raw) - 12))
    elif damage == "not-gzip":
        p.write_bytes(b"hello")
    else:
        with gzip.open(p, "wt", encoding="utf-8") as f:
            f.write('["a list, not an index"]')
    assert cdx._load_cache_sync("ex.com", 3600) is None
    assert not p.exists()


def test_an_empty_index_is_kept_for_an_hour_only(tmp_path, monkeypatch):
    monkeypatch.setattr(cdx, "_CACHE_DIR", tmp_path)
    cdx._save_cache_sync("none.example", {"snapshots": [], "total_found": 0})
    assert cdx._load_cache_sync("none.example", cdx._CACHE_TTL_SECONDS) is not None
    clock = time.time()
    monkeypatch.setattr(cdx.time, "time", lambda: clock + 3700)
    assert cdx._load_cache_sync("none.example", cdx._CACHE_TTL_SECONDS) is None


# --- the folder is purged -----------------------------------------------------
# Nothing deleted anything in it: it grew for ever and was a dated list of
# every domain looked at, long after the scans had been deleted.

def _aged(path, seconds):
    old = time.time() - seconds
    os.utime(path, (old, old))


def test_files_past_the_retention_are_deleted(tmp_path, monkeypatch):
    from config import settings
    monkeypatch.setattr(cdx, "_CACHE_DIR", tmp_path)
    monkeypatch.setattr(settings, "scan_retention_days", 14)
    for name in ("old.example", "recent.example"):
        cdx._save_cache_sync(name, {"snapshots": [1], "total_found": 1})
    cdx._save_cache_sync("old.example", {"snapshots": [1], "total_found": 1}, "urlkey")
    _aged(cdx._cache_path("old.example"), 15 * 86400)
    _aged(cdx._cache_path("old.example", "urlkey"), 15 * 86400)
    _aged(cdx._cache_path("recent.example"), 13 * 86400)
    assert cdx.purge_cache_sync()["removed"] == 2
    assert [p.name for p in tmp_path.iterdir()] == ["recent.example.json.gz"]


@pytest.mark.parametrize("retention_days, kept_days", [(3, 3), (14, 14), (90, 14), (0, 14)])
def test_a_cached_index_never_outlives_the_scans_nor_fourteen_days(monkeypatch, retention_days, kept_days):
    from config import settings
    monkeypatch.setattr(settings, "scan_retention_days", retention_days)
    assert cdx.cache_max_age_seconds() == kept_days * 86400


def test_the_folder_stays_under_its_size_and_the_oldest_go_first(tmp_path, monkeypatch):
    monkeypatch.setattr(cdx, "_CACHE_DIR", tmp_path)
    for n in range(5):
        p = tmp_path / f"site{n}.example.json.gz"
        p.write_bytes(b"x" * 1000)
        _aged(p, (5 - n) * 3600)                 # site0 is the oldest
    out = cdx.purge_cache_sync(max_bytes=2500)
    assert out == {"removed": 3, "bytes": 2000}
    assert sorted(p.name for p in tmp_path.iterdir()) == [
        "site3.example.json.gz", "site4.example.json.gz"]


def test_the_default_size_bound_is_200_mb_and_zero_means_none(tmp_path, monkeypatch):
    from config import settings
    assert settings.cdx_cache_max_mb == 200
    monkeypatch.setattr(cdx, "_CACHE_DIR", tmp_path)
    (tmp_path / "big.example.json.gz").write_bytes(b"x" * 5000)
    monkeypatch.setattr(settings, "cdx_cache_max_mb", 0)
    assert cdx.purge_cache_sync()["removed"] == 0


def test_the_purge_only_touches_the_cache_s_own_files(tmp_path, monkeypatch):
    monkeypatch.setattr(cdx, "_CACHE_DIR", tmp_path)
    (tmp_path / "notes.txt").write_text("not ours")
    (tmp_path / "ex.com.json.gz.1-2.tmp").write_bytes(b"a write that never finished")
    for p in tmp_path.iterdir():
        _aged(p, 400 * 86400)
    assert cdx.purge_cache_sync()["removed"] == 1
    assert [p.name for p in tmp_path.iterdir()] == ["notes.txt"]


def test_a_missing_folder_is_not_an_error(tmp_path, monkeypatch):
    monkeypatch.setattr(cdx, "_CACHE_DIR", tmp_path / "never-created")
    assert cdx.purge_cache_sync() == {"removed": 0, "bytes": 0}


@pytest.mark.asyncio
async def test_forgetting_a_domain_removes_every_file_of_that_domain_only(tmp_path, monkeypatch):
    monkeypatch.setattr(cdx, "_CACHE_DIR", tmp_path)
    for name in ("ex.com", "sub.ex.com", "ex.com.evil.example"):
        cdx._save_cache_sync(name, {"snapshots": [1], "total_found": 1})
    cdx._save_cache_sync("ex.com", {"snapshots": [1], "total_found": 1}, "urlkey")
    cdx._remember_unanswered("ex.com", "urlkey", "timeout", "CDX API unreachable: TimeoutError")
    assert await cdx.forget_domain("ex.com") == 2
    assert sorted(p.name for p in tmp_path.iterdir()) == [
        "ex.com.evil.example.json.gz", "sub.ex.com.json.gz"]
    assert cdx._unanswered == {}


# --- an earlier answer, when there is no new one ------------------------------

@pytest.mark.asyncio
async def test_an_index_past_its_six_hours_is_still_there_to_fall_back_on(tmp_path, monkeypatch):
    monkeypatch.setattr(cdx, "_CACHE_DIR", tmp_path)
    cdx._save_cache_sync("ex.com", {"snapshots": [1, 2], "total_found": 2})
    fresh = await cdx.cached_index("ex.com")
    assert fresh["total_found"] == 2 and fresh["stale"] is False
    clock = time.time()
    monkeypatch.setattr(cdx.time, "time", lambda: clock + 3 * 86400)
    assert cdx._load_cache_sync("ex.com", cdx._CACHE_TTL_SECONDS) is None      # not served as fresh
    held = await cdx.cached_index("ex.com")
    assert held["total_found"] == 2 and held["stale"] is True
    # Past what is kept, it is not served at all.
    monkeypatch.setattr(cdx.time, "time", lambda: clock + 15 * 86400)
    assert await cdx.cached_index("ex.com") is None


@pytest.mark.asyncio
async def test_the_usual_index_is_preferred_to_the_fallback_one(tmp_path, monkeypatch):
    monkeypatch.setattr(cdx, "_CACHE_DIR", tmp_path)
    cdx._save_cache_sync("ex.com", {"snapshots": [9], "total_found": 1}, "urlkey")
    assert (await cdx.cached_index("ex.com"))["total_found"] == 1
    cdx._save_cache_sync("ex.com", {"snapshots": [1, 2], "total_found": 2})
    assert (await cdx.cached_index("ex.com"))["total_found"] == 2
