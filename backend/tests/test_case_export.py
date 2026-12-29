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
      page.el('exp-case').checked = {json.dumps(notes)}; page.el('exp-aside').checked = true; const out = {{}};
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
def test_a_count_of_one_is_written_without_a_verb_to_agree():
    # "1 d'entre elles n'ont pas été téléchargées": a count before a verb
    # cannot agree with it. The count now comes after the words.
    job = copy.deepcopy(JOB)
    job["meta"]["site_files"] = {"read": {"script": 1}}
    fr = built(job, "report", lang="fr")["report"].replace("\u00a0", " ")
    en = built(job, "report")["report"]
    assert "- Non téléchargées, l'index leur donnant le contenu d'une autre capture lue : 1" in fr
    # A number of files, not of captures: theirs are among the others.
    assert "- Parmi elles, les captures de 1 fichier du site lu en plus des pages : scripts, robots.txt, sitemaps" in fr and "d'entre elles" not in fr
    assert "- Not downloaded, the index giving them the content of one that was read: 1" in en
    assert "- Among them, the captures of 1 file of the site read besides the pages: scripts, robots.txt, sitemaps" in en and "of them" not in en
    for calque in ("in all\n", "Noted with it", "Read on ", "says neither", "What became of it"):
        assert calque not in en, calque


@needs_node
def test_a_month_is_not_a_date():
    """A report from before captures were listed dates one capture, and gives
    months for the rest: that is what is written."""
    text = built(OLD, "report")["report"]
    assert text.count("- First seen in 2004-03, last seen in 2009-01, in 7 captures") == 2
    assert text.count("dated capture, 2004-03-07") == 1 and "last capture" not in text.split("## Limits")[0].replace("last capture of", "")


WITHOUT, WITH = "https://web.archive.org/web/20040307041509/http://www.a.example/", "https://web.archive.org/web/20250627204726/https://www.a.example/"


@needs_node
@pytest.mark.parametrize("lang,said", [
    ("en", f"in one capture\n- Appeared between [2004-03-07]({WITHOUT}) (capture without it) and [2025-06-27]({WITH}) (capture with it)\n- "),
    ("fr", f"dans une capture\n- Apparue entre le [2004-03-07]({WITHOUT}) (capture sans) et le [2025-06-27]({WITH}) (capture avec)\n- ")])
def test_the_report_says_between_which_two_captures_a_value_appeared(lang, said):
    job = copy.deepcopy(JOB)
    job["results"]["emails"][1] = _i("old@a.example", "5", appeared="proved", appeared_after=1)
    files = built(job, "report", "sheet", lang=lang)
    assert said in files["report"].replace("\u00a0", " ")
    assert f'<a href="{WITHOUT}">2004-03-07</a>' in files["sheet"] and f'<a href="{WITH}">2025-06-27</a>' in files["sheet"]
    assert files["report"].count("(capture with it)" if lang == "en" else "(capture avec)") == 1


@needs_node
@pytest.mark.parametrize("more", [{}, {"appeared": "proved"}, {"appeared_after": 1}, {"appeared": "proved", "appeared_after": 5},
                                  {"appeared": "proved", "appeared_after": 9}, {"appeared": "proved", "appeared_after": "1"}])
def test_no_window_without_a_capture_before_it(more):
    job = copy.deepcopy(JOB)
    job["results"]["emails"][1] = _i("old@a.example", "5", **more)
    assert "Appeared between" not in built(job, "report")["report"]


@needs_node
def test_what_was_not_read_has_its_title_in_stix_and_misp():
    out = built(JOB, "stix", "misp")
    grouping = next(o for o in json.loads(out["stix"])["objects"] if o["type"] == "grouping")["description"]
    comment = next(a for a in json.loads(out["misp"])["Event"]["Attribute"] if a["type"] == "comment")["value"]
    for text in (grouping, comment):
        assert "\nWhat was not read\nIn all, 4 usable captures of the index\n" in text, text


@needs_node
def test_the_marking_is_on_every_printed_page():
    """TLP 2.0 asks for it at the head and the foot of each page, which a
    table repeats on every page it runs over."""
    out = run_node(f"""const page = require({json.dumps(str(PAGE))}).load({json.dumps(str(FRONTEND / 'app.js'))}, {{}});
      page.win.__job = {json.dumps(JOB)}; page.run('renderV2InLegacyView(__job)'); page.win.print = () => {{}}; const out = {{}};
      (async () => {{ for (const tlp of ['amber', '']) {{ page.win.__t = tlp; page.run("exportFormat = 'report'; exportTlp = __t");
          await page.run('printExport()'); out[tlp || 'none'] = page.el('print-sheet').innerHTML; }}
        page.done(out); }})();""")
    head = out["amber"].split("<tbody>")[0]
    assert head.startswith('<table class="sheet-mark"><thead><tr><th>TLP:AMBER</th></tr></thead><tfoot><tr><th>TLP:AMBER</th></tr></tfoot>')
    assert "<h1>" in out["amber"] and "sheet-mark" not in out["none"] and out["none"].startswith("<h1>")


