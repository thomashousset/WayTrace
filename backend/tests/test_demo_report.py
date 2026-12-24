"""The sample report every instance ships (services/demo.py).

Somebody who has not run a scan opens it from the home page. It has to work in
every view, say everywhere that its data is invented, send nobody to an archive
that never had its captures, and stay out of everything that is the reader's:
their history, their searches, their figures.
"""
import csv
import gzip
import io
import json
import re
import urllib.parse

import httpx
import pytest

import db
import main
from services import demo, value_index
from tests.node_page import FRONTEND, module, needs_node, page

pytestmark = pytest.mark.anyio
ARCHIVE = "https://web.archive.org/web/"


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
async def client(tmp_path):
    await db.init_db(str(tmp_path / "t.db"))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://localhost") as c:
        yield c


@pytest.fixture(scope="module")
def stored():
    return {s["url_id"]: s for s in json.loads(gzip.decompress(demo._FILE.read_bytes()))["scans"]}


@pytest.fixture(scope="module")
def job(stored):
    """The sample as the page receives it."""
    s = stored["demo"]
    text = json.dumps({**{k: s[k] for k in ("url_id", "domain", "created_at", "completed_at", "meta", "results")},
                       "pages": s["captures"], "status": "completed", "can_publish": False,
                       "expires_at": "9999-12-31T00:00:00Z"}, ensure_ascii=False)
    return json.loads(text.replace(ARCHIVE, demo.WEB))


READINGS = ["", "/search?q=intranet", "/urls?limit=500", "/urls.csv", "/urls.txt", "/export.json", "/export.jsonl",
            "/export.csv", "/export.html", "/comparable", "/compare?with=demo-2022", "/changes",
            "/changes/page?address=acme-industries.example/team", "/elsewhere"]


# --- it works, and leads to no archive ---------------------------------------

@pytest.mark.parametrize("route", READINGS)
async def test_every_reading_answers_without_a_link_to_the_archive(client, route):
    r = await client.get("/api/s/demo" + route)
    assert r.status_code == 200 and r.content
    # A capture on the archive is a date and an address. The page an export is
    # made of carries the application, which builds such links for real scans.
    assert not re.search(r"web\.archive\.org/web/\d", r.text)


async def test_the_views_have_something_to_show(client):
    async def got(route):
        return (await client.get("/api/s/demo" + route)).json()
    whole = await got("")
    assert whole["status"] == "completed" and len([c for c in whole["results"].values() if c]) > 50
    assert (await got("/search?q=intranet"))["count"] > 0
    assert {u["state"] for u in (await got("/urls?limit=500"))["items"]} >= {"live", "removed", "gone_quiet"}
    assert len((await got("/changes"))["pages"]) > 10
    assert [s["url_id"] for s in (await got("/comparable"))["scans"]] == ["demo-2022"]
    compared = await got("/compare?with=demo-2022")
    assert compared["before"]["url_id"] == "demo-2022" and compared["findings"]["totals"]["appeared"] > 0


async def test_two_captures_of_a_page_compare(client):
    captures = (await client.get("/api/s/demo/changes/page?address=acme-industries.example/team")).json()["captures"]
    ids = [c["id"] for c in captures if c.get("id")]
    r = await client.get("/api/s/demo/changes/diff", params={
        "address": "acme-industries.example/team", "from": ids[0], "to": ids[-1]})
    assert r.status_code == 200 and "web.archive.org" not in r.text


async def test_a_kept_answer_is_the_same_compressed_or_not(client):
    plain = await client.get("/api/s/demo", headers={"Accept-Encoding": "identity"})
    packed = await client.get("/api/s/demo", headers={"Accept-Encoding": "gzip"})
    assert "content-encoding" not in plain.headers and packed.headers["content-encoding"] == "gzip"
    assert plain.content == packed.content
    assert int(packed.headers["content-length"]) < 150_000       # what opening it costs
    assert packed.headers["cache-control"] == "no-store"


