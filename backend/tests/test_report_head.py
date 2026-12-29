"""The head of a report: where its values come from, from when, until when,
and its actions in the order the eye and the Tab key take them.

The page's own code runs under Node, on tests/fake_page.js; the layout is
judged by looking (tools/capture) and walked (tools/e2e)."""
import copy
import html
import re

from tests.node_page import FRONTEND, needs_node, page
from tests.test_case_export import JOB as CASE
from tests.test_case_export import built
from tests.test_phone_layout import css_rules

INDEX = (FRONTEND / "index.html").read_text(encoding="utf-8")
CSS = (FRONTEND / "styles.css").read_text(encoding="utf-8")


def _job(**more):
    job = copy.deepcopy(CASE)
    meta = more.pop("meta", {})
    job["meta"] = {**job["meta"], **meta}
    return {**job, **more}


def _head(job, lang="en"):
    out = page("out.meta = page.el('res-meta').innerHTML; out.where = page.el('r2-where').textContent;"
               "out.acts = page.run(\"document.querySelector('#view-results .results-actions').innerHTML\");", job, lang)
    head, details = html.unescape(out["meta"]).replace("\xa0", " ").split('<details class="r2-scandetails">')
    return head, details, out


@needs_node
def test_the_head_names_the_archive_of_the_captures():
    link = '<a href="https://web.archive.org/" target="_blank" rel="noopener">Wayback Machine</a>'
    # The figure of the index in the words of the details, which say "Captures read: 5 of 9 usable in the index".
    head, details, _ = _head(_job())
    assert f"<span>5 captures read of 9 usable in the index of the {link}</span>" in head
    assert "<li>Captures read: 5 of 9 usable in the index</li>" in details
    head, details, _ = _head(_job(), "fr")
    assert f"<span>5 captures lues sur les 9 utilisables de l'index de la {link}</span>" in head
    assert "<li>Captures lues : 5 sur les 9 utilisables de l'index</li>" in details
    head, _, _ = _head(_job(meta={"sources": ["wayback", "commoncrawl"]}), "fr")
    assert f"de l'index de la {link} et Common Crawl</span>" in head
    head, _, _ = _head(_job(meta={"sources": ["commoncrawl"], "source": "commoncrawl"}))
    assert "usable in the index of Common Crawl</span>" in head and "web.archive.org" not in head
    # One capture is one.
    one = _job(pages=CASE["pages"][:1], meta={"pages_same_content": 0})
    assert "<span>1 capture read of 9 usable" in _head(one)[0] and "<span>1 capture lue sur les 9 utilisables" in _head(one, "fr")[0]


@needs_node
def test_the_sample_names_no_archive_it_was_never_asked_of():
    # Its note says that no archive was asked for anything: the line under it agrees.
    for lang, line in (("en", "<span>5 captures read of 9 usable in the index</span>"),
                       ("fr", "<span>5 captures lues sur les 9 utilisables de l'index</span>")):
        head, _, out = _head(_job(meta={"demo": True}), lang)
        assert 'class="demo-note"' in head and line in head
        assert "Wayback Machine" not in head and "web.archive.org" not in out["meta"]
    head, _, _ = _head(_job(meta={"demo": True, "total_snapshots_found": None}))
    assert "<span>5 captures read</span>" in head


@needs_node
def test_the_details_say_what_was_read_in_the_words_and_figures_of_the_written_report():
    for lang in ("en", "fr"):
        head, details, _ = _head(_job(), lang)
        # The Markdown of the report, without the marks that keep its text from being markup.
        report = re.sub(r"\\(.)", r"\1", built(CASE, "report", lang=lang)["report"].replace("\xa0", " "))
        lines = re.findall(r"<li>(.*?)</li>", details)
        assert len(lines) >= 4
        for line in lines:
            assert "- " + line + "\n" in report, line
        # And the head says the figure of the first of them.
        assert re.search(r"Captures (read|lues) : 5 ", lines[0].replace("read:", "read :")) and "<span>5 captures" in head
    # A download that failed is not a capture the archive has not got.
    _, details, _ = _head(_job(meta={"pages_missing": 1}))
    assert "<li>1 capture chosen for the scan that the archive did not serve</li>" in details
    assert "<li>1 capture not downloaded: error or timeout</li>" in details
    assert "- 1 capture not downloaded: error or timeout\n" in built(_job(meta={"pages_missing": 1}), "report")["report"]


