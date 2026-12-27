"""The cards (frontend/cards.js): what brings two findings together, and what
must not. A card that joins two people is worse than two cards."""
import json

import pytest

from services.extractor.highlights import _PERSONAL_EMAIL_DOMAINS, _ROLE_LOCAL_PARTS, _email_role
from tests.node_page import FRONTEND, module, needs_node

pytestmark = needs_node
D = "acme.example"


def _f(category, value, pages="1", first="2012-01", last="2014-01", /, **metadata):
    return {"category": category, "value": value, "first_seen": first, "last_seen": last, "metadata": {"pages": pages, **metadata}}


def _person(name, pages="1", **declared):
    return _f("persons", name, pages, context="json-ld:Person", **({"declared": declared} if declared else {}))


def _mail(address, *named, pages="1"):
    return _f("emails", address, pages, **({"named": list(named)} if named else {}))


def _build(findings, links=(), body=""):
    """The cards, by title: what is on them, what looks alike, what is linked."""
    return module("cards.js", f"""const P = require({json.dumps(str(FRONTEND / 'pivots.js'))}), F = {json.dumps(findings)};
      const notes = (f) => P.notes(f.metadata), ix = P.index(F, {{ notes, domain: '{D}' }}), print = (i) => 'f' + i;
      let links = {json.dumps(list(links))}, r;
      const build = () => (r = M.build(F, ix, {{ notes, domain: '{D}', links, print }}));
      const at = (v) => F.findIndex(f => f.value === v), card = (v) => r.of.get(at(v));
      const keep = (list) => {{ for (const [a, b, x] of list) {{ links = links.filter(l => !(l.includes(a) && l.includes(b))); if (x) links.push([a, b, x]); }} build(); }};
      const show = () => r.list.map(c => ({{ title: c.title, kind: c.kind, on: c.members.map(m => F[m.i].value), why: c.members.slice(1).map(m => m.how + ':' + m.why),
        leaves: c.leaves.map(m => F[m.i].value), like: c.like.map(k => k.card.title), others: c.like.map(k => k.others.map(o => o.title)), links: c.links.map(k => k.why + ' ' + k.card.title), apart: c.apart.map(a => F[a.i].value),
        captures: c.captures, first: c.first, last: c.last, addresses: c.addresses, many: c.many.length, wide: c.wide.length }}));
      build(); {body or 'out = show();'}""")


def _by(cards):
    return {c["title"]: c for c in cards}


# --- what brings together -----------------------------------------------------

def test_the_word_of_a_page_brings_an_address_to_a_name():
    cards = _by(_build([_person("Pierre Lefebvre", "1-3", email=["p.lefebvre@acme.example"], url=["https://x.com/plefebvre", "https://acme.example/author/plef/"]),
                        _mail("p.lefebvre@acme.example", pages="2-9"), _mail("pierre@home.example", "Pierre Lefebvre"),
                        _f("social_profiles", "https://twitter.com/plefebvre", platform="twitter", handle="plefebvre", url="https://twitter.com/plefebvre"),
                        _f("usernames", "plef", source="wp_author")]))
    card = cards["Pierre Lefebvre"]
    assert sorted(card["on"][1:]) == ["https://twitter.com/plefebvre", "p.lefebvre@acme.example", "pierre@home.example", "plef"]
    assert set(card["why"]) == {"declared:data", "declared:link"}
    assert card["captures"] == 9 and len(cards) == 1


def test_a_name_that_looks_alike_is_shown_and_never_joins():
    cards = _by(_build([_person("Pierre Lefebvre"), _mail("p.lefebvre@acme.example"), _f("usernames", "plefebvre"), _f("html_comments", "Mirrored by plefebvre")]))
    assert cards["Pierre Lefebvre"]["on"] == ["Pierre Lefebvre"]
    assert sorted(cards["Pierre Lefebvre"]["like"]) == ["p.lefebvre@acme.example", "plefebvre"]
    # The comment writes the login itself, letter for letter: it cites it, not the person.
    assert cards["plefebvre"]["leaves"] == ["Mirrored by plefebvre"]
    assert cards["Pierre Lefebvre"]["leaves"] == [] == cards["p.lefebvre@acme.example"]["leaves"]