def test_the_file_stays_small():
    assert demo._FILE.stat().st_size < 400_000


async def test_a_capture_opens_here_and_says_it_is_invented(client):
    rows = list(csv.DictReader(io.StringIO((await client.get("/api/s/demo/export.csv")).text)))
    links = [r["source"] for r in rows if r["value"].startswith("mysql://acme_app")] + [r["proof"] for r in rows if r["proof"]][:3]
    assert len(links) == 4
    for link in links:
        assert link.startswith(demo.WEB)
        r = await client.get(link)
        assert r.status_code == 200 and "This page never existed" in r.text and "n&#x27;a jamais existé" in r.text
    assert "acme_app:****@10.12.4.17" in (await client.get(links[0])).text


@pytest.mark.parametrize("path", [
    "20120922234842/http:/www.acme-industries.example/debug.php",          # a proxy made one slash of two
    "20120922234842im_/http://www.acme-industries.example/favicon.ico"])
async def test_other_forms_of_a_capture_address_open_too(client, path):
    assert (await client.get(demo.WEB + path)).status_code == 200


@pytest.mark.parametrize("path", ["20120922234842/https://elsewhere.example/", "x/http://www.acme-industries.example/",
                                  "20120922234842/http://evilacme-industries.example/"])
async def test_the_page_of_captures_answers_for_the_sample_only(client, path):
    assert (await client.get(demo.WEB + path)).status_code == 404


async def test_the_address_of_a_capture_is_escaped(client):
    r = await client.get(demo.WEB + "20120922234842/http://www.acme-industries.example/" + urllib.parse.quote("<img src=x onerror=1>"))
    assert r.status_code == 200 and "<img" not in r.text


# --- it is nobody's ----------------------------------------------------------

async def test_it_is_in_nothing_that_is_the_readers(client):
    before = (await client.get("/api/service-status")).json()["service"]
    for i in demo.IDS:
        assert (await client.get("/api/s/" + i)).status_code == 200
    assert (await client.get("/api/local-scans")).json()["scans"] == []
    found = await client.post("/api/search", json={"q": "jeanne"})
    assert found.status_code == 200 and "acme-industries" not in found.text
    assert (await client.get("/api/s/demo/elsewhere")).json()["available"] is False
    after = (await client.get("/api/service-status")).json()["service"]
    assert after.get("last_scan_at") == before.get("last_scan_at") is None
    # Nor do the passes over the stored scans write a row of it.
    await value_index.catch_up(0)
    await db.delete_expired_jobs()
    conn = await db.get_db()
    try:
        for table in ("jobs", "scan_index", "scan_values", "scan_urls", "scan_pages_range"):
            cur = await conn.execute(f"SELECT COUNT(*) FROM {table}")
            assert (await cur.fetchone())[0] == 0, table
    finally:
        await conn.close()


@pytest.mark.parametrize("method", ["DELETE", "POST", "PUT", "PATCH"])
@pytest.mark.parametrize("path", ["/api/s/demo", "/api/s/demo-2022", "/api/s/demo/publish"])
async def test_it_cannot_be_changed(client, method, path):
    r = await client.request(method, path)
    assert r.status_code == 403 and r.json()["detail"]["error"] == "sample_report"
    assert (await client.get("/api/s/demo")).json()["can_publish"] is False


async def test_its_base_refuses_a_write(client):
    conn = await demo.connect()
    try:
        with pytest.raises(Exception, match="readonly"):
            await conn.execute("DELETE FROM jobs")
    finally:
        await conn.close()


async def test_an_id_that_looks_like_it_is_not(client):
    assert (await client.get("/api/s/demo2")).status_code == 404
    assert (await client.delete("/api/s/demo2")).status_code == 404


async def test_without_the_file_there_is_no_sample_and_the_rest_works(client, monkeypatch, tmp_path):
    monkeypatch.setattr(demo, "_base", None)
    monkeypatch.setattr(demo, "_FILE", tmp_path / "missing.gz")
    assert (await client.get("/api/example-scan")).status_code == 404
    assert (await client.get("/api/s/demo-2022/urls")).status_code == 404
    assert (await client.get("/api/local-scans")).status_code == 200


