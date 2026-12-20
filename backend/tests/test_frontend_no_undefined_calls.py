"""app.js must not call a function this build does not define.

The page search of a large scan answered "Search failed." although the server
had replied correctly: _pageSearchCoverage() called _n(), a number formatter
that exists only inside a block the public build does not carry. The call sat
in a try, so the ReferenceError was swallowed and replaced the results with
the failure line. Nothing caught it because app.js has no build step and no
linter: an undefined name only shows up when the line finally runs.

This is a text scan, not a parser. It blanks comments, strings and regular
expressions, keeps the ${...} parts of template literals, then compares every
name found in call position with the names the file declares. Scope is
ignored on purpose: a name declared anywhere counts, which is enough to catch
a name declared nowhere.
"""
import re
from pathlib import Path

FRONTEND = Path(__file__).resolve().parents[2] / "frontend"
APP = (FRONTEND / "app.js").read_text(encoding="utf-8")
INDEX = (FRONTEND / "index.html").read_text(encoding="utf-8")

IDENT = r"[A-Za-z_$][\w$]*"

KEYWORDS = set("""
    async await break case catch class const continue debugger default delete do
    else export extends false finally for function get if import in instanceof
    let new null of return set static super switch this throw true try typeof
    undefined var void while with yield
""".split())

# What the browser provides. Established from the calls app.js makes; a new
# platform function has to be added here the day the file starts using it.
BROWSER_GLOBALS = set("""
    AbortController Array Blob Boolean Date Error IntersectionObserver Map
    Number Object Promise RegExp Set String URL URLSearchParams WeakMap
    cancelAnimationFrame clearInterval clearTimeout confirm decodeURIComponent
    encodeURIComponent fetch getComputedStyle isFinite isNaN matchMedia
    parseFloat parseInt requestAnimationFrame setInterval setTimeout
""".split())

_REGEX_AFTER_WORD = {"return", "typeof", "case", "in", "of", "delete", "void",
                     "throw", "new", "else", "do"}


def code_only(src: str) -> str:
    """The source with comments, strings and regex literals blanked.

    Template literals keep their ${...} expressions, since that is code, and
    line breaks are kept so a position still maps to its line.
    """
    out: list[str] = []
    stack: list[str] = []        # "T" template text, "{" template expression, "B" block
    last = ""                    # last significant character written
    i, n = 0, len(src)

    def emit(s: str) -> None:
        nonlocal last
        out.append(s)
        for ch in s:
            if not ch.isspace():
                last = ch

    def regex_can_start() -> bool:
        if last == "" or last in "([{,;:=!&|?+-*%<>~^":
            return True
        m = re.search(r"(" + IDENT + r")\s*$", "".join(out[-40:]))
        return bool(m and m.group(1) in _REGEX_AFTER_WORD)

    while i < n:
        c = src[i]
        if stack and stack[-1] == "T":
            if c == "\\":
                i += 2
            elif c == "`":
                stack.pop()
                emit("`")
                i += 1
            elif c == "$" and src[i + 1:i + 2] == "{":
                stack.append("{")
                emit("${")
                i += 2
            else:
                if c == "\n":
                    out.append("\n")
                i += 1
            continue
        if c == "/" and src[i + 1:i + 2] == "/":
            j = src.find("\n", i)
            i = n if j == -1 else j
            continue
        if c == "/" and src[i + 1:i + 2] == "*":
            j = src.find("*/", i + 2)
            j = n - 2 if j == -1 else j
            out.append("\n" * src.count("\n", i, j + 2))
            i = j + 2
            continue
        if c in "'\"":
            j = i + 1
            while j < n and src[j] != c:
                j += 2 if src[j] == "\\" else 1
            emit(c + c)
            i = j + 1
            continue
        if c == "`":
            stack.append("T")
            emit("`")
            i += 1
            continue
        if c == "/" and regex_can_start():
            j, in_class = i + 1, False
            while j < n and src[j] != "\n":
                ch = src[j]
                if ch == "\\":
                    j += 2
                    continue
                if ch == "[":
                    in_class = True
                elif ch == "]":
                    in_class = False
                elif ch == "/" and not in_class:
                    break
                j += 1
            if j < n and src[j] == "/":
                j += 1
                while j < n and src[j].isalpha():
                    j += 1
                emit("0")
                i = j
                continue
        if c == "{":
            stack.append("B")
        elif c == "}" and stack and stack[-1] in "{B":
            stack.pop()
        emit(c)
        i += 1
    return "".join(out)


