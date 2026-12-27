"""Pivots (frontend/pivots.js): what links two findings, where a value can be
looked up, and what must never leave the report."""
import json
import re

import pytest
from httpx import ASGITransport, AsyncClient

from services.extractor import registry
from services.html_export import _JS_FILES, build_standalone_html
from tests.node_page import FRONTEND, module, needs_node, page
from tests.test_value_index_derived import OAUTH, VECTORS
from tests.test_value_index_derived import _derived as server_keys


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
    assert out["db"][0][:3] == ["id", "ident", "acme_prod"] and out["db"][0][3] == [SITE[3]["value"]]
    # A person, their mail address, and the comment that signs with their login.
    assert out["who"][0][3] == ["p.lefebvre@acme.example", SITE[9]["value"]]


@needs_node
def test_an_identifier_is_not_said_to_be_more_than_it_is():
    """A name in snake_case is a variable or a cookie, the beginning of an
    e-mail address no host, an encoded "/" no part of a name, and what the
    page or the extractor notes of itself links nothing."""
    cases = [
        _f("meta_info", "cookie never_ok"),
        _f("meta_info", "Write to jean.paul.martin@acme.example"),
        _f("assets", "/x.css", url="https://fonts.example/css?family=Roboto:400%2C100italic&from=%2Fatelier-1234"),
        _f("linked_documents", "/robots.txt", copy_url="https://web.archive.org/web/2020/https://a.example/robots.txt"),
        _f("cms_components", "wordpress plugin hello-elementor-child", slug="hello-elementor-child"),
        dict(_f("http_headers", "x_cache: MISS from 123456"), metadata={"type": "x_cache", "header": "x-cache", "value": "MISS from 123456"}),
        _f("outgoing_links", "https://b.example/?utm_source=news"),
    ]
    out = module("pivots.js", f"""const ctx = {{ domain: 'a.example', notes: (f) => M.notes(f.metadata) }};
      out = {json.dumps(cases)}.map(f => [...M.idsOf(f, ctx)].map(([k, x]) => [k, x.kind]));""")
    assert out == [[["never_ok", "ident"]], [["jean.paul.martin@acme.example", "email"]], [["fonts.example", "host"], ["atelier-1234", "ident"]],
                   [], [], [], [["b.example", "host"]]]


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
    # A password has no word to tell it by.
    _f("html_comments", "root:Zq8xTr29! (prod)"),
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


# --- what an identifier says of whom it belongs to ----------------------------------

@needs_node
def test_the_page_and_the_server_read_the_same_owner_in_an_identifier():
    """tests/derived_vectors.json, read by both: the same keys, and none for the decoys."""
    fs = [{"category": v["category"], "value": str(v["item"].get("value", "")), "metadata": v["item"]} for v in VECTORS]
    ours = module("pivots.js", f"out = {json.dumps(fs)}.map(f => M.derived(f).map(k => k.slice(0, 2)));")
    assert ours == [server_keys(v["category"], v["item"]) for v in VECTORS] == [v["keys"] for v in VECTORS]


def _item(category, first="2016-04", last="2019-11", **item):
    return {"category": category, "value": item["value"], "first_seen": first, "last_seen": last, "metadata": item}


DSN = "https://{}@o447951.ingest.sentry.io/{}"
OWNED = [
    # The number of the project, bare, and read first: it joins the project's group.
    _item("endpoints", value="/v1/projects/604213987755/messages:send"),
    _item("api_keys", type="Google_OAuth_Client", tier="public", value=OAUTH),
    _item("baas_configs", service="firebase_app_id", value="firebase_app_id:1:604213987755:web:5c2e9a7b14d36f08e1a2",
          resource_id="1:604213987755:web:5c2e9a7b14d36f08e1a2"),
    # Another project: of no group.
    _item("baas_configs", service="firebase_sender", value="firebase_sender:918274650312", resource_id="918274650312"),
    _item("api_keys", type="Sentry_DSN", tier="public", value=DSN.format("3f9a1c7e5b2d4086a9e1f3c5b7d90246", "4504123")),
    _item("api_keys", type="Sentry_DSN", tier="public", value=DSN.format("8d2b6f0a4c9e1735b3a7d5f9e2c4a6b8", "5512210")),
    _item("api_keys", type="Slack_Webhook", tier="secret", value="hooks.slack" ".com/services/T04QZ7K2M/B05H3N8VR1/pX9dK2mQ7vL4sT8wZ1nB6cYe"),
    _item("api_keys", type="Slack_Webhook", tier="secret", value="hooks.slack" ".com/services/T04QZ7K2M/B07K1W4XQ9/Rm3sV8nC2xZ6qL9tY4wB1pDk"),
    # One bot, its token made again.
    _item("api_keys", type="Telegram_Bot", tier="secret", value="6042139877:" "AAFq7Z2xK9mP4vR1sT8wY3nB6cD0eG5hJ2k"),
    _item("api_keys", type="Telegram_Bot", tier="secret", value="6042139877:" "AAG3mN8vQ1xZ5kR7tY2wB9cD4eF6hJ0sLpU"),
]


