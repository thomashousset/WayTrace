"""Pivots (frontend/pivots.js): what links two findings, where a value can be
looked up, and what must never leave the report."""
import json
import re

import pytest
from httpx import ASGITransport, AsyncClient

from services.extractor import registry
from services.html_export import _JS_FILES, build_standalone_html
from tests.node_page import FRONTEND, module, needs_node


def _f(category, value, first="2012-09", last="2012-09", **metadata):
    return {"category": category, "value": value, "first_seen": first, "last_seen": last, "metadata": metadata}


SITE = [
    _f("html_comments", "Debug: db host is 10.12.4.17, replica 10.12.4.18"),
    _f("internal_ips", "10.12.4.17", context="$dbhost = '10.12.4.17'"),
    _f("internal_ips", "10.12.4.30"),
    _f("connection_strings", "mysql://acme_app:****@10.12.4.17:3306/acme_prod", type="mysql"),
    _f("assets", "/backup/acme_prod.sql.gz"),
    _f("persons", "Pierre Lefebvre"),
    _f("emails", "p.lefebvre@acme.example"),
    _f("emails", "sales@partner.example"),
    _f("emails", "info@partner.example"),
    _f("html_comments", "Mirrored by plefebvre from the sales folder"),
    _f("linked_documents", "/docs/report-2012.xlsx", extension="xlsx"),
    _f("linked_documents", "/docs/report-2013.xlsx", extension="xlsx"),
    _f("linked_documents", "/docs/press.pdf", extension="pdf"),
    _f("hidden_fields", "to:sales", form_action="/cgi-bin/formmail.pl", name="to"),
    _f("hidden_fields", "subject:Hello", form_action="/cgi-bin/formmail.pl", name="subject"),
]
RUN = f"""const F = {json.dumps(SITE)};
  const ctx = {{ domain: 'acme.example', notes: (f) => M.notes(f.metadata), pages: () => ['acme.example/debug.php'], hosts: () => ['acme.example'] }};
  const ix = M.index(F, ctx), at = (v) => F.findIndex(f => f.value.startsWith(v));
  const groups = (v) => M.inside(at(v), F, ix, ctx).map(g => [g.kind, g.sort || g.name || '', g.key, g.idx.map(i => F[i].value)]);
"""


@needs_node
def test_every_category_is_in_the_table_with_a_link_or_a_reason():
    out = module("pivots.js", "out = Object.entries(M.TABLE).map(([k, t]) => [k, t.outside.length, t.none || '', t.outside.every(o => !!M.SERVICES[o[0]])]);")
    assert sorted(k for k, *_ in out) == sorted(registry.names())
    assert all(links or none for _, links, none, _ in out)
    assert all(known for *_, known in out)


@needs_node
def test_the_same_identifier_links_values_wherever_it_stands():
    out = module("pivots.js", RUN + "out = { ip: groups('10.12.4.17'), db: groups('/backup/'), who: groups('Pierre') };")
    kind, sort, key, values = out["ip"][0]
    assert (kind, sort, key) == ("id", "ip", "10.12.4.17")
    assert values == [SITE[0]["value"], SITE[3]["value"]]
    assert ["net", "", "10.12.4", ["10.12.4.30"]] in out["ip"]
    # A dump is named after the database of a connection string.
    assert out["db"][0][:3] == ["id", "account", "acme_prod"] and out["db"][0][3] == [SITE[3]["value"]]
    # A person, their mail address, and the comment that signs with their login.
    assert out["who"][0][3] == ["p.lefebvre@acme.example", SITE[9]["value"]]


@needs_node
def test_a_word_of_a_comment_links_only_when_it_names_somebody():
    out = module("pivots.js", RUN + "out = groups('sales@');")
    assert not any("Mirrored" in v for g in out if g[0] == "id" for v in g[3])


@needs_node
def test_the_other_groups_follow_the_table():
    out = module("pivots.js", RUN + "out = { doc: groups('/docs/report-2012'), field: groups('to:'), mail: groups('sales@'), own: groups('p.lefebvre') };")
    assert [g[:3] for g in out["doc"]] == [["shape", "", "/docs/report-#.xlsx"], ["folder", "", "/docs/"], ["page", "", "acme.example/debug.php"]]
    assert ["field", "form_action", "/cgi-bin/formmail.pl", ["subject:Hello"]] in out["field"]
    assert ["mail", "", "partner.example", ["info@partner.example"]] in out["mail"]
    # Every address of the site shares its domain: that says nothing.
    assert not any(g[0] == "mail" for g in out["own"])


@needs_node
def test_what_the_whole_site_carries_links_nothing_and_a_wide_group_says_so():
    out = module("pivots.js", """
      const F = Array.from({ length: 60 }, (_, i) => ({ category: 'assets', value: `/x/${i % 2 ? 'a' : 'b'}-${i}.js`, metadata: { note: 'theme_acme' } }));
      const ctx = { domain: 'a.example', notes: (f) => M.notes(f.metadata), pages: () => ['a.example/'], hosts: () => ['a.example'] }, ix = M.index(F, ctx);
      out = [ix.by.size, M.inside(0, F, ix, ctx).map(g => [g.kind, g.idx.length, g.wide])];""")
    assert out == [0, [["folder", 59, True], ["shape", 29, False]]]


