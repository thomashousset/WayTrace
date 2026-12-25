"""The investigation report made in the browser (frontend/caseexport.js), in
Markdown and as a sheet to print: what it says, what it leaves out and says so,
and that nothing an archived page holds is markup or a link in it."""
import copy
import html.parser
import json
import re

import pytest

from tests.node_page import FRONTEND, PAGE, needs_node, run_node

ARCHIVES = ("https://web.archive.org/web/", "https://index.commoncrawl.org/")
PAGES = [["20040307041509", "http://www.a.example/", None], ["20090101000000", "http://www.a.example/team", None],
         ["20120922234842", "http://www.a.example/debug.php?a[]=1&b=(x)", None], ["20210623222224", "https://staging.a.example/", None],
         ["20250627204726", "https://www.a.example/", None]]


def _i(value, pages="1", **more):
    n = [int(x) for x in re.findall(r"\d+", pages)]
    month = lambda k: f"{PAGES[k - 1][0][:4]}-{PAGES[k - 1][0][4:6]}"  # noqa: E731
    return {"value": value, "first_seen": month(n[0]), "last_seen": month(n[-1]), "pages": pages, "occurrences": len(n), **more}


JOB = {"url_id": "x1", "domain": "a.example", "status": "completed", "created_at": "2026-12-20T05:00:00", "completed_at": "2026-12-20T05:18:01Z",
       "meta": {"snapshots_analyzed": 6, "pages_scraped": 4, "pages_failed": 2, "pages_attempted": 6, "pages_same_content": 1, "total_snapshots_found": 9,
                "last_read": "2025-06-27", "categories_searched": ["emails", "subdomains"]},
       "pages": PAGES,
       "results": {
           "emails": [_i("jane@a.example", "1-3,5", presence="removed", presence_at="2025-06-27", proof=5), _i("old@a.example", "2")],
           "subdomains": [_i("staging.a.example", "4", presence="page_gone", presence_at="2022-01-01", proof="https://web.archive.org/web/20220101000000/https://staging.a.example/")],
           "related_domains": [_i("canonical: b.example", "1-4", relation="canonical", domain="b.example", strength="declared"),
                               _i("js_redirect: c.example", "3", relation="js_redirect", domain="c.example", strength="weak")],
           "url_credentials": [_i("https://deploy:****@staging.a.example", "3", kind="basic_auth", user="deploy", host="staging.a.example")],
           "sensitive_paths": [{**_i("/dump.sql", "2"), "source": "index", "pages": None, "index_answer": "copy", "source_url": "https://web.archive.org/web/20090901093842/http://www.a.example/dump.sql",
                                "copy_url": "https://web.archive.org/web/20090901093842/http://www.a.example/dump.sql"}, _i("/.env", "3", source="link", host="a.example")],
           "analytics_trackers": [{**_i("UA-1234567-1", "2-3"), "id": "UA-1234567-1", "type": "UA"}],
           "outgoing_links": [{**_i("https://partner.example/a?b[]=1", "2"), "url": "https://partner.example/a?b[]=1"}],
           "iframe_sources": [{**_i("https://partner.example/a?b[]=1", "3-4"), "url": "https://partner.example/a?b[]=1"}],
           "highlights": []}}


# A report from before captures were listed.
OLD = {**{k: v for k, v in JOB.items() if k != "pages"}, "results": {"highlights": [], "emails": [
    {"value": "a@a.example", "first_seen": "2004-03", "last_seen": "2009-01", "occurrences": 7, "source_url": "https://web.archive.org/web/20040307041509/http://www.a.example/"},
    {"value": "b@a.example", "first_seen": "2004-03", "last_seen": "2009-01", "occurrences": 7}]}}


