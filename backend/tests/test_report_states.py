"""What the report says became of a value: the server's word, its date and its
proof, and what an older report is still given to say."""
import copy
import html
import re

from tests.node_page import needs_node, page
from tests.test_report_query_language import JOB, _i
from tests.test_report_workbench import PAGES

DATED = {**copy.deepcopy(JOB), "pages": PAGES, "results": {"emails": [
    _i("here@a.example", "2004-03", "2025-06", pages="1-2,6", presence="present", presence_at="2025-06-01", proof=6),
    _i("out@a.example", "2004-03", "2006-01", pages="1-2", presence="removed", presence_at="2015-01-01", proof=4),
    _i("lost@a.example", "2012-09", "2012-09", pages="3", presence="page_gone", presence_at="2013-02-01",
       proof="https://web.archive.org/web/20130201000000/http://www.a.example/debug.php"),
    _i("later@a.example", "2006-01", "2006-01", pages="2", presence="unread", presence_at="2006-01-01", proof=2, unread=1),
    _i("maybe@a.example", "2004-03", "2004-03", pages="1", presence="unread", presence_at="2015-01-01", proof=4, unread=3),
    _i("silent@a.example", "2004-03", "2025-06"),
    _i("old@a.example", "2004-03", "2004-03", pages="1", presence="quiet", presence_at="2004-03-07", proof=1),
    _i("footer@a.example", "2004-03", "2006-01", pages="1-2", presence="removed", presence_at="2015-01-01", proof=4, quiet_pages=2),
]}}
SAY = """const at = (v) => `_r2.findings.find(f => f.value === '${v}@a.example')`;
for (const v of ['here', 'out', 'lost', 'later', 'maybe', 'silent', 'old', 'footer'])
  out[v] = [page.run(`_r2State(${at(v)})`), page.run(`_r2StateSay(${at(v)})`), page.run(`_r2Proof(${at(v)})`)];"""


@needs_node
def test_each_state_says_its_dates_and_leads_to_its_proof():
    out = page(SAY, DATED)
    assert out["here"][:2] == ["live", "Still there on 2025-06-01, the last capture of its page where the page showed normally."]
    assert out["out"] == ["removed", "Last seen in 2006-01, missing on 2015-01-01.",
                          "https://web.archive.org/web/20150101000000/http://www.a.example/"]
    assert out["lost"][0] == "page_gone" and out["lost"][2].endswith("/20130201000000/http://www.a.example/debug.php")
    assert out["later"][1] == "On its page on 2006-01-01, when it was last read. 1 later capture not read."
    # Read again without it: missing then, whatever came after.
    assert out["maybe"][1] == "Last seen in 2004-03, missing on 2015-01-01, when its page was last read. 3 later captures not read."


@needs_node
def test_a_page_nobody_captured_since_is_not_still_there():
    out = page(SAY, DATED)
    assert out["old"][:2] == ["quiet", "There on 2004-03-07, the last capture of its page where the page showed normally."]
    assert out["footer"][1] == "Last seen in 2006-01, missing on 2015-01-01. 2 older pages still showed it the last time they showed normally."


@needs_node
def test_a_state_says_no_more_than_the_index_lists():
    # The index lists one capture per page and per month: a 200 can hide
    # behind a redirection of the same month, and a capture listed later
    # with another answer is no proof that nobody looked since.
    for lang in ("en", "fr"):
        out = page(SAY + "\nout.tips = page.run(\"['live_t', 'quiet_t', 'page_gone_t', 'say.page_gone'].map(k => t('pres.' + k))\");"
                   "\nout.ph = page.run(\"[t('ph.f.last'), t('ph.f.redirect'), t('urls.st.redirect')]\");", DATED, lang=lang)
        said = " ".join([out["old"][1], out["here"][1], out["footer"][1], *out["tips"], *out["ph"]]).lower()
        for wrong in ("last known", "not captured since", "nobody", "has not answered", "elsewhere", "away",
                      "connue", "recapturée", "ne répond plus", "ailleurs", "l'archive l'a vue"):
            assert wrong not in said, (lang, wrong)
        assert ("404 or 410" if lang == "en" else "404 ou 410") in out["tips"][2]
        assert "redirect" not in out["tips"][2]


@needs_node
def test_an_older_report_keeps_the_redirect_in_a_page_gone():
    # Up to extractor 2, a redirect from its own address also made a page
    # gone, and the state is stored with the report: reopened, one made then
    # must not read as a 404 or a 410 the index never gave.
    said = "\nout.said = [page.run(`_r2StateSay(${at('lost')})`), page.run('t(R2_STATE.page_gone.tip)')];"

    def lost(extractor, lang):
        job = copy.deepcopy(DATED)
        if extractor:
            job["meta"]["extractor"] = extractor
        return page(SAY + said, job, lang=lang)["said"]

    for extractor in (None, 2):
        assert lost(extractor, "en") == ["Last seen in 2012-09. Its page has answered 404, 410 or a redirect since 2013-02-01.",
                                         "Its page has answered 404, 410 or a redirect since."]
        assert "ou redirige" in lost(extractor, "fr")[0] and "redirection" in lost(extractor, "fr")[1]
    assert lost(3, "en") == ["Last seen in 2012-09. Its page has answered 404 or 410 since 2013-02-01.",
                             "Its page has answered 404 or 410 since."]
    assert "redirig" not in " ".join(lost(3, "fr")) and "redirection" not in " ".join(lost(3, "fr"))


