"""The detail of a finding: what it shares with the others, where to look it up,
and that nothing written by an archived page runs in it."""
import html as htmllib
import json
import re

from tests.node_page import needs_node, page

WB = "https://web.archive.org/web/20120922234842/http://www.a.example"


def _i(value, first="2012-09", last="2012-09", path="/debug.php", page_id=2, **more):
    return {"value": value, "first_seen": first, "last_seen": last, "occurrences": more.pop("n", 1),
            "source_url": WB + path, "source_page_id": page_id, **more}


JOB = {"url_id": "d1", "domain": "a.example", "status": "completed", "created_at": "2026-12-22T03:00:00", "completed_at": "2026-12-22T03:02:00",
       "meta": {"snapshots_analyzed": 3, "pages_scraped": 3},
       "results": {
           "internal_ips": [_i("10.12.4.17", context="$h = '10.12.4.17';"), _i("10.12.4.30", path="/", page_id=1)],
           "connection_strings": [_i("mysql://acme_app:****@10.12.4.17:3306/acme_prod", type="mysql")],
           "html_comments": [{**_i(None), "comment": "db host is 10.12.4.17"}],
           "hidden_fields": [_i("sales", path="/contact", page_id=3, name="to", form_action="/cgi-bin/formmail.pl"),
                             _i("Hello", path="/contact", page_id=3, name="subject", form_action="/cgi-bin/formmail.pl")],
           "subdomains": [_i("staging.a.example"), _i("shop.a.example", "2010-01", "2016-01", path="/", page_id=1)],
           "api_keys": [_i("AKIAFAKEFAKE0000FAKE", type="AWS", tier="secret")],
           "jwt_tokens": [{**_i(None), "token": "eyJhbGciOi...", "claims": {"sub": "svc-reporting", "role": "admin", "exp": 1865000000}, "alg": "HS256"}],
           "directory_listings": [{**_i(None), "path": "/backup/", "url": "http://www.a.example/backup/", "entries": [f"file_{n}.sql" for n in range(30)]}],
           "assets": [{**_i(None, path="/", page_id=1), "path": f"/js/a-{n}.js", "type": "js"} for n in range(60)],
           "technologies": [{"technology": "WordPress", "version": "4.7.2", "first_seen": "2010-01", "last_seen": "2016-12", "occurrences": 12}],
       }}

OPEN = "const open = (v) => { page.win.__v = v; page.run('openFindingDrawer(_r2.findings.find(f => f.value === __v).id)'); return page.el('fd-body').innerHTML; };\n"
# Presses the "Show all n" of the detail drawn in html, and gives the detail again.
MORE = ("const more = (html, n) => { const b = html.match(new RegExp('onclick=\"([^\"]*)\">Show all ' + n + '</button>'));"
        " page.run(b[1].replace(/&quot;/g, '\"')); return page.el('fd-body').innerHTML; };\n")


def _sections(html):
    """{heading: html} of the detail, in order."""
    out = {}
    for part in html.split("<section>")[1:]:
        out[re.sub(r"<[^>]*>", "", re.search(r"<h3>(.*?)</h3>", part).group(1)).strip()] = part
    return out


@needs_node
def test_from_the_surest_to_the_farthest_and_nothing_said_of_nothing():
    out = page(OPEN + "out.ip = open('10.12.4.17'); out.host = open('staging.a.example');", JOB)
    html = out["ip"]
    heads = [re.sub(r" \d+$", "", h) for h in _sections(html)]
    # Its captures, the pivots in this scan, and no section for the services a
    # private address is not looked up in.
    assert heads == ["Captures that show it", "Same identifier", "In common", "On the same captures"]
    assert [re.sub(r" \d+$", "", h) for h in _sections(out["host"])][-1] == "Look elsewhere"
    same = _sections(html)["Same identifier"]
    assert "acme_prod" in same and "db host is 10.12.4.17" in same
    # Counted, with the filter that lists it.
    assert '<span class="fd-gn">2</span>' in same
    assert 'report2AddQuery(&quot;id:=10.12.4.17&quot;, true)' in same
    assert "Same /24 network" in _sections(html)["In common"]


