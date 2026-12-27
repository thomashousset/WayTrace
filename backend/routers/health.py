from __future__ import annotations

import time

from fastapi import APIRouter, HTTPException

from config import APP_VERSION, settings
from models import HealthResponse, StatsResponse
from services import archive_events, archive_health, archive_rate, background_tasks, maintenance, page_cache, scan_archive
from services import sources as scan_sources
from store import store

router = APIRouter(prefix="/api", tags=["health"])

_start_time: float = 0.0


def set_start_time() -> None:
    global _start_time
    _start_time = time.monotonic()


@router.get("/health", response_model=HealthResponse)
async def health():
    active = await store.active_count()
    from services import identity
    return HealthResponse(
        status="ok",
        active_jobs=active,
        uptime_seconds=round(time.monotonic() - _start_time, 1),
        version=APP_VERSION,
        commit=settings.waytrace_commit,
        built_at=settings.waytrace_built_at,
        instance=identity.fingerprint(await identity.get_instance_id()),
    )


@router.get("/archive-status")
async def archive_status():
    """Public archive.org health (ok / slow / paused) so the UI can warn users.
    Includes the live adaptive request rate so it can be watched auto-tuning."""
    return {**archive_health.status(), "rate_per_minute": archive_rate.current_rate_per_minute()}


@router.get("/diagnostics")
async def diagnostics():
    """What to read after archive.org has slowed this server down or blocked
    it: the rate in force, the state of the breaker, what was sent and what
    came back wrong since the process started and over the last day, and the
    summary of the last scans.

    For whoever runs the instance: answered only where the Settings page is
    (CONFIG_PANEL_ENABLED), 404 otherwise. It names no domain and no scan."""
    if not settings.config_panel_enabled:
        raise HTTPException(status_code=404)
    from services import cdx
    day = await archive_events.counts(hours=24)
    counted = archive_events.totals()
    return {
        "uptime_seconds": round(time.monotonic() - _start_time, 1),
        "rate": {
            "per_minute": archive_rate.current_rate_per_minute(),
            "start": settings.archive_rate_per_minute,
            "min": settings.archive_rate_min,
            "max": settings.archive_rate_max,
            "pause_remaining": round(archive_rate.hold_remaining(), 1),
            "refusals": counted["refusals"],
            "pauses": counted["pauses"],
            "paused_seconds": counted["paused_seconds"],
        },
        "breaker": archive_health.snapshot(),
        "requests": counted["requests"],
        "incidents": {
            "since_start": counted["incidents"],
            "last_24h": {f"{endpoint}/{kind}": n for (endpoint, kind), n in sorted(day.items())},
            "last": archive_events.last_incident(),
        },
        "queue": {"active": len(store.active), "waiting": len(store.waiting)},
        "index_cache": await cdx.cache_stats(),
        **({"page_cache": await page_cache.stats()} if page_cache.enabled() else {}),
        "last_scans": archive_events.recent_scans(),
        # Common Crawl's lanes, apart from archive.org's figures above.
        **({"commoncrawl": _commoncrawl_diagnostics()} if settings.commoncrawl_enabled else {}),
    }


def _commoncrawl_diagnostics() -> dict:
    from services import cc_politeness
    return cc_politeness.diagnostics()


# Longest snapshot list a scan request may carry: the bound declared on
# JobCreate.selected_snapshots, read from the model so the two cannot drift.
def _max_selected_snapshots() -> int:
    from models import JobCreate
    for meta in JobCreate.model_fields["selected_snapshots"].metadata:
        bound = getattr(meta, "max_length", None)
        if isinstance(bound, int):
            return bound
    return 0


_MAX_SELECTED_SNAPSHOTS = _max_selected_snapshots()

# The banner threshold: this many WAITING scans reads as "high traffic".
BUSY_WAITING_THRESHOLD = 3

# When the last scan was submitted, for the homepage status strip.
# /service-status is polled by every open tab, so the DB is only re-asked once a
# minute.
#
# A TIMESTAMP is cached, never an age. An age computed here would be up to a
# minute stale by the time it is displayed; a timestamp stays correct however
# long it sits in the cache, and the browser turns it into "5 min ago" at the
# moment it paints.
_LAST_SCAN_TTL = 60.0
_last_scan_cache: dict = {"value": None, "ts": 0.0}