@needs_node
def test_a_dated_report_never_guesses_from_the_last_month():
    # Seen in the last month of the scan, and the server says nothing of it.
    assert page(SAY, DATED)["silent"][0] == "gone"


@needs_node
def test_a_removal_is_placed_at_its_proof_not_at_the_last_sight():
    out = page("out = page.run('(() => { const y = _r2YearCounts(_r2.findings); return y.down.map((n, i) => [y.lo + i, n]).filter(x => x[1]); })()');", DATED)
    assert out == [[2015, 2]]


@needs_node
def test_only_the_states_of_the_report_are_offered():
    out = page("out = page.el('r2-rail').innerHTML;", DATED)
    for key in ("live", "removed", "page_gone", "unread", "gone"):
        assert f'data-fk="pres:{key}"' in out, key
    old = page("out = page.el('r2-rail').innerHTML;", JOB)
    assert 'data-fk="pres:page_gone"' not in old and 'data-fk="pres:unread"' not in old
    assert 'data-fk="pres:removed"' in old


@needs_node
def test_a_proof_that_is_not_an_address_makes_no_link():
    job = copy.deepcopy(DATED)
    job["results"]["emails"][2]["proof"] = "javascript:alert(1)"
    job["results"]["emails"][1]["proof"] = 9999
    out = page("""page.run("openFindingDrawer(_r2.findings.find(f => f.value === 'lost@a.example').id)"); out.a = page.el('fd-body').innerHTML;
      page.run("openFindingDrawer(_r2.findings.find(f => f.value === 'out@a.example').id)"); out.b = page.el('fd-body').innerHTML;""", job)
    assert "javascript:" not in out["a"] and "See the capture" not in out["b"]


@needs_node
def test_a_state_is_named_and_told_without_an_answer_code():
    # "No proof" beside a value read as "this value is not proved", and "a
    # 200 answer" is jargon, in the proof quoted too.
    words = {"en": "Undetermined", "fr": "Indéterminée"}
    for lang in ("en", "fr"):
        out = page(SAY + "\nout.label = page.run('t(R2_STATE.gone.label)');"
                   "\nout.all = page.run(\"Object.keys(I18N_EN).filter(k => /^pres\\\\./.test(k)).map(k => t(k))\");", DATED, lang=lang)
        assert out["label"] == words[lang]
        said = " ".join([*out["all"], *(v[1] for k, v in out.items() if k not in ("label", "all"))])
        assert not re.search(r"(?<![\d-])200(?![\d-])", said) and "No proof" not in said and "Sans preuve" not in said, lang
        assert ("showed normally" if lang == "en" else "s'affichait normalement") in out["here"][1]


@needs_node
def test_the_states_fold_under_one_line_that_opens_on_a_choice():
    # Six states and what they mean stood between "All findings" and the
    # categories; on a phone the sheet of the filters ran over several screens.
    out = page("""const fold = () => (/<details class="r2-rgroup r2-states"([^>]*)>\\s*<summary class="r2-rfold" data-fk="states">([\\s\\S]*?)<\\/summary>/.exec(page.el('r2-rail').innerHTML) || []).slice(1);
      out.folded = fold(); out.lines = page.el('r2-rail').innerHTML.includes('data-fk="pres:removed"');
      page.run("report2SetPresence('removed')"); out.chosen = fold();
      page.run("report2SetPresence('all')"); out.back = fold();
      page.run("Hints.keep(true, true); report2RenderRail()"); out.kept = fold();""", DATED, lang="fr")
    words = lambda h: html.unescape(re.sub(r"<[^>]+>", " ", h)).split()
    is_open = lambda x: x[0].startswith(" open ")
    assert not is_open(out["folded"]) and words(out["folded"][1]) == ["État", "dans", "l'archive", "tous"]
    assert out["lines"], "the lines are there, under the fold"
    # Chosen, the state is read once, in its token and on its line: the fold is open and says no more.
    assert is_open(out["chosen"]) and words(out["chosen"][1]) == ["État", "dans", "l'archive"]
    assert not is_open(out["back"]) and is_open(out["kept"])


@needs_node
def test_a_value_read_again_without_it_is_removed_whatever_came_later_unread():
    # Missing at the last reading of its page, with a later capture of it
    # left unread: the server calls it removed (presence.py) and counts the
    # captures. The word, the sign, the sentence and the copied proof agree;
    # the captures left unread are said by the sentence (pres.say.later_unread).
    job = copy.deepcopy(DATED)
    job["results"]["emails"].append(_i("left@a.example", "2004-03", "2004-03", pages="1", presence="removed",
                                       presence_at="2015-01-01", proof=4, unread=1))
    for lang, said in (("en", "Last seen in 2004-03, missing on 2015-01-01."),
                       ("fr", "Vue pour la dernière fois en 2004-03, absente le 2015-01-01.")):
        out = page("""const f = page.run("_r2.findings.findIndex(f => f.value === 'left@a.example')");
          out.st = page.run(`_r2State(_r2.findings[${f}])`); out.say = page.run(`_r2StateSay(_r2.findings[${f}])`);
          out.tag = page.run(`_r2StateTag(_r2.findings[${f}])`);
          out.cite = page.run(`CaseExport.cite([_r2.findings[${f}]], Object.assign(_exportInput(), { list: [_r2.findings[${f}]] }))`);""", job, lang=lang)
        assert out["st"] == "removed" and out["say"].startswith(said)
        assert "glyph-removed" in out["tag"] and ("Removed" if lang == "en" else "Retirée") in out["tag"]
        assert out["say"] in out["cite"]
