"""The report holds even if the server's own fields turn hostile.

The review of the v3 interface found no exploitable path from archived
content: every value a page can write is escaped, passed through jsArg, or
read from data-*. But several places held only because the server sends
well-typed data: a category key or a source_page_id written raw into a
handler, a number concatenated as a string into the markup, an href taken
from source_url or from the capture links of the inventory as it came. One
regression on the server, and with the policy allowing inline script, a
stored XSS. Here every such field is hostile, the real renderers run on
tests/fake_page.js, and what they write is read back as HTML.
"""
import json
import os
import re
import shutil
import subprocess
from html.parser import HTMLParser
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
APP_PATH = ROOT / "frontend" / "app.js"
APP = APP_PATH.read_text(encoding="utf-8")
PAGE = Path(__file__).resolve().parent / "fake_page.js"


def _node():
    for cand in (os.environ.get("WT_NODE"), shutil.which("node")):
        if not cand:
            continue
        try:
            if subprocess.run([cand, "-e", "0"], capture_output=True, timeout=20).returncode == 0:
                return cand
        except (OSError, subprocess.SubprocessError):
            continue
    return None


needs_node = pytest.mark.skipif(not _node(), reason="no node binary (set WT_NODE to run the page's own code)")


def _fn(name: str) -> str:
    m = re.search(r"^function " + re.escape(name) + r"\(", APP, re.M)
    return APP[m.start():APP.index("\n}\n", m.start()) + 2]


@needs_node
def test_safe_href_lets_only_http_https_and_relative_addresses_through():
    cases = {
        "https://web.archive.org/web/2020/https://a.example/": True, "http://a.example/": True,
        "/api/s/x/urls.csv": True, "#/s/abc": True, "//cdn.example/x": True, "page.html": True,
        "HTTPS://A.EXAMPLE/": True, "javascript:alert(1)": False, " JavaScript:alert(1)": False,
        "java\nscript:alert(1)": False, "java\tscript:alert(1)": False, "\x01javascript:alert(1)": False,
        "data:text/html,<b>x</b>": False, "vbscript:x": False, "blob:https://a.example/1": False,
        "file:///etc/passwd": False, "": False,
    }
    script = "\n".join([
        "const esc = s => String(s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/\"/g,'&quot;').replace(/'/g,'&#39;');",
        "const escAttr = esc, IS_EXPORT = false;", (ROOT / "frontend" / "demo.js").read_text(encoding="utf-8"), _fn("_safeHref"),
        f"const cases = {json.dumps(list(cases))};",
        "console.log(JSON.stringify(cases.map(c => _safeHref(c)).concat([_safeHref('https://a/\"onmouseover=\"x')])));",
    ])
    out = json.loads(subprocess.run([_node(), "-e", script], capture_output=True, text=True, check=True).stdout)
    *results, quoted = out
    for (case, allowed), got in zip(cases.items(), results):
        assert bool(got) == allowed, (case, got)
    assert quoted == "https://a/&quot;onmouseover=&quot;x"


# --- the whole page, with hostile server fields --------------------------------

H = "\"'><pwn-x onpwn=PWN1>');pwn('PWN2');//`${pwn('PWN3')}`</script><!--<script>"
SRC = "javascript:pwn('PWN10')//web.archive.org/web/20200101/https://a.example/"
PID = "7);pwn('PWN11'"
CAT = "emails');pwn('PWN12"
NUM = "3<pwn-x onpwn=PWN6>');pwn('PWN7"


def _item(extra):
    return {"first_seen": "2019-03", "last_seen": "2024-11", "occurrences": NUM, "source_url": SRC,
            "source_page_id": PID, "type": H, "presence": "removed", **extra}


RESULTS = {
    "emails": [_item({"value": "jane" + H + "@acme.example"}), _item({"value": "x@acme.example"})],
    "favicons": [_item({"url": "https://acme.example/f.ico", "value": "https://acme.example/f.ico", "image": PID})],
    "outgoing_links": [_item({"url": "https://evil.example/", "value": "https://evil.example/", "domain": H})],
    CAT: [_item({"value": "cat-key-test"})],
}
JOB = {"url_id": "AbC'\");pwn('PWN13", "domain": "acme.example", "status": "completed",
       "created_at": "2026-12-01T10:00:00", "completed_at": "2026-12-01T10:05:00", "results": RESULTS,
       "meta": {"snapshots_analyzed": 12, "pages_scraped": 11, "total_snapshots_found": 400,
                "urls": {"available": True, "addresses": 2, "index_first": "2004-01-01", "index_last": "2025-01-01",
                         "sensitive": NUM, "downloaded": NUM, "by_state": {"removed": NUM}, "by_kind": {"page": NUM},
                         "years": [{"year": "2019", "captures": NUM, "removed": NUM, "went_quiet": NUM}, {"year": NUM, "captures": 2},
                                   {"year": "2020", "captures": 4, "removed": 1}]}}}
