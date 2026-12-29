"""The view "Cards" of a report (frontend/cardview.js), run on the fake page:
what it says, what a decision changes and keeps, and that nothing of an
archived page is written as markup."""
import json
import re

import pytest

from tests.node_page import FRONTEND, PAGE, needs_node, page, run_node

pytestmark = needs_node

SCAN, D = "a1b2c3d4e5f6a7b8c9d0e1f2", "acme.example"
HOSTILE = '<img src=x onerror=alert(1)>"\'&`'


def _v(field, value, pages, first="2012-03", last="2014-01", **more):
    return {field: value, "first_seen": first, "last_seen": last, "occurrences": 1, "pages": pages, **more}


JOB = {
    "url_id": SCAN, "domain": D, "status": "completed", "created_at": "2026-12-01T00:00:00Z",
    "meta": {"domain": D, "pages_scraped": 3, "date_first_seen": "2012-03", "date_last_seen": "2014-01"},
    "pages": [["20120304101112", f"http://www.{D}/team", None], ["20130109080706", f"http://www.{D}/team", None], ["20140101000000", f"http://www.{D}/contact", None]],
    "results": {
        "persons": [_v("name", "Pierre Lefebvre", "1-2", context="json-ld:Person", declared={"email": ["pierre@home.example"], "job": ["Webmaster"], "org": ["Acme SA"]}),
                    _v("name", "Paul Lefebvre", "3", context="meta:author")],
        "emails": [_v("value", f"p.lefebvre@{D}", "2-3"), _v("value", "pierre@home.example", "2"), _v("value", f"contact@{D}", "1-3")],
        "organizations": [_v("name", "Acme SA", "1-3", type="Organization", url=f"https://www.{D}/")],
        "internal_ips": [_v("ip", "10.0.0.7", "1", last="2012-03", context="")],
        "html_comments": [_v("comment", "ask pierre@home.example about 10.0.0.7", "1", last="2012-03")]},
}
FP = "const fp = (v) => { page.win.__v = v; return page.run(\"(() => { const f = _r2.findings.find(f => f.value === __v); return CaseFile.prints(f.category, f.value)[0]; })()\"); };"


def _open(query, body="", lang="en", job=JOB):
    return page(f"""{FP} page.run("publicScanUrlId = '{SCAN}'; location.hash = '#/s/{SCAN}?{query}'"); page.win.__job = {json.dumps(job)}; page.run('renderV2InLegacyView(__job)');
      const main = () => page.el('r2-main').innerHTML, go = (code) => page.run(code);
      {body}
      out.html = main(); out.url = go('_r2UrlQuery()');""", None, lang)


def _text(html):
    return " ".join(re.sub(r"<[^>]*>", " ", html).split())


def _card(value, body="", **more):
    return _open("view=cards", f"go(`CardView.open('${{fp({json.dumps(value)})}}')`); {body}", **more)


def test_the_list_has_a_line_per_card_and_says_what_it_does_not_know():
    out = _open("view=cards")
    text = _text(out["html"])
    assert "All (5)" in text and "People and accounts (3)" in text and "Infrastructure (1)" in text and "Names to compare (2)" in text
    assert "Pierre Lefebvre Person 2 pierre@home.example First seen" in text
    # One line at the head; what one name makes is said by its column.
    assert "One name makes one card, even if two people share it." not in text
    assert 'title="One name makes one card, even if two people share it."' in out["html"]
    # Days, not months, once the captures are known.
    assert "First seen 2012-03-04" in text and "Last seen 2014-01-01" in text


def test_the_choices_are_in_the_address_and_checked():
    out = _open("view=cards&ct=person&q=lefeb&co=name")
    assert "Paul Lefebvre" in out["html"] and "Acme SA" not in _text(out["html"]).split("Kind", 1)[1]
    assert out["url"] == "view=cards&ct=person&co=name&q=lefeb"
    assert _open("view=cards&ct=%3Cimg%3E&co=nope&card=%22%3E%3Cimg%3E")["url"] == "view=cards"
    assert "No card fits" in _text(_open("view=cards&q=zzzz")["html"])
    # The link of a card list made before the field of the bar keeps its words.
    assert _open("view=cards&cf=lefeb")["url"] == "view=cards&q=lefeb"