def built(job, *formats, setup="", lang="en", tlp=None, notes=True):
    """{format: text} of the files the drawer makes, the report of *job* open."""
    script = f"""const page = require({json.dumps(str(PAGE))}).load({json.dumps(str(FRONTEND / 'app.js'))}, {{}});
      page.run("LANG = '{lang}'; WT_VERSION = '3.1.0'"); page.win.__job = {json.dumps(job)}; page.run('renderV2InLegacyView(__job)');
      page.el('exp-notes').checked = {json.dumps(notes)}; page.el('exp-aside').checked = true; const out = {{}};
      const mark = (cat, value, change) => {{ page.win.__m = [{{ category: cat, value }}, change]; page.run('_r2.case.setAll([__m[0]], __m[1])'); }};
      (async () => {{ {setup}
        for (const f of {json.dumps(formats)}) {{ page.win.__f = f; page.run('exportFormat = __f; exportTlp = {json.dumps(tlp)}');
          const m = await page.run('CaseExport.build(exportFormat, _exportInput())'); out[f] = m.parts.join(''); }}
        page.done(out); }})().catch(e => {{ console.error(e); process.exit(1); }});"""
    return run_node(script)


def outside_code(markdown: str) -> str:
    """What a CommonMark reader takes for markup: the text without its fenced
    blocks and its code spans (a run of backticks closed by an equal one)."""
    out, fence = [], ""
    for line in markdown.split("\n"):
        m = re.match(r"^ {0,3}(`{3,})(.*)$", line)
        if fence:
            if m and len(m.group(1)) >= len(fence) and not m.group(2).strip():
                fence = ""
            continue
        if m and "`" not in m.group(2):
            fence = m.group(1)
            continue
        text, i = "", 0
        while i < len(line):
            if line[i] == "\\" and i + 1 < len(line):
                text += line[i:i + 2]
                i += 2
                continue
            run = re.match(r"`+", line[i:])
            if not run:
                text += line[i]
                i += 1
                continue
            n = len(run.group(0))
            end = re.search(rf"(?<!`)`{{{n}}}(?!`)", line[i + n:])
            if end:
                text += "\N{REPLACEMENT CHARACTER}"
                i += n + end.end()
            else:
                text += run.group(0)
                i += n
        out.append(text)
    assert not fence, "a fence nothing closes"
    return "\n".join(out)


def links_of(markdown: str) -> list[str]:
    """Where its links lead, once checked that nothing else can become one."""
    text = outside_code(markdown)
    found = re.findall(r"(?<!\\)\[(?:\\.|[^\]\\])*\]\(([^()\s]*)\)", text)
    rest = re.sub(r"(?<!\\)\[(?:\\.|[^\]\\])*\]\([^()\s]*\)", "", text)
    # A bare address, a www. name and a mailbox are links on GitHub, Obsidian
    # and in most readers; < opens a tag; ![ an image; [[ a link of Obsidian.
    assert not re.search(r"[a-z][a-z0-9+.-]*://|\bwww\.|\w@\w", rest, re.IGNORECASE), rest
    assert not re.search(r"(?<!\\)[<\[]", rest), rest
    return found


# --- what it says ----------------------------------------------------------------------

KEEP = "mark('emails', 'jane@a.example', { state: 'kept', note: 'Same address as the 2012 dump.\\nCall her.' }); mark('emails', 'old@a.example', { state: 'aside' });"


@needs_node
def test_the_report_says_what_was_read_what_was_not_and_the_limits():
    text = built(JOB, "report", lang="fr")["report"].replace("\u00a0", " ")
    for said in ("# Rapport d'enquête : `a.example`", "- Captures lues : 5 sur les 9 utilisables de l'index", "- Première capture lue : 2004-03-07 ; dernière : 2025-06-27",
                 "## Ce qui n'a pas été lu", "- 4 des captures utilisables de l'index, en tout", "- 2 captures choisies pour le scan, que l'archive n'a pas données",
                 "Catégories que ce scan n'a pas cherchées : ", "Clés API", "## Limites de la méthode", "- Vue la première fois le 2004-03-07 04:15:09 UTC, la dernière le 2025-06-27 20:47:26 UTC, dans 4 captures",
                 "- Retirée. Vue pour la dernière fois en 2025-06, absente le 2025-06-27.", "[capture où sa page a disparu, 2022-01-01](https://web.archive.org/web/20220101000000/https://staging.a.example/)"):
        assert said in text, said
    for lang in ("en", "fr"):
        text = built(JOB, "report", lang=lang)["report"]
        assert "undefined" not in text and "null" not in text and not re.search(r"\bce\.|\(s\)|\{\w\}|—", text)


