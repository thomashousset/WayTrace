"""Self-host configuration panel API.

GET  /api/config         - effective values + metadata, grouped by pipeline stage
PUT  /api/config         - partial update {key: value}; validates, persists, applies hot
POST /api/config/reset   - {"keys": [...]} drops those overrides ({} drops all)
POST /api/config/restart - re-exec the server so restart-required settings take effect

Every endpoint 404s when config_panel_enabled is off (the hosted service).
"""
import asyncio
import multiprocessing
import os
import sys

from fastapi import APIRouter, HTTPException, Request
from loguru import logger

from config import settings
from services import identity, runtime_config

router = APIRouter()

_GROUPS = (
    ("instance", "Instance & identity"),
    ("archive", "Archive.org politeness"),
    ("commoncrawl", "Common Crawl"),
    ("selection", "Snapshot selection"),
    ("queue", "Scans & queue"),
    ("advanced", "Advanced"),
)

_SETUP_KEY = "setup_completed"


def _guard() -> None:
    if not settings.config_panel_enabled:
        raise HTTPException(status_code=404)


async def _json_body(request: Request):
    """The request body as JSON, or a 400. A body that is not JSON used to
    surface as a 500 with a traceback in the log."""
    try:
        return await request.json()
    except ValueError:
        raise HTTPException(status_code=400, detail="expected a JSON body")


# A text setting ends up in places that are one line wide: the page title, the
# User-Agent sent to archive.org, security.txt. Nothing legitimate needs a
# control character or more than a few hundred characters there.
_MAX_TEXT_SETTING = 500


def _check_text(key: str, value: object) -> None:
    if not isinstance(value, str):
        return
    if len(value) > _MAX_TEXT_SETTING:
        raise ValueError(f"{key}: longer than {_MAX_TEXT_SETTING} characters")
    if any(ord(ch) < 0x20 or ord(ch) == 0x7f for ch in value):
        raise ValueError(f"{key}: control characters are not allowed")


async def setup_completed() -> bool:
    """True once the first-run wizard has been completed or skipped."""
    from db import get_app_state
    return (await get_app_state(_SETUP_KEY)) == "1"


async def _mark_setup_completed() -> None:
    from db import set_app_state
    await set_app_state(_SETUP_KEY, "1")


def _describe(key: str, spec: runtime_config.Tunable) -> dict:
    return {
        "key": key,
        "type": spec.type,
        "value": getattr(settings, key),
        "default": runtime_config.boot_value(key),
        "recommended": spec.recommended,
        "min": spec.min,
        "max": spec.max,
        "step": spec.step,
        "unit": spec.unit,
        "restart": spec.restart,
        "risk": spec.risk,
        "infinite_at": spec.infinite_at,
        "choices": list(spec.choices) or None,
        "overridden": key in runtime_config.overrides(),
        "desc": spec.desc,
    }


@router.get("/api/config")
async def get_config():
    _guard()
    groups = []
    for gkey, gtitle in _GROUPS:
        items = [_describe(k, s) for k, s in runtime_config.TUNABLES.items()
                 if s.group == gkey]
        groups.append({"key": gkey, "title": gtitle, "settings": items})
    return {
        "enabled": True,
        "groups": groups,
        "setup_completed": await setup_completed(),
        "instance_id": await identity.get_instance_id(),
    }


@router.post("/api/config/complete-setup")
async def complete_setup():
    """Mark the first-run wizard done (whether completed or skipped) so it does
    not show again. Self-host only."""
    _guard()
    await _mark_setup_completed()
    return {"setup_completed": True}


@router.put("/api/config")
async def put_config(request: Request):
    _guard()
    body = await _json_body(request)
    if not isinstance(body, dict) or not body:
        raise HTTPException(status_code=400, detail="expected {key: value}")
    validated: dict[str, object] = {}
    for key, value in body.items():
        try:
            _check_text(key, value)
            validated[key] = runtime_config.coerce(key, value)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
    restart = runtime_config.apply(validated)
    await runtime_config.save_overrides(validated)
    return {"applied": sorted(validated), "restart_required": restart}


@router.post("/api/config/reset")
async def reset_config(request: Request):
    _guard()
    body = await _json_body(request)
    keys = body.get("keys") if isinstance(body, dict) else None
    if keys is not None and not (isinstance(keys, list)
                                 and all(isinstance(k, str) for k in keys)):
        raise HTTPException(status_code=400, detail="keys must be a list of setting names")
    await runtime_config.reset_keys(keys)
    return {"ok": True}


def _runs_under_a_supervisor() -> bool:
    """True when this process was started by another Python process that keeps
    it: a worker of `uvicorn --reload` or `--workers`. The supervisor holds
    the port, and a worker that re-executes the whole command starts a second
    server on it: "Address already in use", and nothing answers any more."""
    return multiprocessing.parent_process() is not None


async def _reexec_soon() -> None:
    # Let the HTTP response flush, then replace this process with a fresh copy
    # of the exact command that started it. os.execv works the same whether the
    # server runs bare (uvicorn), under Docker, or behind a process manager, so
    # the restart is portable and does not depend on the deployment.
    # orig_argv and not argv: started as `python -m uvicorn`, argv names a file
    # inside the package, which does not run as a script.
    await asyncio.sleep(0.4)
    command = [sys.executable, *sys.orig_argv[1:]]
    logger.info("Restarting: re-exec {}", command)
    os.execv(sys.executable, command)


@router.post("/api/config/restart")
async def restart_server():
    """Restart the server so restart-required settings take effect. Self-host
    only (the panel is disabled on the hosted build). Refused under a
    supervisor, where it used to stop the server for good."""
    _guard()
    if _runs_under_a_supervisor():
        raise HTTPException(status_code=409, detail={
            "error": "restart_unavailable",
            "message": "This server runs with --reload or --workers and cannot restart itself. "
                       "Stop it where it was started, and start it again."})
    asyncio.get_event_loop().create_task(_reexec_soon())
    return {"restarting": True}