def test_the_words_of_the_bar_find_the_cards_and_its_fields_do_not():
    # The field of the bar, without its fields: a name, an address, a login.
    out = _open("view=cards&q=lefebvre%20cat%3Aemails")
    text = _text(out["html"])
    assert "Pierre Lefebvre" in text and "Paul Lefebvre" in text and "Acme SA" not in text.split("Kind", 1)[1]
    assert "cd-find" not in out["html"] and "CardView.find" not in out["html"]


def test_the_years_chosen_on_the_strata_narrow_the_list():
    # Said once, by the Period of the bar; the list keeps no line of its own.
    out = _open("view=cards&ct=infra&from=2013&to=2014", "out.tokens = page.el('r2-tokens').innerHTML;")
    text = _text(out["html"])
    assert "10.0.0.7" not in text and "2013–2014" not in text
    assert _text(out["tokens"]) == "Period 2013–2014" and 'data-fk="tok:period"' in out["tokens"]


def test_a_card_says_why_each_finding_is_on_it():
    out = _card("Pierre Lefebvre")
    text = _text(out["html"])
    assert "Person. From 2012-03-04 to 2013-01-09, on 1 page and 2 captures." in text
    assert "The structured data of a page gives as role: Webmaster." in text
    assert "Said by a page : the structured data of a page gives it to Pierre Lefebvre 2013-01-09, 1 capture in common" in text.replace(" , ", ", ").replace("page: ", "page : ")
    assert re.search(r"Identical\s*:?\s*it has the address pierre@home\.example", text)
    # The comment stands on another card too, and says so.
    assert "also on: 10.0.0.7" in text
    # Alike, linked: neither is on the card.
    assert "an initial and the name: plefebvre it could also be Paul Lefebvre" in text
    assert "names Acme SA as the employer" in text
    assert f'href="#/s/{SCAN}?view=changes&amp;page=acme.example%2Fteam"' in out["html"]
    assert re.fullmatch(r"view=cards&card=[a-z0-9]{1,12}", out["url"]) and "ierre" not in out["url"]


def test_a_card_of_another_scan_is_said_and_nothing_else():
    assert "This card is not in this report." in _text(_open("view=cards&card=zzz")["html"])


def test_a_decision_is_kept_without_a_value_and_can_be_taken_back():
    out = _card("Pierre Lefebvre", f"""const a = fp('Pierre Lefebvre'), b = fp('p.lefebvre@{D}');
      go(`CardView.unite('${{a}}', '${{b}}')`); out.one = main(); out.raw = page.win.localStorage.getItem('wt_case:{D}'); out.live = page.text('r2-live');
      go("renderV2InLegacyView(__job)"); go(`CardView.open('${{a}}')`); out.reload = main();
      go(`CardView.takeOut(${{go("_r2.findings.findIndex(f => f.value === 'p.lefebvre@{D}')")}})`); out.two = main();
      go(`CardView.undo(${{go("_r2.findings.findIndex(f => f.value === 'Pierre Lefebvre')")}}, ${{go("_r2.findings.findIndex(f => f.value === 'p.lefebvre@{D}')")}})`); out.back = page.win.localStorage.getItem('wt_case:{D}');""")
    for html in (out["one"], out["reload"]):
        assert "Your decision" in html and "you put it on this card" in html
    assert set(json.loads(out["raw"])["l"].values()) == {1} and "lefebvre" not in out["raw"]
    assert out["live"] == f"Pierre Lefebvre and p.lefebvre@{D} are on one card"
    assert "Kept apart by you" in out["two"] and "Names that look alike" not in out["two"]
    assert out["back"] is None and "Names that look alike" in out["html"]


def _decided_before(links):
    """A case file as 3.2.1 wrote it: under the fingerprint of each value as written."""
    fp = run_node(f"const C = require({json.dumps(str(FRONTEND / 'casefile.js'))}); console.log(JSON.stringify({json.dumps([v for a, b, _ in links for v in (a, b)])}.map(x => C.fingerprint(...x))));")
    body = {"v": 1, "e": {}, "l": {".".join(sorted(fp[2 * k:2 * k + 2])): x for k, (_, _, x) in enumerate(links)}}
    return f"page.win.localStorage.setItem('wt_case:{D}', {json.dumps(json.dumps(body))}); go('renderV2InLegacyView(__job)');"