def test_the_same_account_under_two_findings_is_one_card():
    cards = _by(_build([_f("analytics_trackers", "UA-1234-1", type="GA"), _f("analytics_trackers", "UA-1234-7", type="GA"), _f("analytics_trackers", "UA-99-1", type="GA"),
                        _f("adsense_ids", "ca-pub-1234567890123456", type="adsense_publisher"), _f("adsense_ids", "1234567890", type="ad_slot"),
                        # The site 7 of one service is not the site 7 of another.
                        _f("analytics_trackers", "7", type="Matomo"), _f("analytics_trackers", "7", type="Piano"),
                        _f("cloud_buckets", "acme.s3.amazonaws.com/a", bucket="s3:acme"), _f("cloud_buckets", "acme.s3.amazonaws.com/b", bucket="s3:acme"),
                        _f("french_business_ids", "123456782", type="siren"), _f("french_business_ids", "12345678200010", type="siret")]))
    assert cards["UA-1234-1"]["on"] == ["UA-1234-1", "UA-1234-7"] and cards["UA-99-1"]["on"] == ["UA-99-1"]
    assert "1234567890" not in cards
    assert cards["7"]["on"] == ["7"]
    assert len(cards["acme.s3.amazonaws.com/a"]["on"]) == 2 and len(cards["123456782"]["on"]) == 2


@pytest.mark.parametrize("platform,url,kind", [
    ("linkedin", "https://linkedin.com/company/acme-industries", "org"),
    ("viadeo", "https://www.viadeo.com/fr/company/acme-industries", "org"),
    ("viadeo", "https://fr.viadeo.com/company/acme-industries", "org"),
    ("xing", "https://www.xing.com/companies/acme-industries", "org"),
    ("gitlab", "https://gitlab.com/acme-industries", "account"),
])
def test_the_page_of_a_company_on_a_network_is_an_organisation(platform, url, kind):
    cards = _build([_f("social_profiles", url, platform=platform, handle="acme-industries", url=url)])
    assert [c["kind"] for c in cards] == [kind]


def test_an_account_only_an_ads_txt_names_is_no_card_of_the_site():
    cards = _by(_build([_f("adsense_ids", "ca-pub-1234567890123456", type="adsense_publisher", read_in=["page", "ads"], relationship="DIRECT"),
                        _f("adsense_ids", "ca-pub-7300000000000000", type="adsense_publisher", read_in=["ads"], relationship="RESELLER"),
                        _f("adsense_ids", "ca-app-pub-7300000000007919", type="admob", read_in=["ads"], relationship="DIRECT")]))
    assert list(cards) == ["ca-pub-1234567890123456"]


# --- people with the same name --------------------------------------------------

def test_a_machine_and_a_company_of_europe_have_their_card():
    cards = _by(_build([_f("internal_hosts", "SQL01.corp.acme.local", kind="suffix"), _f("connection_strings", "mssql://sa:****@sql01.corp.acme.local/crm", type="mssql"),
                        _f("internal_hosts", "srv-files01", kind="share"), _f("internal_hosts", "localhost.localdomain", kind="suffix"),
                        _f("company_registrations", "HRB 41877 Köln", country="DE", kind="register"),
                        _f("company_registrations", "DE994120587", country="DE", kind="vat"), _f("html_comments", "VAT DE994120587")]))
    assert cards["sql01.corp.acme.local"]["kind"] == "host" and len(cards["sql01.corp.acme.local"]["on"]) == 2
    assert cards["srv-files01"]["kind"] == "host" and "localhost.localdomain" not in cards
    assert cards["HRB 41877 Köln"]["kind"] == "company" == cards["DE994120587"]["kind"]
    assert cards["DE994120587"]["leaves"] == ["VAT DE994120587"]


