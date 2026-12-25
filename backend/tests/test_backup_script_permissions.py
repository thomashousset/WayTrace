"""A database backup is readable by its owner only.

The archive holds account emails and the full findings of scans. backup.sh
wrote it with the mode docker cp gave it, 0644, into a directory any account
on the server could list, so every local user could read every backup.

The script runs here against a stand-in for docker that writes the copy with
0644, as the real one does, and the test checks what lands on disk.
"""
import os
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

_SCRIPT = Path(__file__).resolve().parents[2] / "deploy" / "scripts" / "backup.sh"

_FAKE_DOCKER = """#!/bin/sh
# exec CONTAINER python -c ... / exec CONTAINER rm -f ... : nothing to do here.
# cp CONTAINER:/tmp/wt-backup.db OUT : write a copy with the container's mode.
if [ "$1" = "cp" ]; then
    printf 'SQLite format 3' > "$3"
    chmod 644 "$3"
fi
exit 0
"""


@pytest.mark.skipif(not _SCRIPT.exists(), reason="deploy scripts are not part of this tree")
@pytest.mark.skipif(shutil.which("bash") is None or shutil.which("gzip") is None,
                    reason="needs bash and gzip")
def test_backup_is_private(tmp_path):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    docker = bindir / "docker"
    docker.write_text(_FAKE_DOCKER)
    docker.chmod(0o755)
    backups = tmp_path / "backups"

    env = {
        "PATH": f"{bindir}{os.pathsep}{os.environ.get('PATH', '')}",
        "HOME": str(tmp_path),
        "BACKUP_DIR": str(backups),
    }
    # A permissive umask, as a cron shell may have: the script must not rely on it.
    subprocess.run(["bash", "-c", f"umask 022; exec bash {_SCRIPT}"], env=env,
                   check=True, capture_output=True, timeout=60)

    written = list(backups.glob("waytrace-*.db.gz"))
    assert len(written) == 1
    assert stat.S_IMODE(written[0].stat().st_mode) == 0o600
    assert stat.S_IMODE(backups.stat().st_mode) == 0o700
