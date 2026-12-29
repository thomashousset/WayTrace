"""The menus of the report's bar and the line over its table: one Searches
menu, buttons that keep their names, the order of the list in the Display
menu, a filter said once, an empty search that leads to the text of the
pages, and the searches the report writes in the reader's words."""
import json
import re

from tests.node_page import FRONTEND, module, needs_node, page
from tests.test_phone_layout import css_rules
from tests.test_report_query_language import JOB

INDEX = (FRONTEND / "index.html").read_text(encoding="utf-8")


# --- one Searches menu -------------------------------------------------------------

def test_one_menu_holds_every_search():
    """Syntax and Searches were two buttons alike, both holding searches, with
    names as if swapped: Syntax opened on the searches of the report."""
    assert 'id="r2-saved"' not in INDEX and INDEX.count('class="wt-menu rq-help" id="r2-qmenu"') == 1
    menu = INDEX[INDEX.index('id="r2-qmenu"'):]
    menu = menu[:menu.index("</details>")]
    assert '<summary class="btn" data-i18n="tm.s_btn">Searches</summary>' in menu
    # From the nearest to the most general.
    at = [menu.index(f'id="{k}"') for k in ("r2-qtry", "r2-saved-pop", "r2-qhelp", "r2-qfields")]
    assert at == sorted(at)


@needs_node
def test_the_searches_menu_offers_to_keep_a_search_once_there_is_one():
    out = page("""page.run('report2QueryFields()'); out.empty = page.el('r2-saved-pop').innerHTML; out.help = page.el('r2-qhelp').innerHTML;
      page.run("report2State.filter = 'cat:emails'; report2QueryFields()"); out.typed = page.el('r2-saved-pop').innerHTML;""", JOB, "fr")
    # A visitor's field is empty: nothing to keep, and no sentence to say so.
    assert "tm-keep" not in out["empty"] and "Tapez" not in out["empty"] and 'href="#/terms"' in out["empty"]
    assert 'class="tm-keep"' in out["typed"] and "<code>cat:emails</code>" in out["typed"]
    assert out["help"].startswith("<h3>Syntaxe</h3><table>")


# --- the buttons keep their names --------------------------------------------------

@needs_node
def test_the_filters_and_the_period_keep_their_names():
    """"E-mails 37" on the button stood beside the token "Category E-mails ×",
    and "2010–2016" beside "Period 2010–2016 ×": the choice is said once."""
    out = page("""page.run("report2OpenCat('emails'); report2SetPeriod(2010, 2012)");
      out.btn = page.el('r2-catbtn').innerHTML; out.summary = page.run("document.getElementById('r2-period').querySelector('summary').innerHTML");
      out.tokens = page.el('r2-tokens').innerHTML;""", JOB, "fr")
    assert re.sub(r"<svg.*?</svg>", "", out["btn"]) == "<span>Filtres</span>"
    assert out["summary"] == ""
    assert "E-mails" in out["tokens"] and "2010" in out["tokens"]
    summary = INDEX[INDEX.index('id="r2-period"'):]
    assert re.match(r'id="r2-period" hidden>\s*<summary class="btn"><svg[^>]*><use href="#i-calendar"/></svg> <span data-i18n="rp.period">Period</span>', summary)


def test_the_period_menu_stays_inside_the_window():
    """Anchored on its left, at 1440px it ran out of the window and cut the
    second year: it opens leftwards from its button, as the other menus."""
    rule = [body for at, sel, body in css_rules() if sel == ".r2-period-pop" and not at]
    assert rule and all("left:" not in b and "right: auto" not in b for b in rule)
    assert any(sel == ".wt-menu-pop" and "right: 0" in body for at, sel, body in css_rules() if not at)


# --- a filter said once ------------------------------------------------------------

@needs_node
def test_the_count_beside_a_list_says_only_that_it_is_cut():
    out = page("""out.one = page.run('_r2ShownNote(1, 1)'); out.cut = page.run('_r2ShownNote(200, 520)');
      page.run("report2Filter('jane'); report2OpenCat('emails')"); out.head = page.el('r2-main').innerHTML;""", JOB)
    assert out["one"] == "" and "200" in out["cut"] and "520" in out["cut"]
    # "1 of 2 shown" said again what the token and the rail say.
    assert "r2-filtered" not in out["head"] and "r2-filterall" not in out["head"]


@needs_node
def test_a_heading_of_group_says_of_what_it_counts():
    out = page("""page.run("report2State.group = 'host'"); out.host = page.run("_r2GroupRow({ label: 'a.example', n: 269, of: 271 })");
      page.run("report2State.group = 'page'"); out.page = page.run("_r2GroupRow({ label: 'a.example/x', n: 1, of: 3 })");
      page.run("report2State.group = 'id'"); out.id = page.run("_r2GroupRow({ label: 'k', n: 2, of: 5 })");""", JOB, "fr")
    said = {k: re.sub(r"\s", " ", v) for k, v in out.items()}
    assert "269 valeurs ici (271 sur cet hôte)" in said["host"]
    assert "1 valeur ici (3 sur cette page)" in said["page"]
    assert "2 valeurs ici (5 en tout)" in said["id"]


