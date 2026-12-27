"""The actions of the CI are pinned to a commit.

A version tag can be moved by its owner to other code. The workflow said so
in nine lines, and still used the tags.
"""
import re
from pathlib import Path

import pytest

CI = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "ci.yml"
pytestmark = pytest.mark.skipif(not CI.exists(), reason="no CI workflow here")


def test_every_action_is_pinned_to_a_commit_with_its_release():
    uses = re.findall(r"^\s*(?:-\s*)?uses:\s*(\S+)(.*)$", CI.read_text(encoding="utf-8"), re.M)
    assert uses
    for ref, rest in uses:
        assert re.fullmatch(r"[\w.-]+/[\w.-]+@[0-9a-f]{40}", ref), ref
        assert re.fullmatch(r"\s*#\s*v\d+\.\d+\.\d+\s*", rest), (ref, rest)
