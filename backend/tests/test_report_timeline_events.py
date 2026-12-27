"""The log of the timeline, a line an event: the values that left or came with
one capture.

- A departure gathers the values that the same capture showed last and the
  same capture proved gone: read again without them, or their page gone. Two
  values missing from the same capture but last seen on different ones are two
  events; a value still shown on another page has none.
- An arrival gathers the values a capture of a page showed first after a
  reading of it without them (appeared: proved). A first view without that
  proof is the first reading of its page, a line of its own, not an event of
  the site.
- A line opens on its values, as lines of the findings table, and its button
  keeps the focus. The bars count a page gone under its own name.

On the sample report: as many lines as groups counted here apart, and the
page /debug.php gone with its twenty values on one line.

The page's own code runs under Node, on tests/fake_page.js.
"""
import collections
import gzip
import json
import re
from pathlib import Path

import pytest

from services import demo
from tests.node_page import needs_node, page

ARCHIVE = "https://web.archive.org/web/"
PAGES = [["20100105000000", "http://a.example/"], ["20120610000000", "http://a.example/"],
         ["20140301000000", "http://a.example/"], ["20190307000000", "http://a.example/"],
         ["20100105000000", "http://a.example/team"], ["20150101000000", "http://a.example/team"],
         ["20240501000000", "http://a.example/team"], ["20110101000000", "http://a.example/old"]]
OLD_404 = ARCHIVE + "20130101000000/http://a.example/old"


def _v(value, pages, first, last, presence, at, proof, **more):
    return {"value": value, "first_seen": first, "last_seen": last, "occurrences": 1, "pages": pages,
            "presence": presence, "presence_at": at, "proof": proof, **more}


JOB = {"url_id": "ev1", "domain": "a.example", "status": "completed", "created_at": "2026-12-22T03:00:00", "pages": PAGES,
       "meta": {"snapshots_analyzed": 8, "pages_scraped": 8},
       "results": {
           "emails": [
               # Last seen on capture 2, missing from capture 4: with the key.
               _v("kept@a.example", "1-2", "2010-01", "2012-06", "removed", "2019-03-07", 4),
               # Missing from the same capture, last seen on capture 3: an event of its own.
               _v("late@a.example", "2-3", "2012-06", "2014-03", "removed", "2019-03-07", 4, appeared="proved"),
               # Gone from the home page, still on /team: no departure.
               _v("both@a.example", "1,5-7", "2010-01", "2024-05", "present", "2024-05-01", 7),
               _v("new@a.example", "3-4", "2014-03", "2019-03", "present", "2019-03-07", 4, appeared="proved"),
               # The same day as capture 1, another page: another first reading.
               _v("team@a.example", "5", "2010-01", "2010-01", "present", "2024-05-01", 7)],
           "api_keys": [_v("FAKE-KEY-0001", "2", "2012-06", "2012-06", "removed", "2019-03-07", 4, appeared="proved", type="AWS", tier="secret")],
           "internal_ips": [_v("10.0.0.1", "8", "2011-01", "2011-01", "page_gone", "2013-01-01", OLD_404),
                            _v("10.0.0.2", "8", "2011-01", "2011-01", "page_gone", "2013-01-01", OLD_404)],
           "highlights": []}}

# Every event as the page works it out: its kind, its values, its dates.
EVENTS = """out.events = page.run(`_r2TlEvents(_r2List().rows.filter(f => _r2Month(f.first_seen) != null)).map(e => ({
  id: e.id, kind: e.kind, values: e.list.map(f => f.value).sort(), page: e.page && e.page.url,
  from: e.from ? e.from.ts : null, at: e.at ? e.at.ts : null,
  lasts: [...new Set(e.list.map(f => { const p = _r2PagesOf(f); return p.length ? p[p.length - 1].href : ''; }))] }))`);"""


def _lines(html):
    """The lines of the log, each a list of the texts of its cells."""
    log = html.split('id="tl-log"', 1)[1]
    return [[" ".join(re.sub(r"<[^>]+>", " ", c).split()) for c in re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)]
            for row in re.findall(r'<tr class="r2-ev tl-evrow[^"]*">(.*?)</tr>', log, re.S)]


