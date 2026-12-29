"""The view "Page changes" of a report (frontend/pagehistory.js), run on the
fake page: what it says, what it asks for, and that nothing of an archived page
is written as markup."""
import json
import re
from pathlib import Path

import pytest

from tests.node_page import FRONTEND, needs_node, page

pytestmark = needs_node

SCAN, D = "a1b2c3d4e5f6a7b8c9d0e1f2", "acme.example"
TEAM = f"{D}/team"
A, B, C = "20120304101112", "20130109080706", "20140101000000"
JOB = {
    "url_id": SCAN, "domain": D, "status": "completed", "created_at": "2026-12-01T00:00:00Z",
    "meta": {"domain": D, "pages_scraped": 3, "date_first_seen": "2012-03", "date_last_seen": "2014-01"},
    "pages": [[A, f"http://www.{TEAM}", None], [B, f"http://www.{TEAM}", None], [C, f"http://www.{TEAM}", None]],
    "results": {"emails": [
        {"value": f"alain@{D}", "first_seen": "2012-03", "last_seen": "2012-03", "occurrences": 1, "pages": "1", "presence": "removed",
         "presence_at": "2013-01-09", "proof": 2, "source_url": f"https://web.archive.org/web/{A}/http://www.{TEAM}"},
        {"value": f"sofia@{D}", "first_seen": "2013-01", "last_seen": "2014-01", "occurrences": 2, "pages": "2-3"},
        {"value": f"info@{D}", "first_seen": "2012-03", "last_seen": "2014-01", "occurrences": 3, "pages": "1-3"}]},
}
HOSTILE = '<img src=x onerror=alert(1)>"\'&`'


def _capture(stamp, n, change=None, **more):
    return {"id": stamp, "n": n, "date": f"{stamp[:4]}-{stamp[4:6]}-{stamp[6:8]}", "url": f"http://www.{TEAM}",
            "capture_url": f"https://web.archive.org/web/{stamp}/http://www.{TEAM}", "text": "kept", "why": None, "lines": 9,
            "cut": False, "change": change, **more}


def _step(removed=1, added=2, **more):
    return {"from": A, "to": B, "from_date": "2012-03-04", "to_date": "2013-01-09", "status": "changed", "removed": removed,
            "added": added, "shared": {"removed": 0, "added": 0}, "share": 5, "set_aside": {}, "values": {"gone": 1, "new": 0}, **more}


COUNTS = {"pages": 9, "captures": 20, "compared": 5, "changed": 2, "set_aside": 1, "same": 2, "once": 3, "never": 1, "without_text": 4, "not_compared": 0}
LIST = {"available": True, "reason": None, "lines": True, "partial": False, "counts": COUNTS, "pages": [
    {"address": TEAM, "captures": 3, "read": 3, "steps": [_step()]},
    {"address": f"{D}/news", "captures": 2, "read": 2, "steps": [_step(7, 0, from_date="2015-01-01", to_date="2016-01-01")]},
    {"address": f"{D}/date", "captures": 2, "read": 2, "steps": [_step(0, 0, status="set_aside", set_aside={"dates": 1})]}]}
PAGE = {"address": TEAM, "available": True, "lines": True, "partial": False,
        "archive": {"state": "removed", "removed_by": "gone", "captures": 12, "last_ok": "2014-01-01",
                    "gone": {"date": "2015-02-03", "status": 404, "capture_url": f"https://web.archive.org/web/20150203000000/http://www.{TEAM}"}},
        "captures": [_capture(A, 1, {"status": "first"}),
                     _capture(B, 2, {"from": A, "passed_over": 0, "status": "changed", "removed": 5, "added": 1, "set_aside": {},
                                     "gone": [f"Alain {HOSTILE}"], "new": ["Sofia Keller"], "values": {"gone": 1, "new": 1}}),
                     _capture(C, 3, None, text=None, why="limit")]}
DIFF = {"address": TEAM, "available": True, "lines": True, "from": _capture(A, 1), "to": _capture(B, 2),
        "change": {"status": "changed", "removed": 1, "added": 1, "share": 9, "set_aside": {"dates": 1}},
        "blocks": [{"op": "same", "lines": [f"line {i} {HOSTILE}" for i in range(20)]},
                   {"op": "change", "real": False, "rows": [{"op": "removed", "text": "12 March", "set_aside": "dates"},
                                                            {"op": "added", "text": "13 March", "set_aside": "dates"}]},
                   {"op": "same", "lines": ["Lyon"]},
                   {"op": "change", "real": True, "rows": [
                       {"op": "removed", "text": f"Alain {HOSTILE}", "parts": [[0, "Alain "], [1, HOSTILE]]}, {"op": "added", "text": "Sofia Keller"}]}],
        "values": None}