@needs_node
def test_the_same_project_or_account_links_its_identifiers_under_its_name():
    out = module("pivots.js", f"""const F = {json.dumps(OWNED)};
      const ctx = {{ domain: 'a.example', notes: (f) => M.notes(f.metadata), pages: () => [], hosts: () => [] }}, ix = M.index(F, ctx);
      out = F.map((f, i) => M.inside(i, F, ix, ctx).filter(g => g.kind === 'id').map(g => [g.sort, g.key, g.idx]));""")
    assert out[1] == [["gcp_project", "604213987755", [0, 2]]] and out[2] == [["gcp_project", "604213987755", [0, 1]]]
    assert out[0][0] == ["gcp_project", "604213987755", [1, 2]]
    assert out[3] == []
    assert out[4][0] == ["sentry_org", "o447951", [5]]
    # The host every webhook has links them too: the workspace is named first, and once.
    assert out[6] == [["slack_team", "T04QZ7K2M", [7]]]
    assert out[8] == [["telegram_bot", "6042139877", [9]]]


@needs_node
@pytest.mark.parametrize("lang,said", [("fr", ["Projet Google", "Organisation Sentry", "Espace Slack", "Bot Telegram"]),
                                       ("en", ["Google project", "Sentry organisation", "Slack workspace", "Telegram bot"])])
def test_the_detail_names_the_project_or_the_account(lang, said):
    results = {}
    for f in OWNED:
        results.setdefault(f["category"], []).append({**f["metadata"], "first_seen": f["first_seen"], "last_seen": f["last_seen"]})
    job = {"url_id": "p1", "domain": "a.example", "status": "completed", "created_at": "2026-12-22T03:00:00", "completed_at": "2026-12-22T03:02:00",
           "meta": {"snapshots_analyzed": 1, "pages_scraped": 1}, "results": results}
    body = """out = [OAUTH, DSN, HOOK, BOT].map(v => { page.run(`openFindingDrawer(_r2.findings.find(f => f.value === ${JSON.stringify(v)}).id)`);
      const html = page.el('fd-body').innerHTML, at = html.indexOf('class="fd-gs"'); return html.slice(at, html.indexOf('</ul>', at)); });
      page.win.__q = 'id:=604213987755'; page.run('report2State.filter = __q'); out.push(page.run('_r2List().rows.map(f => f.category).sort()'));"""
    for name, value in (("OAUTH", OAUTH), ("DSN", OWNED[4]["value"]), ("HOOK", OWNED[6]["value"]), ("BOT", OWNED[8]["value"])):
        body = f"const {name} = {json.dumps(value)};\n" + body
    *out, listed = page(body, job, lang)
    # The filter of the group lists the client, the config and the address that has the number.
    assert listed == ["api_keys", "baas_configs", "endpoints"]
    for html, name, key in zip(out, said, ["604213987755", "o447951", "T04QZ7K2M", "6042139877"]):
        first = re.search(r'<span class="fd-gl">(.*?)</span><code class="fd-gk"[^>]*>(.*?)</code>', html)
        assert first and first.groups() == (name, key), html[:400]


