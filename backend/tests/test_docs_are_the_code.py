"""What the documents say of the API and the schema, held against the code.

Each assertion is a value the code gives and the documents left out, or a
sentence of theirs the code contradicted."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _doc(name: str) -> str:
    return (ROOT / name).read_text(encoding="utf-8")


def _code(name: str) -> str:
    return (ROOT / "backend" / name).read_text(encoding="utf-8")


def test_every_reason_a_capture_has_no_text_is_in_the_api():
    from services import page_history
    table = _doc("docs/API.md").split("| `why` | |")[1].split("\n\n")[0]
    named = set(re.findall(r"`([a-z_]+)`", table))
    assert set(page_history.NO_TEXT) <= named, set(page_history.NO_TEXT) - named


def test_the_codes_the_routes_answer_are_listed():
    api, schema = _doc("docs/API.md"), _doc("docs/SCHEMA.md")
    # The inventory that cannot be read, a scan without text, a list of
    # files that could not be built.
    assert '"unreadable"' in _code("routers/public.py") and "`unreadable`, an inventory that could not be read" in api
    assert '"no_text"' in _code("services/page_changes.py") and 'reason: "no_text"' in api
    assert 'reason="error"' in _code("routers/scan.py") and "`error` (the list could not be built)" in api
    # What a running scan already shows, and what a comparison says of a file.
    assert '"live_preview"' in _code("routers/public.py") and "`live_preview`, the first values found" in api
    assert '"imported": false' in api and "and `imported`,\nwhether it was read from a file" in api
    # The sample report has no archive, and an import can time out.
    assert "except `export.waytrace`\n(`409`, `not_archivable`)" in api
    assert '"upload_timeout"' in _code("routers/scan_archive.py") and "`408` (`upload_timeout`" in api
    errors = api[api.index("## Errors"):]
    for code in ("sample_report", "not_archivable", "import_busy", "restart_unavailable", "not_completed"):
        assert f"`{code}`" in errors, code
    # Common Crawl records that are a redirect, or not a response.
    assert '"redirect"' in _code("services/cc_fetch.py") and '"warc_type"' in _code("services/warc.py")
    failures = re.search(r"^\| `failures` \|.*$", schema, re.M).group(0)
    assert "`redirect`" in failures and "`warc_type`" in failures


def test_the_schema_no_longer_contradicts_itself():
    schema = _doc("docs/SCHEMA.md")
    assert "The categories a scan was asked for are not recorded" not in schema
    assert "`meta.categories_searched` tells them apart" in schema
    # A scan stopped by refusals counts every page it did not ask for.
    assert "Below `snapshots_analyzed` when the download stopped early" not in schema
    assert "even those never asked for. Below `snapshots_analyzed` only when the time ran out" in schema
    # The dates are those of the period asked for, before duplicates and the cap.
    for doc in (schema, _doc("docs/API.md")):
        assert "page selected" not in doc and "page it chose" not in doc


def test_the_architecture_names_every_router_and_the_views():
    hosted = set()
    diagram = _doc("docs/ARCHITECTURE.md").split("```")[1]
    for path in sorted((ROOT / "backend/routers").glob("*.py")):
        if path.name != "__init__.py" and path.name not in hosted:
            assert f"── {path.name}" in diagram, path.name
    assert "or\n  whatever has come once five seconds have passed" in _doc("docs/ARCHITECTURE.md")
    assert "_BATCH_MAX_WAIT_SECONDS = 5.0" in _code("routers/scan.py")
    views = _doc("frontend/README.md")
    for route in ("#/setup", "#/themes", "#/changelog", "#/legal"):
        assert f"`{route}`" in views, route
    assert not re.search(r"about \d+ pictures", _doc("tools/capture/README.md"))