@needs_node
def test_a_printed_page_carries_no_address_of_the_report():
    """A browser prints the address of the page at the head of each sheet,
    and keeps its links: either opens the whole scan to whoever has the paper."""
    out = run_node(f"""const page = require({json.dumps(str(PAGE))}).load({json.dumps(str(FRONTEND / 'app.js'))}, {{ hash: '#/s/abc123?cat=emails' }});
      page.win.__job = {json.dumps(JOB)}; page.run('renderV2InLegacyView(__job)');
      const went = [], link = {{ h: '#/s/abc123?view=changes', getAttribute() {{ return this.h; }}, setAttribute(k, v) {{ this.h = v; }} }};
      page.win.history.replaceState = (s, t, u) => went.push(u); page.win.location.href = 'http://localhost/#/s/abc123?cat=emails';
      page.win.document.querySelectorAll = (sel) => (sel.includes('#/s/') ? [link] : []);
      page.run('_printHide()'); const during = [went.slice(), link.h]; page.run('_printShow()');
      page.done({{ during, after: [went, link.h] }});""")
    assert out["during"] == [["/"], "#"]
    assert out["after"] == [["/", "http://localhost/#/s/abc123?cat=emails"], "#/s/abc123?view=changes"]


@needs_node
def test_the_captures_of_files_are_not_counted_against_the_index():
    """The index total counts pages: the captures of scripts and sitemaps read
    beside them are said apart, and without their number nothing is compared."""
    files = {**JOB, "meta": {**JOB["meta"], "site_files": {"files": 2, "read": {"script": 1, "sitemap": 1}, "captures": 3}}}
    text = built(files, "report", "stix")
    assert "- Captures read: 2 of 9 usable in the index" in text["report"] and "- In all, 7 usable captures of the index" in text["report"]
    assert "- Besides them, 3 captures of files of the site: scripts, robots.txt, sitemaps" in text["report"]
    assert "Captures read: 2 of 9" in text["stix"]
    # One capture is one, verb and all.
    assert "- 1 capture was not downloaded: the index gives it the same content as one that was\n" in text["report"]
    assert "- 1 capture n'a pas été téléchargée" in built(files, "report", lang="fr")["report"]
    before = {**files, "meta": {**files["meta"], "site_files": {"files": 2, "read": {"script": 1, "sitemap": 1}}}}
    text = built(before, "report")["report"]
    assert "- Captures read: 5\n" in text and "usable captures of the index" not in text and " of 9 usable" not in text
    # Two files, not two captures: how many captures they took is not known.
    assert "- Among them, the captures of 2 files of the site read besides the pages: scripts, robots.txt, sitemaps\n" in text
    assert "les captures de 2 fichiers du site lus en plus des pages" in built(before, "report", lang="fr")["report"]


@needs_node
def test_a_scan_before_3_1_counted_occurrences_not_captures():
    """Up to 3.0, a scan counted every time a value was seen: the report does
    not call that number captures."""
    older = {**OLD, "meta": {k: v for k, v in OLD["meta"].items() if k != "last_read"}}
    text = built(older, "report")["report"]
    assert text.count("- First seen in 2004-03, last seen in 2009-01\n") == 2 and "in 7 captures" not in text


@needs_node
def test_the_kept_findings_go_with_their_note_and_who_signs():
    # The kept ones are chosen: the drawer starts from what the report shows.
    setup = KEEP + "page.run(\"exportOrg = ' Example CERT '; exportPick = 'kept'\");"
    text = built(JOB, "report", setup=setup)["report"]
    assert "- Author: Example CERT\n" in text and "This document: the findings kept in the review, 1 of 11" in text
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
    for line in ("- Recorded with it: Type `AWS key`; Nature `secret`", "- Recorded with it: Kind `env_file`; Host `a.example`", f"MD5 `{'a' * 32}`; SHA-256 `{'b' * 64}`; Shodan `-12`",
                 "`f0.zip`, `f1.zip`, `f2.zip`, `f3.zip`, `f4.zip` (+3)"):
        assert line in text, line


@needs_node
def test_what_is_left_out_is_said():
    out = built(JOB, "report", setup=KEEP + "page.run(\"exportPick = 'all'; exportSkipCats.add('subdomains')\");")["report"]
    assert "old@a.example" not in out and "- Findings set aside in the review, left out: 1" in out
    assert "- Categories left out: Subdomains" in out and "### Subdomains" not in out
    assert "- Review: kept" in out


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


# --- the proof of a value, copied ----------------------------------------------------------

def cited(job, lang="en", pick="_r2.findings"):
    """The proofs CaseExport.cite writes for *pick*, as lists of lines, and the
    whole text, its French spaces made plain."""
    from config import APP_VERSION
    script = f"""const page = require({json.dumps(str(PAGE))}).load({json.dumps(str(FRONTEND / 'app.js'))}, {{}});
      page.run("LANG = '{lang}'; WT_VERSION = '{APP_VERSION}'"); page.win.__job = {json.dumps(job)}; page.run('renderV2InLegacyView(__job)');
      page.win.__l = page.run({json.dumps(pick)});
      page.done(page.run('CaseExport.cite(__l, Object.assign(_exportInput(), {{ list: __l }}))'));"""
    text = run_node(script).replace("\u00a0", " ")
    assert text.endswith("\n") and not text.endswith("\n\n")
    return [b.split("\n") for b in text[:-1].split("\n\n")], text