async def test_it_is_not_written_as_an_archive_and_no_import_passes_for_it(client, stored, monkeypatch, tmp_path):
    """An archive of it would open elsewhere as a scan like the others, its
    data no longer said to be invented; and a file that claims to be it is
    refused."""
    from services import scan_archive, scan_archive_schema as schema
    for i in demo.IDS:
        r = await client.get(f"/api/s/{i}/export.waytrace")
        assert r.status_code == 409 and r.json()["detail"]["error"] == "not_archivable"
    wrong = []
    assert "demo" not in schema.clean_meta({"demo": True, "text_lines": True}, wrong.append) and wrong == ["meta.demo"]

    async def writes_the_sample(url_id):
        return await get_raw("demo")
    get_raw = db.get_job_raw
    monkeypatch.setattr(db, "get_job_raw", writes_the_sample)
    with open(tmp_path / "a.waytrace", "wb") as f:
        await scan_archive.write("some-other-scan-0123456789", f)
    monkeypatch.undo()
    r = await client.post("/api/import", content=(tmp_path / "a.waytrace").read_bytes())
    assert r.status_code == 200, r.text
    new = r.json()["url_id"]
    assert not demo.is_demo(new)
    report = (await client.get(f"/api/s/{new}")).json()
    assert "demo" not in report["meta"] and report["meta"]["imported"]["at"]
    # The home page still opens the sample, and never the imported scan.
    monkeypatch.setattr(main.settings, "example_scan_domain", demo.DOMAIN)
    assert (await client.get("/api/example-scan")).json()["url_id"] == demo.URL_ID


# --- it says so --------------------------------------------------------------

async def test_the_exports_say_the_data_is_invented(client):
    for ext in ("json", "jsonl", "csv", "html"):
        r = await client.get(f"/api/s/demo/export.{ext}")
        assert "waytrace-sample-invented-data-" in r.headers["content-disposition"]
    assert (await client.get("/api/s/demo/export.json")).json()["meta"]["demo"] is True
    first = (await client.get("/api/s/demo/export.jsonl")).text.split("\n", 1)[0]
    assert json.loads(first)["demo"] is True


@needs_node
@pytest.mark.parametrize("lang,said", [("en", "are invented"), ("fr", "sont inventées")])
def test_the_page_says_it_in_every_view_and_in_the_files_it_makes(job, lang, said):
    out = page("""
      out.head = page.text('res-meta');
      page.run("location.origin = 'https://trace.example'; exportOrg = ''; exportFormat = 'report'");
      page.run("_r2.findings.length");
      out.name = page.run("Demo.fileName('x')");
      out.compared = page.run("Demo.compared('demo-2022')");
      out.none = page.run("Demo.note({ meta: {} }) + Demo.compared('abc')");
      out.input = page.run("(() => { const x = _exportInput(); return [x.invented, x.link('/s/demo/web/2012/http://a/')]; })()");
      const made = page.run("Promise.all(['report', 'stix', 'misp'].map(f => CaseExport.build(f, { ..._exportInput(), pause: () => Promise.resolve(), list: _r2.findings.filter(x => x.category === 'connection_strings') }).then(r => r.parts.join(''))))");
      made.then(files => { out.files = files; page.done(out); });
      page.done = ((was) => (o) => (o.files ? was(o) : null))(page.done);
    """, job, lang)
    assert said in out["head"] and said in out["compared"] and out["none"] == ""
    assert out["name"].startswith("sample-invented-data-")
    assert out["input"] == [True, "https://trace.example/s/demo/web/2012/http://a/"]
    report, stix, misp = out["files"]
    for text in (report, stix, misp):
        assert said in text and "web.archive.org/web/" not in text
        assert "https://trace.example/s/demo/web/20120922234842" in text
    tag = "[INVENTED DATA]" if lang == "en" else "[DONNÉES INVENTÉES]"
    assert json.loads(misp)["Event"]["info"].startswith(tag)
    assert any(o["type"] == "grouping" and o["name"].startswith(tag) for o in json.loads(stix)["objects"])


