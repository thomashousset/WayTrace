"""The page's side of a saved scan (frontend/scanarchive.js): the case file is
added and taken off in the browser, and what an imported report says of itself."""
import base64
import gzip
import json
import re

from services import scan_archive
from tests.node_page import FRONTEND, module, needs_node, page, run_node
from tests.test_report_hostile_server_fields import _Reader

SCAN = gzip.compress(b'{"record":"waytrace-archive"}\n' * 400, mtime=0)
CASE = {"v": 1, "e": {"abc": {"s": "kept", "n": "é <b>note</b>  ", "t": "2026-12-24T10:00:00.000Z"}, "def": {"s": "aside"}}}


def _b64(data: bytes) -> str:
    return json.dumps(base64.b64encode(data).decode())


def _apart(body: str):
    """scanarchive.js with casefile.js beside it, as the page has them."""
    return run_node(f"global.CaseFile = require({json.dumps(str(FRONTEND / 'casefile.js'))});\n"
                    f"const M = require({json.dumps(str(FRONTEND / 'scanarchive.js'))});\n"
                    "const bin = (s) => new Uint8Array(Buffer.from(s, 'base64')), txt = (b) => Buffer.from(b).toString('base64');\n"
                    f"let out;\n{body}\nconsole.log(JSON.stringify(out));")


@needs_node
def test_the_case_file_goes_in_and_comes_off():
    long = {"v": 1, "e": {f"k{i}": {"n": "x" * 1900} for i in range(200)}}     # past one stored block
    for case in (CASE, long):
        out = _apart(f"const j = M.join(bin({_b64(SCAN)}), {json.dumps(case)}); const s = M.split(j);"
                     "out = [txt(j), txt(s.scan), s.data, s.lost];")
        joined = base64.b64decode(out[0])
        assert joined.startswith(SCAN) and base64.b64decode(out[1]) == SCAN
        assert out[2] == case and out[3] is False
        # The mark the server knows it by, and a file any tool can open.
        assert joined[len(SCAN):].startswith(scan_archive.CASE_HEAD)
        assert json.loads(gzip.decompress(joined).splitlines()[-1]) == {"record": "case", "data": case}


@needs_node
def test_whatever_follows_the_mark_never_leaves_the_browser():
    head = scan_archive.CASE_HEAD
    for tail in (b"", b"\x01", b"\x00\xff\xff\x00\x00", b"\x01\x05\x00\xfa\xffhello" + b"\0" * 8, b"\x03\x00" * 50, gzip.compress(b"x")):
        out = _apart(f"const s = M.split(bin({_b64(SCAN + head + tail)})); out = [txt(s.scan), s.data, s.lost];")
        assert base64.b64decode(out[0]) == SCAN and out[1] is None and out[2] is True
    out = _apart(f"const s = M.split(bin({_b64(SCAN)})); out = [txt(s.scan), s.data, s.lost];")
    assert base64.b64decode(out[0]) == SCAN and out[1:] == [None, False]


@needs_node
def test_the_notes_of_a_file_never_replace_those_that_are_here():
    out = module("casefile.js", """
const store = { d: {}, getItem(k) { return k in this.d ? this.d[k] : null; }, setItem(k, v) { if (this.full) throw new Error('full'); this.d[k] = v; }, removeItem(k) { delete this.d[k]; } };
const c = M.open('acme.example', store);
c.set('emails', 'a@acme.example', { note: 'mine' });
const k = M.fingerprint('emails', 'a@acme.example');
const other = { v: 1, e: { [k]: { n: 'theirs' }, zz1: { s: 'kept' }, constructor: { n: 'x' }, '../../x': { n: 'no' }, zz2: { s: 'hacked' }, zz3: 'text', zz4: { n: 'n'.repeat(9000) } } };
c.link([['aa1', 'bb2', -1]]);
other.l = { 'aa1.bb2': 1, 'aa1.cc3': 1, 'x': 1, 'dd4.ee5': 7 };
const n = c.merge(other), again = c.merge(other), kept = M.open('acme.example', store).data().e;
store.full = true;
const full = c.merge({ v: 1, e: { zz9: { s: 'kept' } } });
out = { n, again, mine: kept[k].n, keys: Object.keys(kept).sort(), long: kept.zz4.n.length, full, still: Object.keys(c.data().e).length, count: M.count(other), none: M.count('x'), links: M.open('acme.example', store).links(), whole: c.whole() };
""")
    assert out["mine"] == "mine" and out["n"] == 4 and out["again"] == 0
    assert len(out["keys"]) == 4 and "../../x" not in out["keys"] and out["long"] == 2000
    assert out["full"] is False and out["still"] == 4 and out["count"] == 6 and out["none"] == 0
    # What was decided of the cards goes the same way.
    assert out["links"] == [["aa1", "bb2", -1], ["aa1", "cc3", 1]] and out["whole"] == 6


