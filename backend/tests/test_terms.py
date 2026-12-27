"""The watched terms (frontend/terms.js): how a list is read, kept and compared,
and that a term has the normal form the server gives a finding
(services/value_keys.py)."""
import json

import pytest

from services import value_keys
from tests.node_page import module, needs_node


def _found(terms, text):
    """[[term, what is written there]] in *text*."""
    return module("terms.js", f"""const terms = {json.dumps(terms)}, text = {json.dumps(text)}; out = [];
      M.compile([{{ name: '', terms }}]).scan(text, (i, a, b) => out.push([terms[i], text.slice(a, b)]));""")


@needs_node
def test_a_term_has_the_keys_the_server_gives():
    texts = ["01 99 00 12 34", "+33199001234", "0033 1 99 00 12 34", "0800 123 456", "+32 2 555 01 23", "0711 555010", "+330478316429", "123 456 782", "12345678200010", "FR 11 123 456 782",
             "UA-3812345-9", "https://www.x.com/acme_ind/", "twitter.com/@acme_ind", "https://www.linkedin.com/in/jeanne-martin", "https://acme.example/", "10.12.4.17",
             "ABCD EF01 2345 6789 ABCD EF01 2345 6789 ABCD EF01", "0x52908400098527886E0F7030069857D2E4169EE7", "jane@acme.example", "Jeanne Martin", "Straße 12", "é", ""]
    texts += ["RCS Lyon 123 456 782", "ca-pub-1234567890123456", "Acme Industries SAS", "12, rue des Forges, 69007, Lyon",
              "https://github.com/acme-team/site", "https://fr.linkedin.com/company/acme-ind?locale=fr_FR", "https://acme.github.io/site"]
    ours = module("terms.js", f"out = {json.dumps(texts)}.map(x => M.keys(x).filter(k => k[0] !== 'bank'));")
    for text, keys in zip(texts, ours):
        theirs = {k for k in value_keys.wanted(text).exact if k[0] != "secret"}
        assert {tuple(k) for k in keys} == theirs, text
    names = ["Acme Industries S.A.S.", "SARL Dupont & Fils", "Été Voyages GmbH", "The Acme Company Ltd."]
    ours = module("terms.js", f"out = {json.dumps(names)}.map(x => M.keys(x).find(k => k[0] === 'organization'));")
    assert [tuple(k) for k in ours] == [next(iter(value_keys._organization({"name": n}))) for n in names]
    iban = "FR76 3000 1007 9412 3456 7890 185"
    assert ["bank", next(iter(value_keys._bank({"kind": "iban", "value": iban})))[1]] in module("terms.js", f"out = M.keys({json.dumps(iban)});")
    words = ["  Société   Générale ", "ÅNGSTRÖM", "İstanbul", "ﬁchier"]
    assert module("terms.js", f"out = {json.dumps(words)}.map(M.fold);") == [value_keys.fold(w) for w in words]


