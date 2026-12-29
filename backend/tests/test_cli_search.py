"""`python -m waytrace search`: the scans of the database that have a value."""
import asyncio
import io
import json
import re

import db
from config import settings
from services.extractor.secret_values import sha8
from tests.cli_harness import run
from tests.test_value_index import MAIL, SECRET, save, seen


def test_the_command_line_indexes_what_is_left_then_searches(tmp_path, monkeypatch):
    path = str(tmp_path / "cli.db")
    monkeypatch.setattr(settings, "database_url", path)
    code, out, _ = run("search", "jane")
    assert code == 0 and b"No value like that in 0 scans" in out

    async def _seed():
        await db.init_db(path)
        await save("s" * 24, "a.example", {"emails": [seen(value="jane\x1b[31m@acme.example", presence="removed"),
                                                      seen(value="jane.old@acme.example", last="2011-01")]}, index=False)
        await save("t" * 24, "long-name.example", {"emails": [seen(**MAIL)], "api_keys": [seen(type="AWS", value=SECRET)]}, index=False)
    asyncio.run(_seed())
    code, out, err = run("search", "jane")
    text = out.decode()
    assert code == 0 and "Indexing the values of the scans saved earlier" in err
    assert re.search(r"^  long-name\.example  2010-01 to 2014-05  .*t{24}$", text, re.M)
    assert re.search(r"^  a\.example  .*removed .*s{24}$", text, re.M) and "\x1b" not in text
    # Nothing to tell of it: the word of the interface, Undetermined.
    assert re.search(r"^  a\.example +2010-01 to 2011-01  undetermined .*s{24}$", text, re.M), text
    code, out, _ = run("search", "jane@acme.example", "--format", "json")
    assert json.loads(out)["values"][0]["scans"][0]["domain"] == "long-name.example"
    monkeypatch.setattr("sys.stdin", io.StringIO(SECRET + "\n"))
    code, out, _ = run("search", "-")
    assert code == 0 and f"AWS #{sha8(SECRET)}  (api_keys)" in out.decode() and SECRET not in out.decode()
    assert run("search", "ab")[0] == 2
    db._db_path = None
