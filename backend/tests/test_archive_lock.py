"""One WayTrace at a time talks to archive.org on a machine.

A server and a command line each run their own rate governor, so side by side
they would send at the sum of both rates. Both take the file lock of
services/archive_lock.py: a scan of the server waits for a command-line scan to
end, and a preflight says the machine is busy instead of waiting long.
"""
import asyncio
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient

from services import archive_lock

_BACKEND = Path(__file__).resolve().parents[1]
_HOLD = r"""
import asyncio, sys, time
sys.path.insert(0, sys.argv[1])
from services.archive_lock import archive_turn

async def main(hold):
    async with archive_turn():
        print("held", flush=True)
        await asyncio.sleep(hold)

asyncio.run(main(float(sys.argv[2])))
"""


@pytest.fixture
def other_process(tmp_path):
    """Another WayTrace process holding the turn for a few seconds."""
    script = tmp_path / "hold.py"
    script.write_text(_HOLD)
    started = []

    def start(hold):
        proc = subprocess.Popen([sys.executable, str(script), str(_BACKEND), str(hold)],
                                stdout=subprocess.PIPE, text=True, env=dict(os.environ))
        assert proc.stdout.readline().strip() == "held"
        started.append(proc)
        return proc
    yield start
    for proc in started:
        proc.kill()
        proc.wait()


def test_tasks_of_one_process_share_the_turn():
    entered = []

    async def user(name):
        async with archive_lock.archive_turn(wait_seconds=1):
            entered.append(name)
            await asyncio.sleep(0.2)

    async def scenario():
        await asyncio.gather(user("a"), user("b"))
    asyncio.run(scenario())
    assert sorted(entered) == ["a", "b"]


def test_the_turn_is_given_back(other_process):
    async def scenario():
        async with archive_lock.archive_turn(wait_seconds=0):
            pass
        async with archive_lock.archive_turn(wait_seconds=0):
            return True
    assert asyncio.run(scenario())
    # Released for other processes too: one of them gets it at once.
    other_process(0)


def test_a_caller_that_will_not_wait_is_told_the_machine_is_busy(other_process):
    other_process(5)

    async def scenario():
        async with archive_lock.archive_turn(wait_seconds=0.3):
            return True
    started = time.monotonic()
    with pytest.raises(archive_lock.ArchiveBusy):
        asyncio.run(scenario())
    assert time.monotonic() - started < 3


@pytest.mark.asyncio
async def test_a_preflight_answers_busy_while_another_process_scans(other_process, monkeypatch, tmp_path):
    import routers.scan as scan_module
    from main import app
    from services import cdx
    # No index of the domain kept: one would be served without the turn.
    monkeypatch.setattr(cdx, "_CACHE_DIR", tmp_path / "cache")
    other_process(5)
    monkeypatch.setattr(scan_module, "_PREFLIGHT_TURN_WAIT_SECONDS", 0.3)

    async def _never(domain):          # the index must not be asked for
        raise AssertionError("the preflight reached archive.org")
    monkeypatch.setattr(scan_module, "_fetch_index", _never)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        r = await c.post("/api/scan/preflight", json={"domain": "example.com"})
    assert r.status_code == 503
    assert r.json()["detail"]["error"] == "archive_busy_local"


@pytest.mark.asyncio
async def test_a_scan_waits_for_another_process_before_reaching_archive_org(other_process, monkeypatch):
    import routers.scan as scan_module
    holder = other_process(1.5)
    reached = []

    async def _pipeline(*args, **kwargs):
        reached.append(time.monotonic())
    monkeypatch.setattr(scan_module, "_scan_pipeline", _pipeline)

    asked = time.monotonic()
    async with scan_module._archive_turn_for_scan("job-x"):
        await scan_module._scan_pipeline()
    # The other process held the turn for 1.5 s: the scan waited for it.
    assert reached and reached[0] - asked >= 1.0
    holder.wait(timeout=10)


def test_a_lock_file_this_user_cannot_write_still_makes_it_wait(tmp_path, monkeypatch):
    """Another user's lock file, readable but not writable here (the host's
    user and the container's on one /data volume): it used to be skipped,
    and with it the only lock the two had in common."""
    from config import settings
    monkeypatch.setattr(settings, "database_url", str(tmp_path / "wt.db"))
    monkeypatch.setenv("WAYTRACE_LOCK_DIR", str(tmp_path / "private"))
    (tmp_path / "private").mkdir()
    shared = tmp_path / ".waytrace-archive.lock"
    shared.write_text("")
    os.chmod(shared, 0o444)
    probe = r"""
import fcntl, sys
with open(sys.argv[1]) as handle:
    try:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        print("free")
    except BlockingIOError:
        print("held")
"""

    def other_user_sees():
        return subprocess.run([sys.executable, "-c", probe, str(shared)],
                              capture_output=True, text=True, timeout=30).stdout.strip()

    async def scenario():
        async with archive_lock.archive_turn(wait_seconds=0):
            return other_user_sees()
    try:
        assert asyncio.run(scenario()) == "held"
        assert other_user_sees() == "free"
        assert shared.read_text() == ""          # no pid written where it cannot be
    finally:
        os.chmod(shared, 0o600)