async def _last_scan_at() -> str | None:
    now = time.monotonic()
    if now - _last_scan_cache["ts"] > _LAST_SCAN_TTL:
        import db as _db
        _last_scan_cache["value"] = await _db.last_scan_created_at()
        _last_scan_cache["ts"] = now
    return _last_scan_cache["value"]


@router.get("/service-status")
async def service_status():
    """One-call status for the frontend banner: archive.org health plus
    WayTrace's own load and the operator maintenance flag. Never 500s; each
    sub-payload degrades independently."""
    try:
        archive = {**archive_health.status(),
                   "rate_per_minute": archive_rate.current_rate_per_minute()}
    except Exception:
        archive = {"state": "ok", "cooldown_remaining": 0, "message": ""}
    try:
        active, waiting = len(store.active), len(store.waiting)
        # A scan a pause of archive.org holds back, the slot maybe free, is
        # not one more in a crowd: its own page says what it waits for.
        crowd = sum(1 for job_id in list(store.waiting)
                    if background_tasks.held_for(store._jobs.get(job_id) or {}) is None)
    except Exception:
        active, waiting, crowd = 0, 0, 0
    try:
        last_scan_at = await _last_scan_at()
    except Exception:
        last_scan_at = None
    if maintenance.is_enabled():
        state = "maintenance"
    elif crowd >= BUSY_WAITING_THRESHOLD:
        state = "busy"
    else:
        state = "ok"
    # First-run gate for the self-host wizard. True (never route to setup) when
    # the panel is off (hosted) so the wizard is a self-host-only concern.
    if settings.config_panel_enabled:
        try:
            from routers.selfhost_config import setup_completed as _setup_done
            setup_ok = await _setup_done()
        except Exception:
            setup_ok = True
    else:
        setup_ok = True
    return {
        "archive": archive,
        "service": {
            "state": state,
            "active": active,
            "waiting": waiting,
            "max_active": settings.max_active_total,
            "max_queue": settings.max_queue_total,
            "maintenance": maintenance.is_enabled(),
            "maintenance_message": maintenance.message() or None,
            "notice": maintenance.notice() or None,
            "last_scan_at": last_scan_at,
            "retention_days": settings.scan_retention_days,
            "config_panel": settings.config_panel_enabled,
            "setup_completed": setup_ok,
            # What the scope page needs to say the truth about this instance:
            # the ceiling a scan is trimmed to (0 = none) and the longest
            # snapshot list a scan request may carry. Read from the settings,
            # so the page never states a limit the server does not apply.
            "snapshot_ceiling": max(int(settings.hosted_snapshot_ceiling or 0), 0),
            "max_selected_snapshots": _MAX_SELECTED_SNAPSHOTS,
            # The archives a scan may read here: ["wayback"], plus
            # "commoncrawl" when COMMONCRAWL_ENABLED is set. The scan form
            # offers the choice only when there is one.
            "sources": scan_sources.available(),
            # Whether a scan may be opened from a file, and how large it may
            # be: the page offers it only then.
            "scan_import": scan_archive.import_enabled(),
            "scan_import_max_bytes": scan_archive.MAX_FILE_BYTES,
            # Only when pages are kept on disk: a scan may then take less
            # time than its number of pages says.
            **({"page_cache": True} if page_cache.enabled() else {}),
        },
        **({"commoncrawl": _commoncrawl_status()} if settings.commoncrawl_enabled else {}),
    }


def _commoncrawl_status() -> dict:
    """ok / slow / paused for Common Crawl, as `archive` is for archive.org."""
    try:
        from services import cc_politeness
        return cc_politeness.status()
    except Exception:
        return {"state": "ok", "cooldown_remaining": 0, "message": ""}


@router.get("/stats", response_model=StatsResponse)
async def stats():
    active = await store.active_count()
    return StatsResponse(
        total_scans_run=store.total_scans_run,
        active_jobs=active,
    )
