"""What the storage does stays in proportion to the scan it concerns.

Measured on synthetic data before these changes (audit 07, script e6, and the
same on this code):

- every call opened the database and closed it, and in WAL mode closing the
  last connection checkpoints and syncs the log: 6.7 ms a write;
- the full-text table has no index on its scan column, so searching one scan,
  deleting one and the hourly sweep read the pages of every scan stored
  (search 119 ms, deletion 134 ms, sweep 84 ms with 150 scans);
- job_id sits after the results in each row and had no index: looking a scan
  up by it read the whole base;
- a deleted scan's content stayed readable in the file.
"""
import asyncio
import os
import random
import sqlite3
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest
import pytest_asyncio

import db


@pytest_asyncio.fixture
async def base(tmp_path):
    path = str(tmp_path / "wt.db")
    await db.init_db(path)
    yield path
    db._db_path = None


def _now():
    return datetime.now(timezone.utc)


async def _scan(url_id, domain="ex.com", *, status="completed", days=7, results=None,
                created=None, job_id=None):
    created = created or _now()
    if job_id:
        await db.save_queued_job(
            url_id=url_id, job_id=job_id, domain=domain, client_ip="9.9.9.9", created_at=created,
            expires_at=created + timedelta(days=days), user_id=None, config_json=None,
            selected_snapshots_json=None, publish_on_complete=False, notify_email=None)
    await db.save_job(url_id=url_id, domain=domain, client_ip="9.9.9.9", created_at=created,
                      expires_at=_now() + timedelta(days=days), status=status,
                      meta={"n": 1}, results=results if results is not None else {"emails": []},
                      completed_at=created)


def _pages(word, n=3):
    return [(f"2020010100000{i}", f"http://ex.com/{word}/{i}", f"{word} page {i} common")
            for i in range(n)]


async def _fetch(sql, *params):
    conn = await db.get_db()
    try:
        return [tuple(r) for r in await (await conn.execute(sql, params)).fetchall()]
    finally:
        await conn.close()


async def _left():
    return [r[0] for r in await _fetch("SELECT url_id FROM jobs ORDER BY url_id")]


# --- schema -------------------------------------------------------------------

@pytest.mark.asyncio
async def test_the_new_migrations_are_the_last_and_are_idempotent(base):
    versions = [v for v, _sql in db.MIGRATIONS]
    # 23 (the URL inventories), 24 (jobs.source, the archive a scan read),
    # 25 (the favicons a scan kept), 26 (the captures it read), 27 (the
    # pages on disk it justifies) and 28 (the values it may share with the
    # others) came after them: see
    # test_url_inventory_storage.py, test_commoncrawl_scan.py,
    # test_favicons_served_by_the_instance.py, test_captures_per_value.py,
    # test_page_cache.py and test_value_index.py.
    hosted = []
    assert versions == sorted(versions)
    assert versions[versions.index(21):] == [21, 22, 23, 24, 25, 26, 27, 28, *hosted]
    assert {21, 22, 23, 24, 25, 26, 27, 28} <= db._IDEMPOTENT_MIGRATIONS
    await db.index_scan_pages("s1", _pages("alpha"))
    # Applied a second time over themselves, as after a start interrupted
    # between a migration and the version it stamps.
    conn = await db.get_db()
    await conn.execute("PRAGMA user_version = 18")
    await conn.commit()
    await conn.close()
    await db.init_db(base)
    assert (await _fetch("PRAGMA user_version"))[0][0] == versions[-1]
    assert await _fetch("SELECT url_id, first_rowid, last_rowid FROM scan_pages_range") == [("s1", 1, 3)]


@pytest.mark.asyncio
async def test_a_base_from_before_gets_its_page_runs_filled_in(tmp_path):
    # A database as the previous version left it: pages indexed, no run
    # written down for them.
    path = str(tmp_path / "old.db")
    await db.init_db(path)
    conn = await db.get_db()
    await conn.execute("DROP TABLE scan_pages_range")
    for index in ("idx_jobs_domain", "idx_jobs_created", "idx_jobs_job_id"):
        await conn.execute(f"DROP INDEX {index}")
    for url_id, word in (("old-a", "alpha"), ("old-b", "beta")):
        for ts, url, text in _pages(word):
            await conn.execute(
                "INSERT INTO scan_pages_fts (text, url_id, timestamp, url) VALUES (?, ?, ?, ?)",
                (text, url_id, ts, url))
    await conn.execute("PRAGMA user_version = 18")
    await conn.commit()
    await conn.close()

    await db.init_db(path)
    try:
        assert await _fetch("SELECT * FROM scan_pages_range ORDER BY url_id") == [
            ("old-a", 1, 3), ("old-b", 4, 6)]
        assert len(await db.search_scan_pages("old-a", "alpha")) == 3
        assert await db.search_scan_pages("old-a", "beta") == []
        names = {r[0] for r in await _fetch("SELECT name FROM sqlite_master WHERE type = 'index'")}
        assert {"idx_jobs_domain", "idx_jobs_created", "idx_jobs_job_id"} <= names
    finally:
        db._db_path = None


