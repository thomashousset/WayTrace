"""Background asyncio tasks: queue worker + expired jobs cleanup.

Wired up in main.py's lifespan. Each task is its own coroutine and
keeps running until cancelled at shutdown.
"""
from __future__ import annotations

import asyncio
import math
import time
from typing import Awaitable, Callable

from loguru import logger

from config import settings
from db import delete_expired_jobs
from services import archive_health, archive_rate, sources


# A pause shorter than this does not hold the queue: the scan waits it out.
_PAUSE_WORTH_WAITING = 5.0


def _archive_held() -> bool:
    return (archive_health.is_open() or archive_health.index_is_open()
            or archive_rate.hold_remaining() > _PAUSE_WORTH_WAITING)


def _can_start(job: dict) -> bool:
    """Whether a waiting scan has anything to do while archive.org is left
    alone: one that asks it nothing (Common Crawl alone), or, when only the
    capture index is, one whose pages are already chosen."""
    if not sources.reads_wayback(sources.scan_source(job.get("config"))):
        return True
    if archive_health.is_open() or archive_rate.hold_remaining() > _PAUSE_WORTH_WAITING:
        return False
    return bool(job.get("selected_snapshots"))


def _due(job: dict) -> bool:
    """Past its not_before (time.monotonic()): a scan launched although its
    index had just failed waits until the index may be asked again
    (routers.scan.create_scan)."""
    return (job.get("not_before") or 0.0) <= time.monotonic()


def held_for(job: dict) -> dict | None:
    """Why a waiting scan does not start, for the pages that follow it:
    {"seconds": the least it still waits, "by": "block" when archive.org
    refuses this server, "asked" when archive.org asked for the pause, "own"
    when this server decided it after failures}. None when nothing holds it
    back but the scans ahead of it. Worked out at each call and never kept:
    the pause is the whole server's, the same for every account, and says
    nothing of anybody else's scans."""
    if job.get("status") != "queued":
        return None
    waits = [((job.get("not_before") or 0.0) - time.monotonic(), "own")]
    if sources.reads_wayback(sources.scan_source(job.get("config"))):
        if archive_health.is_open():
            waits.append((archive_health.seconds_remaining(),
                          "block" if archive_health.is_hard_block() else "own"))
        if archive_rate.hold_remaining() > _PAUSE_WORTH_WAITING:
            waits.append((archive_rate.hold_remaining(), archive_rate.hold_reason() or "own"))
        if archive_health.index_is_open() and not job.get("selected_snapshots"):
            waits.append((archive_health.index_seconds_remaining(), "own"))
    seconds, by = max(waits, key=lambda w: w[0])
    return {"seconds": math.ceil(seconds), "by": by} if seconds > 0 else None


def keeps_waiting(job: dict) -> bool:
    """Whether a new scan goes to the queue even with a slot free, for the
    worker to start it: held back by a pause (held_for), or, after a block
    and until archive.org has answered again, for the worker to start the
    scans that read it one at a time."""
    return held_for(job) is not None or (
        archive_health.block_unproven() and sources.reads_wayback(sources.scan_source(job.get("config"))))


async def _one_reads_archive(store) -> bool:
    """Whether a scan holding a slot reads the Wayback Machine."""
    for job_id in list(store.active):
        job = await store.get_job(job_id)
        if job and sources.reads_wayback(sources.scan_source(job.get("config"))):
            return True
    return False


async def queue_worker_tick(store, run_scan: Callable[[str], Awaitable[None]]) -> str | None:
    """Promote one waiting job to active if a slot is free.

    Returns the promoted job_id, or None if nothing to do.
    Side effect: schedules an asyncio task running run_scan(job_id).

    While archive.org is left alone the queue waits with it. A scan started
    then could not send a request: it ended at once, and one block emptied the
    whole queue, six scans in a tenth of a second, each saved failed or, its
    index being in the cache, complete with no page read.

    After a block, one scan finds out whether it is over: with several
    slots, the next one that reads archive.org waits for a clean answer
    (archive_health.block_unproven).
    """
    held = _archive_held()
    probing = archive_health.block_unproven() and await _one_reads_archive(store)

    def ready(job: dict) -> bool:
        if not _due(job):
            return False
        if probing and sources.reads_wayback(sources.scan_source(job.get("config"))):
            return False
        return _can_start(job) if held else True

    job_id = await store.take_next(ready=ready)
    if job_id is None:
        return None
    asyncio.create_task(run_scan(job_id))
    return job_id


async def queue_worker_loop(
    store, run_scan: Callable[[str], Awaitable[None]], tick_seconds: float = 0.2
) -> None:
    """Long-running coroutine: poll the queue and dispatch waiting jobs."""
    logger.info("Queue worker started (tick={}s)", tick_seconds)
    while True:
        try:
            await queue_worker_tick(store, run_scan)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Queue worker tick failed")
        await asyncio.sleep(tick_seconds)


async def cleanup_loop() -> None:
    """Long-running coroutine: hourly deletion of expired jobs."""
    logger.info("Cleanup loop started (interval={}s)", settings.cleanup_interval_seconds)
    while True:
        try:
            n = await delete_expired_jobs()
            if n:
                logger.info("Cleanup removed {} expired jobs", n)
            # The archive.org incident log has its own, longer retention than
            # the scans: it exists to compare one month with another, which a
            # 14-day window would make impossible.
            from services import archive_events
            gone = await archive_events.purge()
            if gone:
                logger.info("Cleanup removed {} archive events past retention", gone)
            # The cached capture indexes are named after the domains that were
            # looked at: they follow the scans out, and stay under a size.
            from services import cdx
            purged = await cdx.purge_cache()
            if purged["removed"]:
                logger.info("Cleanup removed {} cached index files", purged["removed"])
            # The archived pages kept on disk, when they are: those of the
            # scans just deleted, and past their age or their size bound.
            from services import page_cache
            dropped = await page_cache.sweep()
            if dropped:
                logger.info("Cleanup removed {} kept pages", dropped)
            # The log names them too.
            from services import log_files
            await asyncio.to_thread(log_files.purge_sync)
            from db import maintain, merge_page_index
            # The words of the pages deleted since the last time, before the
            # log that still holds them is truncated. One that fails goes on
            # the next time, and stops nothing of what follows.
            try:
                await merge_page_index()
            except Exception:
                logger.exception("The index of the pages was not merged")
            await maintain()  # PRAGMA optimize + WAL checkpoint
            # The scans saved before the index of shared values existed, or
            # that could not be written in it. Last: on the first start after
            # an update there may be hundreds of them, read one at a time.
            from services import value_index
            await value_index.catch_up()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Cleanup loop failed")
        await asyncio.sleep(settings.cleanup_interval_seconds)