@needs_node
def test_a_departure_is_one_capture_last_showing_and_one_proving_gone():
    out = page(EVENTS + """page.run("report2SetView('activity')"); out.html = page.el('r2-main').innerHTML;""", JOB)
    by = {(e["kind"], tuple(e["values"])): e for e in out["events"]}
    assert sorted(by) == sorted([
        ("down", ("FAKE-KEY-0001", "kept@a.example")), ("down", ("late@a.example",)), ("gone", ("10.0.0.1", "10.0.0.2")),
        ("up", ("FAKE-KEY-0001", "late@a.example")), ("up", ("new@a.example",)),
        ("first", ("both@a.example", "kept@a.example")), ("first", ("team@a.example",)), ("first", ("10.0.0.1", "10.0.0.2"))])
    # The same capture proves both gone: their last sight tells them apart.
    two = by[("down", ("FAKE-KEY-0001", "kept@a.example"))], by[("down", ("late@a.example",))]
    assert two[0]["at"] == two[1]["at"] == "20190307000000" and (two[0]["from"], two[1]["from"]) == ("20120610000000", "20140301000000")
    gone = [v for e in out["events"] if e["kind"] in ("down", "gone") for v in e["values"]]
    assert "both@a.example" not in gone, "a value still on another page did not leave"
    assert all(len(e["lasts"]) == 1 for e in out["events"] if e["kind"] in ("down", "gone"))
    lines = _lines(out["html"])
    assert len(lines) == 8
    assert ["2011-01-01 → 2013-01-01", "Page gone", "/old", "2", "Internal IPs 2"] in lines
    assert ["2012-06-10 → 2019-03-07", "Removed", "/", "2", "API keys 1, Emails 1"] in lines
    # A value alone is written out.
    assert ["2014-03-01 → 2019-03-07", "Removed", "/", "1", "Emails late@a.example"] in lines
    assert ["2012-06-10", "Appeared", "/", "2", "API keys 1, Emails 1"] in lines
    assert ["2010-01-05", "First reading", "/team", "1", "Emails team@a.example"] in lines
    # Each date opens its capture: the last that showed them, the one that proves them gone.
    assert f'href="{OLD_404}"' in out["html"] and 'href="https://web.archive.org/web/20110101000000/http://a.example/old"' in out["html"]
    ends = [line[0].split(" → ")[-1] for line in lines]
    assert ends == sorted(ends, reverse=True), "the latest first"


@needs_node
def test_a_line_opens_on_its_values_and_its_button_keeps_the_focus():
    out = page(EVENTS + """
const id = out.events.find(e => e.kind === 'down' && e.values.length === 2).id;
page.run("report2SetView('activity')"); out.shut = page.el('r2-main').innerHTML;
// The button pressed has the focus, and is drawn again.
const doc = page.win.document, asked = [], qs = doc.querySelector.bind(doc);
doc.querySelector = (sel) => { const el = qs(sel); asked.push(sel); el.focus = () => { doc.activeElement = el; }; return el; };
doc.activeElement = { isConnected: false, closest: (s) => (s === '[data-fk]' ? { getAttribute: () => 'tlev:' + id } : null) };
page.run(`report2TlEvent(${JSON.stringify(id)})`); out.open = page.el('r2-main').innerHTML;
out.focus = doc.activeElement && doc.activeElement.id; out.asked = asked;
page.run(`report2TlEvent(${JSON.stringify(id)})`); out.again = page.el('r2-main').innerHTML;
page.run(`report2TlEvent('</tr><b>')`); out.bad = JSON.stringify(page.run('report2State.log'));
out.id = id; out.values = page.run(`_r2.findings.filter(f => ['kept@a.example', 'FAKE-KEY-0001'].includes(f.value)).map(f => _r2.idx.get(f))`);""", JOB)
    fk = f'data-fk="tlev:{out["id"]}"'
    assert f'{fk} aria-expanded="false"' in out["shut"] and "tl-evvals" not in out["shut"]
    assert f'{fk} aria-expanded="true" aria-controls="tlv-{out["id"]}"' in out["open"]
    vals = out["open"].split(f'<tr class="tl-evvals" id="tlv-{out["id"]}">', 1)[1].split("</table>", 1)[0]
    # On the lines of the findings table: each opens its detail, copies, follows.
    assert sorted(int(i) for i in re.findall(r'<tr class="r2-row[^"]*" data-i="(\d+)"', vals)) == sorted(out["values"])
    assert 'class="r2-copy"' in vals and 'class="r2-sel"' in vals
    assert out["focus"] == f'qs:[{fk}]' and f'[{fk}]' in out["asked"], "the focus stays on the button pressed"
    assert f'{fk} aria-expanded="false"' in out["again"] and "tl-evvals" not in out["again"]
    assert "</tr><b>" not in out["bad"]