# --- an empty search ---------------------------------------------------------------

@needs_node
def test_a_name_found_nowhere_leads_to_the_text_of_the_pages():
    """"Marc Petit" gave 0, then "Without Marc: 1"; the name stood in the text
    of nineteen pages, and the service keeps no names: this is the rule."""
    out = page("""page.run("report2Filter('Marc Petit')"); out.n = page.run('_r2List().rows.length'); out.main = page.el('r2-main').innerHTML;""", JOB, "fr")
    main = out["main"].replace("&nbsp;", " ")
    assert out["n"] == 0
    first = main[main.index('<ul class="r2-loosen">'):]
    assert first.startswith('<ul class="r2-loosen"><li><button type="button" class="btn btn-sm" data-fk="loosen:text" onclick="report2SearchPages(&quot;Marc Petit&quot;)">Chercher « Marc Petit » dans le texte des pages</button></li>')
    # One way there: the link beside the count is for a list that has rows.
    assert main.count("report2SearchPages(") == 1


@needs_node
def test_an_empty_list_offers_only_the_words_in_the_field():
    """A word searched then taken off with ×, and a period that empties the
    list: the button offered to search the pages for the word gone."""
    out = page("""page.run("report2OpenCat('emails'); report2Filter('zzzfoo')"); out.typed = page.el('r2-main').innerHTML.includes('loosen:text');
      page.run("report2Filter(''); report2State.period = { from: 2030, to: 2031 }; report2Render()");
      out.rows = page.run('_r2List().rows.length'); out.main = page.el('r2-main').innerHTML;""", JOB, "fr")
    assert out["typed"] and out["rows"] == 0 and 'data-fk="loosen:text"' not in out["main"] and "zzzfoo" not in out["main"]


@needs_node
def test_a_word_left_out_is_said_as_a_word():
    out = page("""page.run("report2Filter('jane zzzz')"); out.main = page.el('r2-main').innerHTML;""", JOB, "fr")
    main = out["main"].replace("&nbsp;", " ")
    assert "Sans le mot « zzzz »</button> : 1" in main and "<code>" not in main[main.index("r2-loosen"):]


# --- the searches the report writes ------------------------------------------------

@needs_node
def test_a_search_written_by_the_report_is_in_the_readers_words():
    """A mark of the strata wrote "level:leak new:2012-09" while the menu
    taught "niveau:fuite"; a filter of the detail wrote "host:=" for "hote:"."""
    out = page("""const add = (q, only) => { page.win.__q = q; page.win.__o = !!only; page.run('report2AddQuery(__q, __o)'); return page.run('report2State.filter'); };
      out.mark = add('level:leak new:2012-09', true); out.again = add('level:leak new:2012-09');
      out.host = add('host:=intranet.example', true); out.review = add('review:check', true); out.state = add('state:page_gone', true);
      out.noted = add('m.host:=x', true); out.neg = add('-with:"jane doe"', true); out.word = add('staging', true);
      out.leaks = (add('level:leak', true), page.run('_r2List().rows.length'));
      page.run("LANG = 'en'"); out.en = add('level:leak new:2012-09', true); out.enLeaks = (add('level:leak', true), page.run('_r2List().rows.length'));""", JOB, "fr")
    assert out["mark"] == "niveau:fuite nouveau:2012-09" and out["again"] == ""
    assert out["host"] == "hote:=intranet.example" and out["review"] == "classement:verifier" and out["state"] == "etat:page-disparue"
    assert out["noted"] == "m.host:=x" and out["neg"] == '-avec:"jane doe"' and out["word"] == "staging"
    assert out["en"] == "level:leak new:2012-09"
    # The same values, whichever words.
    assert out["leaks"] == out["enLeaks"] > 0
    # "Only these" under a heading of hosts lists one host: the groups go.
    out = page("""page.run("report2SetGroup('host'); report2OnlyGroup('host:=a.example')"); out = page.run('[report2State.group, report2State.filter]');""", JOB, "fr")
    assert out == ["", "hote:=a.example"]


@needs_node
def test_a_link_in_the_other_language_is_taken_off_by_the_same_mark():
    """A link written in English ("?q=level:leak new:2012-09", by a colleague or
    before 3.4) read in French: the same mark takes its terms off, and the
    level the timeline keeps is written in French."""
    out = page("""page.run("report2State.filter = 'level:leak new:2012-09'; report2AddQuery('niveau:fuite nouveau:2012-09')"); out.off = page.run('report2State.filter');
      page.run("report2State.filter = 'level:leak'; report2AddQuery('level:leak new:2012-09')"); out.on = page.run('report2State.filter');
      page.run("report2Filter(''); report2State.tier = 'LEAK'; report2State.view = 'activity'; report2Render(); report2TlOpen('api_keys')"); out.tl = page.run('report2State.filter');
      page.run("report2State.filter = 'level:leak'; report2TlOpen('api_keys')"); out.tl2 = page.run('report2State.filter');""", JOB, "fr")
    assert out["off"] == "" and out["on"] == "level:leak nouveau:2012-09"
    assert out["tl"] == "niveau:fuite" and out["tl2"] == "level:leak"


