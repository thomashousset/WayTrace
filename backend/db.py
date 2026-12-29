# backend/db.py
"""SQLite database module ; schema creation and connection helpers."""
from __future__ import annotations

import asyncio
import json as _json
import re
import unicodedata
from datetime import datetime, timezone

import aiosqlite
from loguru import logger

SCHEMA_SQL = """
-- v1 collect/analyze pipeline tables (domains/snapshots/pages/findings/
-- crawl_state/backup_files) were removed with that dead pipeline. Migration
-- v6 drops them from any pre-existing database.

CREATE TABLE IF NOT EXISTS jobs (
    url_id TEXT PRIMARY KEY,
    domain TEXT NOT NULL,
    client_ip TEXT,
    status TEXT NOT NULL,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    completed_at TEXT,
    is_published INTEGER NOT NULL DEFAULT 0,
    published_at TEXT,
    meta TEXT,
    results TEXT
);
CREATE INDEX IF NOT EXISTS idx_jobs_published ON jobs(is_published, published_at);
CREATE INDEX IF NOT EXISTS idx_jobs_expires ON jobs(expires_at);
CREATE INDEX IF NOT EXISTS idx_jobs_client_ip ON jobs(client_ip);

-- Full-text index over the visible text of a scan's pages, so users can search
-- the archived CONTENT (not only the extracted pivots). Standalone FTS5 table:
-- it stores the text so snippet() can return highlighted excerpts. Keyed by the
-- scan's url_id (UNINDEXED, filtered alongside MATCH); rows are removed with the
-- scan (delete_job / delete_expired_jobs). remove_diacritics folds accents so
-- "societe" matches "société".
CREATE VIRTUAL TABLE IF NOT EXISTS scan_pages_fts USING fts5(
    text,
    url_id UNINDEXED,
    timestamp UNINDEXED,
    url UNINDEXED,
    tokenize = 'unicode61 remove_diacritics 2'
);

"""


# Ordered list of schema migrations. Each entry is (version, sql). The
# version is stored in SQLite's PRAGMA user_version so re-running init_db
# on an already-migrated database is a no-op. Migrations that may collide
# with a column already added out-of-band swallow OperationalError and
# still stamp the version.
MIGRATIONS: list[tuple[int, str]] = [
    (1, "ALTER TABLE pages ADD COLUMN response_headers TEXT"),
    # Auto-depth + truncation transparency: each crawl_state row carries
    # a coverage record so the UI can surface "sampled X of estimated Y"
    # and offer a thorough rescan when the automatic depth pick truncated.
    (2, """
        ALTER TABLE crawl_state ADD COLUMN auto_depth TEXT;
        ALTER TABLE crawl_state ADD COLUMN total_estimate INTEGER;
        ALTER TABLE crawl_state ADD COLUMN sampled_snapshots INTEGER;
        ALTER TABLE crawl_state ADD COLUMN truncated INTEGER DEFAULT 0;
        ALTER TABLE crawl_state ADD COLUMN truncation_reason TEXT;
    """),
    # v3: optional scan ownership (user_id stays NULL for anonymous scans).
    (3, """
        ALTER TABLE jobs ADD COLUMN user_id INTEGER;
        CREATE INDEX IF NOT EXISTS idx_jobs_user ON jobs(user_id);
    """),
    # v6 drops the dead v1 pipeline tables from any pre-existing database. On a
    # fresh database (which never created them) these are harmless no-ops.
    (6, """
        DROP TABLE IF EXISTS findings;
        DROP TABLE IF EXISTS backup_files;
        DROP TABLE IF EXISTS pages;
        DROP TABLE IF EXISTS snapshots;
        DROP TABLE IF EXISTS crawl_state;
        DROP TABLE IF EXISTS domains;
    """),
    # v7 restart-proof queue: queued/running jobs persist their submission
    # payload so a container restart re-enqueues them instead of losing them.
    # app_state is a tiny KV store (maintenance flag etc.).
    (7, """
        ALTER TABLE jobs ADD COLUMN job_id TEXT;
        ALTER TABLE jobs ADD COLUMN config_json TEXT;
        ALTER TABLE jobs ADD COLUMN selected_snapshots_json TEXT;
        ALTER TABLE jobs ADD COLUMN publish_on_complete INTEGER NOT NULL DEFAULT 0;
        ALTER TABLE jobs ADD COLUMN notify_email TEXT;
        CREATE TABLE IF NOT EXISTS app_state (
            key TEXT PRIMARY KEY,
            value TEXT
        );
    """),
    # v13 archive.org incident log, one row per ABNORMAL response (never per
    # request: the successes are already counted elsewhere and a row each would
    # bury the signal).
    #
    # It exists because the four failure families used to reach the circuit
    # breaker through a single call, record_failure(), and on the index path
    # through a single `except` clause. A 429 is a working service asking us to
    # slow down; a TCP refusal is a damaged IP reputation; repeated 503s are
    # their outage (measured 2026-09-07 at under 10 % of our own ceiling, from a
    # fresh IP). Three causes, three opposite corrections, one counter each.
    #
    # No url_id, no user_id, no client_ip, and its own retention: like
    # scan_activity it must outlive the scans so an incident in September can be
    # compared with one in July, which is impossible while the only record lives
    # in jobs.meta and dies with the purge.
    (13, """
        CREATE TABLE IF NOT EXISTS archive_events (
            id             INTEGER PRIMARY KEY AUTOINCREMENT,
            occurred_at    TEXT NOT NULL,
            endpoint       TEXT NOT NULL,
            kind           TEXT NOT NULL,
            http_status    INTEGER,
            retry_after    INTEGER,
            retry_after_raw TEXT,
            server_time_ms INTEGER,
            elapsed_ms     INTEGER,
            rate_at_event  REAL,
            domain         TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_archive_events_at ON archive_events(occurred_at);
        CREATE INDEX IF NOT EXISTS idx_archive_events_kind ON archive_events(kind, occurred_at);
    """),
    # How many times a queued/running job has been started. The restart
    # restore re-enqueues every in-flight job, so a scan that takes the
    # process down (out of memory, say) was started again on every boot of a
    # container set to restart, for as long as its row lived (14 days).
    (18, """
        ALTER TABLE jobs ADD COLUMN start_attempts INTEGER NOT NULL DEFAULT 0;
    """),
    # Numbered 21 and 22: 19 and 20 are the hosted service's, and a number
    # must mean the same change on every database that carries it.
    # Indexes for the lookups the application really makes on jobs, written
    # against the queries below and not against the columns:
    #   idx_jobs_domain   find_recent_scan_for_domain, find_public_demo_scan,
    #                     domain_has_jobs (domain, status, owner, newest first)
    #   idx_jobs_created  last_scan_created_at (MAX), list_recent_scans (ORDER BY)
    #   idx_jobs_job_id   get_job_by_job_id. job_id is stored after the results
    #                     blob in each row, so without an index that lookup read
    #                     every scan of the base in full.
    (21, """
        CREATE INDEX IF NOT EXISTS idx_jobs_domain ON jobs(domain, status, user_id, created_at);
        CREATE INDEX IF NOT EXISTS idx_jobs_created ON jobs(created_at);
        CREATE INDEX IF NOT EXISTS idx_jobs_job_id ON jobs(job_id);
    """),
    # Where each scan's pages sit in the full-text table. Its url_id column is
    # not indexed, so searching one scan, deleting one, and the hourly sweep
    # all went through the pages of every scan in the base. The pages of a
    # scan are inserted in one transaction, so they hold one run of rowids:
    # with that run written down, each of the three touches its own pages
    # only. The INSERT fills the table in for the scans already indexed.
    (22, """
        CREATE TABLE IF NOT EXISTS scan_pages_range (
            url_id      TEXT PRIMARY KEY,
            first_rowid INTEGER NOT NULL,
            last_rowid  INTEGER NOT NULL
        );
        INSERT OR IGNORE INTO scan_pages_range (url_id, first_rowid, last_rowid)
            SELECT url_id, MIN(rowid), MAX(rowid) FROM scan_pages_fts
             WHERE url_id IS NOT NULL GROUP BY url_id;
    """),
    # The URL inventory of each scan (services/url_inventory.py): one row per
    # scan, the whole inventory compressed in it. Not a row per address: it is
    # written once and never changed, it is always read whole (the listing
    # filters and sorts a few tens of thousands of entries in memory, the
    # comparison of two scans walks both, the exports stream all of it), and
    # compressed it weighed 15 to 35 bytes an address on the synthetic indexes
    # measured, where a table with the indexes its sort orders need would take
    # an estimated 400. Deleted with its scan
    # (delete_job) and swept with the expired ones (delete_expired_jobs).
    # Numbered 23: 19 and 20 are the hosted service's, 21 and 22 are taken.
    (23, """
        CREATE TABLE IF NOT EXISTS scan_urls (
            url_id     TEXT PRIMARY KEY,
            version    INTEGER NOT NULL,
            created_at TEXT NOT NULL,
            data       BLOB NOT NULL
        );
    """),
    # The archive a scan read: "wayback", "commoncrawl" or "both"
    # (services/sources.py). NULL on the scans saved before it existed, which
    # all read the Wayback Machine. The reuse guardrail matches on it: a
    # Common Crawl scan is not handed back to someone asking for a Wayback
    # one, nor the reverse. The fork that brought Common Crawl numbered this
    # change 14, a number this tree had long used: on a base already past it
    # the column was never created and every finished scan failed to save.
    (24, """
        ALTER TABLE jobs ADD COLUMN source TEXT;
    """),
    # The favicons a scan downloaded to hash them (services/favicon_hash.py),
    # kept so the report shows them from this server: the page used to load
    # each one from web.archive.org, and every reader of a report told
    # archive.org who they were and which domain they were looking at. A
    # few rows per scan, 16 at most, each a raster image checked by its first
    # bytes; the finding names its row by "image". Deleted with its scan
    # (delete_job) and swept with the expired ones (delete_expired_jobs).
    (25, """
        CREATE TABLE IF NOT EXISTS scan_favicons (
            url_id       TEXT NOT NULL,
            n            INTEGER NOT NULL,
            content_type TEXT NOT NULL,
            data         BLOB NOT NULL,
            PRIMARY KEY (url_id, n)
        );
    """),
    # The captures a scan read, in date order: what the "pages" of its
    # findings number (services/extractor/captures.py). One row per scan, the
    # list compressed in it, and not a column of jobs: the listings of scans
    # read that table and have no use for it. Written in the same transaction
    # as the results, deleted with the scan (delete_job) and swept with the
    # expired ones (delete_expired_jobs). A scan saved before has no row.
    (26, """
        CREATE TABLE IF NOT EXISTS scan_captures (
            url_id TEXT PRIMARY KEY,
            data   BLOB NOT NULL
        );
    """),
    # The archived pages each scan may read from, or leave in, the page cache
    # (services/page_cache.py): a page stays on disk as long as one scan of
    # this table that is still stored names it. The key is a hash of the
    # capture's address, so the table lists no address. Empty unless
    # PAGE_CACHE_ENABLED. Deleted with its scan (delete_job) and swept with the
    # expired ones (delete_expired_jobs).
    (27, """
        CREATE TABLE IF NOT EXISTS scan_kept_pages (
            key    BLOB NOT NULL,
            url_id TEXT NOT NULL,
            PRIMARY KEY (key, url_id)
        ) WITHOUT ROWID;
        CREATE INDEX IF NOT EXISTS idx_scan_kept_pages_scan ON scan_kept_pages(url_id);
    """),
    # The values of each scan that name somebody or something, for a report to
    # say which of them the other scans have (services/value_index.py). The
    # rows of a scan are kept together, under a number of its own rather than
    # its url_id, which would be written twice in each of its thousands of
    # rows. The index holds all that a search compares. No owner here: it is
    # read in jobs. A secret is there by its fingerprint only. Filled by the
    # scans to come, and by value_index.catch_up for those already stored: the
    # migration itself reads none, so that a large base starts at once.
    # Deleted with its scan (delete_job) and swept with the expired ones
    # (delete_expired_jobs).
    (28, """
        CREATE TABLE IF NOT EXISTS scan_index (
            id       INTEGER PRIMARY KEY,
            url_id   TEXT NOT NULL UNIQUE,
            version  INTEGER NOT NULL,
            kept     INTEGER NOT NULL,
            left_out INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS scan_values (
            scan        INTEGER NOT NULL,
            n           INTEGER NOT NULL,
            kind        TEXT NOT NULL,
            norm        TEXT NOT NULL,
            category    TEXT NOT NULL,
            at          INTEGER NOT NULL,
            shown       TEXT,
            first_seen  TEXT,
            last_seen   TEXT,
            presence    TEXT,
            presence_at TEXT,
            PRIMARY KEY (scan, n)
        ) WITHOUT ROWID;
        CREATE INDEX IF NOT EXISTS idx_scan_values_norm ON scan_values(norm, kind);
    """),
]