@needs_node
def test_a_month_is_not_a_date():
    """A report from before captures were listed dates one capture, and gives
    months for the rest: that is what is written."""
    text = built(OLD, "report")["report"]
    assert text.count("- First seen in 2004-03, last seen in 2009-01, in 7 captures") == 2
    assert text.count("dated capture, 2004-03-07") == 1 and "last capture" not in text.split("## Limits")[0].replace("last capture of", "")


@needs_node
def test_the_kept_findings_go_with_their_note_and_who_signs():
    setup = KEEP + "page.run(\"exportOrg = ' Example CERT '\");"
    text = built(JOB, "report", setup=setup)["report"]
    assert "- Author: Example CERT\n" in text and "This document: 1 finding out of 11, those kept in the case file" in text
    assert "> Note:  \n> Same address as the 2012 dump.  \n> Call her.\n" in text and "old@a.example" not in text
    # The note goes when it is asked for, and only then.
    assert "Call her" not in built(JOB, "report", setup=setup, notes=False)["report"]


@needs_node
@pytest.mark.parametrize("tlp", ["", "clear", "amber+strict"])
def test_the_marking_is_written_when_one_is_chosen(tlp):
    text = built(JOB, "report", tlp=tlp)["report"]
    assert (f"- Marking: TLP:{tlp.upper()}\n" in text) is bool(tlp) and ("Marking" in text) is bool(tlp)


@needs_node
def test_what_was_noted_beside_a_value_goes_with_it():
    job = copy.deepcopy(JOB)
    job["results"] = {"api_keys": [_i("AKIAFAKEFAKE0000FAKE", type="AWS_key", tier="secret")], "sensitive_paths": [_i("/.env", tier="LEAK", source="link", kind="env_file", host="a.example")],
                      "favicons": [{**_i("http://www.a.example/f.ico"), "url": "http://www.a.example/f.ico", "md5": "a" * 32, "sha256": "b" * 64, "shodan": -12}],
                      "directory_listings": [{**_i("/backup/"), "path": "/backup/", "entries": [f"f{n}.zip" for n in range(8)]}], "highlights": []}
    text = built(job, "report")["report"]
    for line in ("- Noted with it: Type `AWS key`; Nature `secret`", "- Noted with it: Kind `env_file`; Host `a.example`", f"MD5 `{'a' * 32}`; SHA-256 `{'b' * 64}`; Shodan `-12`",
                 "`f0.zip`, `f1.zip`, `f2.zip`, `f3.zip`, `f4.zip` (+3)"):
        assert line in text, line


@needs_node
def test_what_is_left_out_is_said():
    out = built(JOB, "report", setup=KEEP + "page.run(\"exportPick = 'all'; exportSkipCats.add('subdomains')\");")["report"]
    assert "old@a.example" not in out and "- Left out: 1 finding set aside in the case file" in out
    assert "- Categories left out: Subdomains" in out and "### Subdomains" not in out
    assert "- Case file: kept" in out


# --- what a page may contain ---------------------------------------------------------------

HOSTILE = ["![x](https://attacker.example/p.png)", "[reassuring](https://phish.example)", "<img src=x onerror=alert(1)>", "</pre><script>alert(1)</script>",
           "a | b\n|---|---|\n| x | y |", "one\n\n# a heading\n```\nout\n```", "has `one` and ``two``", "ends with a backtick`", "= this.file.name", " $= dv.pages()",
           "=HYPERLINK(\"https://evil.example\")", "[[Secret note]]", "![[embed]]", "==mark== %%hidden%% $x^2$", "https://target.example/admin", "www.target.example", "x@target.example",
           "abc\u202egnp.exe", "nul\x00byte", "bell\x07", "a\u2028b", "\U0001f512 lone \ud83d end", "<!--", "{{ template }}", "<%* tp.system.prompt() %>", "~~~\nx\n~~~", "x" * 300]