URLS = [{"address": "acme.example/a", "url": "https://acme.example/a", "kind": "page", "state": "removed",
         "removed_by": "gone", "first_seen": "2004-01-01", "last_seen": "2021-01-01", "captures": NUM,
         "statuses": [], "last_ok": "2020-01-01",
         "first_capture_url": "javascript:pwn('PWN14')", "last_capture_url": "data:text/html,PWN15",
         "last_ok_capture_url": " java\nscript:pwn('PWN16')",
         "gone": {"date": "2021-01-01", "status": H, "capture_url": "vbscript:pwn('PWN17')"}}]
# The domain too: a harmless one would not show an esc() left out of a row.
SCAN = {"url_id": "u1');pwn('PWN18", "domain": "acme.example<img src=x onerror=pwn(19)><pwn-x>", "status": "completed", "created_at": "2026-12-01T10:00:00",
        "completed_at": "2026-12-01T10:05:00", "findings": NUM, "pages": NUM}


def _code_outside_strings(src: str) -> str:
    """The parts of a snippet of JS that are not in a string literal."""
    out, i, n = [], 0, len(src)
    while i < n:
        c = src[i]
        if c in "'\"`":
            i += 1
            while i < n and src[i] != c:
                i += 2 if src[i] == "\\" else 1
            i += 1
        else:
            out.append(c)
            i += 1
    return "".join(out)


class _Reader(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.hits = []

    def handle_starttag(self, tag, attrs):
        if tag in ("pwn-x", "script", "iframe", "object", "embed", "base"):
            self.hits.append(("tag", tag))
        for k, v in attrs:
            v = v or ""
            if "pwn" in k:
                self.hits.append(("attribute", k))
            if k.startswith("on") and "pwn(" in _code_outside_strings(v):
                self.hits.append(("handler", v[:120]))
            if k in ("href", "src", "action", "formaction"):
                plain = re.sub(r"[\x00-\x20]", "", v).lower()
                if re.match(r"(javascript|vbscript|data|blob|file):", plain) and not (
                        tag == "img" and plain.startswith("data:image/")):
                    self.hits.append(("address", f"{tag} {k}={v[:80]}"))
    handle_startendtag = handle_starttag


_LIVE_ROWS = ""


@needs_node
def test_hostile_server_fields_never_leave_their_strings():
    body = """
const R = (code) => { try { return page.run(code); } catch (e) { errors.push(code + ': ' + e.message); } };
const errors = [];
page.win.__job = %s; page.win.__urls = %s; page.win.__scan = %s;
R('renderV2InLegacyView(__job)');
R("report2OpenCat('emails')"); R("report2OpenCat('outgoing_links'); report2OutByDomain(true)");
R("report2SetView('activity')"); R('report2FavAll(); report2FeedAll(true)');
R("report2SetView('cats'); report2State.expandedPage = __T.r2.findings[0].metadata.source_page_id; report2RenderMain()");
R('__T.r2.findings.forEach(f => renderFindingDrawer(f))');
R("report2SetView('urls'); __T.urls.key = 'k'; __T.urls.items = __urls; __T.urls.open = new Set([__urls[0].address]); _urlsDrawList()");
// The rows a scan is listed in: the history, a scan again under its domain,
// a failed one, the home page.
R("document.getElementById('h').innerHTML = _histRow(__scan, false, null) + _histRow(__scan, true, null)"
  + " + _histRow({ ...__scan, status: 'failed' }, false, null) + _homeScanRow(__scan)");
%s
for (const c of Object.keys(page.win.__job.results)) R(`report2OpenCat(${JSON.stringify(c)})`);
page.done(({ errors, html: page.sinks.map(s => s.html) }));
""" % (json.dumps(JOB), json.dumps(URLS), json.dumps(SCAN), _LIVE_ROWS)
    script = (f"const page = require({json.dumps(str(PAGE))}).load({json.dumps(str(APP_PATH))}, {{}});\n"
              + body)
    run = subprocess.run([_node(), "-e", script], capture_output=True, text=True, timeout=60)
    assert run.returncode == 0, run.stderr[-2000:]
    out = json.loads(run.stdout.strip().splitlines()[-1])
    assert out["errors"] == []
    hits = []
    for html in out["html"]:
        reader = _Reader()
        reader.feed(html)
        reader.close()
        hits += reader.hits
    assert hits == [], sorted(set(map(str, hits)))[:12]
    joined = "\n".join(out["html"])
    # The renderers did run over the hostile values: they are on the page, as text.
    assert "PWN1" in joined and "cat-key-test" in joined and ">acme.example</span>/a" in joined