# Migrations whose OperationalError is expected and safe to swallow. v1/v2 ALTER
# the v1 tables (pages/crawl_state), which no longer exist in the schema, so on a
# fresh database they raise "no such table" and are simply skipped; v6 then drops
# the tables from any pre-existing database.
_LEGACY_ADHOC_MIGRATIONS: set[int] = {1, 2}

# Migrations that must be idempotent: run each statement on its own and tolerate
# a re-application (SQLite has no ALTER TABLE ADD COLUMN IF NOT EXISTS, so a
# crash between two of v7's ALTERs and the version bump would otherwise raise
# "duplicate column name" on the next boot and crash-loop the app). Statements
# here are only forgiven for the "already applied" errors below, never for a
# genuine failure.
_IDEMPOTENT_MIGRATIONS: set[int] = {7, 13, 18, 21, 22, 23, 24, 25, 26, 27, 28}
_ALREADY_APPLIED = ("duplicate column name", "already exists")

_db_path: str | None = None

# One connection kept open for as long as the process lives, and used for
# nothing. Every call below opens its own connection and closes it, and in WAL
# mode closing the LAST connection to a database checkpoints the whole log and
# syncs it to disk: with nothing else open, every single write paid for that
# (6.7 ms a write measured, against 0.1 ms on a connection that stays). While
# this one is open no close is the last one; the log is still checkpointed by
# SQLite as it grows and truncated every hour by maintain().
_anchor: aiosqlite.Connection | None = None


async def _hold_anchor(path: str) -> None:
    global _anchor
    previous, _anchor = _anchor, None
    if previous is not None:
        try:
            await previous.close()
        except Exception as exc:
            logger.debug("previous anchor connection not closed: {}", exc)
    try:
        conn = await _connect(path)
        # A read, so the connection really holds the database open.
        await (await conn.execute("PRAGMA user_version")).fetchone()
        _anchor = conn
    except Exception as exc:
        # Without it everything works as before, only slower.
        logger.debug("no anchor connection: {}", exc)


async def _get_user_version(db: aiosqlite.Connection) -> int:
    cursor = await db.execute("PRAGMA user_version")
    row = await cursor.fetchone()
    return int(row[0]) if row and row[0] is not None else 0


async def _set_user_version(db: aiosqlite.Connection, version: int) -> None:
    await db.execute(f"PRAGMA user_version = {int(version)}")


async def _apply_idempotent_migration(db: aiosqlite.Connection, version: int, sql: str) -> None:
    """Run a migration statement-by-statement, skipping any statement that has
    already been applied (see _ALREADY_APPLIED). Lets a half-applied migration
    from a crashed deploy finish cleanly on the next boot instead of crashing."""
    for stmt in (s.strip() for s in sql.split(";")):
        if not stmt:
            continue
        try:
            await db.execute(stmt)
        except aiosqlite.OperationalError as exc:
            if any(marker in str(exc).lower() for marker in _ALREADY_APPLIED):
                logger.debug("Migration v{} statement already applied: {}", version, exc)
            else:
                raise
    logger.info("Applied schema migration v{} (idempotent)", version)


async def _apply_migrations(db: aiosqlite.Connection) -> None:
    current = await _get_user_version(db)
    for version, sql in MIGRATIONS:
        if version <= current:
            continue
        if version in _IDEMPOTENT_MIGRATIONS:
            await _apply_idempotent_migration(db, version, sql)
            await _set_user_version(db, version)
            continue
        try:
            await db.executescript(sql)
            logger.info("Applied schema migration v{}", version)
        except aiosqlite.OperationalError as exc:
            if version in _LEGACY_ADHOC_MIGRATIONS:
                logger.debug(
                    "Migration v{} raised OperationalError ({}); "
                    "treating as already-applied by legacy startup hook",
                    version, exc,
                )
            else:
                raise
        await _set_user_version(db, version)


async def init_db(db_path: str) -> None:
    """Create all tables if they don't exist, then apply pending migrations."""
    global _db_path
    _db_path = db_path
    async with _connect(db_path) as db:
        await db.executescript(SCHEMA_SQL)
        await db.execute("PRAGMA journal_mode=WAL")
        await db.execute("PRAGMA foreign_keys=ON")
        await db.execute("PRAGMA secure_delete=ON")      # see get_db
        await _apply_migrations(db)
        await _range_pages_of_older_versions(db)
        await db.commit()
    await _hold_anchor(db_path)
    logger.info("Database initialized at {}", db_path)