@needs_node
@pytest.mark.parametrize("term,text,found", [
    ("ann", "annual Ann, joann ann_x", ["Ann", "ann"]),
    ("Société Générale", "SOCIETE GENERALE, societe-generale; sociétés générales", ["SOCIETE GENERALE", "societe-generale"]),
    # A name in either order, over a line break, never over another word.
    ("Jeanne Martin", "MARTIN, Jéanne. jeanne\nmartin. Jeanne A. Martin. Jeannette Martin", ["MARTIN, Jéanne", "jeanne\nmartin"]),
    ("Jean de La Tour", "de La Tour Jean; Jean de Tour", ["de La Tour Jean"]),
    ("O'Neil", "Mr O’Neil", ["O’Neil"]),
    # Numbers, however they are grouped, and never a part of a longer one.
    ("+33 1 99 00 12 34", "01.99.00.12.34, 0199001234 ; (01) 99-00-12-34 x 0033199001234", ["01.99.00.12.34", "0199001234", "(01) 99-00-12-34", "0033199001234"]),
    ("+33 (0)1 99 00 12 34", "tel:+33199001234 +33 (0)1 99 00 12 34", ["+33199001234", "+33 (0)1 99 00 12 34"]),
    ("0199001234", "0199001234567 9901990012 34 2012 01 99 00 12 34", ["01 99 00 12 34"]),
    ("123 456 782", "SIREN 123456782, SIRET 123 456 782 00010, 123.456.782", ["123456782", "123 456 782", "123.456.782"]),
    # A domain in its subdomains and its e-mails, not in a longer domain.
    ("acme.example", "mail.acme.example x@acme.example https://www.ACME.example/a. notacme.example my-acme.example acme.example.org acme.example-shop.org", ["acme.example", "acme.example", "ACME.example"]),
    ("https://www.acme.example/", "acme.example", ["acme.example"]),
    ("société.example", "société.example societe.example xn--socit-esab.example", ["société.example", "xn--socit-esab.example"]),
    ("jane@acme.example", "mailto:Jane@Acme.example?x x.jane@acme.example jane@acme.example.org", ["Jane@Acme.example"]),
    ("https://linkedin.com/in/jane-doe/", "www.linkedin.com/in/jane-doe?x linkedin.com/in/jane-doerr", ["linkedin.com/in/jane-doe"]),
    ("UA-3812345-1", "UA-3812345-9 UA-38123450-1", ["UA-3812345"]),
    ("FR7630001007941234567890185", "FR76 3000 1007 9412 3456 7890 185", ["FR76 3000 1007 9412 3456 7890 185"]),
    ("acme_app", "acme_app_prod acme-app", ["acme_app"]),
    ("東京電力", "本社は東京電力です", ["東京電力"]),
    ("a|b(c)+*", "a|b(c)", ["a|b(c"]),
])
def test_a_term_is_found_as_a_whole_however_it_is_written(term, text, found):
    assert [x[1] for x in _found([term], text)] == found


@needs_node
def test_what_was_pasted_is_read_line_by_line_and_by_case():
    out = module("terms.js", """const l = M.blank();
      out.said = M.read(l, '\\ufeffjane@acme.example\\r\\n\\r\\nMartin, Jeanne; "01 99 00 12 34"\\tab\\n# Affaire Forges\\nacme.example\\nACME.example\\n' + 'x'.repeat(201), 'Une');
      out.groups = l.groups; out.kinds = ['jane@acme.example', '01 99 00 12 34', 'acme.example', 'jean.dupont', 'dump.sql', '10.1.2.3', 'Jeanne Martin', '12 rue des Forges', 'x.com/acme', 'acme'].map(M.kind);""".replace("out.said", "out = {}; out.said", 1))
    assert out["said"] == {"added": 4, "had": 1, "short": 1, "long": 1, "full": 0, "searches": 0}
    assert out["groups"] == [{"name": "Une", "on": True, "terms": ["jane@acme.example", "Martin, Jeanne", "01 99 00 12 34"]},
                             {"name": "Affaire Forges", "on": True, "terms": ["acme.example"]}]
    assert out["kinds"] == ["email", "number", "domain", "id", "id", "id", "name", "phrase", "url", "word"]


@needs_node
def test_a_list_goes_out_to_a_file_and_comes_back_whole():
    out = module("terms.js", """const l = M.blank(); M.add(l, 'A', ['jane', 'acme.example']); M.add(l, '', ['paul']); l.groups[0].on = false;
      M.keepSearch(l, 'Leaks', 'level:leak -gmail'); const file = M.write(l), back = M.blank();
      out = { said: M.read(back, file, 'ignored'), same: JSON.stringify(back) === JSON.stringify(l), again: M.read(back, file), n: M.count(back),
        bad: ['{"a":1}', '[1]', '{', 'a\\u0000b'].map(x => M.read(M.blank(), x)) };""")
    assert out["same"] and out["said"]["added"] == 3 and out["said"]["searches"] == 1
    assert out["again"]["had"] == 3 and out["n"] == 3 and out["bad"] == [None] * 4