def test_an_address_two_names_fit_goes_to_neither():
    cards = _by(_build([_person("Jeanne Martin"), _person("Jean Martin"), _mail("j.martin@acme.example"), _mail("jean.martin@acme.example")]))
    assert all(len(c["on"]) == 1 for c in cards.values())
    alike = cards["j.martin@acme.example"]
    assert sorted(alike["like"]) == ["Jean Martin", "Jeanne Martin"]
    # Each of the two is told of the other; the full first name leaves no doubt.
    assert alike["others"] == [["Jean Martin"], ["Jeanne Martin"]] or alike["others"] == [["Jeanne Martin"], ["Jean Martin"]]
    # Two people with the same initial and surname do not look alike for it.
    assert "Jean Martin" not in cards["Jeanne Martin"]["like"]


def test_one_name_with_two_addresses_says_it_may_be_two_people():
    cards = _by(_build([_person("Jean Martin", email=["jean.martin@acme.example", "jean.martin2@acme.example"]), _mail("jean.martin@acme.example"), _mail("jean.martin2@acme.example")]))
    assert cards["Jean Martin"]["addresses"] == 2


def test_a_name_too_common_is_counted_and_not_listed():
    cards = _build([_person("Jean Martin")] + [_mail(f"jean.martin@site{i}.example") for i in range(20)])
    assert all(c["like"] == [] and c["many"] == 1 for c in cards)


# --- shared mailboxes ---------------------------------------------------------------

def test_a_list_of_members_does_not_drown_what_there_is_to_compare():
    """A page can name two thousand people (a register, an alumni list). Each
    is a card with nothing else on it; only the mailboxes that spell one of
    the names are to compare, and two people do not look alike for a surname."""
    first = "Jean Marie Pierre Paul Anne Claire Louis Hugo Emma Alice Marc Luc Nina Rose Leo".split()
    last = [f"Du{a}o{b}ier" for a in "bcdfghjklmnp" for b in "bcdfghjklmnp"][:140]
    names = [_person(f"{f} {n}", str(1 + i % 600)) for i, (n, f) in enumerate((n, f) for n in last for f in first)]
    boxes = [_mail(f"{f.lower()}.{n.lower()}@acme.example") for n in last[:20] for f in first[:5]]
    cards = _build(names + boxes)
    assert len(names) == 2100 and len(cards) == 2200
    assert sum(len(c["like"]) for c in cards) == 2 * len(boxes)
    # Those with something on them are told from the others, and come first in the list.
    assert sum(bool(c["like"] or c["links"] or c["leaves"] or len(c["on"]) > 1) for c in cards) <= 2 * len(boxes) + 1


def test_a_shared_mailbox_belongs_to_a_domain_and_never_to_a_person():
    cards = _by(_build([_person("Pierre Lefebvre", email=["contact@acme.example"]), _person("Jeanne Martin"), _mail("contact@acme.example", "Jeanne Martin"), _mail("info@acme.example"),
                        _mail("info@partner.example"), _mail("contact@gmail.com"), _mail("j.martin@acme.example")]))
    assert cards["acme.example"]["on"] == ["contact@acme.example", "info@acme.example"] and cards["acme.example"]["kind"] == "dom"
    assert cards["partner.example"]["on"] == ["info@partner.example"]
    # A webmail is nobody's domain.
    assert cards["contact@gmail.com"]["on"] == ["contact@gmail.com"]
    assert cards["Pierre Lefebvre"]["on"] == ["Pierre Lefebvre"] and cards["Jeanne Martin"]["on"] == ["Jeanne Martin"]
    assert cards["Pierre Lefebvre"]["links"] == ["mailbox acme.example"]
    # A personal address of that domain is linked to it, no more.
    assert cards["j.martin@acme.example"]["links"] == ["at acme.example"]


