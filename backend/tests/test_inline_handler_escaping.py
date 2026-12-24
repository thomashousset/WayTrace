"""Values inside inline handlers must be real JS literals, not HTML-escaped text.

The HTML parser decodes &#39; back to ' before an onclick runs, so
onclick="f('${esc(x)}')" let any value close the string: an archived URL
path on the scope page (reachable by anyone who can get archive.org to
capture a crafted URL) and an account email in the admin tabs (the signup
check accepts a quote) both ran their own code. jsArg() emits a
JSON-encoded literal instead, and esc() now escapes quotes for the
attributes it also lands in.
"""
import re
from pathlib import Path

FRONTEND = Path(__file__).resolve().parents[2] / "frontend"
# The two that write what an archived page said: checked as one.
APP = (FRONTEND / "app.js").read_text(encoding="utf-8") + "\n" + (FRONTEND / "pagehistory.js").read_text(encoding="utf-8") + "\n" + (FRONTEND / "watch.js").read_text(encoding="utf-8")


def test_no_quoted_escape_inside_an_inline_handler():
    bad = [
        (n, line.strip()) for n, line in enumerate(APP.splitlines(), 1)
        if re.search(r'\bon[a-z]+="', line) and re.search(r"'\$\{esc(?:Attr)?\(", line)
    ]
    assert bad == [], bad


def test_esc_escapes_both_quotes():
    m = re.search(r"^const esc = .*$", APP, re.M)
    assert m and "&quot;" in m.group(0) and "&#39;" in m.group(0)


def test_jsarg_is_a_json_literal_escaped_for_the_attribute():
    m = re.search(r"^const jsArg = .*$", APP, re.M)
    assert m and "JSON.stringify" in m.group(0) and "escAttr" in m.group(0)


# --- every interpolation in a handler, every address in an href ----------------
#
# The review of v3 found handlers that held only because the server sends
# well-typed data: report2OpenCat('${c}'), report2ToggleCooc(event, ${pid}),
# copyScanLink('${uid}'), and hrefs taken from source_url or the capture links
# as they came. One change on the server (a category key, a type, an address
# written by a page) and, with the policy allowing inline script, a stored XSS.

def _interpolations(value: str) -> list[str]:
    out, i = [], 0
    while True:
        j = value.find("${", i)
        if j < 0:
            return out
        depth, k = 1, j + 2
        while k < len(value) and depth:
            depth += {"{": 1, "}": -1}.get(value[k], 0)
            k += 1
        out.append(value[j + 2:k - 1].strip())
        i = k


def _handlers(src: str):
    """(line, value) of every on…="…" attribute written in app.js, the value
    read up to its closing quote, past the ${…} it holds."""
    for m in re.finditer(r'\bon[a-z]+="', src):
        k, depth = m.end(), 0
        while k < len(src):
            if src.startswith("${", k):
                depth += 1
                k += 2
                continue
            c = src[k]
            if depth and c == "{":
                depth += 1
            elif depth and c == "}":
                depth -= 1
            elif not depth and c == '"':
                break
            k += 1
        yield src.count("\n", 0, m.start()) + 1, src[m.end():k]


def test_every_value_in_an_inline_handler_is_a_literal_or_a_number():
    bad = []
    for line, value in _handlers(APP):
        for expr in _interpolations(value):
            if not re.match(r"^(jsArg|Number)\(", expr):
                bad.append((line, expr[:60]))
        # A handler written in a JS string: '…f(' + x + ')…'.
        if re.search(r"""['"]\s*\+\s*[^'"]+?\+\s*['"]""", value):
            bad.append((line, "concatenated: " + value[:60]))
    assert bad == [], bad


def test_the_check_reads_the_handlers():
    assert sum(1 for _ in _handlers(APP)) > 80
    assert [e for _, v in _handlers('<b onclick="f(${jsArg(a)}, ${x})">') for e in _interpolations(v)] == ["jsArg(a)", "x"]


def test_every_href_built_from_data_goes_through_safe_href():
    # An address that starts with a value: it chooses its own scheme.
    starts = [(APP.count("\n", 0, m.start()) + 1, APP[m.start():m.start() + 70])
              for m in re.finditer(r"""\bhref=(?:"|'|\\")(?:\$\{|'\s*\+|"\s*\+)""", APP)]
    bad = [(n, s) for n, s in starts if not re.match(r"""href=["']\$\{_safeHref\(""", s)]
    assert starts and bad == [], bad
    # The same for an address set from script: a literal path, or a blob.
    for m in re.finditer(r"\.href\s*=\s*([^;\n]+)", APP):
        rhs = m.group(1).strip()
        before = APP[max(0, m.start() - 300):m.start()]
        ok = (re.match(r"""^['"`][/#]""", rhs) or rhs.startswith("_safeHref(")
              or (rhs == "url" and "URL.createObjectURL(" in before))
        assert ok, rhs


def test_safe_href_is_one_function_and_lets_only_http_and_relative_through():
    assert len(re.findall(r"^function _safeHref\(", APP, re.M)) == 1
    body = APP[APP.index("function _safeHref("):]
    body = body[:body.index("\n}\n")]
    assert "https?" in body and "escAttr(" in body