async def _range_pages_of_older_versions(db: aiosqlite.Connection) -> None:
    """Write down the run of rowids of pages indexed by a version that kept
    none (scan_pages_range, migration 22).

    Migration 22 does it once. Back on 2.4.1 and up again, user_version
    stays at 22 or more, so the scans indexed in between never got their
    range: deleting one, or its expiry, left its page text in the base,
    which secure_delete is there to prevent. Such pages can only come after
    the last range written down, so only they are looked at: two lookups on
    rowids when there is nothing to do."""
    try:
        cur = await db.execute("SELECT COALESCE(MAX(id), 0) FROM scan_pages_fts_content")
    except aiosqlite.OperationalError:
        return
    last_page = int((await cur.fetchone())[0])
    cur = await db.execute("SELECT COALESCE(MAX(last_rowid), 0) FROM scan_pages_range")
    last_known = int((await cur.fetchone())[0])
    if last_page <= last_known:
        return
    await db.execute(
        "INSERT OR IGNORE INTO scan_pages_range (url_id, first_rowid, last_rowid)"
        " SELECT url_id, MIN(rowid), MAX(rowid) FROM scan_pages_fts"
        " WHERE rowid > ? AND url_id IS NOT NULL GROUP BY url_id", (last_known,))


def _connect(path: str) -> aiosqlite.Connection:
    """aiosqlite.connect with a DAEMON worker thread.

    Each aiosqlite connection runs a non-daemon thread blocked on a queue. If
    the owning coroutine is abandoned mid-close (event loop shutting down, task
    cancelled during cleanup), that thread waits forever and blocks interpreter
    exit - a hung `docker stop` in prod, a hung pytest run in dev. Daemonizing
    is safe: WAL-mode SQLite is crash-consistent, so a write cut at hard exit
    is no worse than a SIGKILL.

    The daemon flag is a best-effort optimisation reached through aiosqlite's
    private `_thread` attribute; if a future aiosqlite version renames or drops
    it, we degrade to the (non-daemon) default rather than break every DB call.
    """
    conn = aiosqlite.connect(path)
    try:
        conn._thread.daemon = True   # before the first await starts the thread
    except AttributeError:
        logger.debug("aiosqlite worker thread not daemonizable on this version")
    return conn


async def get_db(db_path: str | None = None) -> aiosqlite.Connection:
    """Get a new database connection. Caller must close it."""
    path = db_path or _db_path
    if path is None:
        raise RuntimeError("Database not initialized ; call init_db first")
    db = await _connect(path)
    db.row_factory = aiosqlite.Row
    await db.execute("PRAGMA foreign_keys=ON")
    # Wait for a lock instead of failing instantly: with several scans persisting
    # concurrently plus the hourly cleanup, a bare connection would raise
    # "database is locked". NORMAL sync is safe under WAL and cuts fsyncs.
    await db.execute("PRAGMA busy_timeout=5000")
    await db.execute("PRAGMA synchronous=NORMAL")
    # Deleted content is overwritten with zeros. Without it the pages a
    # deleted scan occupied kept its results (addresses, keys, names) in the
    # file, and in every copy of the file, until something else was written
    # there: "deleted" was only true for the application.
    await db.execute("PRAGMA secure_delete=ON")
    return db


async def _base_of(url_id: str) -> aiosqlite.Connection:
    """Where a scan is read: the sample report has a base of its own, in memory
    (services/demo.py), and no other function of this module knows of it.
    Caller must close it."""
    from services import demo
    return (await demo.connect() if demo.is_demo(url_id) else None) or await get_db()


async def maintain() -> None:
    """Periodic SQLite hygiene: let the planner refresh its stats and truncate
    the WAL so it doesn't grow without bound. Cheap; safe to call on a schedule.
    """
    db = await get_db()
    try:
        await db.execute("PRAGMA optimize")
        await db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        await db.commit()
    finally:
        await db.close()


# ---------------------------------------------------------------------------
# v2 jobs persistence (retention window, public lookup by url_id)
# ---------------------------------------------------------------------------

def _iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _row_to_job(row) -> dict:
    return {
        "url_id": row["url_id"],
        "domain": row["domain"],
        "client_ip": row["client_ip"],
        "status": row["status"],
        "created_at": row["created_at"],
        "expires_at": row["expires_at"],
        "completed_at": row["completed_at"],
        "is_published": row["is_published"],
        "published_at": row["published_at"],
        "meta": _json.loads(row["meta"]) if row["meta"] else None,
        "results": _json.loads(row["results"]) if row["results"] else None,
        "user_id": row["user_id"] if "user_id" in row.keys() else None,
    }


async def save_job(
    *,
    url_id: str,
    domain: str,
    client_ip: str | None,
    created_at: datetime,
    expires_at: datetime,
    status: str,
    meta: dict | None,
    results: dict | None,
    completed_at: datetime | None = None,
    user_id: int | None = None,
    source: str | None = None,
    captures: bytes | None = None,
) -> None:
    """Insert or update a job row, preserving is_published/published_at on update.
    `source` is the archive the scan read (None keeps what the row holds).
    `captures` is the packed table the "pages" of the results number: saved
    with them or not at all, since either means nothing without the other."""
    db = await get_db()
    try:
        await db.execute(
            """INSERT INTO jobs
                 (url_id, domain, client_ip, status, created_at, expires_at,
                  completed_at, is_published, published_at, meta, results, user_id, source)
               VALUES (?, ?, ?, ?, ?, ?, ?, 0, NULL, ?, ?, ?, ?)
               ON CONFLICT(url_id) DO UPDATE SET
                 domain = excluded.domain,
                 client_ip = excluded.client_ip,
                 status = excluded.status,
                 created_at = excluded.created_at,
                 expires_at = excluded.expires_at,
                 completed_at = excluded.completed_at,
                 meta = excluded.meta,
                 results = excluded.results,
                 user_id = COALESCE(excluded.user_id, jobs.user_id),
                 source = COALESCE(excluded.source, jobs.source)
               """,
            (
                url_id, domain, client_ip, status,
                _iso(created_at), _iso(expires_at), _iso(completed_at),
                _json.dumps(meta) if meta is not None else None,
                _json.dumps(results) if results is not None else None,
                user_id, source,
            ),
        )
        if captures is not None:
            await db.execute(
                "INSERT OR REPLACE INTO scan_captures (url_id, data) VALUES (?, ?)", (url_id, captures))
        await db.commit()
    finally:
        await db.close()


async def last_scan_created_at() -> str | None:
    """When the most recent scan was submitted, ISO, or None on an empty base.

    Any status: a scan that is still running is the freshest sign of life there
    is, and waiting for it to finish would make the homepage claim the service
    is idler than it is.

    No time window. If the last scan is forty days old the honest answer is
    "forty days ago", not "none": the caller is reporting freshness, and hiding
    an old timestamp behind a cutoff would be the same flattery as the weekly
    counter this replaced.
    """
    db = await get_db()
    try:
        cur = await db.execute(
            f"SELECT created_at FROM jobs WHERE NOT {IMPORTED} ORDER BY created_at DESC LIMIT 1")
        row = await cur.fetchone()
        return row[0] if row and row[0] else None
    finally:
        await db.close()


async def get_app_state(key: str) -> str | None:
    """Read a value from the tiny app_state KV table (maintenance flag etc.)."""
    db = await get_db()
    try:
        cur = await db.execute("SELECT value FROM app_state WHERE key = ?", (key,))
        row = await cur.fetchone()
        return row["value"] if row else None
    finally:
        await db.close()