def _unread(job, lang):
    """The lines of "What was not read" in the written report."""
    report = re.sub(r"\\(.)", r"\1", built(job, "report", lang=lang)["report"].replace("\xa0", " "))
    part = next(p for p in report.split("\n## ") if p.startswith(("What was not read\n", "Ce qui n'a pas été lu\n")))
    return set(re.findall(r"^- (.*)$", part, re.M))


@needs_node
def test_the_details_do_not_say_again_what_the_head_says():
    cut = {"pages_attempted": 4, "truncated": True, "truncation_reason": "scrape_budget"}
    for lang in ("en", "fr"):
        base = _unread(_job(), lang)
        for meta in ({"narrow_sample": True, "unique_paths": 8}, {"index_stale": True}, {"pages_truncated": 3},
                     {"pages_blocked": 2, "pages_failed": 4}, {"pages_abandoned": 2, "pages_failed": 4}, {"pages_unextracted": 2}, cut):
            # What this scan adds to the lines of the written report, the head says in view.
            more = _unread(_job(meta=meta), lang) - base
            assert len(more) == 1, (meta, more)
            _, details, _ = _head(_job(meta=meta), lang)
            assert not [line for line in more if f"<li>{line}</li>" in details], meta
            # And the details still say the rest.
            assert all(f"<li>{line}</li>" in details for line in base), meta
    # What the head does not say, the details do: a narrow sample of no known width.
    _, details, _ = _head(_job(meta={"narrow_sample": True}))
    assert "<li>The index of this domain is far larger than what could be read: this is a narrow sample</li>" in details


@needs_node
def test_the_head_says_the_day_of_the_scan_and_the_day_it_expires():
    head, _, _ = _head(_job(expires_at="2027-01-07T10:00:00"))
    when = re.search(r'<span class="rm-when">(.*?)</span></span></span>', head).group(1)
    assert when.startswith("Scanned 20 Dec 2026<span class=\"v2-expires-badge\">, <span title=\"expires ")
    assert re.search(r">expires 7 Jan( 2027)?$", when)
    head, _, _ = _head(_job(expires_at="2027-01-07T10:00:00"), "fr")
    assert re.search(r"Scanné le 20 déc\. 2026<span class=\"v2-expires-badge\">, <span title=\"[^\"]+\">expire le 7 janv\.( 2027)?</span>", head)
    # A scan kept for good (the sample), or without an end, says no end.
    for job in (_job(expires_at="2040-01-01T00:00:00"), _job()):
        head, _, _ = _head(job)
        assert "expire" not in head and '<span class="rm-when">Scanned 20 Dec 2026</span>' in head
    # On paper the end goes, and its comma with it.
    paper = [sel for at, sel, body in css_rules(CSS) if any("print" in a for a in at) and "display: none" in body]
    assert any(".v2-expires-badge" in sel for sel in paper)


@needs_node
def test_the_counts_that_took_the_line_are_in_the_details():
    head, details, _ = _head(_job(meta={"unique_paths": 85, "pages_indexed": 4}))
    assert "85" not in head and "categories" not in head
    assert "<div><dt>Distinct pages archived</dt><dd>85</dd></div>" in details
    assert re.search(r"<div><dt>Findings in</dt><dd>\d+ of \d+ categories</dd></div>", details)
    assert "<div><dt>Pages whose text is kept</dt><dd>4</dd></div>" in details
    _, details, _ = _head(_job(meta={"unique_paths": 85, "pages_indexed": 4}), "fr")
    assert "<dt>Pages distinctes archivées</dt>" in details and "<dt>Pages dont le texte est gardé</dt><dd>4</dd>" in details