def _open(query, body="", lang="en", job=JOB, answers=None):
    """The view at this address, once the server has answered."""
    said = {"": LIST, "/page": PAGE, "/diff": DIFF, **(answers or {})}
    return page(f"""
      const said = {json.dumps(said)}, asked = [];
      page.win.fetch = async (u) => {{ asked.push(String(u)); const m = /\\/changes(\\/page|\\/diff)?(\\?|$)/.exec(u);
        const d = m && said[m[1] || ''];
        return m ? {{ ok: !d.refuse, status: d.refuse ? 404 : 200, json: async () => d }} : {{ ok: false, status: 599, json: async () => ({{}}) }}; }};
      page.win.__job = {json.dumps(job)};
      page.run("publicScanUrlId = '{SCAN}'; location.hash = '#/s/{SCAN}?{query}'; renderV2InLegacyView(__job)");
      (async () => {{
        const wait = () => new Promise(r => setTimeout(r, 30));
        await wait();
        const main = () => page.el('r2-main').innerHTML;
        {body}
        out.html = main(); out.asked = asked.filter(u => u.includes('/changes'));
        page.done(out);
      }})();
      setTimeout(() => {{}}, 2000);
      if (0)""", None, lang)


def _text(html):
    return " ".join(re.sub(r"<[^>]*>", " ", html).split())


def test_the_list_shows_the_pages_and_says_where_the_others_went():
    out = _open("view=changes")
    text = _text(out["html"])
    assert out["asked"] == [f"/api/s/{SCAN}/changes"]
    # The largest change first, and the page where only a date differs left out by name.
    assert text.index("/news") < text.index("/team") and "/date" not in text
    assert "Also show 1 page where only dates, counters or the order differ" in text
    assert "Not listed: 2 pages with the same text every time, 3 pages read only once, 1 without a text to compare." in text
    assert "4 captures without a text to compare, passed over." in text
    assert f"view=changes&amp;page=acme.example%2Fteam&amp;va={A}&amp;vb={B}" in out["html"]


def test_the_words_of_the_bar_find_a_page_by_its_address():
    # Its fields left out: a page that changed is found by its address.
    out = _open("view=changes&q=team%20cat%3Aemails")
    text = _text(out["html"])
    assert "/team" in text and "/news" not in text and out["asked"] == [f"/api/s/{SCAN}/changes"]
    assert "No page that changed has these words in its address." in _text(_open("view=changes&q=legal")["html"])
    assert "Aucune page modifiée n'a ces mots dans son adresse." in _text(_open("view=changes&q=legal", lang="fr")["html"]).replace("&#39;", "'")


def test_the_years_chosen_on_the_strata_narrow_the_list():
    out = _open("view=changes&from=2012&to=2013")
    assert "/team" in _text(out["html"]) and "/news" not in _text(out["html"])


def test_the_pages_set_aside_and_the_order_are_in_the_address():
    out = _open("view=changes&ca=1&cs=page", "page.run(\"out = {}; __u = _r2UrlQuery()\"); out.url = page.win.__u;")
    text = _text(out["html"])
    assert text.index("/date") < text.index("/news") < text.index("/team")
    assert out["url"] == "view=changes&cs=page&ca=1"


def test_the_captures_of_a_page_say_what_each_removed_and_what_is_not_known():
    out = _open(f"view=changes&page={TEAM}")
    text = _text(out["html"])
    assert "This scan read 3 of the 12 captures the archive lists for this page. The address has answered 404 since 2015-02-03" in text
    assert "5 lines removed, 1 added" in text and "and 4 more" in text and "1 gone, 1 new" in text
    assert "2014-01-01 1 capture whose text was not kept, past the limit of pages" in text
    assert f'href="https://web.archive.org/web/{A}/' in out["html"]