JOB = {"url_id": "AbCdEfGhIjKlMnOpQrStUvWx", "domain": "acme.example", "status": "completed", "created_at": "2026-12-01T10:00:00Z",
       "completed_at": "2026-12-01T10:05:00Z", "expires_at": "2027-01-07T10:00:00Z",
       "results": {"emails": [{"value": "jane@acme.example", "first_seen": "2019-03", "last_seen": "2024-11", "occurrences": 2}]},
       "meta": {"snapshots_analyzed": 12, "pages_scraped": 11, "total_snapshots_found": 400,
                "imported": {"at": "2026-12-24T09:00:00Z", "exported_at": "2026-12-02T09:00:00Z", "written_by": "3.1.0<b>",
                             "sha256": "ab" * 32, "again": True, "left_out": 1, "not_kept": {"usernames": 3}}}}


@needs_node
def test_an_imported_report_says_so_in_both_languages():
    for lang, words in (("en", ("Imported on 24 Dec 2026", "Nothing proves", "was itself imported", "1 value of")),
                        ("fr", ("Importé le 24 déc. 2026", "Rien ne prouve", "était lui-même importé", "Valeurs du scan qui"))):
        html = page("out = page.win.document.getElementById('res-meta').innerHTML;", JOB, lang)
        text = re.sub("<[^>]+>", "", html)
        for word in words:
            assert word in text, (word, text)
        assert "ab" * 32 in html and "3.1.0<b>" not in html
        reader = _Reader()
        reader.feed(html)
        assert reader.hits == []
    plain = {**JOB, "meta": {k: v for k, v in JOB["meta"].items() if k != "imported"}}
    assert "Imported" not in page("out = page.win.document.getElementById('res-meta').innerHTML;", plain)


@needs_node
def test_the_lists_and_the_written_report_say_so():
    row = {"url_id": "x", "domain": "acme.example", "status": "completed", "created_at": "2026-12-01T10:00:00Z", "findings": 1, "pages": 1}
    out = page(f"page.win.__s = {json.dumps(row)};" """
out = [page.run('_histRow({...__s, imported: true}, false, null)'), page.run('_histRow(__s, false, null)'), page.run('_homeScanRow({...__s, imported: true})')];
""")
    assert "Imported" in out[0] and "Imported" not in out[1] and "Imported" in out[2]


def test_the_warnings_are_where_the_choice_is_made():
    text = (FRONTEND / "scanarchive.js").read_text(encoding="utf-8")
    assert "p('arc.save_clear')" in text and "p('arc.open_trust')" in text
    # Never by default, one way or the other.
    assert 'id="arc-case"' in text and "checked>" not in text
    # What is sent is what split() left of the file, and nothing else is.
    assert text.count("method: 'POST'") == 1 and "body: new Blob([scan])" in text


@needs_node
def test_whatever_the_description_lets_through_stays_text():
    """A finding of every category, each field holding the worst the import
    accepts there, drawn by the page: nothing of it becomes markup, a handler
    or an address that runs."""
    from services import scan_archive_schema as schema
    from services.extractor import registry
    from tests.test_report_hostile_server_fields import H
    results = {}
    for n, category in enumerate(registry.names()):
        for text in (H, "javascript:pwn('PWN20')"):
            item = {"first_seen": "2019-03", "last_seen": "2024-11", "occurrences": 2, "pages": "1-2", "source_page_id": 1, "proof": 2,
                    "source_url": "https://web.archive.org/web/20190304050607/https://a.example/\"'><pwn-x onpwn=1>"}
            for field in sorted(schema.fields_of(category)):
                for value in (text, [text], {text: text}, "https://a.example/" + H, 1, True):
                    if schema._field_fits(category, field, value, 2):
                        item[field] = value
                        break
            assert schema.clean_finding(category, item, 2, lambda where: None) is not None
            results.setdefault(category, []).append(item)
    job = {**JOB, "results": results, "pages": [["20190304050607", "https://a.example/" + H, None]] * 2}
    html = page("""
out = [];
for (const c of Object.keys(page.win.__job.results)) page.run(`report2OpenCat(${JSON.stringify(c)})`);
page.run('__T.r2.findings.forEach(f => renderFindingDrawer(f))');
page.run("report2SetView('activity')");
out = page.sinks.map(s => s.html);
""", job)
    hits = []
    for some in html:
        reader = _Reader()
        reader.feed(some)
        reader.close()
        hits += reader.hits
    assert hits == [], sorted(set(map(str, hits)))[:12]
    assert sum("PWN20" in some for some in html) > 20