def test_a_decision_of_3_2_1_can_be_undone_and_contradicted():
    """The writing a value is known by changed after 3.2.1 ("Pierre Lefebvre" is
    known as "pierre lefebvre"): what was decided under the old one is still
    what the buttons change."""
    at = "_r2.findings.findIndex(f => f.value === '{}')"
    out = _card("Pierre Lefebvre", _decided_before([(("persons", "Pierre Lefebvre"), ("emails", "pierre@home.example"), -1)]) + f"""
      go(`CardView.open('${{fp('Pierre Lefebvre')}}')`); out.before = main();
      go(`CardView.undo(${{go("{at.format('Pierre Lefebvre')}")}}, ${{go("{at.format('pierre@home.example')}")}})`); out.raw = page.win.localStorage.getItem('wt_case:{D}');""")
    assert "Kept apart by you" in out["before"] and "Kept apart by you" not in out["html"] and out["raw"] is None
    out = _card("Paul Lefebvre", _decided_before([(("persons", "Paul Lefebvre"), ("emails", f"p.lefebvre@{D}"), -1)]) + f"""
      go(`CardView.open('${{fp('Paul Lefebvre')}}')`); go(`CardView.unite('${{fp('Paul Lefebvre')}}', '${{fp('p.lefebvre@{D}')}}')`);
      go(`CardView.open('${{fp('Paul Lefebvre')}}')`); out.raw = page.win.localStorage.getItem('wt_case:{D}');""")
    assert "Your decision" in out["html"] and set(json.loads(out["raw"])["l"].values()) == {1}


def test_not_the_same_takes_the_pair_off_the_list():
    out = _open("view=cards&ct=like", f"out.before = main(); go(`CardView.apart('${{fp('Paul Lefebvre')}}', '${{fp('p.lefebvre@{D}')}}')`);")
    assert out["before"].count('class="cd-row"') == 2 and out["html"].count('class="cd-row"') == 1
    assert "Keep separate" in out["html"]


def test_a_browser_that_refuses_is_said_and_nothing_is_pretended():
    out = _card("Pierre Lefebvre", f"page.win.localStorage.setItem = () => {{ throw new Error('quota'); }}; go(`CardView.unite('${{fp('Pierre Lefebvre')}}', '${{fp('p.lefebvre@{D}')}}')`);")
    assert "refused to keep it" in out["html"] and "Your decision" not in out["html"]


def test_any_card_can_be_put_with_another_by_its_name():
    out = _card("Pierre Lefebvre", "go(\"CardView.offer('acme')\"); out.offer = page.el('cd-offer').innerHTML; go(\"CardView.offer('zzz')\"); out.none = page.el('cd-offer').innerHTML;")
    assert "Acme SA" in out["offer"] and "CardView.unite(" in out["offer"] and "No other card" in out["none"]


def test_the_detail_of_a_finding_leads_to_its_cards():
    out = _open("", "go(\"openFindingDrawer(_r2.findings.find(f => f.category === 'html_comments').id)\"); out.fd = page.el('fd-body').innerHTML;")
    assert out["fd"].count("CardView.openFrom(") == 2


@pytest.mark.parametrize("query", ["view=cards", "view=cards&ct=like", "card"])
def test_nothing_of_a_page_is_written_as_markup(query):
    name = "Zoe " + HOSTILE
    results = {"persons": [_v("name", name, "1", declared={"email": ["z@x.example"], "job": [HOSTILE], "org": [HOSTILE]}), _v("name", "z x " + HOSTILE, "1")],
               "emails": [_v("value", "z@x.example", "1", named=[HOSTILE, name]), _v("value", HOSTILE + "@x.example", "1")],
               "organizations": [_v("name", HOSTILE, "1", url="javascript:alert(1)")], "usernames": [_v("value", HOSTILE, "1")],
               "html_comments": [_v("comment", HOSTILE + " z@x.example", "1")], "internal_ips": [_v("ip", HOSTILE, "1")]}
    job = {**JOB, "results": results, "pages": [["20120304101112", f"http://{D}/{HOSTILE}", "javascript:alert(1)//" + HOSTILE]]}
    out = _card(name, job=job) if query == "card" else _open(query, job=job)
    assert "&lt;img" in out["html"]
    assert "<img" not in out["html"] and 'href="javascript' not in out["html"]
    for tag in re.findall(r"<[^>]*>", re.sub(r'="[^"]*"', '=""', out["html"])):
        assert not re.search(r"\sonerror", tag), tag