def test_a_term_is_the_same_whatever_the_language_of_its_field():
    """The rail of the watched terms asks whether "term:*" is in the field,
    which holds "terme:*" once the report wrote it in French."""
    out = module("query.js", """out = { has: M.has('terme:* acme', 'term:*'), off: M.toggle('hote:a b', 'host:a'), on: M.toggle('b', 'host:a'),
      neg: M.has('-hote:a', 'host:a'), same: M.toggle('niveau:fuite', 'niveau:fuite') };
      // With the words of the values, "fuite" is "leak"; without them, two words.
      const words = { level: { LEAK: ['leak', 'fuite'] }, state: { removed: ['removed', 'retiree'] } };
      out.word = M.has('niveau:fuite', 'level:leak', words); out.bare = M.has('niveau:fuite', 'level:leak');
      out.word_off = M.toggle('level:leak etat:retiree x', 'niveau:fuite state:removed', words); out.other = M.has('niveau:fuite', 'level:pivot', words);""")
    assert out == {"has": True, "off": "b", "on": "b host:a", "neg": False, "same": "", "word": True, "bare": False, "word_off": "x", "other": False}


# --- the Display menu --------------------------------------------------------------

@needs_node
def test_the_shortcuts_open_from_the_display_menu_and_give_it_the_keyboard_back():
    out = page("""page.el('r2-display').open = true; page.run('report2Shortcuts()');
      out.open = page.el('r2-display').open; out.panel = page.el('kb-overlay').classList.contains('visible');
      out.head = (page.run("report2OpenCat('emails')"), page.el('r2-main').innerHTML);""", JOB)
    assert out["open"] is False and out["panel"] is True
    # Over the table, nothing that does not act on it.
    assert "r2-kbhint" not in out["head"] and "r2-sortby" not in out["head"] and 'data-fk="group"' not in out["head"]
    head = out["head"][out["head"].index('<div class="r2-dhead">'):]
    head = head[:head.index("</div>")]
    assert re.findall(r'<(button|select|details|span role="button")', head) == ["details"]


def test_the_words_of_the_lot_exist_in_both_languages():
    app = (FRONTEND / "app.js").read_text(encoding="utf-8")
    en = app[app.index("const I18N_EN"):]
    en = en[:en.index("\n};")]
    fr = app[app.index("const I18N = {"):]
    fr = fr[:fr.index("\n};")]
    for key in ("cp.m.proofs", "rp.g.n_of_host", "rp.g.n_of_page", "cp.m.list", "cp.m.ticked", "cp.m.values", "cp.m.table", "hint.without_w", "hint.text_q"):
        assert f"'{key}':" in en and f"'{key}':" in fr, key
    for gone in ("filter.only", "filter.widen", "tm.s_none", "Copy column", "tm.s_h"):
        assert f"'{gone}':" not in en + fr, gone
    assert json.dumps("hôte de la valeur", ensure_ascii=False) in fr and "'rp.g.host': \"hôte de la page\"" in fr


@needs_node
def test_what_a_category_is_takes_one_line():
    """Three lines of description on a phone pushed the first value down; the
    whole of it stays on hover, and in the page for a screen reader."""
    out = page("""page.run("report2OpenCat('emails')"); out = page.el('r2-main').innerHTML;""", JOB)
    desc = re.search(r'<p class="r2-ddesc is-line" title="([^"]+)"[^>]*>([^<]+)</p>', out)
    assert desc and desc.group(1) == desc.group(2) and desc.group(1).startswith("E-mail addresses found in the pages.")
    assert any(sel == ".r2-ddesc.is-line" and "white-space: nowrap" in body and "text-overflow: ellipsis" in body for at, sel, body in css_rules() if not at)
    # A touch screen shows no title: two lines there, and the whole at a touch.
    assert 'onclick="report2DescOpen(this)"' in out
    assert any(sel == ".r2-ddesc.is-line" and "line-clamp: 2" in body for at, sel, body in css_rules() if at == ("@media (pointer: coarse)",))
    assert any(sel == ".r2-ddesc.is-line.is-open" and "white-space: normal" in body for at, sel, body in css_rules() if not at)


def test_the_readme_sends_to_the_searches_menu():
    """The Syntax button is gone into the Searches menu."""
    root = FRONTEND.parent
    assert "the Searches menu lists them" in (root / "README.md").read_text(encoding="utf-8")
    assert "le menu Recherches les liste" in (root / "README.fr.md").read_text(encoding="utf-8")


def test_the_foot_of_the_display_menu_is_one_rule():
    assert len([sel for at, sel, body in css_rules() if sel == ".dsp-foot"]) == 1