async def set_app_state(key: str, value: str) -> None:
    db = await get_db()
    try:
        await db.execute(
            "INSERT INTO app_state (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )
        await db.commit()
    finally:
        await db.close()


async def save_queued_job(
    *,
    url_id: str,
    job_id: str,
    domain: str,
    client_ip: str | None,
    created_at: datetime,
    expires_at: datetime,
    user_id: int | None,
    config_json: str | None,
    selected_snapshots_json: str | None,
    publish_on_complete: bool,
    notify_email: str | None,
) -> None:
    """Persist a job at submission time (status 'queued') with its full
    payload, so a restart can rebuild the in-memory queue. The final
    save_job upsert overwrites status/meta/results when the scan ends."""
    db = await get_db()
    try:
        await db.execute(
            """INSERT INTO jobs
                 (url_id, job_id, domain, client_ip, status, created_at, expires_at,
                  is_published, meta, results, user_id, config_json,
                  selected_snapshots_json, publish_on_complete, notify_email)
               VALUES (?, ?, ?, ?, 'queued', ?, ?, 0, NULL, NULL, ?, ?, ?, ?, ?)
               ON CONFLICT(url_id) DO UPDATE SET
                 job_id = excluded.job_id,
                 status = 'queued',
                 config_json = excluded.config_json,
                 selected_snapshots_json = excluded.selected_snapshots_json,
                 publish_on_complete = excluded.publish_on_complete,
                 notify_email = excluded.notify_email
               """,
            (
                url_id, job_id, domain, client_ip,
                _iso(created_at), _iso(expires_at), user_id,
                config_json, selected_snapshots_json,
                1 if publish_on_complete else 0, notify_email,
            ),
        )
        await db.commit()
    finally:
        await db.close()


async def update_job_queue_status(url_id: str, status: str) -> None:
    """Best-effort status mirror (queued -> running) for the restart restore.
    Moving to running also counts one start (see restore_pending_jobs)."""
    db = await get_db()
    try:
        await db.execute(
            "UPDATE jobs SET status = ?, "
            "start_attempts = start_attempts + (CASE WHEN ? = 'running' THEN 1 ELSE 0 END) "
            "WHERE url_id = ?", (status, status, url_id))
        await db.commit()
    finally:
        await db.close()


async def fail_job_row(url_id: str, code: str) -> None:
    """Mark a persisted queued/running job failed with a reason code, the
    shape _failure_meta gives a scan that failed while running, so the page
    explains it instead of showing a scan stuck in flight."""
    meta = {"error": code,
            "failed_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
    db = await get_db()
    try:
        await db.execute(
            "UPDATE jobs SET status = 'failed', meta = ?, completed_at = ? WHERE url_id = ?",
            (_json.dumps(meta), _iso(datetime.now(timezone.utc)), url_id))
        await db.commit()
    finally:
        await db.close()


async def load_resumable_jobs() -> list[dict]:
    """Queued/running jobs from before a restart, oldest first."""
    db = await get_db()
    try:
        now = _iso(datetime.now(timezone.utc))
        cur = await db.execute(
            """SELECT url_id, job_id, domain, client_ip, created_at, user_id,
                      config_json, selected_snapshots_json, publish_on_complete,
                      notify_email, start_attempts
                 FROM jobs
                WHERE status IN ('queued', 'running')
                  AND job_id IS NOT NULL
                  AND expires_at > ?
                ORDER BY created_at ASC""",
            (now,),
        )
        return [dict(r) for r in await cur.fetchall()]
    finally:
        await db.close()


async def get_job_by_url_id(url_id: str) -> dict | None:
    db = await _base_of(url_id)
    try:
        cur = await db.execute("SELECT * FROM jobs WHERE url_id = ?", (url_id,))
        row = await cur.fetchone()
        return _row_to_job(row) if row else None
    finally:
        await db.close()


# A scan read from a file and not made here (services/scan_archive.py): its
# meta says so. It is read, searched and compared like the others. It never
# passes for one this instance ran: whoever wrote the file wrote its findings.
IMPORTED = "(CASE WHEN json_valid(meta) THEN json_extract(meta, '$.imported') IS NOT NULL ELSE 0 END)"


# Every column of a scan but its results, the only large one.
_HEAD_COLUMNS = ("url_id, domain, status, created_at, expires_at, completed_at, "
                 "is_published, published_at, meta, user_id")


def _row_to_head(row) -> dict:
    head = {key: row[key] for key in (
        "url_id", "domain", "status", "created_at", "expires_at", "completed_at",
        "is_published", "published_at", "user_id")}
    head["meta"] = _json.loads(row["meta"]) if row["meta"] else None
    return head


async def get_job_head(url_id: str) -> dict | None:
    """A stored scan without its results: what is needed to know that it
    exists, whose it is, whether it has expired and what its meta says.

    The search, the deletion and the exports used get_job_by_url_id for that,
    which reads and parses the whole results (several MB) to look at two
    fields; the search did it on every keystroke."""
    db = await _base_of(url_id)
    try:
        cur = await db.execute(f"SELECT {_HEAD_COLUMNS} FROM jobs WHERE url_id = ?", (url_id,))
        row = await cur.fetchone()
        return _row_to_head(row) if row else None
    finally:
        await db.close()


async def get_job_raw(url_id: str) -> dict | None:
    """A stored scan as get_job_head gives it, plus `results` as the JSON text
    it is stored as, in bytes and not parsed (None when there is none), and
    `captures`, the packed table of the captures it read (captures.table_json
    reads it; None on a scan saved before it was kept).

    For the callers that hand the results on as they are, or read them in a
    thread: parsing them here costs the event loop 25 ms for 6 MB, and
    serialising them again five times that."""
    db = await _base_of(url_id)
    try:
        cur = await db.execute(
            f"SELECT {_HEAD_COLUMNS}, CAST(results AS BLOB) AS results,"
            " (SELECT data FROM scan_captures c WHERE c.url_id = jobs.url_id) AS captures"
            " FROM jobs WHERE url_id = ?",
            (url_id,))
        row = await cur.fetchone()
        if row is None:
            return None
        raw = _row_to_head(row)
        raw["results"] = bytes(row["results"]) if row["results"] is not None else None
        raw["captures"] = bytes(row["captures"]) if row["captures"] is not None else None
        return raw
    finally:
        await db.close()


async def get_scan_categories(url_id: str) -> list[str] | None:
    """The categories a scan was launched with, for one that did not record
    those it searched (services/scan_scope.py). None when its launch named
    none, which left them to the settings of the instance that day."""
    db = await _base_of(url_id)
    try:
        cur = await db.execute("SELECT config_json FROM jobs WHERE url_id = ?", (url_id,))
        row = await cur.fetchone()
    finally:
        await db.close()
    try:
        asked = (_json.loads(row["config_json"]) if row and row["config_json"] else {}).get("categories")
    except (ValueError, AttributeError):
        return None
    return [c for c in asked if isinstance(c, str)] if isinstance(asked, list) and asked else None


async def get_job_by_job_id(job_id: str) -> dict | None:
    """A saved job by the id its submitter was handed (ScanCreateResponse.job_id).

    The row is keyed by url_id; job_id is written at submission (see
    save_queued_job) and kept by the final save. It is what /api/jobs/{id}
    and its event stream are addressed by, and what lets them answer once
    the job has left the in-memory queue."""
    if not job_id:
        return None
    db = await get_db()
    try:
        cur = await db.execute("SELECT * FROM jobs WHERE job_id = ?", (job_id,))
        row = await cur.fetchone()
        return _row_to_job(row) if row else None
    finally:
        await db.close()


async def delete_job(url_id: str) -> bool:
    """Hard-delete a single job row by url_id. Returns True if a row was removed.

    The jobs table is self-contained (findings live in the row's JSON
    ``results`` column), so a single DELETE fully removes the scan. Also drops
    the scan's full-text page index, which lives in its own table.
    """
    db = await get_db()
    try:
        cur = await db.execute("DELETE FROM jobs WHERE url_id = ?", (url_id,))
        await _delete_scan_content(db, url_id)
        await db.commit()
        removed = cur.rowcount > 0
    finally:
        await db.close()
    # The pages on disk that only this scan had read go with it.
    from services import page_cache
    await page_cache.sweep()
    return removed


async def _delete_scan_content(db: aiosqlite.Connection, url_id: str) -> None:
    """What a scan has outside its row of jobs, inside the caller's
    transaction."""
    await _delete_scan_pages(db, url_id)
    await db.execute("DELETE FROM scan_urls WHERE url_id = ?", (url_id,))
    await db.execute("DELETE FROM scan_favicons WHERE url_id = ?", (url_id,))
    await db.execute("DELETE FROM scan_captures WHERE url_id = ?", (url_id,))
    await db.execute("DELETE FROM scan_kept_pages WHERE url_id = ?", (url_id,))
    await delete_scan_values(db, url_id)


# How many times pages were deleted, and what that number was when their words
# were last removed from the index. Two numbers and not a flag: pages deleted
# while the index is being merged wait for the next time.
_PAGES_DELETED = "pages_deleted"
_PAGES_MERGED = "pages_merged"


async def _delete_scan_pages(db: aiosqlite.Connection, url_id: str) -> None:
    """Remove a scan's pages from the full-text table, inside the caller's
    transaction. Through the run of rowids written down for it
    (scan_pages_range): `WHERE url_id = ?` alone reads the pages of every scan
    in the base, the column not being indexed."""
    cur = await db.execute(
        "SELECT first_rowid, last_rowid FROM scan_pages_range WHERE url_id = ?", (url_id,))
    span = await cur.fetchone()
    if span is None:
        return
    await db.execute(
        "DELETE FROM scan_pages_fts WHERE rowid BETWEEN ? AND ? AND url_id = ?",
        (span[0], span[1], url_id))
    await db.execute("DELETE FROM scan_pages_range WHERE url_id = ?", (url_id,))
    # Its words are still in the index, for merge_page_index to remove.
    await db.execute(
        "INSERT INTO app_state (key, value) VALUES (?, '1') "
        "ON CONFLICT(key) DO UPDATE SET value = value + 1", (_PAGES_DELETED,))


async def merge_page_index() -> int:
    """Remove the words of the deleted pages from the full-text index. Returns
    the number of steps it took, 0 when no page was deleted since the last time.

    To delete a page, FTS5 only writes that it is gone: its words stay in the
    file in their order, in the backups too, until the part of the index they
    are in is merged with another, weeks later on a base of 80 scans. The
    whole index is merged here, a little at a time: a step holds the write
    lock a fraction of a second, and one interrupted goes on the next time.
    The option of FTS5 that does it at once ("secure-delete") holds it for
    several seconds for each scan deleted."""
    deleted = await get_app_state(_PAGES_DELETED) or "0"
    if await get_app_state(_PAGES_MERGED) == deleted:
        return 0
    steps = 0
    db = await get_db()
    try:
        while True:
            before = db.total_changes
            # Negative at every step: the whole index is put in one merge, or
            # that merge goes on. Positive, a scan saved in between ends it:
            # its segments are looked at first, and are too few to be merged.
            await db.execute("INSERT INTO scan_pages_fts(scan_pages_fts, rank) VALUES ('merge', -256)")
            await db.commit()
            steps += 1
            if db.total_changes - before < 2:       # nothing was left to merge
                break
            await asyncio.sleep(_WRITE_GAP)
    finally:
        await db.close()
    await set_app_state(_PAGES_MERGED, deleted)
    return steps


async def delete_scan_values(db: aiosqlite.Connection, url_id: str) -> None:
    """Remove a scan from the index of the values the scans share, inside the
    caller's transaction (services/value_index.py)."""
    await db.execute("DELETE FROM scan_values WHERE scan IN (SELECT id FROM scan_index WHERE url_id = ?)", (url_id,))
    await db.execute("DELETE FROM scan_index WHERE url_id = ?", (url_id,))


async def save_scan_urls(url_id: str, version: int, data: bytes) -> None:
    """Store (or replace) the URL inventory of a scan, compressed as
    url_inventory.pack writes it."""
    db = await get_db()
    try:
        await db.execute(
            "INSERT OR REPLACE INTO scan_urls (url_id, version, created_at, data) VALUES (?, ?, ?, ?)",
            (url_id, int(version), _iso(datetime.now(timezone.utc)), data))
        await db.commit()
    finally:
        await db.close()


async def get_scan_urls(url_id: str) -> bytes | None:
    """The stored URL inventory of a scan, compressed, or None."""
    db = await _base_of(url_id)
    try:
        cur = await db.execute("SELECT data FROM scan_urls WHERE url_id = ?", (url_id,))
        row = await cur.fetchone()
        return bytes(row[0]) if row and row[0] is not None else None
    finally:
        await db.close()


async def save_scan_favicons(url_id: str, icons: list[tuple[int, str, bytes]]) -> None:
    """Store the favicons of a scan, [(n, content type, bytes)], in place of
    any it had (a scan run again after a restart writes them again)."""
    db = await get_db()
    try:
        await db.execute("DELETE FROM scan_favicons WHERE url_id = ?", (url_id,))
        await db.executemany(
            "INSERT INTO scan_favicons (url_id, n, content_type, data) VALUES (?, ?, ?, ?)",
            [(url_id, int(n), str(kind), bytes(data)) for n, kind, data in icons])
        await db.commit()
    finally:
        await db.close()


async def get_scan_favicon(url_id: str, n: int) -> tuple[str, bytes] | None:
    """One stored favicon of a scan: (content type, bytes), or None."""
    db = await _base_of(url_id)
    try:
        cur = await db.execute(
            "SELECT content_type, data FROM scan_favicons WHERE url_id = ? AND n = ?", (url_id, int(n)))
        row = await cur.fetchone()
        return (str(row[0]), bytes(row[1])) if row and row[1] is not None else None
    finally:
        await db.close()


async def get_scan_favicons(url_id: str) -> dict[int, tuple[str, bytes]]:
    """Every stored favicon of a scan, by number: what the HTML export embeds."""
    db = await _base_of(url_id)
    try:
        cur = await db.execute(
            "SELECT n, content_type, data FROM scan_favicons WHERE url_id = ? ORDER BY n", (url_id,))
        return {int(n): (str(kind), bytes(data)) for n, kind, data in await cur.fetchall()
                if data is not None}
    finally:
        await db.close()


async def justify_pages(url_id: str, keys: list[bytes]) -> None:
    """This scan may read these pages from the page cache, or leave them
    there: none is deleted for want of a reason while the scan is stored."""
    db = await get_db()
    try:
        await db.executemany("INSERT OR IGNORE INTO scan_kept_pages (key, url_id) VALUES (?, ?)",
                             [(key, url_id) for key in keys])
        await db.commit()
    finally:
        await db.close()


async def pages_justified(keys: list[bytes]) -> set[bytes]:
    """Those of these pages that a stored scan justifies. Asked of the scans
    themselves, so that one removed in any other way than delete_job counts
    as gone."""
    found: set[bytes] = set()
    db = await get_db()
    try:
        for start in range(0, len(keys), 500):
            some = keys[start:start + 500]
            cur = await db.execute(
                "SELECT DISTINCT p.key FROM scan_kept_pages p JOIN jobs j ON j.url_id = p.url_id"
                f" WHERE p.key IN ({','.join('?' * len(some))})", some)
            found.update(bytes(row[0]) for row in await cur.fetchall())
        return found
    finally:
        await db.close()


async def forget_kept_pages() -> None:
    """The page cache was switched off and emptied: what named its pages goes."""
    db = await get_db()
    try:
        await db.execute("DELETE FROM scan_kept_pages")
        await db.commit()
    finally:
        await db.close()


async def list_domain_scans(domain: str, owner_id: int | None, limit: int = 50) -> list[dict]:
    """The OWNER's completed, non-expired scans of a domain, newest first,
    each with its meta and whether it has a URL inventory.

    Scoped exactly like find_recent_scan_for_domain, and for the same reason:
    owner_id=None is the anonymous owner (the self-hosted build, where every
    scan is unowned), never "any owner". The listing it serves lets a reader
    pick a second scan to compare a report with; it must not show anyone a
    scan the "already scanned" guardrail would not hand them."""
    if not domain:
        return []
    limit = max(1, min(int(limit), 100))
    db = await get_db()
    try:
        now = _iso(datetime.now(timezone.utc))
        sql = ("SELECT j.url_id, j.domain, j.created_at, j.completed_at, j.meta,"
               " EXISTS(SELECT 1 FROM scan_urls u WHERE u.url_id = j.url_id) AS has_urls"
               " FROM jobs j WHERE j.domain = ? AND j.status = 'completed' AND j.expires_at > ?")
        params: list = [domain, now]
        if owner_id is None:
            sql += " AND j.user_id IS NULL"
        else:
            sql += " AND j.user_id = ?"
            params.append(owner_id)
        sql += " ORDER BY j.created_at DESC, j.url_id DESC LIMIT ?"
        params.append(limit)
        cur = await db.execute(sql, params)
        rows = []
        for r in await cur.fetchall():
            rows.append({"url_id": r["url_id"], "domain": r["domain"],
                         "created_at": r["created_at"], "completed_at": r["completed_at"],
                         "meta": _json.loads(r["meta"]) if r["meta"] else {},
                         "has_urls": bool(r["has_urls"])})
        return rows
    finally:
        await db.close()


async def domain_has_jobs(domain: str) -> bool:
    """True while at least one scan of this domain is stored, in any state."""
    if not domain:
        return False
    db = await get_db()
    try:
        cur = await db.execute("SELECT 1 FROM jobs WHERE domain = ? LIMIT 1", (domain,))
        return await cur.fetchone() is not None
    finally:
        await db.close()


# Cap the text stored per page and the number of pages indexed per scan so the
# full-text index stays bounded (visible text, not raw HTML). ~40 KB x 600 pages
# is a few MB per scan, purged on the retention window.
FTS_MAX_CHARS_PER_PAGE = 40_000
FTS_MAX_PAGES = 600

# What one search may ask of that index, which looks every word up in the pages
# of all the scans before the search is bounded to one. On a base of 80 scans,
# a word takes 40 ms, the start of a word 80 ms for three letters and 1.8 s for
# one, and a word given again multiplies the rest: 20 s of CPU for 32 times the
# same, over eight minutes for 3,000. 40 different words, enough for a sentence
# copied from a page, take 0.4 s when they are the commonest of the base.
FTS_MAX_QUERY_CHARS = 500
FTS_MAX_QUERY_WORDS = 40
FTS_MIN_PREFIX = 3
# A word as the index cuts them: letters and digits.
_FTS_WORD_RE = re.compile(r"[^\W_]+")
# Scripts written without spaces between words: Thai, Lao, Myanmar, Khmer,
# kana, ideographs, half-width katakana. The index takes a whole run of them
# for one word and finds only its start: such a word is looked for in the
# text itself (search_scan_pages).
_UNSPACED_RE = re.compile("[\u0e00-\u0eff\u1000-\u109f\u1780-\u17ff\u3040-\u30ff"
                          "\u3400-\u9fff\uf900-\ufaff\uff66-\uff9d]")
# Characters of text around the first of those words, for the excerpt.
_UNSPACED_EXCERPT = 90
# The addresses a search of the pages lists, the oldest first: nearly as many
# as the pages of a scan.
FTS_MAX_ADDRESSES = 500


def _unspaced_parts(word: str) -> list[str]:
    """The pieces of such a word that are looked for: cut where there is
    neither a letter, nor a mark, nor a digit. Not at the marks, as
    _FTS_WORD_RE cuts: the vowels and signs of Thai and Khmer are marks, and
    "สวัสดี" was looked for as "สว" and "สด", each anywhere on a page."""
    return "".join(c if unicodedata.category(c)[0] in "LMN" else " " for c in word).split()


async def insert_imported_scan(*, url_id: str, domain: str, created_at: str, completed_at: str,
                               expires_at: datetime, meta: str, results: str, user_id: int | None,
                               source: str | None, captures: bytes | None, urls: tuple[int, bytes] | None,
                               favicons: list[tuple[int, str, bytes]],
                               pages: list[tuple[str, str, str]]) -> None:
    """Store a scan read from a file (services/scan_archive.py), all of it or
    none of it. INSERT and not an upsert, in every table: what comes from a
    file never takes the place of a scan that is here, whatever its id."""
    db = await get_db()
    try:
        await db.execute("BEGIN IMMEDIATE")
        await db.execute(
            """INSERT INTO jobs (url_id, domain, client_ip, status, created_at, expires_at, completed_at,
                                 is_published, published_at, meta, results, user_id, source)
               VALUES (?, ?, NULL, 'completed', ?, ?, ?, 0, NULL, ?, ?, ?, ?)""",
            (url_id, domain, created_at, _iso(expires_at), completed_at, meta, results, user_id, source))
        if captures is not None:
            await db.execute("INSERT INTO scan_captures (url_id, data) VALUES (?, ?)", (url_id, captures))
        if urls is not None:
            await db.execute("INSERT INTO scan_urls (url_id, version, created_at, data) VALUES (?, ?, ?, ?)",
                             (url_id, urls[0], _iso(datetime.now(timezone.utc)), urls[1]))
        await db.executemany("INSERT INTO scan_favicons (url_id, n, content_type, data) VALUES (?, ?, ?, ?)",
                             [(url_id, n, kind, data) for n, kind, data in favicons])
        if pages:
            await _insert_scan_pages(db, url_id, pages)
        await db.commit()
    finally:
        await db.close()


async def _insert_scan_pages(db: aiosqlite.Connection, url_id: str, pages: list[tuple[str, str, str]]) -> None:
    """Put (timestamp, url, text) rows in the full-text table, inside the
    caller's write transaction: the rowids must not be taken in between."""
    first = await _next_page_rowid(db)
    # One call for all the pages (it was one round trip to the
    # database thread per page), on consecutive rowids that are
    # written down so the scan can find its own pages again.
    await db.executemany(
        "INSERT INTO scan_pages_fts (rowid, text, url_id, timestamp, url)"
        " VALUES (?, ?, ?, ?, ?)",
        [(first + i, text, url_id, ts, url) for i, (ts, url, text) in enumerate(pages)],
    )
    await db.execute(
        "INSERT OR REPLACE INTO scan_pages_range (url_id, first_rowid, last_rowid)"
        " VALUES (?, ?, ?)", (url_id, first, first + len(pages) - 1))


async def index_scan_pages(url_id: str, rows: list[tuple[str, str, str]]) -> int:
    """Index (timestamp, url, text) rows for a scan into the full-text table.

    Best-effort: callers wrap it so a failure never breaks the scan. Replaces any
    existing rows for this url_id (idempotent on re-scan of the same url_id).
    """
    if not rows:
        return 0
    pages = [(ts or "", url or "", text[:FTS_MAX_CHARS_PER_PAGE])
             for ts, url, text in rows[:FTS_MAX_PAGES] if text]
    db = await get_db()
    try:
        # One write transaction from the start: the rowids given below must
        # not be taken by another writer in between.
        await db.execute("BEGIN IMMEDIATE")
        await _delete_scan_pages(db, url_id)
        if pages:
            await _insert_scan_pages(db, url_id, pages)
        await db.commit()
        return len(pages)
    finally:
        await db.close()


async def _next_page_rowid(db: aiosqlite.Connection) -> int:
    """The rowid after the last page in the full-text table. Read from the
    table FTS5 keeps the page rows in, where it is one step down an index;
    asked of the virtual table itself, MAX(rowid) reads every page."""
    try:
        cur = await db.execute("SELECT COALESCE(MAX(id), 0) FROM scan_pages_fts_content")
    except aiosqlite.OperationalError:
        cur = await db.execute("SELECT COALESCE(MAX(rowid), 0) FROM scan_pages_fts")
    return int((await cur.fetchone())[0]) + 1


async def list_scan_pages(url_id: str) -> list[tuple[int, str, str]]:
    """The pages of a scan whose text is kept: (where, timestamp, url), `where`
    being what read_scan_pages takes."""
    db = await _base_of(url_id)
    try:
        cur = await db.execute(
            "SELECT first_rowid, last_rowid FROM scan_pages_range WHERE url_id = ?", (url_id,))
        span = await cur.fetchone()
        if span is None:
            return []
        # Within the scan's own run of rowids, as in search_scan_pages.
        cur = await db.execute(
            "SELECT rowid, timestamp, url FROM scan_pages_fts WHERE rowid BETWEEN ? AND ? AND url_id = ?",
            (span[0], span[1], url_id))
        return [(int(r[0]), r[1] or "", r[2] or "") for r in await cur.fetchall()]
    finally:
        await db.close()


async def read_scan_pages(url_id: str, where: list[int]) -> dict[int, str]:
    """The text kept of these pages of the scan (list_scan_pages), by `where`."""
    db = await _base_of(url_id)
    try:
        out: dict[int, str] = {}
        for i in range(0, len(where), 200):
            some = where[i:i + 200]
            cur = await db.execute(
                f"SELECT rowid, text FROM scan_pages_fts WHERE rowid IN ({','.join('?' * len(some))}) AND url_id = ?",
                (*some, url_id))
            out.update((int(r[0]), r[1] or "") for r in await cur.fetchall())
        return out
    finally:
        await db.close()


def _page_query(query: str) -> tuple[str, list[str]] | None:
    """What a search of the pages asks of the index: the MATCH expression of
    its words ("" when all are of a script written without spaces) and those
    other words, looked for in the text itself. None when it has no word."""
    # A null character ends the MATCH expression in the middle of a quoted
    # word, and the search answered with an error.
    q = (query or "")[:FTS_MAX_QUERY_CHARS].replace("\x00", " ")
    # Each word once, whatever its case, accents and punctuation: the index
    # does not tell them apart.
    from services.value_keys import fold
    words: dict[tuple, str] = {}
    for word in q.split():
        parts = _FTS_WORD_RE.findall(word)
        if parts:
            words.setdefault(tuple(map(fold, parts)), word)
    asked = list(words.values())[:FTS_MAX_QUERY_WORDS]
    if not asked:
        return None
    # A word of a script written without spaces is mostly in the middle of
    # what the index holds as one word, where MATCH does not look: "寿司" in
    # "当店は京都市中京区にある寿司と蕎麦の店です" was "no page". Those are
    # looked for in the text of the scan's pages, without the punctuation
    # around them; the others go to MATCH.
    unspaced = list(dict.fromkeys(part for word in asked if _UNSPACED_RE.search(word)
                                  for part in _unspaced_parts(word)))[:FTS_MAX_QUERY_WORDS]
    spaced = [word for word in asked if not _UNSPACED_RE.search(word)]
    # Sanitize for FTS5 MATCH: a raw user query with punctuation (an email, a URL,
    # a hyphen, quotes, or bare operators like AND/OR/NEAR) is invalid MATCH syntax
    # and throws. Split on whitespace and wrap each token as a double-quoted string
    # (escaping internal quotes) so any characters are treated as literal terms;
    # a trailing "*" on the last token gives prefix search as the user types.
    parts = ['"' + tok.replace('"', '""') + '"' for tok in spaced]
    # Not after one or two letters: they start too many words. Where no space
    # parts the words, in Thai or Khmer (cut at their vowels), a run of
    # characters goes on into the next word.
    if spaced and spaced[-1] == asked[-1]:
        typing = _FTS_WORD_RE.findall(asked[-1])[-1]
        if len(typing) >= FTS_MIN_PREFIX or max(typing) >= "\u2e80" or "\u0e00" <= max(typing) < "\u1e00":
            parts[-1] = parts[-1] + "*"   # prefix-match the final (in-progress) token
    return " ".join(parts), unspaced


def _page_where(match: str, unspaced: list[str], span, url_id: str, urls: list[str] | None = None) -> tuple[str, tuple]:
    """The pages of the scan that hold the words, as a WHERE clause and its
    arguments; on those URLs only when `urls` is given.

    Within the scan's own run of rowids. `url_id = ?` alone made every search
    look at the matches of all the scans in the base, 115 ms for a common word
    with 150 scans stored against 11 ms bounded (measured, for a whole word:
    the start of one is looked up in all of them); it stays in the query as
    the check that a row is this scan's."""
    sql = ("scan_pages_fts MATCH ? AND " if match else "") + "rowid BETWEEN ? AND ? AND url_id = ?"
    args = ((match,) if match else ()) + (span[0], span[1], url_id)
    if urls is not None:
        sql, args = sql + " AND url IN (" + ",".join("?" * len(urls)) + ")", args + tuple(urls)
    return sql + " AND instr(lower(text), lower(?)) > 0" * len(unspaced), args + tuple(unspaced)


async def search_scan_pages(url_id: str, query: str, limit: int = 50, url: str | None = None) -> list[dict]:
    """Full-text search within a scan's pages. Returns url/timestamp + a
    highlighted snippet, ranked by relevance (bm25); with `url`, the captures
    of its address only, in any of its forms (count_scan_pages), the oldest
    first."""
    asked = _page_query(query)
    if asked is None:
        return []
    match, unspaced = asked
    limit = max(1, min(limit, 200))
    db = await _base_of(url_id)
    try:
        cur = await db.execute(
            "SELECT first_rowid, last_rowid FROM scan_pages_range WHERE url_id = ?", (url_id,))
        span = await cur.fetchone()
        if span is None:
            return []          # no page of this scan was indexed
        where, args = _page_where(match, unspaced, span, url_id)
        if url is not None:
            # The URLs of the matches that are forms of its address.
            cur = await db.execute("SELECT DISTINCT url FROM scan_pages_fts WHERE " + where, args)
            key = _page_address(url)
            forms = [r[0] for r in await cur.fetchall() if _page_address(r[0]) == key]
            if not forms:
                return []
            where, args = _page_where(match, unspaced, span, url_id, forms)
        if match:
            # The ranking is unchanged: bm25 has always scored against all
            # the pages.
            cur = await db.execute(
                """SELECT url, timestamp,
                          snippet(scan_pages_fts, 0, '<mark>', '</mark>', ' … ', 12) AS snippet
                     FROM scan_pages_fts
                    WHERE """ + where + """
                    ORDER BY """ + ("timestamp" if url is not None else "bm25(scan_pages_fts)") + """
                    LIMIT ?""",
                (*args, limit),
            )
            rows = await cur.fetchall()
            return [
                {"url": r["url"], "timestamp": r["timestamp"], "snippet": r["snippet"].replace("\n", " ")}
                for r in rows
            ]
        # Only such words: the excerpt is the text around the first one.
        before = _UNSPACED_EXCERPT // 3
        cur = await db.execute(
            "SELECT url, timestamp, max(1, instr(lower(text), lower(?)) - ?) AS start,"
            " substr(text, max(1, instr(lower(text), lower(?)) - ?), ?) AS excerpt"
            " FROM scan_pages_fts WHERE " + where + (" ORDER BY timestamp" if url is not None else "") + " LIMIT ?",
            (unspaced[0], before, unspaced[0], before, _UNSPACED_EXCERPT, *args, limit),
        )
        out = []
        for r in await cur.fetchall():
            text = (r["excerpt"] or "").replace("\n", " ")
            at = text.lower().find(unspaced[0].lower())
            if at >= 0:
                end = at + len(unspaced[0])
                text = f"{text[:at]}<mark>{text[at:end]}</mark>{text[end:]}"
            out.append({"url": r["url"], "timestamp": r["timestamp"],
                        "snippet": ("… " if r["start"] > 1 else "") + text})
        return out
    finally:
        await db.close()


def _page_address(url: str) -> str:
    """The address of a page, as the URL inventory has it: two URLs that
    differ by the scheme, a www or a default port are the same page."""
    from services.url_inventory import address_of
    return address_of(url) or url


async def count_scan_pages(url_id: str, query: str) -> dict:
    """Every page of the scan a search finds, where search_scan_pages gives
    the best few: their number, and their addresses, the oldest first, each
    with its number of captures and the first and last of them, and the URL
    of these two (FTS_MAX_ADDRESSES at most; `address_count` has them all).
    The first and the last capture date a word on the pages kept, which is
    not to say it was not elsewhere, or that it went."""
    none = {"total": 0, "address_count": 0, "addresses": []}
    asked = _page_query(query)
    if asked is None:
        return none
    db = await _base_of(url_id)
    try:
        cur = await db.execute(
            "SELECT first_rowid, last_rowid FROM scan_pages_range WHERE url_id = ?", (url_id,))
        span = await cur.fetchone()
        if span is None:
            return none
        where, args = _page_where(*asked, span, url_id)
        # One reading of the matches, as long as that of the 50 best (a scan
        # has FTS_MAX_PAGES pages at most): the number is their sum.
        cur = await db.execute(
            "SELECT url, count(*) AS n, min(timestamp) AS first, max(timestamp) AS last"
            " FROM scan_pages_fts WHERE " + where + " GROUP BY url ORDER BY first, url", args)
        rows = await cur.fetchall()
    finally:
        await db.close()
    # The forms of one address (http and https, www or not) were as many
    # lines, each with its own dates: one line each, in the order of the
    # first of their captures.
    found: dict[str, dict] = {}
    for r in rows:
        key = _page_address(r["url"])
        a = found.setdefault(key, {"address": key, "url": r["url"], "last_url": r["url"], "captures": 0,
                                   "first": r["first"], "last": r["last"]})
        a["captures"] += r["n"]
        if r["last"] > a["last"]:
            a["last"], a["last_url"] = r["last"], r["url"]
    return {"total": sum(r["n"] for r in rows), "address_count": len(found),
            "addresses": list(found.values())[:FTS_MAX_ADDRESSES]}


async def list_recent_scans(limit: int = 50, before: str | None = None,
                            domain: str | None = None,
                            before_id: str | None = None) -> list[dict]:
    """Every non-expired scan this instance has run (published or not), newest
    first. For the SOLO/self-hosted build only: a single-user install has no
    account to scope by, so "My scans" lists everything it has run. The hosted
    build must NOT use this (it would expose other users' private scans).

    `before` continues a listing: only the scans submitted before that
    created_at (the last one of the previous page), `before_id` being that
    scan's url_id, which settles two scans submitted in the same second.
    `domain` keeps the scans whose domain contains that text. Without them a
    listing stopped at 100 scans, and with scans kept for ever the older ones
    could not be reached."""
    limit = max(1, min(limit, 100))
    db = await get_db()
    try:
        now = _iso(datetime.now(timezone.utc))
        # "+expires_at": nearly every stored scan passes this test (the others
        # are purged every hour), so the index on expires_at selects nothing
        # and costs a sort. The plus keeps the planner off it: the listing
        # then walks idx_jobs_created, newest first, and stops at `limit`.
        # expires_at: My scans says the day each one is deleted.
        sql = ("SELECT url_id, domain, status, is_published, created_at, completed_at, expires_at"
               " FROM jobs WHERE +expires_at > ?")
        params: list = [now]
        if before and before_id:
            sql += " AND (created_at < ? OR (created_at = ? AND url_id < ?))"
            params += [before, before, before_id]
        elif before:
            sql += " AND created_at < ?"
            params.append(before)
        if domain:
            # The text is matched as it is: % and _ in it are not wildcards.
            escaped = domain.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            sql += " AND domain LIKE ? ESCAPE '\\'"
            params.append(f"%{escaped}%")
        sql += " ORDER BY created_at DESC, url_id DESC LIMIT ?"
        params.append(limit)
        cur = await db.execute(sql, params)
        return [dict(r) for r in await cur.fetchall()]
    finally:
        await db.close()


async def find_recent_scan_for_domain(domain: str, owner_id: int | None,
                                      source: str = "wayback",
                                      config_json: str | None = None) -> dict | None:
    """The OWNER's most recent completed, non-expired scan of this domain,
    from the same archive (`source`, see services/sources.py; a row saved
    before the column existed read the Wayback Machine). With `config_json`,
    only one made with those very options from the index, not handed its
    captures: a request for a period or for some categories is not answered
    by a report that did not look for them. Its `extractor` is that of the
    meta, None when the report is older than the mark.

    Guardrail against re-scanning a domain we already have, which would hammer
    archive.org for data we hold. It is scoped to a single owner, always, and
    owner_id is a required argument so no future caller can reuse across
    accounts by forgetting it.

    Why the scoping matters more than the saved request: on this service a
    domain is an investigation target. Handing someone else's report to whoever
    submits the same domain discloses both the findings and the fact that the
    domain is being looked at, which is the more sensitive of the two.

    owner_id=None means the anonymous owner, which is the self-hosted build
    where there are no accounts and every scan is unowned. It does NOT mean
    "any owner"; see find_public_demo_scan for the one deliberate exception.

    A scan that chose pages and read none, or less than one in ten because
    archive.org refused the others or kept cutting the connection (the pages
    abandoned), or this machine could not reach it, is not one we have: its
    empty report used to be handed back for as long as it was kept, 14 days,
    to whoever asked for the domain again. Nor is one imported from a file,
    whose findings nobody here saw on a page: asking for a scan gets one.
    """
    if not domain:
        return None
    db = await get_db()
    try:
        now = _iso(datetime.now(timezone.utc))
        sql = ("""SELECT url_id, domain, created_at,
                         CASE WHEN json_valid(meta) THEN json_extract(meta, '$.extractor') END AS extractor
                    FROM jobs
                  WHERE domain = ? AND status = 'completed' AND expires_at > ?""")
        params: list = [domain, now]
        if owner_id is None:
            sql += " AND user_id IS NULL"
        else:
            sql += " AND user_id = ?"
            params.append(owner_id)
        sql += " AND COALESCE(source, 'wayback') = ?"
        params.append(source or "wayback")
        if config_json is not None:
            sql += " AND config_json = ? AND selected_snapshots_json IS NULL"
            params.append(config_json)
        sql += (" AND NOT (CASE WHEN json_valid(meta) THEN"
                " COALESCE(json_extract(meta, '$.snapshots_analyzed'), 0) > 0"
                " AND (COALESCE(json_extract(meta, '$.pages_scraped') = 0, 0)"
                " OR (COALESCE(json_extract(meta, '$.pages_blocked'), 0)"
                " + COALESCE(json_extract(meta, '$.pages_abandoned'), 0)"
                " + COALESCE(json_extract(meta, '$.pages_unreachable'), 0) > 0"
                " AND COALESCE(json_extract(meta, '$.pages_scraped') * 10"
                " < json_extract(meta, '$.snapshots_analyzed'), 0))) ELSE 0 END)")
        sql += f" AND NOT {IMPORTED}"
        sql += " ORDER BY created_at DESC LIMIT 1"
        cur = await db.execute(sql, params)
        row = await cur.fetchone()
        return dict(row) if row else None
    finally:
        await db.close()


async def find_public_demo_scan(domain: str) -> dict | None:
    """Most recent completed scan of the operator's demo domain, any owner.

    The single place where a scan crosses account boundaries, and only because
    the operator asked for it: /api/example-scan is dead unless
    EXAMPLE_SCAN_DOMAIN names a domain, which is a deliberate decision to
    publish one report as a product demo. Never reachable for anything else,
    and never an imported scan: anybody could write the demo.
    """
    if not domain:
        return None
    db = await get_db()
    try:
        now = _iso(datetime.now(timezone.utc))
        cur = await db.execute(
            f"""SELECT url_id, domain, created_at FROM jobs
               WHERE domain = ? AND status = 'completed' AND expires_at > ? AND NOT {IMPORTED}
               ORDER BY created_at DESC LIMIT 1""",
            (domain, now),
        )
        row = await cur.fetchone()
        return dict(row) if row else None
    finally:
        await db.close()


async def expire_job_now(url_id: str) -> bool:
    """Force-expire a single job by setting expires_at to now()."""
    db = await get_db()
    try:
        now = _iso(datetime.now(timezone.utc))
        cur = await db.execute(
            "UPDATE jobs SET expires_at = ? WHERE url_id = ?",
            (now, url_id),
        )
        await db.commit()
        return cur.rowcount > 0
    finally:
        await db.close()


# Seconds left to the other writers between two transactions of the
# housekeeping. One that waits looks at the lock every tenth of a second, and
# would find it taken again by the next transaction more often than not: with
# 45 scans to delete it waited 1.9 s without this, 0.5 s with it.
_WRITE_GAP = 0.15


async def delete_expired_jobs() -> int:
    """Hard-delete jobs whose expires_at has been reached. Returns count deleted.

    One transaction for each scan, and not one for all of them: after a stop of
    a few days it held the write lock for longer than the five seconds the
    other writers wait, and a sign-in or the save of a scan failed."""
    db = await get_db()
    try:
        now = _iso(datetime.now(timezone.utc))
        deleted = 0
        cur = await db.execute("SELECT url_id FROM jobs WHERE expires_at <= ?", (now,))
        for (url_id,) in await cur.fetchall():
            # The date again: it may have moved since the list was read.
            cur = await db.execute("DELETE FROM jobs WHERE url_id = ? AND expires_at <= ?", (url_id, now))
            if cur.rowcount:
                await _delete_scan_content(db, url_id)
                deleted += 1
            await db.commit()
            await asyncio.sleep(_WRITE_GAP)
        # Prune the full-text index of any scan that no longer exists in any
        # other way, so it follows the same retention window as the scans.
        # Found through scan_pages_range, a few rows, where the same question
        # asked of the full-text table read every page of every scan each hour.
        cur = await db.execute(
            "SELECT url_id FROM scan_pages_range WHERE url_id NOT IN (SELECT url_id FROM jobs)"
        )
        for (orphan,) in await cur.fetchall():
            # Asked again with the write lock held: the scan may have been
            # saved since.
            await db.execute("BEGIN IMMEDIATE")
            cur = await db.execute("SELECT 1 FROM jobs WHERE url_id = ?", (orphan,))
            if await cur.fetchone() is None:
                await _delete_scan_pages(db, orphan)
            await db.commit()
            await asyncio.sleep(_WRITE_GAP)
        # The URL inventories of the scans that are gone, the same way. Both
        # columns are primary keys: this is an anti-join on two indexes.
        await db.execute("DELETE FROM scan_urls WHERE url_id NOT IN (SELECT url_id FROM jobs)")
        # And their favicons: url_id leads the primary key of both tables.
        await db.execute("DELETE FROM scan_favicons WHERE url_id NOT IN (SELECT url_id FROM jobs)")
        # And the captures their findings number.
        await db.execute("DELETE FROM scan_captures WHERE url_id NOT IN (SELECT url_id FROM jobs)")
        # And what they say of the pages on disk, which page_cache.sweep()
        # deletes next.
        await db.execute("DELETE FROM scan_kept_pages WHERE url_id NOT IN (SELECT url_id FROM jobs)")
        # And the values that made them findable from the other scans.
        await db.execute("DELETE FROM scan_values WHERE scan IN"
                         " (SELECT id FROM scan_index WHERE url_id NOT IN (SELECT url_id FROM jobs))")
        await db.execute("DELETE FROM scan_index WHERE url_id NOT IN (SELECT url_id FROM jobs)")
        await db.commit()
        return deleted
    finally:
        await db.close()


