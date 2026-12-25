"""A log level saved on the Settings page is applied by the restart it asks for.

The log sinks are opened while main.py is being imported, before the stored
overrides are loaded. The panel saved the level, said a restart was needed,
and the restart opened the sinks at the environment's level again: the
setting never did anything.
"""
import json

import pytest
import pytest_asyncio
from loguru import logger

import db as dbmod
from config import settings
from services import runtime_config


@pytest_asyncio.fixture
async def boot(tmp_path, monkeypatch):
    """Start the application the way uvicorn does (its lifespan), on a
    database of its own, logging to a folder of its own."""
    import main

    saved_level = settings.log_level
    monkeypatch.setattr(settings, "database_url", str(tmp_path / "wt.db"))
    monkeypatch.setattr(settings, "log_dir", str(tmp_path / "logs"))
    monkeypatch.setattr(settings, "log_level", "INFO")

    # The two background loops are not what is tested, and stopping them in
    # the middle of a database call leaves a worker thread answering a loop
    # that is gone.
    async def _idle(*a, **k):
        return None
    monkeypatch.setattr(main, "queue_worker_loop", _idle)
    monkeypatch.setattr(main, "cleanup_loop", _idle)
    runtime_config.reset_state_for_tests()
    main._configure_logging()                  # what the import did, at INFO
    await dbmod.init_db(settings.database_url)
    log_file = tmp_path / "logs" / "waytrace.log"

    async def _start(overrides: dict | None):
        if overrides is not None:
            await dbmod.set_app_state("cfg_overrides", json.dumps(overrides))
        return main.lifespan(main.app)

    _start.log_file = log_file
    yield _start
    settings.log_level = saved_level
    runtime_config.reset_state_for_tests()
    dbmod._db_path = None
    monkeypatch.undo()
    main._configure_logging()


@pytest.mark.asyncio
async def test_a_saved_log_level_is_in_force_after_the_restart(boot):
    async with await boot({"log_level": "DEBUG"}):
        assert settings.log_level == "DEBUG"
        logger.debug("debug line after an override to DEBUG")
    assert "debug line after an override to DEBUG" in boot.log_file.read_text(encoding="utf-8")


@pytest.mark.asyncio
async def test_a_saved_quieter_level_silences_the_lines_below_it(boot):
    async with await boot({"log_level": "ERROR"}):
        logger.warning("warning line under an override to ERROR")
        logger.error("error line under an override to ERROR")
    text = boot.log_file.read_text(encoding="utf-8")
    assert "error line under an override to ERROR" in text
    assert "warning line under an override to ERROR" not in text


@pytest.mark.asyncio
async def test_without_an_override_the_sinks_are_left_as_they_were(boot, monkeypatch):
    import main
    reopened = []
    monkeypatch.setattr(main, "_configure_logging", lambda: reopened.append(1))
    async with await boot(None):
        logger.debug("debug line with no override")
    assert reopened == []
    assert "debug line with no override" not in boot.log_file.read_text(encoding="utf-8")
