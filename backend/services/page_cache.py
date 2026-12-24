"""The archived pages kept on disk, so that a new scan does not ask for them again.

Off unless PAGE_CACHE_ENABLED is set: off, nothing here writes, and what an
earlier time left behind is deleted. A page kept is one request archive.org does
not get a second time. It is also the content of a domain somebody looked into,
secrets and personal data included, so it stays no longer than what justifies
it, and only on an instance that is its operator's own: where the Settings page
is switched off, an instance is open to visitors, and pages read for one would
tell the next that the domain has been looked at (enabled()).

What names a page
-----------------
The address asked for: the capture's fourteen digits and its URL, hashed. Not
the digest the capture index gives, which is that of the body alone:

* the same bytes are another text under another charset, which the site declares
  in a header, and the headers are findings of their own. They are never taken
  for those of another capture (extractor/captures.py);
* the same body at two URLs has relative links that lead to two places;
* archive.org answers with another capture when it cannot give the one asked
  for, and the digest is then that of a page nobody received;
* a scan handed its captures has no digest, and some rows of the index neither.

A page that came from another capture is kept under that one's address, never
under the one asked for, which is asked for again by the next scan, as before.

What is kept
------------
A 200 that carries the headers of a capture, received to its end and under the
size cap, and not empty. Never a refusal, an error, or a page cut short.

How long
--------
A page is justified by the scans that may read it (db.scan_kept_pages, written
before the page is). Two scans that share a page both justify it: it goes with
the last of the two. Whatever justifies it, it goes SCAN_RETENTION_DAYS after
its download, and the oldest go first past PAGE_CACHE_MAX_MB. sweep() applies
all of it, when a scan is deleted, every hour, and when the setting changes.

The files sit in ``page-cache``, beside the database that says what they are
for. A command that works in another database (--no-save) keeps nothing.
"""
from __future__ import annotations

import asyncio
import errno
import hashlib
import json
import os
import re
import shutil
import stat
import tempfile
import threading
import time
import zlib
from pathlib import Path
from typing import Callable

from loguru import logger

from config import settings
from services import refusals

_FOLDER = "page-cache"
_NAME_RE = re.compile(r"[0-9a-f]{64}\.page\Z")
_LEFTOVER_RE = re.compile(r"\.keep-[A-Za-z0-9_]+\.tmp\Z")
_LEFTOVER_SECONDS = 3600
_FORMAT = 1

# What a file may hold once decompressed: the size cap of a page
# (scraper._MAX_HTML_BYTES) and its headers. A file that gives more was not
# written here.
_MAX_BODY_BYTES = 10 * 1024 * 1024
_MAX_HEAD_BYTES = 1024 * 1024
_MAX_UNPACKED = _MAX_BODY_BYTES + _MAX_HEAD_BYTES
# Never the last of the disk: the database is on it, and a scan that cannot be
# saved is worth more than the pages kept for the next one.
_LEAVE_FREE_BYTES = 200 * 1024 * 1024
_BLOCK = 4096
# Emptied to this share of the bound, so that the folder is not read again for
# every page once it is full.
_EVICT_TO = 0.9

_REPLAY_RE = re.compile(r"/web/([0-9]{14})id_/(https?://.+)\Z", re.I | re.S)

# The bytes the folder holds, as this process counts them. None: to be measured.
_room: dict = {"folder": None, "used": None}
_lock = threading.Lock()
_told = {"ignored": False}
_sweeps: set[asyncio.Task] = set()


def enabled() -> bool:
    """The setting, on an instance that is its operator's own."""
    return bool(settings.page_cache_enabled and settings.config_panel_enabled)


def _folder() -> Path | None:
    """Beside the configured database, when it is the one in use."""
    import db
    if not db._db_path:
        return None
    configured = Path(settings.database_url).expanduser().resolve()
    if Path(db._db_path).expanduser().resolve() != configured:
        return None
    return configured.parent / _FOLDER


def _key(timestamp: str, url: str) -> bytes:
    return hashlib.sha256(f"{timestamp}id_/{url}".encode("utf-8", "surrogatepass")).digest()


def _name(key: bytes) -> str:
    return f"{key.hex()}.page"