@pytest.mark.parametrize("local, shared", [
    ("info", 1), ("contact", 1), ("support2", 1), ("sales-emea", 1), ("contact.presse", 1), ("no-reply", 1), ("info+tag", 1), ("comptabilité", 1),
    ("vae", 1), ("scolarité", 1), ("root", 1), ("press.office", 1),
    ("p.lefebvre", 0), ("jdupont", 0), ("it.rossi", 0), ("infante", 0), ("marie-claire", 0)])
def test_what_a_shared_mailbox_is(local, shared):
    assert module("cards.js", f"out = M.sharedMailbox({json.dumps(local)});") is bool(shared)
    # The highlights say the same of it.
    assert _email_role(f"{local}@acme.example") is bool(shared)


def test_the_lists_are_those_of_the_server():
    shared, webmail = module("cards.js", "out = [[...M.SHARED], [...M.WEBMAIL]];")
    assert set(shared) == _ROLE_LOCAL_PARTS and set(webmail) == _PERSONAL_EMAIL_DOMAINS


def test_the_mailboxes_go_to_the_one_organisation_that_gives_the_domain():
    org = _f("organizations", "Acme SA", type="Organization", url="https://www.acme.example/")
    cards = _by(_build([org, _mail("contact@acme.example"), _mail("info@acme.example")]))
    assert cards["Acme SA"]["on"] == ["Acme SA", "contact@acme.example", "info@acme.example"]
    # Two give it: the agency that made the site, or the company. Neither.
    cards = _by(_build([org, _f("organizations", "Agence Web", type="Organization", url="https://acme.example"), _mail("contact@acme.example")]))
    assert cards["Acme SA"]["on"] == ["Acme SA"] and cards["Agence Web"]["on"] == ["Agence Web"]
    assert cards["acme.example"]["links"] == ["site Acme SA", "site Agence Web"]


# --- providers -----------------------------------------------------------------------

def test_what_a_provider_gives_to_everybody_joins_nobody():
    people = [f"Anna{chr(97 + i)} Rossi{chr(97 + i)}" for i in range(8)]
    declared = {"email": ["studio@agency.example"], "phone": ["+33465712020"], "url": ["https://twitter.com/agency"], "org": ["Agence Web"]}
    cards = _by(_build([_person(p, **declared) for p in people] + [
        _mail("studio@agency.example"), _f("phones", "0465712020", value="+33465712020"), _f("social_profiles", "https://twitter.com/agency", platform="twitter", handle="agency", url="https://twitter.com/agency"),
        _f("organizations", "Agence Web", type="Organization", url="https://agency.example/"),
        _f("html_comments", "Site by studio@agency.example, server 10.0.0.7, hosted at web1.host.example"), _f("internal_ips", "10.0.0.7"), _f("subdomains", "web1.host.example")]))
    for p in people:
        assert cards[p]["on"] == [p] and cards[p]["leaves"] == []
        assert "org Agence Web" in cards[p]["links"] and "several studio@agency.example" in cards[p]["links"]
    # The comment stands on the three cards it cites, and joins none.
    cited = [c["title"] for c in cards.values() if any("Site by" in v for v in c["leaves"])]
    assert sorted(cited) == ["10.0.0.7", "studio@agency.example", "web1.host.example"]
    assert all(len(cards[c]["on"]) == 1 for c in cited)


def test_an_identifier_the_whole_site_carries_brings_nothing():
    cards = _by(_build([_mail("dev@agency.example"), _mail("jo.doe@agency.example")] + [_f("html_comments", f"page {i} by jo.doe@agency.example") for i in range(40)]))
    assert cards["jo.doe@agency.example"]["leaves"] == [] and cards["jo.doe@agency.example"]["wide"] == 1


def test_a_system_login_and_a_local_host_are_no_card():
    assert _build([_f("server_paths", "/home/admin/x", os_user="admin"), _f("usernames", "root"), _f("connection_strings", "mysql://root:****@localhost/x"), _f("internal_ips", "127.0.0.1"),
                   _f("subdomains", "www.acme.example"), _f("analytics_trackers", "acme.example", type="Plausible")]) == []


