"""One bar over the seven views of a report: the tabs in the order of the
work, the arrows that only move between them, the same controls in every
view, and one field that each view reads in its own way."""
import json
import re
from pathlib import Path

from tests.node_page import PAGE, needs_node, page, run_node

ROOT = Path(__file__).resolve().parents[2]
APP = (ROOT / "frontend" / "app.js").read_text(encoding="utf-8")
INDEX = (ROOT / "frontend" / "index.html").read_text(encoding="utf-8")

ORDER = ["cats", "cards", "text", "changes", "urls", "activity", "marks"]


def _later(body: str, job: dict, lang: str = "en"):
    """page(), for a body that waits: sleep(ms) lets the timers of the page run."""
    return run_node(f"const page = require({json.dumps(str(PAGE))}).load({json.dumps(str(ROOT / 'frontend' / 'app.js'))}, {{}});\n"
                    f"page.run(\"LANG = {lang!r}\");\npage.win.__job = {json.dumps(job)};\npage.run('renderV2InLegacyView(__job)');\n"
                    "const sleep = (ms) => new Promise(r => setTimeout(r, ms)), asked = (part) => page.fetched.filter(u => u.includes(part));\n"
                    f"(async () => {{ const out = {{}};\n{body}\npage.done(out); }})();")


def test_the_views_are_in_the_order_of_the_work():
    assert re.findall(r'<button id="r2-vbtn-([a-z]+)"', INDEX) == ORDER
    views = re.search(r"const R2_VIEWS = \[(.*?)\];", APP).group(1)
    assert re.findall(r"\['r2-vbtn-[a-z]+', '([a-z]+)'\]", views) == ORDER


@needs_node
def test_the_arrows_move_the_focus_and_open_nothing():
    out = page("""
const at = [];
for (const v of ['cats', 'cards', 'text', 'changes', 'urls', 'activity', 'marks']) page.el('r2-vbtn-' + v).focus = () => at.push(v);
page.run("report2State.view = 'cats'");
page.win.__key = (key, from) => page.run('report2ViewKey')({ key, target: page.el('r2-vbtn-' + from), preventDefault() {} });
page.win.__key('ArrowRight', 'cats'); page.win.__key('ArrowRight', 'cards'); page.win.__key('ArrowLeft', 'cats');
page.win.__key('End', 'text'); page.win.__key('Home', 'marks'); page.win.__key('ArrowRight', 'marks');
out.at = at; out.view = page.run('report2State.view');
""")
    assert out["at"] == ["cards", "text", "marks", "marks", "cats", "cats"]
    assert out["view"] == "cats"


# The controls of the bar: the field, Syntax, Searches, Period, the filters
# of the rail, Display. 1 within reach, 0 greyed and out of reach. Searches
# speaks the language of the findings, as Syntax: from Cards, it left Cards.
BAR = {"cats": "111111", "cards": "100101", "text": "100001", "changes": "100101",
       "urls": "100111", "activity": "111111", "marks": "000001"}
CONTROLS = ["#r2-query .rq-filter", "#r2-qmenu", "#r2-saved", "#r2-period", "#r2-catbtn", "#r2-display"]


@needs_node
def test_the_bar_is_the_same_in_every_view_and_greys_what_has_no_use_there():
    from tests.test_report_timeline_and_urls import JOB
    out = page("""out.bar = {}; out.ph = {}; out.nosel = {}; out.hidden = {}; out.desc = {};
for (const v of %s) { page.run(`report2SetView('${v}')`);
  out.bar[v] = %s.map(s => page.run(`document.querySelector('${s}').inert`) ? '0' : '1').join('');
  out.ph[v] = [page.el('r2-filter').placeholder, page.el('r2-filter').getAttribute('aria-label')];
  out.desc[v] = page.el('r2-filter').getAttribute('aria-describedby');
  out.nosel[v] = page.run("document.getElementById('report2').classList.contains('is-nosel')");
  out.hidden[v] = %s.filter(s => page.run(`document.querySelector('${s}').hidden`)); }""" % (json.dumps(ORDER), json.dumps(CONTROLS), json.dumps(CONTROLS)), JOB)
    assert out["bar"] == BAR
    # Never hidden, nor moved: the same controls in the same place.
    assert all(not h for h in out["hidden"].values()), out["hidden"]
    # A selection has nothing to do where no value is listed to tick.
    assert [v for v, on in out["nosel"].items() if on] == ["text", "changes", "marks"]
    # The field says what it looks for in each view.
    assert out["ph"]["cats"][0] == out["ph"]["activity"][0] == "a word, cat:email, host:staging, before:2012, -excluded"
    assert out["ph"]["cards"] == ["name or identifier", "Find a card"]
    assert out["ph"]["urls"] == ["part of an address…", "Find an address"]
    assert out["ph"]["text"] == ["a word of the pages", "Any word of the archived pages, extracted or not"]
    assert out["ph"]["changes"] == ["part of an address…", "Find a page that changed"]
    # Its syntax is said only where the field speaks it.
    assert [v for v, d in out["desc"].items() if d] == ["cats", "activity", "marks"]


