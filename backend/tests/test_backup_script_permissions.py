"""A database backup is readable by its owner only.

The archive holds account emails and the full findings of scans. backup.sh
wrote it with the mode docker cp gave it, 0644, into a directory any account
on the server could list, so every local user could read every backup.

The script runs here against a stand-in for docker that hands the copy out on
its standard output, as docker exec cat does, under a permissive umask, and
the test checks what lands on disk. A backup that is interrupted leaves no
copy behind.
"""
import os
import shutil
import stat
import subprocess
import time
from pathlib import Path

import pytest

_SCRIPT = Path(__file__).resolve().parents[2] / "deploy" / "scripts" / "backup.sh"

_FAKE_DOCKER = """#!/bin/sh
# exec CONTAINER python -c ... / exec CONTAINER rm -f ... : nothing to do here.
# exec CONTAINER cat /data/.wt-backup.db : the copy, on standard output.
if [ "$1" = "exec" ] && [ "$3" = "cat" ]; then
    printf 'SQLite format 3'
fi
exit 0
"""


pytestmark = [
    pytest.mark.skipif(not _SCRIPT.exists(), reason="deploy scripts are not part of this tree"),
    pytest.mark.skipif(shutil.which("bash") is None or shutil.which("gzip") is None, reason="needs bash and gzip"),
]


def _run(tmp_path, **programs):
    bindir = tmp_path / "bin"
    bindir.mkdir(exist_ok=True)
    for name, text in {"docker": _FAKE_DOCKER, **programs}.items():
        (bindir / name).write_text(text)
        (bindir / name).chmod(0o755)
    backups = tmp_path / "backups"

    env = {
        "PATH": f"{bindir}{os.pathsep}{os.environ.get('PATH', '')}",
        "HOME": str(tmp_path),
        "BACKUP_DIR": str(backups),
    }
    # A permissive umask, as a cron shell may have: the script must not rely on it.
    done = subprocess.run(["bash", "-c", f"umask 022; exec bash {_SCRIPT}"], env=env,
                          capture_output=True, timeout=60)
    return done.returncode, backups


def test_backup_is_private(tmp_path):
    code, backups = _run(tmp_path)
    assert code == 0

    written = list(backups.glob("waytrace-*.db.gz"))
    assert len(written) == 1
    assert stat.S_IMODE(written[0].stat().st_mode) == 0o600
    assert stat.S_IMODE(backups.stat().st_mode) == 0o700


@pytest.mark.parametrize("stopped", ["cat", "gzip"])
def test_an_interrupted_backup_leaves_no_copy(tmp_path, stopped):
    """The rotation only looked for finished archives, so this one stayed."""
    calls = tmp_path / "calls"
    docker = _FAKE_DOCKER.replace("exit 0", f'echo "$*" >> {calls}\n[ "$3" != {stopped} ]')
    code, backups = _run(tmp_path, gzip="#!/bin/sh\nexit 1\n", docker=docker)
    assert code == 1
    assert list(backups.iterdir()) == []
    assert calls.read_text().splitlines()[-1] == "exec waytrace rm -f /data/.wt-backup.db"


def test_a_backup_leaves_the_copy_of_the_next_one_alone(tmp_path):
    """The one of the night and the one of a deploy use the same name in the
    container. The first removed it once more at its end, minutes of
    compression later: the second had begun, and failed."""
    calls = tmp_path / "calls"
    docker = _FAKE_DOCKER.replace("exit 0", f'echo "$*" >> {calls}')
    gzip = f'#!/bin/sh\necho gzip >> {calls}\nexec {shutil.which("gzip")} "$@"\n'
    assert _run(tmp_path, gzip=gzip, docker=docker)[0] == 0
    assert calls.read_text().splitlines()[-2:] == ["exec waytrace rm -f /data/.wt-backup.db", "gzip"]


def test_the_rotation_takes_the_copies_left_by_an_interrupted_backup(tmp_path):
    backups = tmp_path / "backups"
    backups.mkdir()
    for name, days in (("waytrace-20260101-030001.db", 40), ("waytrace-20260101-030001.db.gz", 40), ("waytrace-20260201-030001.db.gz", 2)):
        (backups / name).write_bytes(b"x")
        then = time.time() - days * 86400
        os.utime(backups / name, (then, then))
    assert _run(tmp_path)[0] == 0
    left = {p.name for p in backups.iterdir()}
    assert "waytrace-20260201-030001.db.gz" in left and len(left) == 2