def test_an_account_with_two_names_given_to_it_is_linked_to_both():
    cards = _by(_build([_person("Jean Martin", email=["jm@acme.example"]), _person("Julie Moreau", email=["jm@acme.example"]), _mail("jm@acme.example")]))
    assert len(cards) == 3 and sorted(cards["jm@acme.example"]["links"]) == ["several Jean Martin", "several Julie Moreau"]


# --- what the reader decides ------------------------------------------------------------

BASE = [_person("Pierre Lefebvre", email=["pierre@home.example"]), _mail("p.lefebvre@acme.example"), _mail("pierre@home.example"), _person("Paul Lefebvre"),
        _f("html_comments", "ask pierre@home.example")]


def test_the_reader_puts_together_and_takes_out_and_the_last_word_wins():
    out = _build(BASE, body="""out = {}; const t = (v) => show().find(c => c.on.includes(v));
      keep(M.unite(card('Pierre Lefebvre'), card('p.lefebvre@acme.example'), links, print)); out.one = t('Pierre Lefebvre');
      keep(M.separate(card('Pierre Lefebvre'), at('p.lefebvre@acme.example'), links, print)); out.two = t('Pierre Lefebvre'); out.links = links.slice();
      keep(M.unite(card('p.lefebvre@acme.example'), card('Pierre Lefebvre'), links, print)); out.again = t('Pierre Lefebvre');
      keep(M.separate(card('Pierre Lefebvre'), at('pierre@home.example'), links, print)); out.declared = t('Pierre Lefebvre'); out.alone = t('pierre@home.example');
      keep(M.unite(card('Pierre Lefebvre'), card('Paul Lefebvre'), links, print)); out.names = t('Paul Lefebvre');""")
    assert sorted(out["one"]["on"]) == ["Pierre Lefebvre", "p.lefebvre@acme.example", "pierre@home.example"] and "reader:reader" in out["one"]["why"]
    assert "p.lefebvre@acme.example" not in out["two"]["on"] and out["two"]["apart"] == ["p.lefebvre@acme.example"]
    # Told they are not the same, the two names are no longer offered.
    assert "p.lefebvre@acme.example" not in out["two"]["like"]
    assert out["links"] == [["f0", "f1", -1]]
    assert "p.lefebvre@acme.example" in out["again"]["on"]
    # What a page says can be refused too, and the comment goes with the address.
    assert "pierre@home.example" not in out["declared"]["on"] and out["alone"]["leaves"] == ["ask pierre@home.example"] and out["declared"]["leaves"] == []
    # Two names on one card: only because the reader said so.
    assert {"Pierre Lefebvre", "Paul Lefebvre"} <= set(out["names"]["on"])


def test_taking_one_mailbox_out_leaves_the_others():
    for one in ("contact", "info", "sales"):
        out = _build([_f("organizations", "Acme SA", url="https://acme.example/"), _mail("contact@acme.example"), _mail("info@acme.example"), _mail("sales@acme.example")],
                     body=f"keep(M.separate(card('Acme SA'), at('{one}@acme.example'), links, print)); out = show();")
        assert sorted(len(c["on"]) for c in out) == [1, 3]


def test_taking_one_out_leaves_what_holds_without_it():
    """What is linked to the card without the one taken out stays, by its own
    reason: not the reader's, who decided nothing about it."""
    cases = [([_person("Jeanne Martin", email=["jeanne@acme.example"]), _mail("jeanne@acme.example"),
               _f("messaging_handles", "xmpp:jeanne@acme.example", platform="xmpp", handle="jeanne@acme.example", kind="email")], "Jeanne Martin", "xmpp:jeanne@acme.example"),
             ([_f("server_paths", "/home/jmartin/a.php", os_user="jmartin"), _f("usernames", "jmartin"),
               _f("server_paths", "/home/jmartin/b.php", os_user="jmartin"), _f("server_paths", "/home/jmartin/c.php", os_user="jmartin")], "jmartin", "/home/jmartin/a.php")]
    for findings, anchor, one in cases:
        out = _build(findings, body=f"keep(M.separate(card('{anchor}'), at('{one}'), links, print)); out = show();")
        card = next(c for c in out if anchor in c["on"])
        assert sorted(card["on"]) == sorted(f["value"] for f in findings if f["value"] != one), out
        assert "reader:reader" not in card["why"]


