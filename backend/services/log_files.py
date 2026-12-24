"""waytrace.log, and how long what it says is kept.

Its lines name the domains that were looked at, and a domain is what somebody
was investigating. They were meant to go with the scans, and did not: the file
was only turned over at 20 MB, which a small instance never reaches, and only
a file turned over was ever deleted. A line of January was still there in
December, with fourteen days of retention.

The file is turned over every day, and a line is gone at the latest when the
scan it speaks of is (scan_retention_days), whether or not anything is logged
that day. 0 days keeps everything, as it does for the scans.
"""
from __future__ import annotations

import os
import re
import time
from datetime import date
from pathlib import Path

from config import settings
from services.extractor.url_credentials_extract import mask_url_passwords

NAME = "waytrace.log"
_MAX_BYTES = 20 * 1024 * 1024
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")


def path() -> Path | None:
    """Where the persistent log goes, or None if we cannot write one.

    Beside the database, which is the only directory a deployment guarantees to
    keep. The container's stdout log is attached to the container, so rebuilding
    the image destroys it: that is how the record of twenty-three failed scans
    was lost. Never fatal, a container that cannot write a log must still serve.
    """
    try:
        base = Path(settings.log_dir) if settings.log_dir else \
            Path(settings.database_url).expanduser().resolve().parent / "logs"
        base.mkdir(parents=True, exist_ok=True)
        return base / NAME
    except OSError:
        return None


def clean(record: dict) -> None:
    """A line names the archived page it is about, whose address anybody may
    have chosen: its password is masked as in the report, and what would end
    the line is written out."""
    message = mask_url_passwords(record["message"])
    record["message"] = _CONTROL_RE.sub(lambda m: repr(m.group())[1:-1], message)


class DailyOrFull:
    """The logger's rotation rule: a file holds one day, and 20 MB at most.
    The day of a file found at start is the one of its last line."""

    def __init__(self) -> None:
        self._day: date | None = None

    def __call__(self, message, file) -> bool:
        today = message.record["time"].date()
        file.seek(0, 2)
        size = file.tell()
        if self._day is None:
            self._day = date.fromtimestamp(os.fstat(file.fileno()).st_mtime) if size else today
        turned = size > 0 and (today != self._day or size + len(message) > _MAX_BYTES)
        self._day = today
        return turned


def _limit_seconds() -> float | None:
    """The age past which a file goes. One day less than the scans: a file is
    dated from its last line, and holds a day of them."""
    days = settings.scan_retention_days
    return max(1, days - 1) * 86400.0 if days > 0 else None


def purge_sync() -> int:
    """Delete the files whose last line is too old, and empty the current one
    when that is its case: an instance nobody uses logs nothing, and turns
    nothing over. Returns how many files were touched."""
    limit = _limit_seconds()
    current = path()
    if limit is None or current is None:
        return 0
    before = time.time() - limit
    touched = 0
    for found in current.parent.glob("waytrace*.log*"):
        try:
            if found.stat().st_mtime > before or not found.stat().st_size:
                continue
            if found.name == NAME:
                os.truncate(found, 0)
            else:
                found.unlink()
            touched += 1
        except OSError:
            continue
    return touched