def test_an_exported_report_shows_the_decisions_and_changes_none():
    fp = run_node(f"const C = require({json.dumps(str(FRONTEND / 'casefile.js'))}); console.log(JSON.stringify([['persons', 'Pierre Lefebvre'], ['emails', 'p.lefebvre@{D}']].map(x => C.fingerprint(...x))));")
    out = run_node(f"""const page = require({json.dumps(str(PAGE))}).load({json.dumps(str(FRONTEND / 'app.js'))}, {{ preload: {json.dumps(JOB)} }}); page.win.__WAYTRACE_CASE__ = {json.dumps({"v": 1, "e": {}, "l": {".".join(sorted(fp)): 1}})};
      page.run("renderV2InLegacyView(window.__WAYTRACE_PRELOAD__); report2SetView('cards'); CardView.open('{fp[0]}')"); const html = page.el('r2-main').innerHTML; page.run("CardView.setType('like')");
      page.done({{ html, asked: page.fetched }});""")
    assert "Your decision" in out["html"] and "Written in this file" in out["html"]
    assert not re.search(r"CardView\.(?:unite|apart|takeOut|undo|offer)\(", out["html"]) and "view=changes" not in out["html"]
    assert not out["asked"]


def test_a_report_from_before_the_captures_were_kept_still_has_cards():
    job = json.loads(json.dumps(JOB))
    del job["pages"]
    for items in job["results"].values():
        for x in items:
            x.pop("pages")
            x["source_url"] = f"https://web.archive.org/web/20120304101112/http://www.{D}/team"
    html = _card("Pierre Lefebvre", job=job)["html"]
    text = _text(html)
    assert "Person. From 2012-03 to 2014-01." in text and "only one page is known for each" in text
    # It counted the occurrences of a value, not its captures.
    assert 'cd-c-num">Occurrences</th>' in html and 'cd-c-num">Captures</th>' in _card("Pierre Lefebvre")["html"]


def test_every_text_exists_in_both_languages():
    app = (FRONTEND / "app.js").read_text(encoding="utf-8")
    view = (FRONTEND / "cardview.js").read_text(encoding="utf-8")

    def words(start):
        block = app[app.index(start):]
        return dict(re.findall(r"^\s+'(cd\.[\w.]+)': \"((?:[^\"\\]|\\.)*)\",$", block[:block.index("\n};")], re.M))
    english, french = words("const I18N_EN"), words("const I18N = {")
    assert english.keys() == french.keys() and len(english) > 90
    said = {k for k in re.findall(r"'(cd\.[\w.]+)'", view) if not k.endswith(".")}
    assert said <= english.keys(), said - english.keys()
    # The reasons cards.js gives: each has its sentence.
    cards = (FRONTEND / "cards.js").read_text(encoding="utf-8")
    for why in ("acct", "page", "login", "email", "host", "tag", "bucket", "siren", "vendor", "dom", "gravatar", "data", "link", "site", "reader"):
        assert why in cards and f"cd.w.{why}" in english
    for key, text in english.items():
        assert sorted(re.findall(r"\{\w+\}", text)) == sorted(re.findall(r"\{\w+\}", french[key])), key
    # A text nobody shows is not kept.
    shown = view + "cd.tab cd.fd"
    assert not [k for k in english if k not in shown and not re.search(r"'cd\.(?:t|k|w|l|r|sort|how)\.' \+|'cd\.t\.'", view) ]


def test_in_french_too():
    text = _text(_card("Pierre Lefebvre", lang="fr")["html"])
    assert "Personne. Du 2012-03-04 au 2013-01-09, sur 1 page et 2 captures." in text and "Dit par une page" in text and "1 capture en commun" in text