def test_two_captures_side_by_side_with_the_findings_that_went():
    out = _open(f"view=changes&page={TEAM}&va={A}&vb={B}")
    text = _text(out["html"])
    assert len(out["asked"]) == 2 and out["asked"][1].endswith(f"&from={A}&to={B}")
    # The rest is folded, and says how much of it there is.
    assert "17 unchanged lines" in text and "line 0 " not in text and "line 17" in text
    # A sign and a word, not a colour alone.
    assert '<span class="ph-s" aria-hidden="true">−</span><span class="sr-only">Removed: </span>' in out["html"]
    assert "date only" in text and "shown on a plain background: 1 line with another date" in text
    assert f"Findings the page no longer shows 1 alain@{D}" in text and f"Findings that appeared 1 sofia@{D}" in text
    assert re.search(r'onclick="openFindingDrawer\(\d+\)"', out["html"])


def test_the_keyboard_goes_from_real_change_to_real_change():
    out = _open(f"view=changes&page={TEAM}&va={A}&vb={B}", """
      page.run("PageHistory.step(1)"); out.live = page.text('r2-live');""")
    # One real change: the date set aside is not a stop.
    assert out["live"].startswith("Change 1 of 1. Removed: Alain")


@pytest.mark.parametrize("query", ["view=changes", f"view=changes&page={TEAM}", f"view=changes&page={TEAM}&va={A}&vb={B}"])
def test_nothing_of_a_page_or_of_the_address_is_written_as_markup(query):
    evil = {**LIST, "pages": [{**LIST["pages"][0], "address": D + "/" + HOSTILE}]}
    page_ = {**PAGE, "address": D + "/" + HOSTILE, "captures": [
        {**c, "capture_url": "javascript:alert(1)//" + HOSTILE} for c in PAGE["captures"]]}
    out = _open(query, answers={"": evil, "/page": page_})
    assert "<img" not in out["html"] and "onerror=alert" not in re.sub(r'"[^"]*"', "", out["html"].replace("&lt;img src=x onerror=alert", ""))
    assert 'href="javascript' not in out["html"]


def test_an_address_typed_in_the_link_is_only_text():
    out = _open("view=changes&page=" + "%22%3E%3Cimg%20src%3Dx%3E&va=1;alert(1)&vb=x")
    assert "<img" not in out["html"]
    assert len(out["asked"]) == 1 and "diff" not in out["asked"][0]


def test_a_capture_without_text_is_told_and_nothing_else():
    missing = {"address": TEAM, "available": False, "from": _capture(A, 1), "to": _capture(C, 3, text=None, why="limit")}
    out = _open(f"view=changes&page={TEAM}&va={A}&vb={C}", answers={"/diff": missing})
    text = _text(out["html"])
    assert "Capture of 2014-01-01: text not kept, past the limit of pages. Nothing can be said of what was removed or added." in text


def test_a_link_to_a_capture_that_was_not_read_still_shows_the_page():
    out = _open(f"view=changes&page={TEAM}&va={A}&vb=20200101000000", "", answers={"/diff": {"detail": {"error": "no_capture"}, "refuse": True}})
    text = _text(out["html"])
    assert "This scan read no such capture of this page." in text and "Captures read" in text and "First capture read" in text


def test_an_answer_that_fails_is_said():
    out = _open("view=changes", "page.win.fetch = async () => { throw new Error('x'); }; page.run('PageHistory.read(new URLSearchParams(\"page=x.example\")); PageHistory.render()'); await wait();")
    assert "The comparison could not be read." in _text(out["html"])


def test_a_finding_leads_to_what_changed_when_it_went():
    out = page("""
      page.run("publicScanUrlId = '%s'; __l = _r2.findings.map(f => PageHistory.linkOf(f))"); out = { l: page.win.__l };""" % SCAN, JOB)
    removed, there = out["l"][0], out["l"][1]
    assert f"va={A}&amp;vb={B}" in removed and "What changed when it was removed" in removed
    assert "va=" not in there and "What changed on it, capture by capture" in there


def test_an_exported_report_has_no_tab_and_no_link_for_it():
    css = (FRONTEND / "styles.css").read_text(encoding="utf-8")
    assert re.search(r"body\.wt-export #r2-vbtn-changes,\s+body\.wt-export #r2-vbtn-text \{ display: none; \}", css)
    app = json.dumps(str(FRONTEND / "app.js"))
    from tests.node_page import PAGE as FAKE, run_node
    out = run_node(f"""const page = require({json.dumps(str(FAKE))}).load({app}, {{ preload: {json.dumps(JOB)} }});
      page.run("renderV2InLegacyView(window.__WAYTRACE_PRELOAD__); __l = _r2.findings.map(f => PageHistory.linkOf(f)).join(''); __v = R2_VIEWS.filter(([, v]) => !(IS_EXPORT && R2_ONLINE.includes(v))).map(v => v[1])");
      page.done({{ l: page.win.__l, v: page.win.__v, asked: page.fetched }});""")
    assert out["l"] == "" and "changes" not in out["v"] and not any("changes" in u for u in out["asked"])