@needs_node
def test_the_log_speaks_french():
    out = page(EVENTS + """page.run("report2SetView('activity')"); out.html = page.el('r2-main').innerHTML;
const id = out.events.find(e => e.kind === 'gone').id; page.run(`report2TlEvent(${JSON.stringify(id)})`); out.open = page.el('r2-main').innerHTML;""", JOB, lang="fr")
    lines = _lines(out["html"])
    assert ["2011-01-01 → 2013-01-01", "Page disparue", "/old", "2", "IP internes 2"] in lines
    assert {line[1] for line in lines} == {"Page disparue", "Retirées", "Retirée", "Apparues", "Apparue", "Première lecture"}
    heads = re.findall(r'<th scope="col" class="tl-[a-z]+">([^<]*)<', out["html"].split('id="tl-log"', 1)[1])
    assert heads == ["Date", "Événement", "Page", "Valeurs", "Catégories"]
    assert re.search(r'aria-label="2 valeurs"[^>]*>', out["html"])
    choice = re.findall(r'<option value="(\w*)"[^>]*>([^<]*)<', out["html"].split('data-fk="tllog:kind"', 1)[1].split("</select>", 1)[0])
    assert choice == [("", "Tous les événements"), ("up", "Premières vues"), ("down", "Retirées"), ("gone", "Page disparue")]
    assert "Catégorie" in out["open"].split("tl-evvals", 1)[1], "the values open under heads of their own"


@needs_node
def test_the_bars_count_a_page_gone_under_its_own_name():
    out = page("""out.y = page.run('(() => { const y = _r2YearCounts(_r2.findings); const at = (a) => a.map((n, i) => [y.lo + i, n]).filter(x => x[1]); return { down: at(y.down), gone: at(y.gone) }; })()');
page.run("report2SetView('activity')"); out.html = page.el('r2-main').innerHTML;
page.run("report2TlLog('gone', 2013, true)"); out.year = page.el('r2-main').innerHTML;""", JOB)
    assert out["y"] == {"down": [[2019, 3]], "gone": [[2013, 2]]}
    moves = re.findall(r'<tr class="tl-moves">.*?glyph-(\w+).*?</span>([^<]*)</td><td class="t-num tl-n">([^<]*)<', out["html"])
    assert moves == [("up", "First seen", "8"), ("removed", "Removed", "3"), ("pagegone", "Page gone", "2")]
    assert 'class="tl-bar is-gone' in out["html"]
    assert [line[1] for line in _lines(out["year"])] == ["Page gone"]
    fr = page("""page.run("report2SetView('activity')"); out.html = page.el('r2-main').innerHTML;""", JOB, lang="fr")
    assert re.search(r'glyph-pagegone" aria-hidden="true"></span>Page disparue</td><td class="t-num tl-n">2<', fr["html"])
    # A report from before page_gone draws no empty line for it.
    old = {**JOB, "results": {**JOB["results"], "internal_ips": []}}
    assert 'glyph-pagegone' not in page("""page.run("report2SetView('activity')"); out.html = page.el('r2-main').innerHTML;""", old)["html"]


