"""The suite keeps its database, log and CDX cache out of the repository.

Importing the application used to open `logs/waytrace.log` at the repository
root and every run appended to it (14 MB after a dozen runs), while the default
database and CDX cache paths pointed there too. conftest.py now sends all three
to a temporary directory before the application is imported.
"""
import tempfile
from pathlib import Path

from config import settings


def test_database_log_and_cache_live_in_a_temporary_directory():
    import main
    from services import cdx

    tmp = Path(tempfile.gettempdir()).resolve()
    paths = {
        "database": Path(settings.database_url),
        "log": main._log_file_path(),
        "CDX cache": cdx._CACHE_DIR,
    }
    for what, path in paths.items():
        assert path is not None, what
        assert tmp in Path(path).resolve().parents, f"{what} is at {path}"