@needs_node
def test_every_group_is_what_its_filter_lists():
    out = page("""for (let i = 0; i < page.run('_r2.findings.length'); i++) { page.win.__i = i; page.run('openFindingDrawer(_r2.findings[__i].id)');
        for (const g of page.run('_r2.fdGroups.map(g => [_fdQuery(g), g.idx.length])')) { page.win.__q = g[0];
          page.run("report2State.filter = __q; report2State.openCat = '__all__'");
          const n = page.run('_r2List().rows.filter(f => _r2.idx.get(f) !== __i).length'), wrong = page.run('_r2Q.errors.length');
          if (n !== g[1] || wrong) (out.bad = out.bad || []).push([i, g, n]); out.n = (out.n || 0) + 1; }
        page.run("report2State.filter = ''"); }""", JOB)
    assert out["n"] > 100 and "bad" not in out, out


@needs_node
def test_a_group_too_wide_is_counted_and_a_small_one_opens_in_place():
    out = page(OPEN + """out.html = open('/js/a-0.js'); out.query = page.run('_r2.fdGroups.map(g => [g.kind, g.wide])');
      open('subject:Hello');
      const k = page.run("_r2.fdGroups.findIndex(g => g.name === 'form_action')"); const box = page.el('fd-g' + k); box.hidden = true;
      page.win.__k = k; page.run('report2Group({ setAttribute() {} }, __k)'); out.drawn = box.innerHTML; out.shown = !box.hidden;""", JOB)
    assert ["folder", True] in out["query"]
    wide = _sections(out["html"])["In common"]
    assert '<span class="fd-gn">59</span>' in wide and "<tr>" not in wide
    assert out["shown"] and "to:sales" in out["drawn"] and "report2Follow(" in out["drawn"]


@needs_node
def test_one_goes_from_value_to_value_and_back():
    out = page(OPEN + """open('10.12.4.17'); const id = (v) => { page.win.__v = v; return page.run('_r2.findings.find(f => f.value === __v).id'); };
      const at = () => page.run('_r2.findings[_r2.openIdx].value'), b = page.el('fd-back');
      page.win.__a = id('10.12.4.30'); page.win.__b = id('staging.a.example'); out.start = b.hidden;
      page.run('report2Follow(__a)'); page.run('report2Follow(__b)'); out.there = [at(), b.textContent, b.hidden];
      page.run('report2Back()'); out.back = [at(), b.textContent]; page.run('report2Back()'); out.first = [at(), b.hidden];
      page.run('report2Follow(__a)'); open('staging.a.example'); out.fresh = b.hidden;""", JOB)
    assert out["start"] is True
    assert out["there"] == ["staging.a.example", "Back to 10.12.4.30", False]
    assert out["back"] == ["10.12.4.30", "Back to 10.12.4.17"]
    assert out["first"] == ["10.12.4.17", True]
    # Another row of the table starts anew.
    assert out["fresh"] is True


@needs_node
def test_a_secret_is_not_looked_up_and_the_target_is_copied():
    out = page(OPEN + "out.key = open('AKIAFAKEFAKE0000FAKE'); out.host = open('staging.a.example');", JOB)
    assert "Look elsewhere" not in _sections(out["key"]) and "No external lookup" not in out["key"]
    assert not re.search(r'href="https?://(?!web\.archive\.org/)', out["key"])
    host = _sections(out["host"])["Look elsewhere"]
    assert 'href="https://crt.sh/?q=staging.a.example" target="_blank" rel="noopener noreferrer"' in host
    assert "the domain looked up" in host
    assert 'data-copy="https://staging.a.example/"' in host and 'href="https://staging.a.example' not in host
    # No link of the whole panel leads to the target.
    assert not re.search(r'href="https?://([\w-]+\.)*a\.example', out["host"])