@needs_node
def test_a_page_gone_still_says_the_later_sight_of_its_value_elsewhere():
    """page_gone outranks removed: a value read again later on another page,
    then missing from it, has the date of the page gone. Its last sight, after
    that proof, is written beside it, not left out."""
    job = json.loads(json.dumps(JOB))
    job["pages"].append(["20180101000000", "http://a.example/robots.txt"])
    job["results"]["internal_ips"].append(_v("10.0.0.3", "8-9", "2011-01", "2018-01", "page_gone", "2013-01-01", OLD_404))
    out = page(EVENTS + """page.run("report2SetView('activity')"); out.html = page.el('r2-main').innerHTML;""", job)
    e = next(e for e in out["events"] if e["kind"] == "gone" and "10.0.0.3" in e["values"])
    assert e["values"] == ["10.0.0.3"] and (e["from"], e["at"]) == ("20180101000000", "20130101000000")
    lines = _lines(out["html"])
    assert ["2013-01-01 Last seen 2018-01-01", "Page gone", "/old", "1", "Internal IPs 10.0.0.3"] in lines
    assert ["2011-01-01 → 2013-01-01", "Page gone", "/old", "2", "Internal IPs 2"] in lines
    assert ('href="https://web.archive.org/web/20180101000000/http://a.example/robots.txt" target="_blank" '
            'rel="noopener noreferrer" title="last capture that shows it">2018-01-01</a>') in out["html"]
    fr = page("""page.run("report2SetView('activity')"); out.html = page.el('r2-main').innerHTML;""", job, lang="fr")
    assert ["2013-01-01 Dernière vue 2018-01-01", "Page disparue", "/old", "1", "IP internes 10.0.0.3"] in _lines(fr["html"])


@needs_node
def test_the_page_of_a_line_keeps_the_case_and_accents_of_its_address():
    """Only the search folds an address: a path or a parameter may tell case
    and accents apart, and the line writes it as the archive has it."""
    job = json.loads(json.dumps(JOB).replace("http://a.example/old", "http://WWW.A.example:8080/Équipe/Login.PHP?ID=AbC"))
    out = page("""page.run("report2SetView('activity')"); out.html = page.el('r2-main').innerHTML;""", job)
    cells = re.findall(r'<td class="tl-page"[^>]*>[^<]*</td>', out["html"])
    assert cells.count('<td class="tl-page" title="a.example/Équipe/Login.PHP?ID=AbC">/Équipe/Login.PHP?ID=AbC</td>') == 2, cells
    assert "equipe" not in out["html"].split('id="tl-log"', 1)[1]


def test_the_keys_of_the_log_are_declared_and_asked_for():
    """A key left behind by a column taken away is a text nobody reads; a
    key asked for and declared nowhere puts its raw name on screen."""
    src = (Path(__file__).resolve().parents[2] / "frontend" / "app.js").read_text(encoding="utf-8")
    blocks = [src[src.index(head):src.index("\n};", src.index(head))] for head in ("const I18N_EN = {", "const I18N = {")]
    code = src
    for b in blocks:
        code = code.replace(b, "")
    key = re.compile(r"^\s*'((?:rp\.tl|tl\.ev)\.[a-z0-9_.]+)':", re.M)
    en, fr = (set(key.findall(b)) for b in blocks)
    assert len(en) > 20 and en == fr
    unused = sorted(k for k in en if f"'{k}'" not in code)
    assert not unused, unused
    missing = sorted(set(re.findall(r"'((?:rp\.tl|tl\.ev)\.[a-z0-9_.]+)'", code)) - en)
    assert not missing, missing


@needs_node
def test_a_value_whose_report_holds_no_proof_is_an_event_alone():
    """No address of a capture, a proof that is not one: nothing to group on."""
    job = json.loads(json.dumps(JOB))
    for f in job["results"]["internal_ips"]:
        f["proof"] = "javascript:alert(1)"
    job["results"]["api_keys"][0]["proof"] = 9999
    out = page(EVENTS + """page.run("report2SetView('activity')"); out.html = page.el('r2-main').innerHTML;""", job)
    alone = [e["values"] for e in out["events"] if e["kind"] in ("down", "gone") and e["at"] is None]
    assert sorted(alone) == [["10.0.0.1"], ["10.0.0.2"], ["FAKE-KEY-0001"]]
    assert "javascript:" not in out["html"]


# --- the sample report ---------------------------------------------------------

@pytest.fixture(scope="module")
def stored():
    return [s for s in json.loads(gzip.decompress(demo._FILE.read_bytes()))["scans"] if s["url_id"] == "demo"][0]


def _runs(p):
    out = []
    for part in str(p).split(","):
        a, _, b = part.partition("-")
        out += range(int(a), int(b or a) + 1)
    return out


