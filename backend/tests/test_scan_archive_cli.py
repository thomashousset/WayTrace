"""python -m waytrace export -o x.waytrace, and import."""
from __future__ import annotations

import json
import re

from config import settings
from tests import cli_harness
from tests.test_scan_archive import base, scanned  # noqa: F401


def test_from_the_command_line(base, tmp_path, monkeypatch):  # noqa: F811
    url_id, data = base
    path = tmp_path / "scan.waytrace"
    code, out, err = cli_harness.run("export", url_id, "-o", path)
    assert (code, out) == (0, b"") and "secrets and personal data" in err
    checksum = re.search("checksum  ([0-9a-f]{64})", err).group(1)
    code, out, err = cli_harness.run("import", path)
    assert code == 0 and checksum in err and "Nothing proves" in err
    new = out.decode().strip()
    code, out, _ = cli_harness.run("list", "--format", "json")
    assert {r["url_id"]: r["imported"] for r in json.loads(out)} == {url_id: False, new: True}
    assert "+ imported from a file" in cli_harness.run("list")[1].decode()
    code, out, _ = cli_harness.run("import", "-q", "-", stdin=data, monkeypatch=monkeypatch)
    assert code == 0 and out.strip()
    # A refusal, an instance that takes none, and what is not a saved scan.
    path.write_bytes(data[:-40])
    code, out, err = cli_harness.run("import", path)
    assert (code, out) == (2, b"") and "damaged" in err
    assert cli_harness.run("export", tmp_path / "none.json", "-f", "waytrace")[0] == 2
    assert cli_harness.run("scan", "example.com", "-o", tmp_path / "x.waytrace")[0] == 2
    monkeypatch.setattr(settings, "config_panel_enabled", False)
    code, _, err = cli_harness.run("import", path)
    assert code == 2 and "does not import" in err