def test_what_was_taken_out_stays_out_when_a_later_scan_sees_it_first():
    """A deeper scan may find the one taken out before the others: it is still
    the one taken out, and the card it was taken from keeps the rest."""
    cases = [("/home/jmartin/b.php", [_f("server_paths", f"/home/jmartin/{n}.php", os_user="jmartin") for n in "abc"]),
             ("UA-1234-2", [_f("analytics_trackers", f"UA-1234-{n}", type="GA") for n in "123"])]
    for one, findings in cases:
        links = _build(findings, body=f"keep(M.separate(r.of.get(0), at('{one}'), links, print)); out = links;")
        later = [dict(f, first_seen="2010-01") if f["value"] == one else f for f in findings]
        out = _build(later, links=links)
        assert sorted(sorted(c["on"]) for c in out) == [sorted(f["value"] for f in findings if f["value"] != one), [one]], out


def test_a_comment_is_taken_off_one_card_only():
    out = _build([_f("internal_ips", "10.0.0.7"), _f("internal_ips", "10.0.0.8"), _f("html_comments", "10.0.0.7 and 10.0.0.8")],
                 body="keep(M.separate(card('10.0.0.7'), 2, links, print)); out = show();")
    assert [c["leaves"] for c in out] == [[], ["10.0.0.7 and 10.0.0.8"]] and out[0]["apart"] == ["10.0.0.7 and 10.0.0.8"]


def test_a_decision_about_what_this_scan_lacks_does_nothing():
    assert len(_build(BASE, links=[["f0", "zzz", 1], ["yyy", "f1", -1]])) == len(_build(BASE))


# --- bounds -------------------------------------------------------------------------------

def test_twenty_thousand_findings_stay_quick():
    out = module("cards.js", f"""const P = require({json.dumps(str(FRONTEND / 'pivots.js'))}), F = [], add = (category, value, metadata = {{}}) => F.push({{ category, value, first_seen: '2010-01', last_seen: '2012-01', metadata: {{ pages: '1-40,60-90', ...metadata }} }});
      for (let i = 0; i < 4000; i++) {{ add('persons', 'Jean' + (i % 60) + ' Martin' + (i % 300), {{ declared: {{ email: ['contact@a.example', 'p' + i + '@a.example'], org: ['Org ' + (i % 5)] }} }}); add('emails', 'p' + i + '@a.example'); add('emails', 'j.martin' + (i % 300) + '@s' + i + '.example'); add('html_comments', 'by p' + i + '@a.example on 10.0.' + (i % 250) + '.' + (i % 200)); add('internal_ips', '10.0.' + (i % 250) + '.' + (i % 200)); }}
      for (let i = 0; i < 5; i++) add('organizations', 'Org ' + i, {{ url: 'https://a.example/' }}); add('emails', 'contact@a.example');
      const notes = (f) => f._n || (f._n = P.notes(f.metadata)), ix = P.index(F, {{ notes, domain: 'a.example' }}), links = []; for (let i = 0; i < 1000; i++) links.push(['f' + i * 5, 'f' + (i * 5 + 2), i % 2 ? 1 : -1]);
      const t0 = performance.now(), r = M.build(F, ix, {{ notes, domain: 'a.example', links, print: (i) => 'f' + i }}); out = [F.length, r.list.length, performance.now() - t0];""")
    assert out[0] > 20000 and out[1] > 5000 and out[2] < 2500, out
