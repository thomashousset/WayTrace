"""The log names the domains looked at, and does not outlive the scans.

It was turned over at 20 MB and only a file turned over was ever deleted: on a
small instance neither happened, and a line of January was still there after
two starts with fourteen days of retention.
"""
import gzip
import os
import time
from datetime import datetime, timedelta

import pytest
from loguru import logger

import main
from config import settings
from services import log_files

DAY = 86400


@pytest.fixture
def logs(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "log_dir", str(tmp_path / "logs"))
    monkeypatch.setattr(settings, "log_level", "INFO")
    monkeypatch.setattr(settings, "scan_retention_days", 14)
    logger.remove()
    yield tmp_path / "logs"
    monkeypatch.undo()
    main._configure_logging()


def _age(path, days):
    then = time.time() - days * DAY
    os.utime(path, (then, then))


def _read_all(folder):
    out = {}
    for f in sorted(folder.iterdir()):
        data = f.read_bytes()
        out[f.name] = (gzip.decompress(data) if f.name.endswith(".gz") else data).decode()
    return out


def test_an_archived_address_gives_the_log_neither_its_password_nor_a_line(logs):
    """The report masks the password of an archived address everywhere; the
    warnings that name the page wrote it down as it is, for fourteen days."""
    main._configure_logging()
    logger.warning("Rate-limited (429) on {}, waiting {:.1f}s",
                   "http://deploy:s3cr3t-Pw@intranet.acme.fr/a\n2026-01-01 | INFO | forged", 8)
    logger.remove()
    text = _read_all(logs)[log_files.NAME]
    assert "s3cr3t-Pw" not in text and "deploy:****@intranet.acme.fr/a" in text
    assert len(text.splitlines()) == 1 and "\\n2026-01-01" in text


def test_a_file_holds_one_day(logs):
    main._configure_logging()
    logger.info("looked at monday.example")
    logger.info("looked at monday-again.example")
    logger.remove()
    assert list(_read_all(logs)) == ["waytrace.log"]
    _age(logs / "waytrace.log", 1)
    # The next line is written the day after, by the same process or by one
    # started since.
    main._configure_logging()
    logger.info("looked at tuesday.example")
    logger.info("looked at tuesday-again.example")
    logger.remove()
    files = _read_all(logs)
    assert len(files) == 2
    assert files["waytrace.log"].count("tuesday") == 2 and "monday" not in files["waytrace.log"]
    turned = next(name for name in files if name != "waytrace.log")
    assert turned.endswith(".log.gz") and files[turned].count("monday") == 2


def test_a_process_that_runs_for_days_turns_it_over_too():
    class _Message(str):
        pass

    class _File:
        def __init__(self, size):
            self.size = size

        def seek(self, *a):
            pass

        def tell(self):
            return self.size

        def fileno(self):
            raise AssertionError("only read for a file found at start")

    def line(when):
        m = _Message("x" * 80)
        m.record = {"time": when}
        return m
    rule, now = log_files.DailyOrFull(), datetime(2026, 5, 4, 23, 59)
    assert rule(line(now), _File(0)) is False
    assert rule(line(now), _File(500)) is False
    assert rule(line(now + timedelta(minutes=2)), _File(900)) is True
    assert rule(line(now + timedelta(minutes=3)), _File(80)) is False
    assert rule(line(now + timedelta(minutes=4)), _File(20 * 1024 * 1024)) is True


def test_lines_older_than_the_scans_are_deleted(logs):
    logs.mkdir()
    for name, days in (("waytrace.2026-01-02_00-00-00_000000.log.gz", 20), ("waytrace.2026-01-09_00-00-00_000000.log.gz", 13),
                       ("waytrace.2026-01-12_00-00-00_000000.log.gz", 5), ("waytrace.log", 0), ("notes.log", 400)):
        (logs / name).write_bytes(b"secret.example")
        _age(logs / name, days)
    assert log_files.purge_sync() == 2
    # Somebody else's file in the same folder is left alone.
    assert sorted(p.name for p in logs.iterdir()) == [
        "notes.log", "waytrace.2026-01-12_00-00-00_000000.log.gz", "waytrace.log"]


def test_an_instance_nobody_uses_forgets_as_well(logs):
    """Nothing is logged, so nothing is turned over: the current file itself
    is emptied, and goes on being written to."""
    main._configure_logging()
    logger.info("looked at old.example")
    _age(logs / "waytrace.log", 15)
    assert log_files.purge_sync() == 1
    assert _read_all(logs) == {"waytrace.log": ""}
    logger.info("looked at new.example")
    logger.remove()
    assert "new.example" in (logs / "waytrace.log").read_text()


def test_kept_for_ever_when_the_scans_are(logs, monkeypatch):
    monkeypatch.setattr(settings, "scan_retention_days", 0)
    logs.mkdir()
    (logs / "waytrace.log").write_text("x")
    _age(logs / "waytrace.log", 4000)
    assert log_files.purge_sync() == 0
    assert (logs / "waytrace.log").read_text() == "x"


@pytest.mark.asyncio
async def test_the_hourly_cleanup_does_it(logs, tmp_path, monkeypatch):
    import asyncio

    import db
    from services import background_tasks, cdx
    monkeypatch.setattr(cdx, "_CACHE_DIR", tmp_path / "cdx")
    await db.init_db(str(tmp_path / "wt.db"))
    logs.mkdir()
    old = logs / "waytrace.2026-01-02_00-00-00_000000.log.gz"
    old.write_bytes(b"x")
    _age(old, 30)
    task = asyncio.ensure_future(background_tasks.cleanup_loop())
    try:
        for _ in range(200):
            await asyncio.sleep(0.02)
            if not old.exists():
                break
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        db._db_path = None
    assert not old.exists()