@needs_node
def test_a_finding_of_the_sample_sends_nobody_to_the_archive(job):
    out = page("""
      out.links = page.run(`_r2.findings.filter(f => ['subdomains', 'favicons', 'connection_strings'].includes(f.category)).map(f => {
        renderFindingDrawer(f); return document.getElementById('fd-body').innerHTML; }).join('')`);
    """, job)
    assert demo.WEB in out["links"] and "web.archive.org" not in out["links"]
    assert "crt.sh" in out["links"] and "are invented: a search finds nothing" in out["links"]


@needs_node
def test_a_real_report_is_as_it_was(job):
    real = json.loads(json.dumps(job).replace(demo.WEB, ARCHIVE))
    del real["meta"]["demo"]
    out = page("""
      out.head = page.text('res-meta');
      out.links = page.run(`_r2.findings.filter(f => f.category === 'subdomains').map(f => {
        renderFindingDrawer(f); return document.getElementById('fd-body').innerHTML; }).join('')`);
    """, real)
    assert "invented" not in out["head"] and ARCHIVE + "*/" in out["links"] and demo.WEB not in out["links"]


# --- the guide says what the sample shows ------------------------------------

@needs_node
@pytest.mark.parametrize("lang", ["en", "fr"])
def test_the_steps_of_the_guide_are_true(job, lang):
    out = page("""
      const list = (q) => page.run(`(() => { report2State.filter = ${JSON.stringify(q)}; const r = _r2List().rows;
        return { errors: _r2Q.errors.length, rows: r.map(f => ({ cat: f.category, v: String(f.value), first: f.first_seen, last: f.last_seen, state: _r2State(f),
          at: (f.metadata || {}).presence_at, n: _r2Captures(f), day: (_r2PagesOf(f)[0] || {}).ts, url: (_r2PagesOf(f)[0] || {}).url })) }; })()`);
      out.steps = page.run('Guide.STEPS.map(s => s.q)').map(list);
      out.searches = page.run(`Guide.TEXT.${page.run('LANG')}.searches.map(s => s[0])`).map(list);
      out.html = page.run('Guide.html()');
    """, job, lang)
    for got in out["steps"] + out["searches"]:
        assert got["rows"] and not got["errors"]
    strings, address, account, on_page = (s["rows"] for s in out["steps"])
    text = re.sub(r"<[^>]+>", "", out["html"])

    assert len(strings) == 4
    leak = next(f for f in strings if f["v"] == "mysql://acme_app:****@10.12.4.17:3306/acme_prod")
    assert (leak["n"], leak["day"][:8], leak["state"], leak["at"]) == (1, "20120922", "page_gone", "2013-03-16")
    assert leak["url"].endswith("/debug.php")

    assert len(address) == 5
    comment = next(f for f in address if f["cat"] == "html_comments")
    assert comment["v"] == "Debug: db host is 10.12.4.17, replica 10.12.4.18"
    assert (comment["n"], comment["first"], comment["last"], comment["state"]) == (93, "2010-03", "2016-12", "unread")

    error = next(f for f in account if f["cat"] == "error_messages" and f["v"].startswith("mysql:"))
    assert "Access denied for user 'acme_app'@'10.12.4.21'" in error["v"]
    assert error["first"] == "2009-05" and error["url"].endswith("/phpinfo.php")

    assert len(on_page) == 27
    assert {"api_keys", "cloud_buckets", "url_credentials"} <= {f["cat"] for f in on_page}

    import html as _html
    said = _html.unescape(text)
    for piece in (leak["v"], comment["v"], "93 captures", "27 findings" if lang == "en" else "27 trouvailles",
                  "Page gone" if lang == "en" else "Page disparue", "Not read again" if lang == "en" else "Non relue"):
        assert piece in said


