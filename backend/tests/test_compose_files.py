"""The compose files a self-hoster runs must honour their .env and stay local.

README says `cp .env.example .env` then `docker compose up -d`. .env is kept
out of the image by .dockerignore, and neither compose file passed it in, so
every setting a self-hoster wrote there (OPERATOR_CONTACT, the snapshot
ceiling, the rate knobs) was silently ignored inside the container. The
hot-reload file also published on 0.0.0.0, opening the scan endpoint to the
whole LAN, while the main file binds to loopback on purpose.

Read as text: PyYAML is not a dependency, and these are the two lines that
matter.
"""
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
FILES = ["docker-compose.yml", "docker-compose.dev.yml"]


@pytest.mark.parametrize("name", FILES)
def test_compose_hands_over_the_dot_env(name):
    text = (ROOT / name).read_text()
    assert re.search(r"^\s*env_file:\s*\n\s*-\s*path:\s*\.env\s*\n\s*required:\s*false", text, re.M), name


@pytest.mark.parametrize("name", FILES)
def test_compose_publishes_on_loopback_only(name):
    text = (ROOT / name).read_text()
    ports = re.findall(r'^\s*-\s*"([^"]+:\d+)"', text, re.M)
    assert ports, name
    assert all(p.startswith("127.0.0.1:") for p in ports), (name, ports)


@pytest.mark.parametrize("name", FILES)
def test_the_database_stays_on_the_volume(name):
    # environment: wins over env_file, so a DATABASE_URL copied from a
    # bare-metal .env can never move the database off /data.
    assert "DATABASE_URL=/data/waytrace.db" in (ROOT / name).read_text()


def test_the_log_level_of_the_dot_env_wins_in_the_container():
    # environment: wins over env_file. A fixed LOG_LEVEL=INFO there meant the
    # value written in .env never reached the server. The line now takes the
    # value from .env (compose reads it for ${...} too) and falls back to INFO.
    text = (ROOT / "docker-compose.yml").read_text()
    assert re.search(r"^\s*-\s*LOG_LEVEL=\$\{LOG_LEVEL:-INFO\}\s*$", text, re.M)
    assert not re.search(r"^\s*-\s*LOG_LEVEL=[A-Za-z]+\s*$", text, re.M)


def test_a_log_level_in_another_case_does_not_stop_the_server(monkeypatch):
    # Now that the .env value arrives, it has to be one the logger accepts:
    # loguru refuses "debug" at import.
    from config import Settings
    for written, read in [("debug", "DEBUG"), (" Warning ", "WARNING"), ("INFO", "INFO"),
                          ("verbose", "INFO"), ("", "INFO")]:
        monkeypatch.setenv("LOG_LEVEL", written)
        assert Settings(_env_file=None).log_level == read


# --- The container gets nothing it does not use --------------------------------
# The process runs as an ordinary user, binds port 8000 and writes to /data.
# Code running inside it (a C parser fed third-party HTML, a dependency) should
# find no capability to use, no way to gain one, and no filesystem to settle in.

def _service_block(name):
    text = (ROOT / name).read_text()
    return text[text.index("  waytrace:"):text.index("\nvolumes:")]


@pytest.mark.parametrize("name", FILES)
def test_compose_drops_every_capability(name):
    assert re.search(r"^    cap_drop:\s*\n\s*-\s*ALL\s*$", _service_block(name), re.M), name


@pytest.mark.parametrize("name", FILES)
def test_compose_forbids_gaining_privileges(name):
    assert re.search(r"^    security_opt:\s*\n\s*-\s*no-new-privileges:true\s*$",
                     _service_block(name), re.M), name


@pytest.mark.parametrize("name", FILES)
def test_compose_root_filesystem_is_read_only_with_a_tmp(name):
    block = _service_block(name)
    assert re.search(r"^    read_only:\s*true\s*$", block, re.M), name
    # Python and SQLite both expect a writable temp directory.
    assert re.search(r"^    tmpfs:\s*\n\s*-\s*/tmp\s*$", block, re.M), name
    # Everything the app writes is on the volume, which stays writable.
    assert re.search(r"^\s*-\s*waytrace-data:/data\s*$", block, re.M), name


def test_every_path_the_app_writes_to_is_under_the_database_directory(tmp_path, monkeypatch):
    # The read-only root is only safe while this holds: the log and the CDX
    # cache default to the directory of the database, which compose pins to
    # /data. A new default elsewhere would fail silently in the container.
    import main
    from config import Settings, settings
    from services import cdx
    monkeypatch.setattr(settings, "database_url", str(tmp_path / "waytrace.db"))
    monkeypatch.setattr(settings, "log_dir", "")
    monkeypatch.setattr(settings, "cdx_cache_dir", "")
    assert main._log_file_path().parent.parent == tmp_path
    assert cdx._default_cache_dir().parent == tmp_path
    # The suite points both at a scratch directory through the environment
    # (conftest.py); what is checked here is the default a container gets.
    monkeypatch.delenv("LOG_DIR", raising=False)
    monkeypatch.delenv("CDX_CACHE_DIR", raising=False)
    assert Settings(_env_file=None).log_dir == "" and Settings(_env_file=None).cdx_cache_dir == ""