def _hostile_job():
    job = copy.deepcopy(JOB)
    job["pages"] = PAGES + [["20250701000000", "http://a.example/x)](https://evil.example)[y]<b>`%zz %%", None]]
    last = {"pages": "3,6", "occurrences": 2, "first_seen": "2012-09", "last_seen": "2025-07"}
    job["results"] = {"html_comments": [{"value": v, "comment": v, **last} for v in HOSTILE], "outgoing_links": [{"url": v, "value": v, **last} for v in HOSTILE],
                      "emails": [{"value": v, **last} for v in HOSTILE], "subdomains": [{"value": v, "source": v, **last} for v in HOSTILE], "highlights": []}
    return job


class _Sheet(html.parser.HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tags, self.links = set(), []

    def handle_starttag(self, tag, attrs):
        self.tags.add(tag)
        assert {k for k, _ in attrs} <= {"href"}, attrs
        self.links += [v for _, v in attrs]


@needs_node
@pytest.mark.parametrize("lang", ["en", "fr"])
def test_nothing_a_page_holds_is_markup_or_a_link(lang):
    note = "; ".join(HOSTILE[:3]) + "\\n" + "see https://target.example/x, www.target.example or me@target.example.\\n---\\n=== <b>"
    setup = f"for (const v of {json.dumps(HOSTILE)}) mark('html_comments', v, {{ note: {json.dumps(note)} }});"
    files = built(_hostile_job(), "report", "sheet", lang=lang, setup=setup)
    report = files["report"]
    leads = links_of(report)
    assert leads and all(x.startswith(ARCHIVES) for x in leads)
    text = outside_code(report)
    # The headings are those of the document, one per section and per finding.
    assert len(re.findall(r"^#### \d+\. \N{REPLACEMENT CHARACTER}$", text, re.M)) == 4 * len(HOSTILE)
    assert not re.search(r"^\s*(?:\||~~~|---|===)", text, re.M) and "<script" not in text and "%%" not in text and "==" not in text
    # No inline code that a plugin of Obsidian would run as a query.
    assert not re.search(r"(?<!`)`+ *\$?=", report)
    assert not re.search("[\x00\x07\u202e\ud800-\udfff]", report) and "`abc[U+202E]gnp.exe`" in report and "`nul[U+0000]byte`" in report
    sheet = _Sheet()
    sheet.feed(files["sheet"])
    assert sheet.tags <= {"h1", "h2", "h3", "h4", "p", "ul", "li", "blockquote", "pre", "code", "a"}
    assert sheet.links == leads or all(x.startswith(ARCHIVES) for x in sheet.links)


@needs_node
def test_a_masked_password_stays_masked():
    files = built(JOB, "report", "sheet")
    assert "`https://deploy:****@staging.a.example`" in files["report"] and "<code>https://deploy:****@staging.a.example</code>" in files["sheet"]


# --- twenty thousand values ------------------------------------------------------------------

def turns_of(*formats):
    """{format: [times the tab had its turn, steps between two of them at most]}."""
    job = copy.deepcopy(JOB)
    job["results"] = {"assets": [{"path": f"/js/{n}.js", "type": "script", "first_seen": "2004-03", "last_seen": "2004-03", "pages": "1", "occurrences": 1} for n in range(300)], "highlights": []}
    script = f"""const page = require({json.dumps(str(PAGE))}).load({json.dumps(str(FRONTEND / 'app.js'))}, {{}});
      page.win.__job = {json.dumps(job)}; page.run('renderV2InLegacyView(__job)'); const out = {{}};
      (async () => {{ for (const f of {json.dumps(formats)}) {{ page.win.__f = f; page.run('exportFormat = __f');
        // A clock on which each reading takes five milliseconds: the work between two of them.
        let now = 0, turns = 0, since = 0, most = 0; page.win.performance.now = () => {{ now += 5; since += 1; if (since > most) most = since; return now; }};
        const x = page.run('_exportInput()'); x.pause = async () => {{ turns += 1; since = 0; }}; page.win.__x = x;
        await page.run('CaseExport.build(exportFormat, __x)'); out[f] = [turns, most]; }}
        page.done(out); }})();"""
    return run_node(script)


@needs_node
def test_a_long_report_gives_the_tab_back_every_few_values():
    for name, (turns, most) in turns_of("report", "sheet").items():
        assert turns >= 100 and most <= 5, (name, turns, most)
