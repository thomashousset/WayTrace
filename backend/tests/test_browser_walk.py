"""Defects found by walking the interface in a real Firefox (tools/e2e).

The walk itself is the proof, and each test names the journey that makes it.
What is kept here is the part that can be checked without a browser, so that
the suite says no before the walk has to."""
import re

from tests.node_page import FRONTEND

APP = (FRONTEND / "app.js").read_text(encoding="utf-8")
INDEX = (FRONTEND / "index.html").read_text(encoding="utf-8")


def _fn(name: str) -> str:
    start = APP.index(f"function {name}(")
    return APP[start:APP.index("\n}\n", start)]


def test_scan_pressed_on_an_empty_field_is_answered():
    # home-what-is-typed: the form kept the press to itself, so the sentence
    # written for that case ("Type a domain first.") was never said.
    form = re.search(r'<form class="home-search" onsubmit="([^"]*)"', INDEX).group(1)
    assert form.rstrip().endswith("startAdvancedScan();")
    assert "if (" not in form
    assert "Type a domain first." in _fn("startAdvancedScan")