@needs_node
def test_the_two_languages_of_the_guide_say_the_same_things():
    text = page("out = page.run('JSON.parse(JSON.stringify(Guide.TEXT))');")
    en, fr = text["en"], text["fr"]
    assert set(en) == set(fr)
    for key in ("steps", "not", "searches"):
        assert len(en[key]) == len(fr[key])
    assert [to for to, _ in en["cards_go"]] == [to for to, _ in fr["cards_go"]]


def test_the_sample_shows_what_this_version_reads(job):
    """Values read in a script, a robots.txt and a sitemap, a name a page gives
    with its address, a machine of the internal network."""
    found = [i for c, items in job["results"].items() if c != "highlights" for i in items]
    assert {k for i in found for k in i.get("read_in", ())} == {"page", "script", "robots", "sitemap"}
    assert any(p.get("declared", {}).get("email") for p in job["results"]["persons"]) and job["results"]["internal_hosts"]
    assert any(e.get("named") for e in job["results"]["emails"])
    from services.extractor.version import EXTRACTOR
    assert job["meta"]["extractor"] == EXTRACTOR


# --- the hints ---------------------------------------------------------------

@needs_node
def test_a_list_with_nothing_says_which_filter_hides_what(job):
    out = page("""
      page.run("report2State.filter = 'cat:api_keys host:staging'; report2State.presence = 'removed'");
      out.n = page.run('_r2List().rows.length');
      out.html = page.run('_r2EmptyRow()');
      out.still = page.run('[report2State.filter, report2State.presence, _r2List().rows.length]');
      page.run('Hints.drop(0)');
      out.after = page.run('[report2State.filter, report2State.presence, _r2List().rows.length]');
      page.run("report2State.filter = 'zzz'; report2State.presence = 'all'");
      out.one = page.run('_r2EmptyRow()');
    """, job)
    assert out["n"] == 0 and out["still"] == ["cat:api_keys host:staging", "removed", 0]
    offers = re.findall(r"<code>([^<]+)</code></button>: (\d+)", out["html"])
    assert [o[0] for o in offers] == ["cat:api_keys", "host:staging"]
    assert out["after"] == ["host:staging", "removed", int(offers[0][1])]
    assert "r2-loosen" not in out["one"]


@needs_node
@pytest.mark.parametrize("lang", ["en", "fr"])
def test_the_searches_offered_find_what_they_count(job, lang):
    out = page("""
      out.list = page.run(`Hints.searches().map(x => { const n = Hints.count(x.q); report2State.filter = x.q; return [x.q, n, _r2List().rows.length, _r2Q.errors.length]; })`);
      page.run('report2QueryFields()');
      out.help = page.run("document.getElementById('r2-qhelp').innerHTML");
    """, job, lang)
    assert len(out["list"]) == 4
    for q, counted, listed, errors in out["list"]:
        assert counted == listed > 0 and not errors, q
    # In English the table of the fields was empty: only French filled it.
    assert "<code>before:2012</code>" in out["help"] or "<code>avant:2012</code>" in out["help"]


@needs_node
def test_every_state_is_explained_where_it_filters(job):
    out = page("""
      page.run("report2State.presence = 'unread'; report2RenderRail()");
      out.rail = page.run("document.getElementById('r2-rail').innerHTML");
      out.over = page.run('Hints.state()');
    """, job)
    assert out["rail"].count("<dt>") == 6 and "this scan did not read them" in out["over"]


@needs_node
def test_split_gives_the_terms_back():
    typed = ["cat:email", '-"jane doe"', 'note:"a b"', "/x\\d/"]
    assert module("query.js", f"out = M.split({json.dumps('  '.join(typed))});") == typed


def test_nothing_opens_by_itself():
    for name in ("demo.js", "hints.js", "guide.js"):
        source = (FRONTEND / name).read_text(encoding="utf-8")
        assert "setTimeout" not in source and "wtDialogOpened" not in source and "localStorage" not in source