@pytest.mark.asyncio
@pytest.mark.parametrize("sql, params, index", [
    ("SELECT url_id FROM jobs WHERE domain = ? AND status = 'completed' AND expires_at > ?"
     " AND user_id IS NULL ORDER BY created_at DESC LIMIT 1", ("ex.com", "2026"), "idx_jobs_domain"),
    ("SELECT url_id FROM jobs WHERE domain = ? AND status = 'completed' AND expires_at > ?"
     " AND user_id = ? ORDER BY created_at DESC LIMIT 1", ("ex.com", "2026", 4), "idx_jobs_domain"),
    ("SELECT 1 FROM jobs WHERE domain = ? LIMIT 1", ("ex.com",), "idx_jobs_domain"),
    ("SELECT * FROM jobs WHERE job_id = ?", ("some-job",), "idx_jobs_job_id"),
    ("SELECT MAX(created_at) FROM jobs", (), "idx_jobs_created"),
    ("SELECT url_id FROM jobs WHERE +expires_at > ? ORDER BY created_at DESC, url_id DESC LIMIT ?",
     ("2026", 50), "idx_jobs_created"),
])
async def test_the_lookups_the_application_makes_use_an_index(base, sql, params, index):
    plan = " ".join(str(row[-1]) for row in await _fetch("EXPLAIN QUERY PLAN " + sql, *params))
    assert index in plan, plan


# --- connections ---------------------------------------------------------------

@pytest.mark.asyncio
async def test_one_connection_stays_open_so_a_close_is_never_the_last(tmp_path):
    first = str(tmp_path / "a.db")
    await db.init_db(first)
    anchor = db._anchor
    assert anchor is not None
    # A write, then its connection closes: the log is not folded back into
    # the database on that close (it was, with a sync, on every call).
    await db.set_app_state("k", "v")
    assert os.path.getsize(first + "-wal") > 0
    # maintain() still truncates it.
    await db.maintain()
    assert os.path.getsize(first + "-wal") == 0
    # Another database: the previous anchor is closed, not left behind.
    await db.init_db(str(tmp_path / "b.db"))
    assert db._anchor is not anchor and anchor._connection is None
    db._db_path = None


@pytest.mark.asyncio
async def test_every_connection_overwrites_what_it_deletes(base):
    conn = await db.get_db()
    try:
        assert (await (await conn.execute("PRAGMA secure_delete")).fetchone())[0] == 1
        assert (await (await conn.execute("PRAGMA journal_mode")).fetchone())[0] == "wal"
        assert (await (await conn.execute("PRAGMA synchronous")).fetchone())[0] == 1     # NORMAL
        assert (await (await conn.execute("PRAGMA busy_timeout")).fetchone())[0] == 5000
    finally:
        await conn.close()


@pytest.mark.asyncio
async def test_a_deleted_scan_is_no_longer_readable_in_the_file(base):
    marker = "MARKER-7f3a-found-on-a-page"
    await _scan("gone", results={"emails": [{"value": f"{marker}-{i}@ex.com"} for i in range(3000)]})
    await db.index_scan_pages("gone", [("20200101000000", "http://ex.com/", f"text with {marker}")])
    await _scan("kept", results={"emails": [{"value": "kept@ex.com"}]})
    await db.maintain()
    assert marker.encode() in open(base, "rb").read()

    assert await db.delete_job("gone")
    await db.maintain()                       # folds the log back and truncates it
    assert marker.encode() not in open(base, "rb").read()
    assert os.path.getsize(base + "-wal") == 0
    assert (await db.get_job_by_url_id("kept"))["results"] == {"emails": [{"value": "kept@ex.com"}]}


def _in_the_file(path, word):
    # The index writes a word without the letters it shares with the one
    # before: its end is looked for.
    return word[2:].encode() in open(path, "rb").read()


async def _housekeeping():
    from services.background_tasks import cleanup_loop
    loop = asyncio.create_task(cleanup_loop())
    for _ in range(200):
        await asyncio.sleep(0.05)
        if await db.get_app_state("pages_merged") == (await db.get_app_state("pages_deleted") or "0"):
            break
    loop.cancel()
    await asyncio.gather(loop, return_exceptions=True)
    await db.maintain()