@needs_node
def test_a_scan_without_addresses_greys_their_filters_too():
    from tests.test_report_query_language import JOB
    out = page("""page.run("report2SetView('urls')"); out.bar = %s.map(s => page.run(`document.querySelector('${s}').inert`) ? '0' : '1').join('');""" % json.dumps(CONTROLS), JOB)
    assert out["bar"] == "000001"


# The pages found: a search that finds something is kept as one that does.
FOUND = """page.win.fetch = async (u) => { page.fetched.push(String(u)); return { ok: true, json: async () => (String(u).includes('/search?')
  ? { total: 1, address_count: 1, addresses: [{ address: 'a.example/', url: 'http://a.example/', captures: 1, first: '20120101000000', last: '20120101000000' }] }
  : { items: [], total: 0 }) }; };
page.run("publicScanUrlId = 'tl1'");
"""


@needs_node
def test_the_words_of_the_field_go_from_one_view_to_the_next():
    from tests.test_report_timeline_and_urls import JOB
    out = _later(FOUND + """page.run("report2Filter('lefebvre cat:emails')");
out.words = page.run('_r2Words()');
page.run("report2SetView('urls')"); await sleep(10); out.urls = asked('/urls?');
out.address = page.run('_r2UrlQuery()');
page.run("report2SetView('text')"); await sleep(10); out.text = asked('/search?');
const table = page.el('pagesearch-results').innerHTML;
// Drawn again for anything else, or left and opened again, the view asks
// nothing more, and its table stays as the reader left it.
page.run('report2RenderMain()'); page.run("report2SetView('cards')"); page.run("report2SetView('text')"); await sleep(10);
out.again = asked('/search?').length; out.same = page.el('pagesearch-results').innerHTML === table && /ps-row/.test(table);
page.run("report2SetView('cats')"); out.filter = page.run('report2State.filter');
// The search of a phrase opens the addresses on its words.
page.run("report2Filter('\\"staging admin\\" -old')"); out.phrase = page.run('_r2Words()');""", JOB)
    assert out["words"] == "lefebvre"
    assert out["urls"] == ["/api/s/tl1/urls?q=lefebvre&limit=100"]
    assert out["address"] == "view=urls&q=lefebvre+cat%3Aemails"
    assert out["text"] == ["/api/s/tl1/search?q=lefebvre"] and out["again"] == 1 and out["same"]
    assert out["filter"] == "lefebvre cat:emails"
    assert out["phrase"] == "staging admin"


@needs_node
def test_a_word_typed_at_a_persons_pace_is_asked_for_once():
    # A key every 150 ms: the views are drawn again at each pause of 120 ms,
    # the server is asked once the typing stops, as each field of its own did.
    from tests.test_report_timeline_and_urls import JOB
    out = _later(FOUND + """const type = async (word) => { for (let i = 1; i <= word.length; i++) { page.run(`report2FilterSoon('${word.slice(0, i)}')`); await sleep(150); } await sleep(600); };
page.run("report2SetView('text')"); await type('backoffice'); out.text = asked('/search?');
page.run("report2Filter('')"); page.run("report2SetView('urls')"); const n = asked('/urls?').length;
await type('contact'); out.urls = asked('/urls?').slice(n);
// Left before the pause is over, the view asks nothing.
page.run("report2FilterSoon('acme')"); await sleep(200); page.run("report2SetView('cards')"); await sleep(400);
page.run("report2Filter('')"); page.run("report2SetView('text')"); page.run("report2FilterSoon('acme')"); await sleep(200);
page.run("report2SetView('cards')"); await sleep(400); out.left = [asked('/urls?').length - n, asked('/search?').length];""", JOB)
    assert out["text"] == ["/api/s/tl1/search?q=backoffice"]
    assert out["urls"] == ["/api/s/tl1/urls?q=contact&limit=100"]
    assert out["left"] == [1, 1]