def _of(blocks, value):
    return next(b for b in blocks if b[0] == value)


@needs_node
def test_a_proof_says_what_when_what_became_of_it_and_where_to_see_it():
    from config import APP_VERSION
    blocks, _ = cited(JOB)
    jane = _of(blocks, "jane@a.example")
    assert jane[:-1] == ["jane@a.example", "Category: Emails", "Domain scanned: a.example",
                         "First seen on 2004-03-07 04:15:09 UTC, last seen on 2025-06-27 20:47:26 UTC, in 4 captures",
                         "Removed. Last seen in 2025-06, missing on 2025-06-27.",
                         "First capture: https://web.archive.org/web/20040307041509/http://www.a.example/",
                         "Last capture: https://web.archive.org/web/20250627204726/https://www.a.example/"]
    assert re.fullmatch(rf"Recorded by WayTrace {re.escape(APP_VERSION)} on \d{{4}}-\d\d-\d\d, from the scan of 2026-12-20 05:18:01 UTC", jane[-1])
    # The capture that settles the state, apart from the one that shows the value.
    assert _of(blocks, "staging.a.example")[4:7] == ["Page gone. Last seen in 2021-06. Its page has answered 404, 410 or a redirect since 2022-01-01.",
                                                "Only capture: https://web.archive.org/web/20210623222224/https://staging.a.example/",
                                                "Proof of the state: https://web.archive.org/web/20220101000000/https://staging.a.example/"]
    # An address of an archive written as a link reads it: what the page left raw is encoded.
    assert "Only capture: https://web.archive.org/web/20120922234842/http://www.a.example/debug.php?a%5B%5D=1&b=(x)" in _of(blocks, "/.env")
    assert len(blocks) == sum(len(v) for k, v in JOB["results"].items() if k != "highlights")


@needs_node
def test_a_proof_of_a_scan_from_before_the_list_of_captures_gives_months():
    blocks, _ = cited(OLD, "fr")
    one, other = _of(blocks, "a@a.example"), _of(blocks, "b@a.example")
    assert one[3:] == ["Vue la première fois en 2004-03, la dernière en 2009-01, dans 7 captures", "Dans la dernière capture où sa page s'affichait normalement.",
                                         "Capture datée : https://web.archive.org/web/20040307041509/http://www.a.example/", one[-1]]
    assert not any("https://" in line for line in other)
    assert other[-1].startswith("Relevé par WayTrace ") and other[-1].endswith(", scan du 2026-12-20 05:18:01 UTC")


@needs_node
@pytest.mark.parametrize("lang", ["en", "fr"])
def test_a_proof_says_what_the_report_says(lang):
    blocks, text = cited(JOB, lang)
    report = built(JOB, "report", lang=lang)["report"].replace("\u00a0", " ")
    for lines in blocks:
        # The dates, the state: the same sentences, word for word.
        for line in lines[3:5]:
            assert "- " + line + "\n" in report, line
    assert "undefined" not in text and "null" not in text and not re.search(r"\bcp\.|\bce\.|\(s\)|\{\w\}", text)


@needs_node
def test_a_value_of_several_lines_or_a_formula_is_written_as_it_is():
    job = copy.deepcopy(JOB)
    job["results"] = {"html_comments": [_i("x", "2", comment="first line\nsecond line"), _i("x", "3", comment="=cmd|' /C calc'!A0"),
                                        _i("x", "4", comment="right\u202eto left " + "y" * 300)], "highlights": []}
    blocks, text = cited(job, "fr")
    assert "first line\nsecond line\nCatégorie : Commentaires HTML\n" in text
    assert _of(blocks, "=cmd|' /C calc'!A0")[1:3] == ["Catégorie : Commentaires HTML", "Domaine scanné : a.example"]
    # Whole, and what would turn the line round is shown, as in the report.
    long = next(b[0] for b in blocks if b[0].startswith("right"))
    assert long == "right[U+202E]to left " + "y" * 300 and "…" not in text


@needs_node
@pytest.mark.parametrize("lang", ["en", "fr"])
def test_a_proof_of_the_sample_says_it_is_invented(lang):
    job = json.loads(json.dumps(JOB).replace(ARCHIVES[0], "/s/demo/web/"))
    job["meta"]["demo"] = True
    _, text = cited(job, lang)
    assert text.split("\n")[:2] == ["[INVENTED DATA]" if lang == "en" else "[DONNÉES INVENTÉES]", ""]
    assert text.count("[INVENTED DATA]" if lang == "en" else "[DONNÉES INVENTÉES]") == 1
    # Its captures open on this instance, which keeps their text: no archive has them.
    assert "/s/demo/web/20040307041509/http://www.a.example/" in text and "web.archive.org" not in text