@needs_node
def test_an_identifier_seen_in_unrelated_categories_is_put_forward():
    out = module("pivots.js", RUN + "out = M.crossings(ix).map(g => [g.say, g.cats]);")
    assert out[0][0] == "10.12.4.17"
    assert "acme_prod" in [k for k, _ in out]
    # A form and its two fields are one category: nothing crosses.
    assert not any("formmail" in k for k, _ in out)


@needs_node
def test_everything_noted_is_flattened_with_its_name():
    out = module("pivots.js", """out = M.notes({ alg: 'HS256', claims: { sub: 'svc', roles: ['a', 'b'], deep: { x: { y: { z: 1 } } } }, on: true, off: false, none: null,
      list: [{ k: 1 }, { k: 2 }], first_seen: '2012-01' }, new Set(['first_seen'])).map(n => [n[0], n[1], n[2].length]);""")
    assert out == [["alg", "HS256", 1], ["claims.sub", "svc", 1], ["claims.roles", "a, b", 2], ["on", "true", 1], ["list.k", "1, 2", 2]]


KEY = "sk_live_" + "FAKEfake0000" * 2
NEVER = [
    _f("api_keys", KEY, tier="secret", type="Stripe"),
    _f("api_keys", "AKIAFAKEFAKE0000FAKE", type="AWS"),                      # no nature noted: secret until said otherwise
    _f("jwt_tokens", "eyJhbGciOiJIUzI1NiJ9.eyJzdWIi...", token="eyJhbGciOiJIUzI1NiJ9.eyJzdWIi..."),
    _f("connection_strings", "mysql://acme_app:****@10.12.4.17/acme"),
    _f("source_code_leaks", "php: $db_pass = '****'"),
    _f("bank_details", "FR7612345678901234567890123"),
    _f("html_comments", "TODO remove admin password changeme"),
    _f("html_comments", "db host is 10.12.4.17"),
    _f("hidden_fields", "csrf:0011223344556677"),
    # A secret in a place that is not one of its own.
    _f("endpoints", "/api/export?token=0011223344556677"),
    _f("outgoing_links", "https://hooks.example/x", domain="hooks.example", url="https://hooks.example/x"),
    _f("assets", f"/js/{KEY}/app.js"),
    _f("meta_info", f"The key of the shop is {KEY}", property="description"),
    _f("html_titles", "Webhook T0/B0/qwertyuiopasdfgh ready"),
]


@needs_node
def test_a_secret_never_leaves():
    out = module("pivots.js", f"""const F = {json.dumps(NEVER)};
      const secrets = M.secretsOf(F); secrets.add('qwertyuiopasdfgh');
      out = F.map(f => [f.category, f.value, M.outside(f, {{ domain: 'a.example', page: {{ host: 'a.example' }}, secrets }}).filter(l => l.nature !== 'target').map(l => decodeURIComponent(l.url))]);""")
    told = [url for *_, urls in out for url in urls]
    # Nothing but the host of a link and the name of a file.
    assert told and all("hooks.example" in u or '"app.js"' in u for u in told), told
    assert module("pivots.js", f"out = [...M.secretsOf({json.dumps(NEVER)})];") == [n["value"] for n in NEVER[:3]]


@needs_node
def test_a_public_key_can_be_looked_up_and_says_who_learns_it():
    out = module("pivots.js", f"""out = M.outside({json.dumps(_f('api_keys', 'AIzaSyFAKE_public_key', tier='public'))}, {{ domain: 'a.example' }}).map(l => [l.service, l.learns, l.nature]);""")
    assert out == [["publicwww", "string", "third"], ["ghcode", "string_account", "third"]]


@needs_node
def test_an_address_of_the_target_is_never_a_link():
    cases = [_f("subdomains", "staging.a.example"), _f("job_boards", "x", pivot_url="https://jobs.lever.co/acme"),
             _f("status_pages", "x", pivot_url="https://acme.statuspage.io/"), _f("cloud_buckets", "acme.s3.amazonaws.com", bucket="s3:acme"),
             _f("endpoints", "/admin"), _f("sitemaps_and_robots", "https://www.a.example/robots.txt"),
             # The table takes it for a public profile; the domain says otherwise.
             _f("social_profiles", "https://social.a.example/@acme", url="https://social.a.example/@acme")]
    out = module("pivots.js", f"""out = {json.dumps(cases)}.map(f => M.outside(f, {{ domain: 'a.example', page: {{ host: 'a.example' }} }}).filter(l => !/web\\.archive\\.org/.test(l.url)).map(l => [l.nature, l.url]));""")
    for case, links in zip(cases, out):
        mine = [u for n, u in links if n == "target"]
        assert mine, case
        assert not any(re.match(r"https?://([\w.-]*\.)?(a\.example|lever\.co|statuspage\.io|acme\.s3)", u) for n, u in links if n != "target"), links