@needs_node
def test_a_storage_that_is_damaged_full_or_refused_never_stops_the_page():
    out = module("terms.js", """const store = (v, more) => { const m = { v }; return { getItem: () => m.v, setItem: (k, x) => { m.v = x; }, removeItem: () => { m.v = null; }, ...more, m }; };
      const no = () => { throw new Error('no'); }; out = {};
      for (const [name, raw] of Object.entries({ empty: null, cut: '{"v":1,"groups":[{"na', number: '7', none: 'null', list: '[]', other: '{"v":9}', nulls: '{"v":1,"groups":[null,3,{"terms":7},{"name":{},"terms":["ok term",null,5,{}]}],"searches":[null,{"name":1}]}' })) {
        const s = store(raw), b = M.open(s); out[name] = [b.damaged, M.count(b.list()), s.m.v === raw]; }
      const full = store(null, { setItem: no }), b = M.open(full), l = M.blank(); M.add(l, '', ['jane']); out.full = [b.save(l), M.count(b.list())];
      const shut = M.open({ getItem: no, setItem: no, removeItem: no }); out.shut = [shut.damaged, M.count(shut.list()), shut.save(l), shut.clear()];
      const s = store(null), k = M.open(s); k.save(l); out.kept = M.count(M.open(s).list()); out.cleared = [k.clear(), s.m.v];""")
    assert out["empty"] == [False, 0, True] and out["nulls"] == [False, 1, True]
    for name in ("cut", "number", "none", "list", "other"):
        assert out[name] == [True, 0, True], name
    assert out["full"] == [False, 0] and out["shut"] == [False, 0, False, False] and out["kept"] == 1 and out["cleared"] == [True, None]


@needs_node
def test_the_list_has_limits_and_says_what_it_left_out():
    out = module("terms.js", """const l = M.blank(), many = Array.from({ length: 5010 }, (_, i) => 'term' + i); out = { said: M.add(l, 'A', many), n: M.count(l) };
      const g = M.blank(); for (let i = 0; i < 205; i++) M.add(g, 'case ' + i, ['term']); out.groups = g.groups.length;
      M.rename(g, 'case 1', 'case 0'); out.merged = [g.groups.length, g.groups[0].terms.length]; M.rename(g, 'case 2', 'New'); out.named = g.groups[1].name;
      const proto = M.compile([{ name: '__proto__', terms: ['constructor', '__proto__', 'toString'] }]), hits = []; proto.scan('constructor tostring __proto__', i => hits.push(proto.terms[i].text)); out.hits = hits;""")
    assert out["said"]["added"] == out["n"] == 5000 and out["said"]["full"] == 10
    assert out["groups"] == 200 and out["merged"] == [199, 1] and out["named"] == "New"
    assert out["hits"] == ["constructor", "toString", "__proto__"]


@needs_node
def test_the_time_follows_the_text_and_not_the_number_of_terms():
    """Two thousand terms cost about what twenty do, and a text written to be
    slow (one word over and over, digits without end) costs no more."""
    out = module("terms.js", """const word = (n) => { let s = ''; for (let i = 0; i < 6; i++) { s += String.fromCharCode(97 + n % 26); n = n * 7 + 3; } return s + 'z'; };
      const make = (n) => M.compile([{ name: '', terms: Array.from({ length: n }, (_, i) => [word(i) + ' ' + word(i * 3), word(i) + '@acme.example', '+33 1 ' + (10 + i % 90) + ' 00 ' + (10 + (i >> 4) % 90) + ' 34', word(i) + '.example'][i % 4]) }]);
      const text = Array.from({ length: 150000 }, (_, i) => (i % 9 ? word(i) : String(i * 7919))).join(' '), few = make(20), many = make(2000);
      const time = (c, s) => { let best = 1e9; for (let i = 0; i < 3; i++) { const t = performance.now(); c.scan(s, () => {}); best = Math.min(best, performance.now() - t); } return best; };
      time(few, text); out = { few: time(few, text), many: time(many, text), digits: time(many, '1 '.repeat(600000)), run: time(many, '1'.repeat(1200000)), same: time(many, (word(0) + ' ').repeat(150000)) };""")
    assert out["many"] < 8 * out["few"] + 50, out
    assert max(out["digits"], out["run"], out["same"]) < 3000, out
