"""One WayTrace at a time talks to archive.org on a machine.

The rate governor, the pauses and the circuit breaker live in the memory of a
process. A server and a command line started side by side each run their own,
so archive.org would see the sum of both rates. They take turns on a file lock
instead: beside the database, so that two containers sharing the /data volume
take turns too, and in the temporary directory, so that two processes of one
user with different databases do as well.

Inside one process the turn is shared: the server runs its scans and preflights
under a single governor already, so they hold the lock together, and it is
released when the last of them is done. Where file locks do not exist
(Windows), this does nothing.
"""
from __future__ import annotations

import asyncio
import contextlib
import os
import tempfile
import time
from pathlib import Path
from typing import Callable

from config import settings

_holders = 0                       # users of the turn in this process
_handles: list = []                # the locked files while _holders > 0
_gates: dict[int, asyncio.Lock] = {}   # one acquisition or release at a time, per event loop
# time.time() when this process last let go of the turn, 0 before it ever had
# it: what another process met with archive.org came after it (see _take_up).
_released_at = 0.0


def _gate() -> asyncio.Lock:
    loop = asyncio.get_running_loop()
    gate = _gates.get(id(loop))
    if gate is None:
        gate = _gates[id(loop)] = asyncio.Lock()
    return gate


class ArchiveBusy(Exception):
    """Another WayTrace process on this machine holds the turn and the caller
    would not wait any longer."""


def _database_path() -> Path:
    return Path(str(settings.database_url or "waytrace.db")).expanduser()


def lock_paths() -> list[Path]:
    paths = []
    folder = _database_path().parent
    if folder.is_dir() and os.access(folder, os.W_OK):
        paths.append(folder / ".waytrace-archive.lock")
    uid = os.getuid() if hasattr(os, "getuid") else "user"
    # WAYTRACE_LOCK_DIR moves the second lock (the test suite points it at its
    # own scratch directory, so that two suites run side by side do not wait
    # for each other).
    folder = os.environ.get("WAYTRACE_LOCK_DIR") or tempfile.gettempdir()
    paths.append(Path(folder) / f"waytrace-archive-{uid}.lock")
    unique: list[Path] = []
    for p in paths:
        if p.resolve() not in [u.resolve() for u in unique]:
            unique.append(p)
    return unique


def _release_all() -> None:
    try:
        import fcntl
    except ImportError:
        _handles.clear()
        return
    for handle in reversed(_handles):
        if handle.writable():
            with contextlib.suppress(OSError):
                handle.seek(0)
                handle.truncate()
        with contextlib.suppress(OSError):
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        with contextlib.suppress(OSError):
            handle.close()
    _handles.clear()


async def _acquire(wait_seconds: float | None, on_wait: Callable[[str | None, str], None] | None) -> None:
    try:
        import fcntl
    except ImportError:
        return
    loop = asyncio.get_running_loop()
    deadline = None if wait_seconds is None else loop.time() + max(wait_seconds, 0.0)
    try:
        for path in lock_paths():
            try:
                handle = open(path, "a+")
            except PermissionError:
                # Another user's lock file (the host's user and the
                # container's on a shared /data, two accounts on a server):
                # it was skipped, and with it the only lock the two had in
                # common, the other one being named after each user. A lock
                # can be taken on a file open for reading.
                try:
                    handle = open(path, "r")
                except OSError:
                    continue
            except OSError:
                continue
            told = False
            while True:
                try:
                    fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if deadline is not None and loop.time() >= deadline:
                        handle.close()
                        raise ArchiveBusy(str(path)) from None
                    if not told and on_wait is not None:
                        handle.seek(0)
                        holder = handle.read().strip() or None
                        on_wait(holder, str(path))
                        told = True
                    await asyncio.sleep(1.0)
            if handle.writable():
                handle.seek(0)
                handle.truncate()
                handle.write(str(os.getpid()))
                handle.flush()
            _handles.append(handle)
    except BaseException:
        _release_all()
        raise


@contextlib.asynccontextmanager
async def archive_turn(*, wait_seconds: float | None = None,
                       on_wait: Callable[[str | None, str], None] | None = None):
    """Hold this machine's turn to talk to archive.org for the duration of the
    block. Waits for another process to finish (forever by default, at most
    wait_seconds otherwise, then ArchiveBusy). on_wait(holder_pid, lock_path)
    is called once when the turn is held elsewhere.

    Taking the turn, the process takes up the pauses that the incident log
    calls for (_take_up): another process may have just been refused."""
    global _holders, _released_at
    gate = _gate()
    if wait_seconds is None:
        await gate.acquire()
    elif wait_seconds <= 0:
        # No wait at all: asyncio.wait_for(..., 0) gives up even on a free lock.
        if gate.locked():
            raise ArchiveBusy("another task of this process is waiting for the turn")
        await gate.acquire()
    else:
        # A caller that will not wait long must not queue behind another one
        # of this process that waits for the turn without limit.
        try:
            await asyncio.wait_for(gate.acquire(), max(wait_seconds, 0.0))
        except asyncio.TimeoutError:
            raise ArchiveBusy("another task of this process is waiting for the turn") from None
    try:
        if _holders == 0:
            await _acquire(wait_seconds, on_wait)
            try:
                # Under the gate: no task of this process sends a request
                # before what the log calls for is in force.
                await _take_up()
            except BaseException:
                _release_all()
                raise
        _holders += 1
    finally:
        gate.release()
    try:
        yield
    finally:
        async with gate:
            _holders -= 1
            if _holders == 0:
                _released_at = time.time()
                _release_all()


async def _take_up() -> None:
    """The pause, the hard-block streak and the slower rate the incident log
    calls for (services/archive_events.resume_from_log), from what the process
    that held the turn before this one met. Never fails the turn."""
    try:
        from services import archive_events
        await archive_events.resume_from_log(others_since=_released_at)
    except Exception:
        pass