def _max_bytes() -> int:
    return int(settings.page_cache_max_mb) * 1024 * 1024


def _too_old(written: float) -> bool:
    days = settings.scan_retention_days
    return days > 0 and time.time() - written > days * 86400


def _on_disk(size: int) -> int:
    """What a file of this size takes: small pages would otherwise count for
    half of the room they use."""
    return -(-size // _BLOCK) * _BLOCK


# ---------------------------------------------------------------------------
# The files. Everything below blocks, and is called in a thread.
# ---------------------------------------------------------------------------

def _prepare(folder: Path) -> None:
    folder.mkdir(mode=0o700, exist_ok=True)
    if not stat.S_ISDIR(os.lstat(folder).st_mode):
        raise NotADirectoryError(f"{folder} is not a folder")
    os.chmod(folder, 0o700)
    with _lock:
        _room.update(folder=folder, used=None)      # another process may have written meanwhile


def _drop(path: Path) -> bool:
    try:
        path.unlink()
        return True
    except OSError:
        return False


def _pages(folder: Path) -> list[tuple[float, int, str]]:
    """(written at, bytes taken, name) of every page, oldest first. Only what
    this module writes is ever listed, and so deleted."""
    found = []
    try:
        with os.scandir(folder) as entries:
            for entry in entries:
                if _NAME_RE.match(entry.name):
                    try:
                        st = entry.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    found.append((st.st_mtime, _on_disk(st.st_size), entry.name))
    except OSError:
        return []
    return sorted(found)


def _leftovers(folder: Path, older_than: float = _LEFTOVER_SECONDS) -> int:
    """Delete the writes that never finished."""
    try:
        paths = [p for p in folder.iterdir() if _LEFTOVER_RE.match(p.name)]
    except OSError:
        return 0
    gone = 0
    for path in paths:
        try:
            if time.time() - path.lstat().st_mtime >= older_than:
                gone += _drop(path)
        except OSError:
            continue
    return gone


def _shrink(folder: Path, pages: list[tuple[float, int, str]], target: float) -> tuple[int, int]:
    """Delete the oldest pages until the others take ``target`` bytes at most.
    Returns (pages deleted, bytes left)."""
    used = sum(size for _at, size, _n in pages)
    gone = 0
    for _at, size, name in pages:
        if used <= target:
            break
        if _drop(folder / name):
            used -= size
            gone += 1
    return gone, used


def _write(folder: Path, name: str, blob: bytes) -> None:
    size, limit = _on_disk(len(blob)), _max_bytes()
    if size > limit:
        return
    with _lock:
        if shutil.disk_usage(folder).free < _LEAVE_FREE_BYTES + size:
            raise OSError(errno.ENOSPC, "the disk is nearly full")
        if _room["folder"] != folder or _room["used"] is None:
            _room.update(folder=folder, used=sum(taken for _at, taken, _n in _pages(folder)))
        if _room["used"] + size > limit:
            _room["used"] = _shrink(folder, _pages(folder), limit * _EVICT_TO - size)[1]
        # mkstemp: a new file, 0600, never through a link that was there.
        fd, partial = tempfile.mkstemp(prefix=".keep-", suffix=".tmp", dir=folder)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(blob)
            os.replace(partial, folder / name)
        except BaseException:
            _drop(Path(partial))
            raise
        _room["used"] += size


def _pack(head: dict, raw) -> bytes | None:
    text = json.dumps(head, separators=(",", ":")).encode("ascii")
    if len(text) >= _MAX_HEAD_BYTES or len(raw) > _MAX_BODY_BYTES:
        return None
    packer = zlib.compressobj(6, zlib.DEFLATED, 31)      # gzip: its checksum tells a damaged file
    return packer.compress(text + b"\n") + packer.compress(raw) + packer.flush()


def _unpack(blob: bytes) -> tuple[dict, bytes]:
    unpacker = zlib.decompressobj(31)
    data = unpacker.decompress(blob, _MAX_UNPACKED)
    if not unpacker.eof or unpacker.unused_data:
        raise ValueError("cut short, or larger than a page can be")
    text, _, raw = data.partition(b"\n")
    head = json.loads(text)
    if not isinstance(head, dict) or head.get("v") != _FORMAT or not isinstance(head.get("headers"), dict):
        raise ValueError("not a page kept by this version")
    return head, raw


def _load(folder: Path, timestamp: str, url: str, decode: Callable) -> dict | None:
    """The page as the scraper gave it when it was downloaded, or None. A file
    that cannot be read is deleted, and the page asked for again."""
    path = folder / _name(_key(timestamp, url))
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    except FileNotFoundError:
        return None
    except OSError as exc:
        logger.warning("A kept page could not be opened, removed: {}", exc.strerror)
        _drop(path)
        return None
    try:
        with os.fdopen(fd, "rb") as handle:
            st = os.fstat(handle.fileno())
            if _too_old(st.st_mtime):
                _drop(path)
                return None
            if not stat.S_ISREG(st.st_mode) or st.st_size > _MAX_UNPACKED:
                raise ValueError("not a file written here")
            blob = handle.read(_MAX_UNPACKED + 1)
        head, raw = _unpack(blob)
        if (head.get("timestamp"), head.get("url")) != (timestamp, url) or not raw.strip():
            raise ValueError("another page than the one it is named after")
        html, encoding = decode(raw, head.get("content_type"))
        return {"timestamp": timestamp, "url": url, "html": html,
                "response_headers": head["headers"], "encoding": encoding}
    except (OSError, ValueError, zlib.error, RecursionError) as exc:
        logger.warning("A kept page could not be read, removed: {!r}", exc)
        _drop(path)
        return None


def _clear(folder: Path) -> int:
    gone = sum(_drop(folder / name) for _at, _size, name in _pages(folder)) + _leftovers(folder, 0)
    try:
        folder.rmdir()
    except OSError:
        pass                    # something else is in it, or a write is ending
    with _lock:
        _room["used"] = None
    return gone


# ---------------------------------------------------------------------------
# A scan
# ---------------------------------------------------------------------------

def _delivered_whole(headers: dict[str, str]) -> bool:
    """Whether the answer said where it ends, which is how a transfer cut on
    the way is told from a short page."""
    return "content-length" in headers or "chunked" in headers.get("transfer-encoding", "").lower()


def _worth_keeping(status: int, headers, raw) -> bool:
    names = {str(k).lower(): str(v) for k, v in headers.items()}
    return (status == 200 and refusals.is_capture(names) and _delivered_whole(names)
            and bool(raw.strip()))


def _named_after(snap: dict, address: str) -> tuple[str, str] | None:
    """(timestamp, URL) a page is kept under: of the capture asked for, or of
    the one archive.org gave in its place. None when the address that answered
    does not say which capture it is, as it was archived."""
    served = _REPLAY_RE.search(address or "")
    if served is None:
        return None
    if served.group(1) == snap["timestamp"]:
        return snap["timestamp"], snap["url"]
    return served.group(1), served.group(2)


class ScanPages:
    """The kept pages, as one scan reads them and adds to them."""

    def __init__(self, folder: Path, url_id: str, decode: Callable) -> None:
        self._folder, self._url_id, self._decode = folder, url_id, decode
        self._stopped = False

    async def page(self, snap: dict) -> dict | None:
        """The page of this capture if an earlier scan left it here."""
        if not enabled():
            return None
        try:
            return await asyncio.to_thread(_load, self._folder, snap["timestamp"], snap["url"], self._decode)
        except Exception as exc:
            logger.warning("Kept pages not read: {!r}", exc)
            return None

    async def keep(self, snap: dict, address: str, status: int, headers, orig_headers: dict, raw) -> None:
        """Keep a page received whole, ``address`` being the one that answered.
        Never a reason for a scan to fail: what cannot be written is not kept,
        and nothing more is for this scan."""
        if self._stopped or not enabled() or not _worth_keeping(status, headers, raw):
            return
        named = _named_after(snap, address)
        if named is None:
            return
        timestamp, url = named
        key = _key(timestamp, url)
        head = {"v": _FORMAT, "timestamp": timestamp, "url": url, "headers": orig_headers,
                "content_type": orig_headers.get("content-type") or headers.get("Content-Type")}

        def _keep() -> None:
            blob = _pack(head, raw)
            if blob is not None:
                _write(self._folder, _name(key), blob)
        try:
            if named != (snap["timestamp"], snap["url"]):
                import db
                await db.justify_pages(self._url_id, [key])
            await asyncio.to_thread(_keep)
        except Exception as exc:
            self._stopped = True
            logger.warning("No more pages are kept for this scan: {!r}", exc)


async def open_scan(job: dict | None, snapshots: list[dict], decode: Callable) -> ScanPages | None:
    """What a scan about to read ``snapshots`` finds and leaves here, or None
    when it keeps nothing. The scan justifies these pages from now on: written
    down before any of them is, so that no page is ever here without a reason."""
    folder = _folder() if enabled() else None
    url_id = (job or {}).get("url_id")
    if folder is None or not url_id:
        return None
    try:
        import db
        await asyncio.to_thread(_prepare, folder)
        await db.justify_pages(url_id, [_key(s["timestamp"], s["url"]) for s in snapshots])
    except Exception as exc:
        logger.warning("Pages are not kept for this scan: {!r}", exc)
        return None
    return ScanPages(folder, url_id, decode)


async def which_held(snapshots: list[dict]) -> set[tuple[str, str]]:
    """The (timestamp, url) of those of these captures that would not be
    asked for."""
    folder = _folder() if enabled() else None
    if folder is None:
        return set()

    def _look() -> set[tuple[str, str]]:
        there = {name for at, _size, name in _pages(folder) if not _too_old(at)}
        return {(s["timestamp"], s["url"]) for s in snapshots if _name(_key(s["timestamp"], s["url"])) in there}
    return await asyncio.to_thread(_look)


async def held(snapshots: list[dict]) -> int:
    """How many of these captures would not be asked for."""
    there = await which_held(snapshots)
    return sum((s["timestamp"], s["url"]) in there for s in snapshots)


# ---------------------------------------------------------------------------
# What does not stay
# ---------------------------------------------------------------------------

async def sweep() -> int:
    """Delete the pages no stored scan justifies any more, those past their
    age, the oldest ones past the size bound, and all of them when the setting
    is off. Returns how many went. Never raises: a scan is deleted whatever
    happens here, and the next pass, within the hour, tries again."""
    if settings.page_cache_enabled and not enabled() and not _told["ignored"]:
        _told["ignored"] = True
        logger.warning("PAGE_CACHE_ENABLED is ignored: pages are only kept where the Settings page is on "
                       "(CONFIG_PANEL_ENABLED), on an instance that is not open to visitors")
    try:
        folder = _folder()
        if folder is None or not await asyncio.to_thread(folder.is_dir):
            return 0
        import db
        if not enabled():
            gone = await asyncio.to_thread(_clear, folder)
            await db.forget_kept_pages()
            return gone
        # The pages first, then their reasons: a page written in between has
        # had its own since before it was.
        pages = await asyncio.to_thread(_pages, folder)
        justified = await db.pages_justified([bytes.fromhex(name[:64]) for _at, _size, name in pages])

        def _apply() -> int:
            gone, kept = _leftovers(folder), []
            for page in pages:
                at, _size, name = page
                if _too_old(at) or bytes.fromhex(name[:64]) not in justified:
                    gone += _drop(folder / name)
                else:
                    kept.append(page)
            with _lock:
                gone += _shrink(folder, kept, _max_bytes())[0]
                _room["used"] = None
            return gone
        return await asyncio.to_thread(_apply)
    except Exception as exc:
        logger.warning("Kept pages not swept: {!r}", exc)
        return 0


def setting_changed() -> None:
    """Switched off or bounded lower on the Settings page: at once, not at the
    next hourly pass."""
    try:
        task = asyncio.get_running_loop().create_task(sweep())
    except RuntimeError:
        return
    _sweeps.add(task)
    task.add_done_callback(_sweeps.discard)


async def stats() -> dict:
    """Counts only, for /api/diagnostics."""
    folder = _folder()
    pages = await asyncio.to_thread(_pages, folder) if folder is not None else []
    return {"files": len(pages), "bytes": sum(size for _at, size, _n in pages), "max_bytes": _max_bytes()}