@needs_node
def test_what_was_noted_is_shown_and_filters_on_itself():
    out = page(OPEN + MORE + "out.jwt = open('eyJhbGciOi...'); out.dir = open('/backup/'); out.all = more(out.dir, 30);", JOB)
    text = re.sub(r"<[^>]*>", " ", out["jwt"])
    assert re.search(r"role \(claims\)\s+admin", text) and "svc-reporting" in text
    assert "2029-02-05" in text                      # an expiry is a date
    assert "report2AddQuery(&quot;m.claims.role:=admin&quot;, true)" in out["jwt"]
    assert out["dir"].count("file_") < out["all"].count("file_") and "Show all 30" in out["dir"]


BAD = ['"><img src=x onerror=alert(1)>', "');alert(1)//", "</script><script>alert(1)</script>", "javascript:alert(1)", "${alert(1)}", "\\\"+alert(1)+\\\"", "a\u2028b"]


def _hostile():
    job = {**JOB, "results": {}}
    for cat in ("internal_ips", "hidden_fields", "subdomains", "api_keys", "emails", "persons", "social_profiles", "outgoing_links", "cms_components", "meta_info", "phones",
                "support_chat", "github_repos", "html_comments", "favicons", "external_resources", "http_headers", "job_boards", "cloud_buckets", "jwt_tokens"):
        job["results"][cat] = [{**_i(b), "name": b, "form_action": b, "context": b, "type": b, "tier": "public", "handle": b, "url": "https://x.example/" + b, "domain": b, "host": b, "pivot_url": b,
                                "slug": b, "cms": "wordpress", "kind": "plugin", "property": b, "content": b, "raw": b, "vendor": b, "tenant_id": b, "owner": b, "repo": b, "comment": b,
                                "sample_url": "https://y.example/" + b, "header": b, "bucket": b, "token": b, "claims": {b: b}, b: b, "entries": [b, b + "2"]} for b in BAD]
    return job


@needs_node
def test_nothing_an_archived_page_wrote_runs_in_the_report():
    out = page("""const seen = []; for (let i = 0; i < page.run('_r2.findings.length'); i++) { page.win.__i = i; page.run('openFindingDrawer(_r2.findings[__i].id)'); seen.push(page.el('fd-body').innerHTML); }
      for (const q of ['alert', 'form_action:alert', 'zzz:"><img src=x onerror=alert(1)>']) { page.win.__q = q; page.run('report2State.filter = __q'); page.run('report2Render()'); seen.push(page.el('r2-main').innerHTML); }
      page.run('report2QueryFields()'); seen.push(page.el('r2-qfields').innerHTML, page.el('r2-qtry').innerHTML); page.run("report2State.filter = ''; closeFindingDrawer()");
      for (const g of page.run("[...R2_GROUPS, 'f:name', 'f:context', 'f:entries', 'f:property']")) { page.win.__g = g; page.run('report2SetGroup(__g)'); seen.push(page.el('r2-main').innerHTML); }
      page.run("report2SetGroup('')"); for (const c of page.run('_r2.found')) for (const v of ['table', 'compact']) { page.win.__c = c; page.win.__v = v; page.run('Display.set({ view: __v, cols: Display.COLUMNS }); report2OpenCat(__c)'); seen.push(page.el('r2-main').innerHTML); }
      page.run("_r2.case.setAll(_r2.findings, { state: 'kept', note: _r2.findings[0].value }); report2OpenCat('__all__'); report2State.selected = new Set([0]); report2Render(); openFindingDrawer(_r2.findings[0].id)");
      for (const id of ['r2-main', 'r2-rail', 'r2-selbar', 'r2-strata', 'r2-tokens', 'fd-body']) seen.push(page.el(id).innerHTML); out = seen;""", _hostile())
    assert len(out) > 190
    for text in out:
        for tag in re.findall(r"<[a-zA-Z!/][^>]*>", text):
            assert not re.match(r"<(img src=x|script)", tag, re.I), tag
            for name, value in re.findall(r'\s([a-z-]+)="([^"]*)"', tag):
                value = htmllib.unescape(value)
                if name == "href" and not tag.startswith("<use"):
                    assert re.match(r"https?://|#/s/", value), value
                if name.startswith("on"):
                    # A call of the page's own, its arguments literals.
                    call = re.fullmatch(r"(report2\w+|openFindingDrawer|openExportDrawer|showKbHelp|PageHistory\.leave|CardView\.openFrom|Watch\.follow|Hints\.\w+)\((.*)\)", value, re.S)
                    assert call, value
                    args = re.sub(r"(^|, )(?:this(?:\.value|\.open)?|event)(?=,|$)", r"\g<1>0", call.group(2))
                    args = re.sub(r"(^|, )'([\w-]*)'(?=,|$)", r'\g<1>"\g<2>"', args)      # a word written in app.js itself
                    try:
                        json.loads("[" + args + "]")
                    except ValueError:
                        raise AssertionError(value) from None