@needs_node
def test_hostile_values_give_addresses_that_hold_them():
    bad = ['"><img src=x onerror=alert(1)>', "javascript:alert(1)", "%", "\ud800", "a.example/{v}{url}", "x' onclick='y", "//evil.example/\\@a.example"]
    out = module("pivots.js", f"""const V = {json.dumps(bad)}; out = [];
      for (const v of V) for (const c of Object.keys(M.TABLE)) {{
        const m = {{ url: v, pivot_url: v, host: v, domain: v, handle: v, owner: v, repo: v, slug: v, bucket: v, tenant_id: v, sample_url: v, cms: 'wordpress', kind: 'plugin', tier: 'public', type: 'btc' }};
        for (const l of M.outside({{ category: c, value: v, metadata: m }}, {{ domain: 'a.example', org: v, page: {{ host: 'a.example' }} }})) {{
          if (!/^https?:\\/\\//.test(l.url) || /[\\s"<>]/.test(l.url)) out.push([c, l.url]);
        }}
      }}""")
    assert out == []


@needs_node
def test_a_long_hostile_value_is_read_in_a_moment():
    out = module("pivots.js", """
      const long = ['a'.repeat(50000), 'a.'.repeat(25000), 'a-1'.repeat(16000), 'a_'.repeat(25000), '1'.repeat(50000), 'a@'.repeat(25000), 'x.sql'.repeat(10000) + 'x', '//a:'.repeat(12000)];
      const F = long.flatMap(v => ['html_comments', 'persons', 'emails', 'endpoints'].map(category => ({ category, value: v, metadata: { url: v, note: v, list: [v, v] } })));
      const ctx = { domain: 'a.example', notes: (f) => M.notes(f.metadata), pages: () => [], hosts: () => [] }, t = performance.now();
      const ix = M.index(F, ctx); F.forEach((f, i) => { M.inside(i, F, ix, ctx); M.outside(f, ctx); });
      out = performance.now() - t;""")
    assert out < 4000


def test_the_page_the_export_and_the_server_know_the_same_modules():
    index = (FRONTEND / "index.html").read_text(encoding="utf-8")
    assert tuple(re.findall(r'<script src="/([\w-]+\.js)"></script>', index)) == _JS_FILES
    html = build_standalone_html({"url_id": "x", "domain": "a.example", "results": {}})
    assert not re.findall(r'<script src="/', html)


@pytest.mark.anyio
async def test_each_module_is_served_like_the_page_script():
    from main import app
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        for name in _JS_FILES:
            r = await c.get("/" + name)
            assert r.status_code == 200 and r.headers["content-type"].startswith("text/javascript"), name
            assert r.headers["cache-control"] == "no-cache" and r.content == (FRONTEND / name).read_bytes(), name


@pytest.fixture
def anyio_backend():
    return "asyncio"


@needs_node
def test_a_secret_after_a_hash_or_written_twice_stays_in():
    """The answer of a sign-in stands after the "#", and an address given to a
    service often holds another one, encoded once more."""
    urls = ["https://w.example/cb#access_token=ya29.FAKEFAKE", "https://w.example/#api_key=FAKEFAKE",
            "https://w.example/?next=https%3A%2F%2Fa.example%2F%3Ftoken%3DFAKEFAKE", "https://w.example/?u=https%253A%252F%252Fa%253Fsecret%253DFAKE"]
    out = module("pivots.js", f"""out = {json.dumps(urls)}.map(u => ['iframe_sources', 'js_urls'].flatMap(c => M.outside({{ category: c, value: u, metadata: {{ url: u }} }}, {{ domain: 'a.example' }}))
      .filter(l => l.nature !== 'target').map(l => decodeURIComponent(l.url)).filter(u => /FAKE/.test(u)));""")
    assert out == [[]] * 4


@needs_node
def test_an_address_is_given_as_it_is_written():
    """A space written "%20" came out "%2520", which no archive holds, and the
    "#" of an address to copy or to open as "%23"."""
    out = module("pivots.js", """const go = (category, url) => M.outside({ category, value: url, metadata: { url } }, { domain: 'a.example' }).map(l => l.url);
      out = { doc: go('linked_documents', 'http://a.example/docs/rapport%20annuel.pdf'), app: go('endpoints', 'http://a.example/#/login'), old: go('social_profiles', 'https://twitter.example/#!/acme'),
              odd: go('endpoints', 'http://a.example/100%/x y') };""")
    assert "https://web.archive.org/web/*/http://a.example/docs/rapport%20annuel.pdf" in out["doc"] and "http://a.example/docs/rapport%20annuel.pdf" in out["doc"]
    assert out["app"] == ["https://web.archive.org/web/*/http://a.example/%23/login", "http://a.example/#/login"]
    assert out["old"][0] == "https://twitter.example/#!/acme"
    assert out["odd"][1] == "http://a.example/100%25/x%20y"
