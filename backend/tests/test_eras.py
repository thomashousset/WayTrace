"""The eras of a site (frontend/eras.js): where its ground changed, and that a
tool added or a version brought up to date does not make one."""
import json
import random

import pytest

from tests.node_page import module, needs_node, page

A, Z = (2008, 1), (2024, 12)


def _m(ym):
    return ym[0] * 12 + ym[1] - 1


def _ym(m):
    return f"{m // 12:04d}-{m % 12 + 1:02d}"


def _site(rules, per_year=12, hole=None, first=A, last=Z):
    """A site read page after page: rules are (category, fields, from, to, share
    of the pages); what comes back is what a scan would have noted of it."""
    rnd = random.Random(7)
    pages = [m for m in range(_m(first), _m(last) + 1) if rnd.random() < per_year / 12 and not (hole and _m(hole[0]) <= m <= _m(hole[1]))]
    findings, years = [], {}
    for category, fields, a, b, share in rules:
        seen = [m for m in pages if _m(a) <= m <= _m(b) and rnd.random() < share]
        if seen:
            findings.append({"category": category, "value": json.dumps(fields), "first_seen": _ym(min(seen)), "last_seen": _ym(max(seen)), "occurrences": len(seen), "metadata": fields})
    for m in pages:
        years[m // 12] = years.get(m // 12, 0) + 7
    return findings, {"pages_scraped": len(pages), "urls": {"years": [{"year": str(y), "captures": n} for y, n in years.items()]}}


def gen(name, a=A, b=Z, share=.95):
    return ("meta_info", {"property": "generator", "content": name}, a, b, share)


def server(value, a=A, b=Z, share=.95):
    return ("http_headers", {"type": "server", "value": value}, a, b, share)


def host(name, a=A, b=Z, share=.95):
    return ("hosting", {"provider": name}, a, b, share)


def tracker(ident, a=A, b=Z):
    return ("analytics_trackers", {"type": "GA", "id": ident}, a, b, .95)


def title(text, a=A, b=Z):
    return ("html_titles", {"property": "title", "content": text}, a, b, .95)


def icon(path, a=A, b=Z):
    return ("favicons", {"type": "favicon", "url": "http://www.site.example" + path}, a, b, .95)


CUT = {
    "a move over six months": ([gen("Joomla 1.5", b=(2015, 2)), gen("WordPress 4.1", a=(2015, 3)), server("Apache/2.2", b=(2015, 5)), server("nginx/1.8", a=(2015, 6)),
                                tracker("UA-1", b=(2015, 8)), tracker("UA-2", a=(2015, 9))], {}, [("Joomla, Apache 2.2", 2008), ("WordPress, nginx 1.8", 2015)]),
    "another host, the same engine": ([gen("WordPress 4"), server("Apache/2.2", b=(2016, 4)), server("cloudflare", a=(2016, 5)), host("OVH", b=(2016, 4)), host("Cloudflare", a=(2016, 5))], {},
                                      [("WordPress, OVH", 2008), ("WordPress, Cloudflare", 2016)]),
    "a domain bought by somebody else": ([gen("WordPress 4", b=(2013, 1)), gen("WordPress 5", a=(2015, 1)), server("Apache/2.2"), title("Dupont Carpentry", b=(2013, 1)), title("Online casino", a=(2015, 1)),
                                          tracker("UA-1", b=(2013, 1)), tracker("UA-9", a=(2015, 1)), icon("/a.ico", b=(2013, 1)), icon("/b.ico", a=(2015, 1))], {"hole": ((2013, 2), (2014, 12))},
                                         [("Dupont Carpentry, WordPress, Apache 2.2", 2008), ("Online casino, WordPress, Apache 2.2", 2015)]),
}
WHOLE = {
    "ten tools added": [gen("Drupal 7"), server("Apache/2.4")] + [("support_chat", {"vendor": f"t{i}", "label": f"Tool {i}"}, (2010 + i, 1), Z, .95) for i in range(10)],
    "PHP and Apache brought up to date": [gen("WordPress 4"), server("Apache/2.2", b=(2017, 1)), server("Apache/2.4", a=(2017, 2)),
                                          *[("http_headers", {"type": "x_powered_by", "value": f"PHP/{v}"}, a, b, .95) for v, a, b in (("5.4", A, (2013, 1)), ("5.6", (2013, 2), (2017, 1)), ("7.4", (2017, 2), Z))]],
    "a shop and a blog on other grounds": [gen("Drupal 7"), server("Apache/2.4", share=.7), gen("Shopify", (2012, 1), (2018, 1), .12), host("Shopify", (2012, 1), (2018, 1), .12), gen("Ghost 2.1", a=(2016, 1), share=.15)],
    "a new front page only": [gen("WordPress 4"), server("Apache/2.4"), title("Before", b=(2014, 1)), title("After", a=(2014, 2)), icon("/a.ico", b=(2014, 1)), icon("/b.ico", a=(2014, 2))],
    "two servers in turn": [gen("WordPress 4"), server("Apache/2.4", share=.5), server("nginx/1.18", share=.5)],
    # A version brought up to date as something else changes beside it.
    "PHP brought up to date, the title retouched": [gen("WordPress 4"), title("Dupont", b=(2017, 1)), title("Dupont & sons", a=(2017, 2)),
                                                    *[("http_headers", {"type": "x_powered_by", "value": f"PHP/{v}"}, a, b, .95) for v, a, b in (("5.6", A, (2017, 1)), ("7.4", (2017, 2), Z))]],
    "nginx brought up to date, another tracker": [gen("WordPress 4"), server("nginx/1.14", b=(2022, 3)), server("nginx/1.18", a=(2022, 4)), tracker("UA-1", b=(2022, 5)), tracker("G-1", a=(2022, 6))],
    "nginx brought up to date, another chat": [gen("WordPress 4"), server("nginx/1.14", b=(2019, 3)), server("nginx/1.18", a=(2019, 4)),
                                               ("support_chat", {"vendor": "crisp", "label": "Crisp"}, A, (2019, 5), .95), ("support_chat", {"vendor": "tawk", "label": "Tawk"}, (2019, 6), Z, .95)],
    "Apache brought up to date, another icon": [gen("WordPress 4"), server("Apache/2.2", b=(2016, 3)), server("Apache/2.4", a=(2016, 4)), icon("/a.ico", b=(2016, 4)), icon("/b.ico", a=(2016, 5))],
}


def _eras(findings, meta):
    return module("eras.js", f"out = M.of({json.dumps(findings)}, {{ domain: 'site.example', meta: {json.dumps(meta)}, page: () => 'site.example/' }});")


@needs_node
@pytest.mark.parametrize("name", CUT)
def test_the_history_is_cut_where_the_ground_changed(name):
    rules, how, want = CUT[name]
    eras = _eras(*_site(rules, **how))
    assert [e["name"] for e in eras] == [n for n, _ in want]
    assert all(abs(e["from"] // 12 - y) <= 1 for e, (_, y) in zip(eras, want))
    assert all(a["to"] < b["from"] for a, b in zip(eras, eras[1:]))


@needs_node
@pytest.mark.parametrize("name", WHOLE)
def test_what_changes_nothing_of_the_ground_cuts_nothing(name):
    assert _eras(*_site(WHOLE[name])) == []


@needs_node
def test_nothing_to_cut_gives_nothing():
    out = module("eras.js", """out = [M.of([], {}), M.of([{ category: 'meta_info', value: 'x', metadata: null }], {}),
      M.of([{ category: 'meta_info', first_seen: '2020-01', last_seen: '2020-01', metadata: { property: 'generator', content: 'Hugo' } }], { meta: null })];""")
    assert out == [[], [], []]


@needs_node
def test_a_hostile_report_is_read_in_a_moment():
    out = module("eras.js", """const F = []; const ym = (i) => `${2005 + i % 20}-${String(1 + i % 12).padStart(2, '0')}`;
      for (let i = 0; i < 8000; i++) F.push({ category: ['meta_info', 'http_headers', 'hosting', 'support_chat'][i % 4], value: 'x', first_seen: ym(i), last_seen: ym(i + 30), occurrences: 5,
        metadata: { property: 'generator', content: 'WordPress' + ' '.repeat(3000) + i, type: 'server', value: 'S' + i, provider: 'P' + i, label: 'T' + i } });
      const t = performance.now(); M.of(F, { domain: 'a.example', meta: { pages_scraped: 100 } }); out = performance.now() - t;""")
    assert out < 1500


def _job(names=("WordPress", "Next.js")):
    a, b = names
    late = {"first_seen": "2017-02", "last_seen": "2025-06", "occurrences": 90}
    early = {"first_seen": "2010-01", "last_seen": "2016-12", "occurrences": 90}
    return {"url_id": "e1", "domain": "site.example", "status": "completed", "created_at": "2026-12-22T03:00:00", "completed_at": "2026-12-22T03:02:00", "meta": {"pages_scraped": 200},
            "results": {"meta_info": [{"property": "generator", "content": a, **early}, {"property": "generator", "content": b, **late}],
                        "hosting": [{"provider": "OVH", **early}, {"provider": "AWS", **late}]}}


@needs_node
def test_the_strata_name_the_eras_and_each_is_a_filter():
    out = page("""const box = page.el('r2-strata'); out.html = box.innerHTML; const eras = page.run('_r2Eras()'); out.names = eras.map(e => e.name);
      page.run('report2SetPeriod(2017, 2025)'); out.on = box.innerHTML; page.run("LANG = 'fr'; _r2Strata = { of: null, key: null }; report2Render()"); out.fr = box.innerHTML;""", _job())
    assert out["names"] == ["WordPress, OVH", "Next.js, AWS"]
    assert out["html"].count('class="st-cut"') == 1 and out["html"].count('data-era="') == 2
    assert 'aria-label="WordPress, OVH: from January 2010 to December 2016. Show only what was on record then"' in out["html"]
    assert out["on"].count('aria-pressed="true"') == 1
    assert "de janvier 2010 à décembre 2016" in out["fr"]


@needs_node
def test_a_name_written_by_the_site_is_escaped():
    job = _job(('WordPress"><img src=x onerror=alert(1)>', "Next.js"))
    out = page("out = page.el('r2-strata').innerHTML;", job)
    assert "&lt;img" in out and "<img" not in out