@pytest.mark.asyncio
async def test_the_words_of_deleted_pages_leave_the_file(base):
    """FTS5 only notes that a page is gone: its words stayed in the index, in
    their order, and in the backups, for weeks."""
    await _scan("kept")
    await db.index_scan_pages("kept", [("20200101000000", "http://ex.com/", "le registre de la restauration")])
    for name, days in (("gone", 7), ("expired", -1)):
        await _scan(name, days=days)
        await db.index_scan_pages(name, [("20200101000000", "http://ex.com/", f"dossier {name}dupontmartin")])
    await db.maintain()
    assert _in_the_file(base, "gonedupontmartin") and _in_the_file(base, "expireddupontmartin")
    assert await db.delete_job("gone")
    await _housekeeping()
    assert await _left() == ["kept"]
    assert not _in_the_file(base, "gonedupontmartin") and not _in_the_file(base, "expireddupontmartin")
    assert len(await db.search_scan_pages("kept", "registre restauration")) == 1
    await _fetch("INSERT INTO scan_pages_fts(scan_pages_fts) VALUES ('integrity-check')")
    # Nothing deleted since: the index is not written again.
    assert await db.merge_page_index() == 0


@pytest.mark.asyncio
async def test_the_words_an_earlier_version_left_go_too(base):
    await _scan("old")
    await db.index_scan_pages("old", _pages("dupontmartin"))
    assert await db.delete_job("old")
    conn = await db.get_db()
    await conn.execute("DELETE FROM app_state")        # it counted nothing
    await conn.commit()
    await conn.close()
    await db.maintain()
    assert _in_the_file(base, "dupontmartin")
    await _housekeeping()
    assert not _in_the_file(base, "dupontmartin")


@pytest.mark.asyncio
async def test_pages_deleted_during_the_merge_wait_for_the_next_one(base, monkeypatch):
    monkeypatch.setattr(db, "_WRITE_GAP", 0.3)
    for name in ("a", "b"):
        await _scan(name)
        await db.index_scan_pages(name, _pages(name + "dupontmartin"))
    assert await db.delete_job("a")
    merge = asyncio.create_task(db.merge_page_index())
    await asyncio.sleep(0.15)                          # between two steps
    assert not merge.done() and await db.delete_job("b")
    assert await merge > 0
    assert await db.merge_page_index() > 0
    assert await db.merge_page_index() == 0
    await db.maintain()
    assert not _in_the_file(base, "adupontmartin") and not _in_the_file(base, "bdupontmartin")


@pytest.mark.asyncio
async def test_a_scan_saved_during_the_merge_does_not_end_it(base, monkeypatch):
    """The segments it added were more numerous than those being merged, and
    too few to be merged themselves: nothing moved, which was read as nothing
    left, and the deleted words stayed until the next deletion."""
    rnd = random.Random(1)
    words = ["".join(rnd.choices("abcdefghijklm", k=7)) for _ in range(20000)]

    def _many(n):
        return [("20200101000000", f"http://ex.com/{i}", " ".join(rnd.choices(words, k=2000))) for i in range(n)]
    await db.index_scan_pages("kept", _many(300))
    await _scan("gone")
    await db.index_scan_pages("gone", _pages("zzdupontmartin"))
    await db.merge_page_index()
    assert await db.delete_job("gone")
    pause, pauses = asyncio.sleep, []

    async def _saved_in_between(seconds):
        pauses.append(seconds)
        if len(pauses) <= 2:
            await db.index_scan_pages(f"new{len(pauses)}", _many(2))
        await pause(0)
    monkeypatch.setattr(db.asyncio, "sleep", _saved_in_between)
    await db.merge_page_index()
    monkeypatch.setattr(db.asyncio, "sleep", pause)
    await db.maintain()
    assert not _in_the_file(base, "zzdupontmartin")


@pytest.mark.asyncio
async def test_a_merge_that_fails_leaves_the_rest_of_the_housekeeping(base, monkeypatch):
    from services import value_index
    from services.background_tasks import cleanup_loop
    done = asyncio.Event()

    async def _locked():
        raise sqlite3.OperationalError("database is locked")

    async def _catch_up():
        done.set()
    maintain, kept_up = db.maintain, []

    async def _maintain():
        kept_up.append(1)
        await maintain()
    monkeypatch.setattr(db, "merge_page_index", _locked)
    monkeypatch.setattr(db, "maintain", _maintain)
    monkeypatch.setattr(value_index, "catch_up", _catch_up)
    loop = asyncio.create_task(cleanup_loop())
    try:
        await asyncio.wait_for(done.wait(), 10)
    finally:
        loop.cancel()
        await asyncio.gather(loop, return_exceptions=True)
    assert kept_up == [1]


