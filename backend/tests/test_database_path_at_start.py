"""DATABASE_URL with "~" or a folder still to be made.

The command line expanded "~" and made the folder; the server passed the
setting as it was to SQLite, which could open neither: "unable to open
database file", and the application did not start.
"""
import pytest

import db as dbmod
from config import settings
from services import runtime_config


@pytest.mark.asyncio
async def test_the_server_starts_on_a_database_under_home_in_a_folder_to_make(tmp_path, monkeypatch):
    import main

    async def _idle(*a, **k):
        return None
    monkeypatch.setattr(main, "queue_worker_loop", _idle)
    monkeypatch.setattr(main, "cleanup_loop", _idle)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(settings, "database_url", "~/not/yet/wt.db")
    monkeypatch.setattr(settings, "log_dir", str(tmp_path / "logs"))
    runtime_config.reset_state_for_tests()
    try:
        async with main.lifespan(main.app):
            assert dbmod._db_path == str(tmp_path / "not" / "yet" / "wt.db")
    finally:
        runtime_config.reset_state_for_tests()
        dbmod._db_path = None
    assert (tmp_path / "not" / "yet" / "wt.db").is_file()