@needs_node
def test_clear_the_filters_of_the_addresses_clears_the_words_and_years_too():
    # The same words as over the findings, for the same act: the list whole.
    from tests.test_report_timeline_and_urls import JOB
    out = page("""page.run("report2Filter('contact')"); page.run("report2SetView('urls')");
out.words = /data-fk="uclear"/.test(page.el('r2-main').innerHTML);
page.run("urlsSet('status', '2xx')"); page.run('report2SetPeriod(2013, 2014)');
page.run('urlsClear()');
out.after = page.run("[report2State.filter, report2State.period, report2State.urls.status, document.getElementById('r2-filter').value, _r2UrlQuery()]");
out.asked = page.fetched.filter(u => u.includes('/urls?')).pop();
out.button = /data-fk="uclear"/.test(page.el('r2-main').innerHTML);""", JOB)
    assert out["words"], "the words alone narrow the list: the button is there"
    assert out["after"] == ["", None, "", "", "view=urls"]
    assert out["asked"] == "/api/s/tl1/urls?limit=100" and not out["button"]


@needs_node
def test_the_line_of_the_page_text_follows_the_language():
    from tests.test_report_timeline_and_urls import JOB
    out = _later("""page.run("report2SetView('text')"); out.fr = page.el('pagesearch-results').innerHTML;
page.run("LANG = 'en'"); page.run('report2Render()'); out.en = page.el('pagesearch-results').innerHTML;""", JOB, lang="fr")
    assert "Le texte entier des pages lues" in out["fr"]
    assert "The whole text of the pages read" in out["en"]


@needs_node
def test_the_filters_greyed_count_nothing():
    # Under Cards 84, Filters 2 270 greyed: a dead button that carried a figure.
    # No view puts one there: the choice is said by its token, the count over
    # the list (test_report_bar_menus).
    from tests.test_report_timeline_and_urls import JOB
    out = page("""out.n = {}; for (const v of %s) { page.run(`report2SetView('${v}')`); out.n[v] = (/class="r2-c">([^<]*)</.exec(page.el('r2-catbtn').innerHTML) || [])[1] || ''; }""" % json.dumps(ORDER), JOB)
    assert out["n"] == {v: "" for v in ORDER}


@needs_node
def test_the_years_of_period_are_those_of_the_addresses():
    from tests.test_report_timeline_and_urls import JOB
    out = page("""page.run("report2SetView('urls')"); page.run('report2SetPeriod(2013, 2014)');
out.asked = page.fetched.filter(u => u.includes('/urls?')).pop(); out.address = page.run('_r2UrlQuery()');
out.selects = /usel:(from|to)/.test(page.el('r2-main').innerHTML); out.field = /id="u-q"/.test(page.el('r2-main').innerHTML);
out.tokens = page.el('r2-tokens').innerHTML;""", JOB)
    assert out["asked"] == "/api/s/tl1/urls?from=2013&to=2014&limit=100"
    assert out["address"] == "view=urls&from=2013&to=2014"
    # No years nor field of their own: those of the bar, said by its token.
    assert not out["selects"] and not out["field"] and 'data-fk="tok:period"' in out["tokens"]