# --- pages: a scan touches its own only ----------------------------------------

@pytest.mark.asyncio
async def test_the_pages_of_a_scan_hold_one_run_of_rowids(base):
    assert await db.index_scan_pages("a", _pages("alpha", 3)) == 3
    assert await db.index_scan_pages("b", _pages("beta", 2)) == 2
    assert await _fetch("SELECT * FROM scan_pages_range ORDER BY url_id") == [("a", 1, 3), ("b", 4, 5)]
    # Indexed again: its old pages go, the new ones take a new run.
    assert await db.index_scan_pages("a", _pages("gamma", 4)) == 4
    assert await _fetch("SELECT * FROM scan_pages_range ORDER BY url_id") == [("a", 6, 9), ("b", 4, 5)]
    assert await db.search_scan_pages("a", "alpha") == []
    assert len(await db.search_scan_pages("a", "gamma")) == 4
    assert await _fetch("SELECT COUNT(*) FROM scan_pages_fts") == [(6,)]


@pytest.mark.asyncio
async def test_pages_without_text_are_not_indexed_and_leave_no_run(base):
    assert await db.index_scan_pages("empty", [("20200101000000", "http://ex.com/", "")]) == 0
    assert await _fetch("SELECT * FROM scan_pages_range") == []
    assert await db.search_scan_pages("empty", "anything") == []
    assert await db.index_scan_pages("none", []) == 0


@pytest.mark.asyncio
async def test_a_search_gives_what_the_unbounded_query_gave_in_the_same_order(base):
    import random
    rng = random.Random(7)
    words = ["contact", "about", "team", "paris", "lyon", "privacy", "login", "common"]
    for n in range(6):
        await db.index_scan_pages(f"scan{n}", [
            (f"20200101{i:06d}", f"http://ex.com/{n}/{i}",
             " ".join(rng.choice(words) for _ in range(rng.randint(5, 60))))
            for i in range(40)])
    for query in ("contact", "paris lyon", "comm", "privacy login team"):
        new = await db.search_scan_pages("scan3", query, limit=200)
        match = " ".join('"' + tok + '"' for tok in query.split()) + "*"
        old = await _fetch(
            """SELECT url, timestamp FROM scan_pages_fts
                WHERE url_id = ? AND scan_pages_fts MATCH ?
                ORDER BY bm25(scan_pages_fts) LIMIT 200""", "scan3", match)
        assert [(r["url"], r["timestamp"]) for r in new] == old
        assert new and all("/3/" in r["url"] for r in new)


@pytest.mark.asyncio
async def test_deleting_a_scan_removes_its_pages_and_nobody_else_s(base):
    for name in ("a", "b", "c"):
        await _scan(name)
        await db.index_scan_pages(name, _pages(name + "word"))
    assert await db.delete_job("b")
    assert await db.search_scan_pages("b", "bword") == []
    assert len(await db.search_scan_pages("a", "aword")) == 3
    assert len(await db.search_scan_pages("c", "cword")) == 3
    assert await _fetch("SELECT url_id FROM scan_pages_range ORDER BY url_id") == [("a",), ("c",)]
    assert await _fetch("SELECT DISTINCT url_id FROM scan_pages_fts ORDER BY url_id") == [("a",), ("c",)]


@pytest.mark.asyncio
async def test_the_hourly_cleanup_removes_the_pages_of_expired_and_vanished_scans(base):
    await _scan("live")
    await _scan("expired", days=-1)
    for name in ("live", "expired", "vanished"):      # "vanished" has no scan row at all
        await db.index_scan_pages(name, _pages(name))
    assert await db.delete_expired_jobs() == 1
    assert await _fetch("SELECT DISTINCT url_id FROM scan_pages_fts") == [("live",)]
    assert await _fetch("SELECT url_id FROM scan_pages_range") == [("live",)]
    assert len(await db.search_scan_pages("live", "live")) == 3


@pytest.mark.asyncio
async def test_the_other_writers_get_in_between_two_expired_scans(base):
    """All of them went in one transaction: past five seconds of it, a sign-in
    or the save of a scan failed with "database is locked"."""
    for n in range(4):
        await _scan(f"s{n}", days=-1)
        await db.index_scan_pages(f"s{n}", _pages(f"w{n}"))
    purge, seen = asyncio.create_task(db.delete_expired_jobs()), set()
    while not purge.done():
        await db.set_app_state("k", "v")
        seen.add(len(await _left()))
        await asyncio.sleep(0.01)
    assert await purge == 4
    assert {1, 2, 3} <= seen