def _groups(stored):
    """The events counted here, from the stored scan, apart from the page."""
    groups = collections.Counter()
    found = [f for c, lst in stored["results"].items() if c != "highlights" and isinstance(lst, list) for f in lst if isinstance(f, dict)]
    for i, f in enumerate(found):
        if not f.get("first_seen"):
            continue
        nums = _runs(f["pages"]) if isinstance(f.get("pages"), str) else []
        first = nums[0] if nums else f.get("source_url")
        kind = "up" if f.get("appeared") == "proved" else "first"
        groups[(kind, "capture", first) if first else (kind, "value", i)] += 1
        if f.get("presence") in ("removed", "page_gone"):
            kind = "down" if f["presence"] == "removed" else "gone"
            proof = f.get("proof")
            groups[(kind, nums[-1], proof) if nums and proof is not None else (kind, i)] += 1
    return groups


@pytest.fixture(scope="module")
def sample(stored):
    job = json.loads(json.dumps({**{k: stored[k] for k in ("url_id", "domain", "created_at", "completed_at", "meta", "results")},
                                 "pages": stored["captures"], "status": "completed", "can_publish": False,
                                 "expires_at": "9999-12-31T00:00:00Z"}, ensure_ascii=False).replace(ARCHIVE, demo.WEB))
    return page(EVENTS + """page.run("report2SetView('activity')"); page.run('report2FeedAll(true)'); out.html = page.el('r2-main').innerHTML;
out.debug = page.run(`_r2TlEvents(_r2List().rows.filter(f => _r2Month(f.first_seen) != null))
  .filter(e => e.kind === 'gone' && e.page && e.page.url.endsWith('/debug.php'))
  .map(e => ({ from: e.from && e.from.ts, at: e.at && e.at.ts, cats: e.list.map(f => [f.category, f.value]) }))`);""", job)


@needs_node
def test_the_sample_has_as_many_lines_as_events_counted_apart(stored, sample):
    groups = _groups(stored)
    kinds = collections.Counter(k[0] for k in groups)
    said = collections.Counter(e["kind"] for e in sample["events"])
    assert said == kinds
    assert len(_lines(sample["html"])) == len(groups)
    # Fewer lines than values, and no line holds two values last seen apart.
    for kind in ("down", "gone", "up"):
        values = sum(n for k, n in groups.items() if k[0] == kind)
        assert said[kind] * 2 < values, (kind, said[kind], values)
    assert all(len(e["lasts"]) == 1 for e in sample["events"] if e["kind"] in ("down", "gone"))


@needs_node
def test_the_sample_says_debug_php_gone_on_one_line_with_all_its_values(sample):
    # 21 since 3.3: a route of a subdomain keeps its host, and a linked dump is a file.
    whole = [e for e in sample["debug"] if e["from"] == "20120922234842"]
    assert len(whole) == 1
    e = whole[0]
    assert len(e["cats"]) == 21 and e["at"] == "20130316200538"
    cats = collections.Counter(c for c, _ in e["cats"])
    assert cats["connection_strings"] == 3 and cats["internal_ips"] == 2
    values = {v for _, v in e["cats"]}
    assert {"AKIAFAKEFAKE0000FAKE", "acme-backups-2012.s3.amazonaws.com/nightly/dump.sql.gz",
            "192.168.1.254", "172.16.30.5", "mongo-int.acme-industries.example"} <= values
    line = next(x for x in _lines(sample["html"]) if x[1] == "Page gone" and x[2] == "/debug.php" and x[3] == "21")
    assert line[0] == "2012-09-22 → 2013-03-16" and line[4].startswith("Connection strings 3, ")
    # Both dates lead to their captures, the second is the proof.
    for ts in ("20120922234842", "20130316200538"):
        assert f'href="{demo.WEB}{ts}/http://www.acme-industries.example/debug.php"' in sample["html"]
    # The /admin it links to is the staging host's, a route of its own since
    # 3.3: it is no longer the /admin robots.txt names on the main host, and
    # has no line of its own after the page was gone.
    assert "staging.acme-industries.example/admin" in values
    late = [x for x in _lines(sample["html"]) if x[1] == "Page gone" and x[2] == "/debug.php" and x[3] == "1" and x[4].endswith(" /admin")]
    assert late == []