@needs_node
def test_a_link_made_before_the_one_field_keeps_its_words():
    from tests.test_report_timeline_and_urls import JOB
    out = page("""out.urls = page.run("_r2ReadUrlState('view=urls&uq=staging'); _r2UrlQuery()");
out.cards = page.run("_r2ReadUrlState('view=cards&cf=lefeb'); _r2UrlQuery()");
out.years = page.run("_r2ReadUrlState('view=urls&uf=2013&ut=2014-06'); _r2UrlQuery()");""", JOB)
    assert out == {"urls": "view=urls&q=staging", "cards": "view=cards&q=lefeb", "years": "view=urls&from=2013&to=2014"}


def test_one_field_and_no_other():
    # The fields each view had of its own are gone, with what fed them.
    assert 'id="pagesearch-input"' not in INDEX and "rp.text.label" not in INDEX
    assert "u-q" not in APP and "cd-find" not in (ROOT / "frontend" / "cardview.js").read_text(encoding="utf-8")
    assert "debouncedPageSearch" not in APP and "pagesearch-input" not in (ROOT / "frontend" / "watch.js").read_text(encoding="utf-8")


HEADS = ["cd.desc", "urls.desc", "ph.desc", "rp.tl.cmp_hint", "hint.text", "hint.text_n"]


@needs_node
def test_each_view_opens_on_one_line_that_says_what_it_shows():
    out = page("""const t = page.run('t'); out.en = %s.map(k => t(k)); page.run("LANG = 'fr'"); out.fr = %s.map(k => t(k));
out.cols = ['ph.c.values', 'ph.c.removed', 'ph.c.added', 'ph.c.shared', 'ph.values'].map(k => t(k));
out.ph = ['cd.find_ph', 'rp.text.ph', 'urls.q'].map(k => t(k)); page.run("LANG = 'en'"); out.ph.push(...['cd.find_ph', 'rp.text.ph', 'urls.q'].map(k => t(k)));""" % (json.dumps(HEADS), json.dumps(HEADS)))
    for said in out["en"] + out["fr"]:
        # A line of the view's width, no gesture promised to a finger or a key.
        assert len(said) <= 100, said
        assert not re.search(r"\b(Click|Press|Cliquez|Tapez)\b", said), said
    # "Parties" read as "in pieces": what went is "disparues", and the lines say they are lines.
    assert out["cols"] == ["Trouvailles disparues", "Lignes retirées", "Lignes ajoutées", "Lignes communes", "{a} disparue(s), {b} nouvelle(s)"]
    # A year chosen in Period narrows the timeline and lists nothing: a box does.
    assert "Period" not in out["en"][3] and "Période" not in out["fr"][3]
    # The example of each field holds in the field, on a phone as on a laptop
    # (cut at 390 px, "partie de l'adresse d'une page", and at 1440).
    assert all(len(t) <= 22 for t in out["ph"]), out["ph"]


CSS = (ROOT / "frontend" / "styles.css").read_text(encoding="utf-8")


def test_a_report_folds_the_field_to_scan_a_domain_behind_its_button():
    on = "body:not(.wt-export):has(#view-results.view.active)"
    # Outside any width: on a laptop as on a phone, the report keeps one field.
    rules = {m.group(1).strip(): m.group(2) for m in re.finditer(r"^ {4}(" + re.escape(on) + r"[^{]*)\{([^}]*)\}", CSS, re.M)}
    assert "display: none" in rules[on + " .navbar:not(.is-finding) .nav-search"]
    assert "display: inline-flex" in rules[on + " .navbar:not(.is-finding) #nav-find"]
    # The button says what it does: a magnifier over a report reads as its
    # search. On a narrow phone the name of the account gives way to the word.
    assert "display: inline" in rules[on + " #nav-find .nav-find-w"] and "min-width: 0" in rules[on + " .nav-actions"]
    button = INDEX[INDEX.index('id="nav-find"'):INDEX.index("</button>", INDEX.index('id="nav-find"'))]
    assert '<span class="nav-find-w" aria-hidden="true" data-i18n="nav.scan">Scan</span>' in button


@needs_node
def test_the_domain_typed_is_emptied_once_its_scope_page_is_left():
    out = page("""const f = page.el('domain-input'), go = (h) => page.run(`navigate('${h}')`);
f.value = 'acme.example'; go('#/scope/acme.example'); out.scope = f.value;
go('#/changelog'); out.left = f.value;""")
    assert out == {"scope": "acme.example", "left": ""}