def _dictionary(app, start):
    block = app[app.index(start):]
    return dict(re.findall(r"^\s+'(ph\.[\w.]+)': \"((?:[^\"\\]|\\.)*)\",$", block[:block.index("\n};")], re.M))


def test_every_text_exists_in_both_languages_and_every_reason_has_its_words():
    app = (FRONTEND / "app.js").read_text(encoding="utf-8")
    view = (FRONTEND / "pagehistory.js").read_text(encoding="utf-8")
    english, french = _dictionary(app, "const I18N_EN"), _dictionary(app, "const I18N = {")
    assert english.keys() == french.keys() and len(english) > 80
    said = set(re.findall(r"'(ph\.[\w.]+[\w])'", view + app[app.index("function _r2UrlQuery"):]))
    assert said <= english.keys()
    from services import page_history as ph
    for why in ph.NO_TEXT + ph.NOT_THE_PAGE:
        assert {f"ph.why.{why}", f"ph.run.{why}"} <= english.keys()
    for reason in ph.SET_ASIDE:
        assert {f"ph.aside.{reason}", f"ph.l.{reason}"} <= english.keys()
    # The same places to fill in, and none left over.
    for key, text in english.items():
        assert sorted(re.findall(r"\{\w+\}", text)) == sorted(re.findall(r"\{\w+\}", french[key])), key


def test_in_french_too():
    text = _text(_open(f"view=changes&page={TEAM}&va={A}&vb={B}", lang="fr")["html"])
    assert "5 lignes retirées, 1 ajoutée" in text and "17 lignes inchangées" in text and "1 disparue, 1 nouvelle" in text


# --- read under every theme ---------------------------------------------------------

def _linear(channel: float) -> float:
    return channel / 12.92 if channel <= 0.04045 else ((channel + 0.055) / 1.055) ** 2.4


def _mix(ground: str, colour: str, share: float) -> str:
    """color-mix(in oklab, ground, colour share%), as the stylesheet asks."""
    def lab(hx):
        r, g, b = (_linear(int(hx[i:i + 2], 16) / 255) for i in (1, 3, 5))
        lms = [(0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b), (0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b),
               (0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b)]
        x, y, z = (v ** (1 / 3) for v in lms)
        return (0.2104542553 * x + 0.7936177850 * y - 0.0040720468 * z, 1.9779984951 * x - 2.4285922050 * y + 0.4505937099 * z,
                0.0259040371 * x + 0.7827717662 * y - 0.8086757660 * z)
    big, a, b = (p * (1 - share) + q * share for p, q in zip(lab(ground), lab(colour)))
    x, y, z = ((big + 0.3963377774 * a + 0.2158037573 * b) ** 3, (big - 0.1055613458 * a - 0.0638541728 * b) ** 3,
               (big - 0.0894841775 * a - 1.2914855480 * b) ** 3)
    out = (4.0767416621 * x - 3.3077115913 * y + 0.2309699292 * z, -1.2684380046 * x + 2.6097574011 * y - 0.3413193965 * z,
           -0.0041960863 * x - 0.7034186147 * y + 1.7076147010 * z)
    return "#" + "".join(f"{round(255 * min(1, max(0, 12.92 * c if c <= 0.0031308 else 1.055 * c ** (1 / 2.4) - 0.055))):02X}" for c in out)


def test_a_line_removed_or_added_is_readable_under_every_theme():
    from tests.test_palette_contrast import DARK, LIGHT
    from tests.test_theme_presets_contrast import FACES, contrast
    css = (FRONTEND / "styles.css").read_text(encoding="utf-8")
    grounds = re.findall(r"--(del|add)(?:-w)?: color-mix\(in oklab, var\(--bg\), var\((--st-\d)\) (\d+)%\)", css)
    assert len(grounds) == 4
    low = []
    for name, mode, face in [("default", "dark", {}), ("default", "light", {}), *FACES]:
        face = {**(DARK if mode == "dark" else LIGHT), **face}
        for _, step, share in grounds:
            ratio = contrast(face["--text"], _mix(face["--bg"], face[step], int(share) / 100))
            if ratio < 4.5:
                low.append((name, mode, step, share, round(ratio, 2)))
    assert not low, low
