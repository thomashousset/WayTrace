"""The exports built in the browser neutralise what the server's do.

The export drawer builds a CSV and a Markdown file from the findings already
in the page, and every value there came out of someone else's archived page.

- CSV: the server prefixes a cell that a spreadsheet would read as a formula,
  full-width characters included (test_csv_formula_injection.py). The drawer
  had its own copy of the rule, without the full-width forms.
- Markdown: values were written as they came. "![x](https://attacker/p.png)"
  loaded a remote image for every reader of the report the export was pasted
  into, "[text](url)" was a link in disguise, "<img ...>" passed through as
  HTML and a line break let a value start a heading or a table.

These read app.js as text, like the other frontend tests here; the two rules
written as regular expressions are compiled and compared character by
character. The behaviour itself is driven in a browser by
tools/e2e (hostile_values, exports_of_the_drawer).
"""
import re
from pathlib import Path

from routers.public import _FORMULA_LEAD

_FRONTEND = Path(__file__).resolve().parents[2] / "frontend"
APP = (_FRONTEND / "app.js").read_text(encoding="utf-8")
# The two Markdown functions, which the investigation report uses too.
EXPORTS = (_FRONTEND / "caseexport.js").read_text(encoding="utf-8")


def _fn(name: str) -> str:
    start = APP.index(f"function {name}(")
    return APP[start:APP.index("\n}\n", start)]


def _md(name: str) -> str:
    assert f"{name} = CaseExport.{name[1:]}" in APP
    start = EXPORTS.index(f"function {name[1:]}(")
    return EXPORTS[start:EXPORTS.index("\n  }\n", start)]


def _regex(name: str, source: str = APP) -> str:
    m = re.search(r"^ *const " + re.escape(name) + r" = /(.+)/g?;$", source, re.M)
    assert m, f"{name} not found"
    return m.group(1)


def _markdown_branch() -> str:
    body = _fn("formatExport")
    return body[body.index("if (format === 'markdown')"):]


def _csv_branch() -> str:
    body = _fn("formatExport")
    return body[body.index("if (format === 'csv')"):body.index("if (format === 'markdown')")]


# --- CSV ------------------------------------------------------------------

def test_the_drawer_neutralises_exactly_the_cells_the_server_does():
    lead = re.compile(_regex("_CSV_FORMULA_LEAD"))
    caught = {chr(cp) for cp in range(0x110000)
              if not 0xD800 <= cp <= 0xDFFF and lead.match(chr(cp))}
    assert caught == set(_FORMULA_LEAD)
    # The four full-width forms are the ones the drawer was missing.
    assert {"＝", "＋", "－", "＠"} <= caught


def test_the_csv_cells_go_through_that_rule_and_no_other():
    branch = _csv_branch()
    assert "v = _neutralCell(v);" in branch
    assert "if (_CSV_FORMULA_LEAD.test(v)) v = \"'\" + v;" in _fn("_neutralCell")
    # The copy of the rule that used to live in the loop.
    assert "/^[=+" not in branch
    # Every column goes through the same cell function.
    assert "cols.map(c => {" in branch


# --- Markdown ---------------------------------------------------------------

def test_a_value_is_written_as_inline_code():
    branch = _markdown_branch()
    assert "lines.push(`- ${_mdCode(_writtenValue(f))}${sev}${range}${said}`);" in branch
    assert "${f.value}" not in branch


def test_nothing_from_the_scan_reaches_the_markdown_unescaped():
    branch = _markdown_branch()
    # Every piece of data interpolated into the document, and the function
    # it goes through.
    for raw, safe in (("job.domain", "_mdText(job.domain)"),
                      ("taken", "_mdText(taken)"),
                      ("catLabel(cat)", "_mdText(catLabel(cat))"),
                      ("sevKey", "_mdCode(sevKey)"),
                      ("f.first_seen", "_mdText(f.first_seen)"),
                      ("f.last_seen", "_mdText(f.last_seen)")):
        assert "${" + safe + "}" in branch, safe
        assert "${" + raw + "}" not in branch, raw


def test_the_code_fence_is_longer_than_any_run_of_backticks_in_the_value():
    body = _md("_mdCode")
    assert "text.match(/`+/g)" in body
    assert "'`'.repeat(longest + 1)" in body
    assert "return fence + pad + text + pad + fence;" in body
    # A value that starts or ends with a backtick is kept apart from the fence.
    assert "text[0] === '`'" in body and "text.endsWith('`')" in body


def test_a_value_cannot_leave_its_line():
    assert ".replace(LINE_BREAKS, ' ')" in _md("_mdCode")
    assert ".replace(LINE_BREAKS, ' ')" in _md("_mdText")
    breaks = re.compile(_regex("LINE_BREAKS", EXPORTS))
    for ch in ("\n", "\r", "\r\n", "\u2028", "\u2029", "\x0b", "\x0c", "\x85"):
        assert breaks.fullmatch(ch), repr(ch)
    assert not breaks.search("a value on one line, with spaces\tand a tab")


def test_a_label_has_its_markup_characters_escaped():
    body = _md("_mdText")
    # .replace(/[...]/g, '\\$&'): each character of the class gets a backslash.
    tail = "/g, '\\\\$&')"
    assert tail in body, "the escaping replace was not found in _mdText"
    head = body[:body.index(tail)]
    escaped = re.compile(head[head.rindex(".replace(/") + len(".replace(/"):])
    # What starts a link, an image, emphasis, code, a tag, an entity, a table
    # cell or a heading.
    for ch in "\\`*_[]<>|~&!#{}":
        assert escaped.fullmatch(ch), ch
    # What an ordinary domain, date or category name is made of.
    for ch in "example.com 2026-09-01 Emails (API)":
        assert not escaped.fullmatch(ch), ch