@pytest.mark.asyncio
async def test_a_scan_given_more_time_during_the_purge_keeps_everything(base, monkeypatch):
    monkeypatch.setattr(db, "_WRITE_GAP", 0.5)
    for name in ("a", "b"):
        await _scan(name, days=-1)
        await db.index_scan_pages(name, _pages(name + "word"))
        await db.save_scan_urls(name, 1, b"list")
    purge = asyncio.create_task(db.delete_expired_jobs())
    while len(left := await _left()) == 2:
        await asyncio.sleep(0.01)
    conn = await db.get_db()
    await conn.execute("UPDATE jobs SET expires_at = ?", (db._iso(_now() + timedelta(days=7)),))
    await conn.commit()
    await conn.close()
    assert await purge == 1
    assert len(left) == 1 and await _left() == left
    assert len(await db.search_scan_pages(left[0], left[0] + "word")) == 3
    assert await db.get_scan_urls(left[0]) == b"list"


@pytest.mark.asyncio
async def test_a_scan_saved_during_the_purge_keeps_its_pages(base, monkeypatch):
    monkeypatch.setattr(db, "_WRITE_GAP", 0.5)
    for name in ("a", "b"):                           # indexed, and in jobs only when it ends
        await db.index_scan_pages(name, _pages(name + "word"))
    purge = asyncio.create_task(db.delete_expired_jobs())
    while len(left := await _fetch("SELECT url_id FROM scan_pages_range")) == 2:
        await asyncio.sleep(0.01)
    name = left[0][0]
    await _scan(name)
    assert await purge == 0
    assert len(await db.search_scan_pages(name, name + "word")) == 3


# --- reading a scan without its results ----------------------------------------

@pytest.mark.asyncio
async def test_the_head_of_a_scan_has_everything_but_the_results(base, monkeypatch):
    await _scan("s1", results={"emails": [{"value": "a@ex.com"}]})
    calls = []
    monkeypatch.setattr(db, "_row_to_job", lambda row: calls.append(1))
    head = await db.get_job_head("s1")
    assert head["domain"] == "ex.com" and head["status"] == "completed"
    assert head["meta"] == {"n": 1} and head["user_id"] is None
    assert "results" not in head and "client_ip" not in head
    raw = await db.get_job_raw("s1")
    assert raw["results"] == b'{"emails": [{"value": "a@ex.com"}]}'
    assert raw["captures"] is None          # the scan kept no list of them
    assert {k: v for k, v in raw.items() if k not in ("results", "captures")} == head
    assert await db.get_job_head("nope") is None and await db.get_job_raw("nope") is None
    assert calls == []                      # the results were never parsed


@pytest.mark.asyncio
async def test_a_scan_is_found_by_its_job_id(base):
    await _scan("by-job", job_id="job-123", results={"emails": [{"value": "a@ex.com"}]})
    found = await db.get_job_by_job_id("job-123")
    assert found["url_id"] == "by-job" and found["results"] == {"emails": [{"value": "a@ex.com"}]}
    assert await db.get_job_by_job_id("job-999") is None
    assert await db.get_job_by_job_id("") is None


# --- the listing goes past a hundred scans --------------------------------------

@pytest.mark.asyncio
async def test_the_listing_can_be_continued_and_narrowed(base):
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    for i in range(7):
        # Two scans share each second: the cursor must not skip or repeat one.
        await _scan(f"u{i}", domain=f"site{i}.example.com", created=start + timedelta(seconds=i // 2))
    seen, before, before_id = [], None, None
    for _ in range(10):
        page = await db.list_recent_scans(limit=3, before=before, before_id=before_id)
        seen += [row["url_id"] for row in page]
        if len(page) < 3:
            break
        before, before_id = page[-1]["created_at"], page[-1]["url_id"]
    assert seen == ["u6", "u5", "u4", "u3", "u2", "u1", "u0"]

    await _scan("pct", domain="100%_real.example.com")
    assert [r["url_id"] for r in await db.list_recent_scans(domain="site3")] == ["u3"]
    assert len(await db.list_recent_scans(domain="example")) == 8
    # % and _ are looked for as written, not as wildcards.
    assert [r["url_id"] for r in await db.list_recent_scans(domain="%_r")] == ["pct"]
    assert await db.list_recent_scans(domain="s_te") == []


def test_fts5_is_what_this_interpreter_s_sqlite_offers():
    conn = sqlite3.connect(":memory:")
    options = {row[0] for row in conn.execute("PRAGMA compile_options")}
    assert "ENABLE_FTS5" in options