@needs_node
def test_an_address_off_the_main_host_keeps_its_host():
    """A file found on a subdomain is written after its host, and a tenant of
    an identity provider is named by the host the page linked to."""
    cases = [_f("sensitive_paths", "intranet.a.example/backup/db.sql.gz", host="intranet.a.example", kind="db_dump"),
             _f("endpoints", "/phpmyadmin", host="intranet.a.example"),
             _f("auth_providers", "auth0:acme-corp", platform="auth0", tenant="acme-corp", host="acme-corp.eu.idp.example"),
             # Saved before the host was noted: no address rather than a wrong one.
             _f("auth_providers", "auth0:acme-corp", platform="auth0", tenant="acme-corp")]
    out = module("pivots.js", f"""out = {json.dumps(cases)}.map(f => M.outside(f, {{ domain: 'a.example', page: {{ host: 'www.a.example' }} }}).map(l => l.url));""")
    assert out[0] == ["https://web.archive.org/web/*/http://intranet.a.example/backup/db.sql.gz", "http://intranet.a.example/backup/db.sql.gz"]
    assert out[1] == ["https://web.archive.org/web/*/http://intranet.a.example/phpmyadmin", "http://intranet.a.example/phpmyadmin"]
    assert out[2] == ["https://web.archive.org/web/*/acme-corp.eu.idp.example/*"]
    assert out[3] == []


@needs_node
def test_what_a_service_learns_is_what_it_is_sent():
    """A person's name sent to the register of companies is not a company, a
    GitHub account is a profile, and a phone number is no account name."""
    cases = [_f("persons", "Jeanne Martin"), _f("addresses", "1 rue X", street="1 rue X", postal_code="75001"), _f("usernames", "jmartin"),
             _f("messaging_handles", "whatsapp:33612345678", platform="whatsapp", handle="33612345678", kind="phone"),
             _f("messaging_handles", "telegram:jmartin", platform="telegram", handle="jmartin", kind="username")]
    out = module("pivots.js", f"""out = {{ links: {json.dumps(cases)}.map(f => M.outside(f, {{ domain: 'a.example' }}).map(l => [l.service, l.learns])),
      learns: [...new Set(Object.values(M.SERVICES).map(s => s[1]))] }};""")
    links = out["links"]
    assert ["annuaire_nom", "name_state"] in links[0] and ["linkedin", "name_account"] in links[0]
    assert ["annuaire_lieu", "place_state"] in links[1]
    assert ["ghuser", "profile"] in links[2]
    assert not any(s == "whatsmyname" for s, _ in links[3]) and ["whatsmyname", "handle"] in links[4]
    # Said in both languages.
    app = (FRONTEND / "app.js").read_text(encoding="utf-8")
    assert all(app.count(f"'pv.l.{k}':") == 2 for k in out["learns"]), [k for k in out["learns"] if app.count(f"'pv.l.{k}':") != 2]


@needs_node
def test_neither_a_share_link_nor_an_ordinary_header_is_looked_up():
    """The identifier of a share opens it, a header set everywhere teaches
    nothing, and NVD knows a version, not the suffix of its package."""
    cases = [_f("paste_and_file_hosting", "nextcloud:cloud.a.example/index.php/s/AbCdEfGhIjKlMnO", service="nextcloud", id="cloud.a.example/index.php/s/AbCdEfGhIjKlMnO"),
             _f("paste_and_file_hosting", "pastebin:AbCdEfGh", service="pastebin", id="AbCdEfGh")]
    cases += [dict(_f("http_headers", f"{t}: {v}"), metadata={"type": t, "header": h, "value": v}) for t, h, v in [
        ("x_frame", "x-frame-options", "SAMEORIGIN"), ("x_content_type", "x-content-type-options", "nosniff"), ("x_cache", "x-cache", "MISS from 123456"),
        ("x_frame", "x-frame-options", "ALLOW-FROM https://partner.example"), ("x_powered_by", "x-powered-by", "PHP/7.0.33-0+deb9u1")]]
    out = module("pivots.js", f"""out = {json.dumps(cases)}.map(f => M.outside(f, {{ domain: 'a.example' }}).map(l => [l.service, decodeURIComponent(l.url)]));""")
    assert out[0] == [] and out[1] == [["web", 'https://duckduckgo.com/?q="AbCdEfGh"']]
    assert out[2] == out[3] == out[4] == []
    assert [s for s, _ in out[5]] == ["shodan"]
    assert out[6] == [["nvd", "https://nvd.nist.gov/vuln/search/results?query=PHP 7.0.33"]]
