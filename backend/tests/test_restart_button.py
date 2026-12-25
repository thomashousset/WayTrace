"""The restart button of the Settings page restarts the server, or says no.

It re-executes the command that started the server. Under `uvicorn --reload`,
the command the README gave, the process it runs in is a worker: the new server
found the port taken by its own supervisor, and nothing answered any more.
Started as `python -m uvicorn`, it ran a file of the package that is not a
script, and did not come back either.
"""
import asyncio
import multiprocessing
import os
import sys

import pytest
from httpx import ASGITransport, AsyncClient

from config import settings
from routers import selfhost_config


def _answer(queue):
    queue.put(selfhost_config._runs_under_a_supervisor())


def test_a_worker_knows_it_has_a_supervisor():
    assert selfhost_config._runs_under_a_supervisor() is False
    # How uvicorn starts its workers (uvicorn/_subprocess.py).
    spawn = multiprocessing.get_context("spawn")
    queue = spawn.Queue()
    worker = spawn.Process(target=_answer, args=(queue,))
    worker.start()
    try:
        assert queue.get(timeout=60) is True
    finally:
        worker.join(10)


@pytest.mark.asyncio
async def test_the_restart_is_refused_where_it_would_stop_the_server(monkeypatch):
    from main import app
    monkeypatch.setattr(settings, "config_panel_enabled", True)
    restarts = []

    async def _no_reexec():
        restarts.append(1)
    monkeypatch.setattr(selfhost_config, "_reexec_soon", _no_reexec)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        monkeypatch.setattr(selfhost_config, "_runs_under_a_supervisor", lambda: True)
        refused = await client.post("/api/config/restart")
        await asyncio.sleep(0)
        assert refused.status_code == 409 and restarts == []
        assert refused.json()["detail"]["error"] == "restart_unavailable"
        monkeypatch.setattr(selfhost_config, "_runs_under_a_supervisor", lambda: False)
        assert (await client.post("/api/config/restart")).json() == {"restarting": True}
        await asyncio.sleep(0)
        assert restarts == [1]


@pytest.mark.parametrize("started", [
    ["python", "/venv/bin/uvicorn", "main:app", "--port", "8000"],
    ["python", "-m", "uvicorn", "main:app"],
])
@pytest.mark.asyncio
async def test_the_restart_runs_the_command_that_was_typed(monkeypatch, started):
    ran = []
    monkeypatch.setattr(sys, "orig_argv", started)
    monkeypatch.setattr(os, "execv", lambda path, argv: ran.append((path, argv)))
    await selfhost_config._reexec_soon()
    assert ran == [(sys.executable, [sys.executable, *started[1:]])]