@needs_node
def test_a_new_scan_of_the_domain_is_asked_for_in_the_details_and_nowhere_else():
    _, details, out = _head(_job())
    assert "scanMore" not in out["acts"]
    assert details.endswith('<p class="rm-explain"><button class="btn-link rm-again" type="button" onclick="scanMore("a.example")" '
                            'title="Scan this domain again, with other choices">New scan of a.example</button></p></details>')
    _, details, _ = _head(_job(), "fr")
    assert ">Nouveau scan de a.example</button>" in details
    # Not where a scan cannot be made from it: the sample, a report of another.
    _, details, _ = _head(_job(can_publish=False))
    assert "rm-again" not in details


def test_the_actions_come_before_the_facts_for_the_eye_and_for_the_tab_key():
    header = re.search(r'<div class="results-header">(.*?)\n    </div>', INDEX, re.S).group(1)
    order = [header.index(c) for c in ('class="results-domain-row"', 'class="results-actions"', 'id="res-meta"')]
    assert order == sorted(order)
    assert "rp-id" not in INDEX and ".rp-id" not in CSS


@needs_node
def test_the_bar_that_sticks_says_which_scan_once_the_header_is_gone():
    # After the views, where they leave room; hidden, it keeps its place, and
    # the rows under the bar do not move as it comes and goes.
    assert re.search(r'id="r2-nmarks"></span></button>\s*</div>\s*<span class="rq-where" id="r2-where"></span>\s*<div class="rq-find">', INDEX)
    assert [body.strip() for at, sel, body in css_rules(CSS) if sel.strip() == ".rq-where:not(.is-on)"] == ["visibility: hidden;"]
    [where] = [body for at, sel, body in css_rules(CSS) if sel.strip() == ".rq-where" and "flex" in body]
    assert "flex-basis: 100%" not in where and "flex: 1 1 auto" in where
    _, _, out = _head(_job())
    assert out["where"] == "a.example · scan of 20 Dec 2026"
    _, _, out = _head(_job(), "fr")
    assert out["where"] == "a.example · scan du 20 déc. 2026"
    # A phone's bar does not stick: its tab says the domain.
    phone = [sel for at, sel, body in css_rules(CSS) if any("max-width: 639px" in a for a in at) and "display: none" in body]
    assert ".rq-where" in phone


@needs_node
def test_a_partial_scan_says_one_figure_for_what_it_read_and_one_for_what_it_did_not_request():
    # 10 chosen, 6 requested, 4 downloaded and 1 of the same content as another: 5 captures in the list.
    cut = {"total_snapshots_found": 40, "snapshots_analyzed": 10, "pages_attempted": 6, "pages_scraped": 4, "pages_failed": 2,
           "truncated": True, "truncation_reason": "scrape_budget", "timings": {"download_seconds": 1500.0}}
    report = built(_job(meta=cut), "report")["report"]
    assert "- Captures read: 5 of 40 usable in the index\n" in report
    assert "- 4 captures chosen that the scan had no time to request\n" in report
    head, _, _ = _head(_job(meta=cut))
    assert "<span>5 captures read of 40 usable" in head
    assert "Partial scan: <b>4</b> captures not requested out of the <b>10</b> chosen. A scan stops after 25 min." in head
    assert " read." not in head and "<b>6</b>" not in head
    head, _, _ = _head(_job(meta=cut), "fr")
    assert "Scan partiel : <b>4</b> captures non demandées sur les <b>10</b> choisies. Un scan s'arrête au bout de 25 min." in head
    head, _, _ = _head(_job(meta={**cut, "pages_attempted": 9}), "fr")
    assert "Scan partiel : <b>1</b> capture non demandée sur les <b>10</b> choisies." in head


@needs_node
def test_the_head_states_facts_and_gives_no_advice():
    head, _, _ = _head(_job(meta={"pages_unextracted": 2}))
    assert "is in this report." in head and "smaller selection" not in head
    head, _, _ = _head(_job(meta={"pages_unextracted": 2}), "fr")
    assert "ne figure dans ce rapport." in head and "sélection plus petite" not in head
    head, _, _ = _head(_job(meta={"narrow_sample": True, "unique_paths": 8}))
    assert ("This scan covers <b>8</b> distinct pages. The index of this domain is far larger than what could be read: "
            "this is a narrow sample.") in head and " we " not in head