@needs_node
def test_a_filter_pressed_in_a_detail_that_covers_the_page_shows_its_rows():
    """fake_page answers no to every media query: the window is a narrow one."""
    out = page(OPEN + """open('10.12.4.17'); const d = page.el('finding-drawer'); out.before = d.classList.contains('open'); page.run("document.body.classList.contains('fd-open')");
      page.run("report2AddQuery('id:=10.12.4.17', true)"); out.after = d.classList.contains('open'); out.n = page.run('_r2List().rows.length');
      page.win.matchMedia = () => ({ matches: true }); open('10.12.4.17'); page.run("report2AddQuery('id:=10.12.4.17', true)"); out.docked = d.classList.contains('open');""", JOB)
    assert out == {"before": True, "after": False, "n": 3, "docked": True}


@needs_node
def test_every_rest_of_a_list_is_one_button_that_opens_its_own_list_alone():
    # review-show-all: "Show all 62" under the captures opened the 294 values of
    # the same captures too, and took their own button away.
    pages = [[f"2012{m:02d}01000000", "http://www.a.example/team", None] for m in range(1, 13)]
    job = {**JOB, "pages": pages, "results": {"emails": [
        {"value": f"{n}@a.example", "first_seen": "2012-01", "last_seen": "2012-12", "occurrences": 12, "pages": "1-12"} for n in ["jane", *(f"u{k:02d}" for k in range(14))]]}}
    out = page(OPEN + MORE + "out.one = open('jane@a.example'); out.caps = more(out.one, 12); out.near = more(out.one, 14);", job)

    def drawn(html):
        parts = {re.sub(r" \d+$", "", k): v for k, v in _sections(html).items()}
        return parts["Captures that show it"].count("<li>"), parts["On the same captures"].count('class="fd-cooccur-item"')

    assert "<details" not in out["one"]
    # One form of button for every rest, each naming its own list.
    assert re.findall(r'<button type="button" class="btn btn-sm" onclick="report2NearAll\(&quot;(\w+)&quot;\)">Show all (\d+)</button>', out["one"]) == [("caps", "12"), ("near", "14")]
    assert drawn(out["one"]) == (8, 12)
    assert drawn(out["caps"]) == (12, 12) and "Show all 12" not in out["caps"] and "Show all 14" in out["caps"]
    assert drawn(out["near"]) == (8, 14) and "Show all 12" in out["near"] and "Show all 14" not in out["near"]
    # What 12/12 counts, said above it.
    near = {re.sub(r" \d+$", "", k): v for k, v in _sections(out["one"]).items()}["On the same captures"]
    assert '<th scope="col">Captures</th>' in near and ">12/12</td>" in near
