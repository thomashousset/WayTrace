"""`python -m waytrace changes`: what changed on the pages of a saved scan."""
import asyncio
import json

import pytest

import db
from tests.cli_harness import install, run
from tests.test_page_changes_api import PAGE, SCAN, seed


@pytest.fixture
def archive(monkeypatch, tmp_path):
    install(monkeypatch, tmp_path)
    yield tmp_path
    from services import runtime_config
    runtime_config.reset_state_for_tests()


def test_the_command_line_lists_shows_and_compares(archive):
    code, out, err = run("scan", "acme-industries.example", "--cap", "150", "--format", "json")
    assert code == 0, err
    scan = json.loads(out)["url_id"]
    code, out, err = run("changes", scan)
    assert code == 0 and "acme-industries.example/team" in out.decode(), err
    listed = json.loads(run("changes", scan, "--format", "json")[1])
    step = next(p for p in listed["pages"] if p["address"].endswith("/team"))["steps"][0]
    code, out, _ = run("changes", scan, "--page", "acme-industries.example/team")
    assert code == 0 and step["to"] in out.decode() and "first capture read" in out.decode()
    code, out, _ = run("changes", scan, "--page", "acme-industries.example/team", "--from", step["from"], "--to", step["to"])
    text = out.decode()
    assert code == 0 and text.startswith("--- https://web.archive.org/web/" + step["from"])
    assert any(line.startswith(("- ", "+ ")) for line in text.split("\n"))
    for wrong in (("--from", step["from"]), ("--page", "acme-industries.example/team", "--from", "2004", "--to", "2005"),
                  ("--page", "http://[")):
        assert run("changes", scan, *wrong)[0] == 2
    assert run("changes", "0" * 24)[0] == 2


def test_the_command_line_shows_no_control_character_of_a_page(archive):
    async def _scan():
        await db.init_db(str(archive / "waytrace.db"))
        await seed(texts=["Home\nAlain", "Home\n\x1b]0;owned\x07‮evil"])
    asyncio.run(_scan())
    code, out, err = run("changes", SCAN, "--page", PAGE)
    assert code == 0, err
    assert "\x1b" not in out.decode() and "‮" not in out.decode() and "]0;ownedevil" in out.decode()