def declared(code: str) -> set[str]:
    """Every name the code binds, wherever it binds it."""
    names: set[str] = set()

    def params(text: str) -> None:
        names.update(re.findall(IDENT, re.sub(r"=[^,]*", "", text)))

    for m in re.finditer(r"\bfunction\s*\*?\s*(" + IDENT + r")?\s*\(([^)]*)\)", code):
        if m.group(1):
            names.add(m.group(1))
        params(m.group(2))
    for m in re.finditer(r"\b(?:const|let|var)\s*[\[{]([^=]*?)[\]}]\s*=", code):
        names.update(re.findall(IDENT, m.group(1)))
    for m in re.finditer(r"\(([^()]*)\)\s*=>", code):
        params(m.group(1))
    names.update(re.findall(r"(" + IDENT + r")\s*=>", code))
    names.update(re.findall(r"\bcatch\s*\(\s*(" + IDENT + r")", code))
    names.update(re.findall(r"\bclass\s+(" + IDENT + r")", code))
    # A plain binding or assignment: `const a = …`, and the later names of a
    # declaration that runs over several lines (`const a = 1,\n b = 2`).
    names.update(re.findall(r"(?<![\w$.])(" + IDENT + r")\s*=(?![=>])", code))
    names.update(re.findall(r"\b(?:const|let|var)\s+(" + IDENT + r")", code))
    return names - KEYWORDS


def called(code: str) -> dict[str, int]:
    """Names in call position, not reached through a dot, with a line number."""
    found: dict[str, int] = {}
    for m in re.finditer(r"(?<![\w$.])(" + IDENT + r")\s*\(", code):
        name = m.group(1)
        if name not in KEYWORDS:
            found.setdefault(name, code.count("\n", 0, m.start()) + 1)
    return found


def guarded(code: str) -> set[str]:
    """Hooks of the hosted build: called only behind `typeof x === 'function'`."""
    return set(re.findall(r"typeof\s+(" + IDENT + r")\s*===\s*(?:''|\"\")", code))


def undefined_calls(src: str) -> dict[str, int]:
    code = code_only(src)
    known = declared(code) | BROWSER_GLOBALS | guarded(code)
    return {name: line for name, line in called(code).items() if name not in known}


def test_the_formatter_that_broke_page_search_is_not_called():
    assert not re.search(r"(?<![\w$.])_n\s*\(", code_only(APP))


def test_page_search_coverage_formats_with_a_function_that_exists():
    body = APP[APP.index("function _pageSearchCoverage("):]
    body = body[:body.index("\n}\n")]
    assert "nfmt(d.pages_indexed)" in body and "nfmt(d.pages_scraped)" in body
    assert re.search(r"^function nfmt\(", APP, re.M)


def test_every_function_app_js_calls_is_defined():
    missing = undefined_calls(APP)
    assert missing == {}, f"called but defined nowhere (name: line): {missing}"


def test_every_inline_handler_calls_a_defined_function():
    # Handlers are written in markup, in index.html and in the HTML strings
    # app.js builds, so they are invisible to the scan above.
    known = declared(code_only(APP)) | BROWSER_GLOBALS
    missing = set()
    for text in (APP, INDEX):
        for m in re.finditer(r'\bon[a-z]+\s*=\s*"([^"]*)"', text):
            handler = re.sub(r"'[^']*'", "''", m.group(1))
            for name in re.findall(r"(?<![\w$.])(" + IDENT + r")\s*\(", handler):
                if name not in KEYWORDS and name not in known:
                    missing.add(name)
    assert missing == set(), f"inline handlers call undefined functions: {sorted(missing)}"


def test_the_scan_sees_what_it_is_meant_to_see():
    # A scan that goes blind passes for ever. It has to find an undefined call
    # in plain code and inside a template expression, and to ignore the same
    # name in a comment, a string, a regex and behind a dot.
    sample = """
      function shown(d) { return `<b>${_n(d.a)}</b> ${fmt(d.b)}`; }
      const fmt = (v) => String(v);
      // _c(1) in a comment
      const s = '_s(1)' + "_d(1)" + obj._m(1);
      const re = /_r(1)/.test(s);
      if (typeof _hook === 'function') _hook();
      function later() { return gone(2); }
    """
    assert set(undefined_calls(sample)) == {"_n", "gone"}
