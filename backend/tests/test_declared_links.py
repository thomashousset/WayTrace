"""What a page gives as one person's (extractor/declared_links.py): read where
the page says it, never from two values standing side by side."""
import json
import time

from services.extractor import extract_all


def _run(*pages):
    return extract_all([{"html": h, "url": f"https://acme.example/p{i}", "timestamp": f"2022060112000{i}"} for i, h in enumerate(pages)], "acme.example")


def _ld(**node):
    return f'<script type="application/ld+json">{json.dumps({"@type": "Person", "name": "Pierre Lefebvre", **node})}</script>'


def _person(found, name="Pierre Lefebvre"):
    return next(p for p in found["persons"] if p["name"] == name)


def _mail(found, address):
    return next(e for e in found["emails"] if e["value"] == address)


def test_the_json_ld_of_a_person_gives_its_address_accounts_and_employer():
    found = _run(_ld(email="mailto:P.Lefebvre@acme.example", telephone="+33 4 65 71 20 20", jobTitle="Webmaster",
                     sameAs=["https://twitter.com/plefebvre"], url="https://acme.example/", worksFor={"@type": "Organization", "name": "Acme SA"}),
                 _ld(email="pierre@home.example", url="https://acme.example/author/plefebvre/"))
    said = _person(found)["declared"]
    assert said == {"email": ["p.lefebvre@acme.example", "pierre@home.example"], "phone": ["+33465712020"], "job": ["Webmaster"], "org": ["Acme SA"],
                    # The home page is not an address of the person's.
                    "url": ["https://twitter.com/plefebvre", "https://acme.example/author/plefebvre/"]}
    # The phone is written as the phones are.
    assert "+33465712020" in {p["value"] for p in found["phones"]}


def test_the_phone_of_a_person_is_written_as_the_phones_of_the_site():
    page = {"html": _ld(name="Rainer Kranz", telephone="0711 555010"), "url": "https://acme.de/", "timestamp": "20220601120000"}
    found = extract_all([page], "acme.de")
    assert _person(found, "Rainer Kranz")["declared"] == {"phone": ["0711555010"]}
    assert [p["value"] for p in found["phones"]] == ["0711555010"]


def test_a_name_beside_an_address_says_nothing():
    found = _run('<p><span class="author">Pierre Lefebvre</span> <a href="mailto:p.lefebvre@acme.example">p.lefebvre@acme.example</a></p>')
    assert "declared" not in _person(found)
    assert "named" not in _mail(found, "p.lefebvre@acme.example")


def test_the_text_of_a_mail_link_names_the_address():
    found = _run('<a href="mailto:p.lefebvre@acme.example?subject=x">Pierre\n Lefebvre</a> <a href="mailto:direction@acme.example">Jeanne Martin</a>',
                 '<span class="author">Jeanne Martin</span>')
    assert _mail(found, "p.lefebvre@acme.example")["named"] == ["Pierre Lefebvre"]
    # Nothing of the address says so, but the scan found her elsewhere.
    assert _mail(found, "direction@acme.example")["named"] == ["Jeanne Martin"]


def test_the_words_of_a_button_are_not_a_name():
    found = _run("".join(f'<a href="mailto:contact@acme.example">{t}</a>' for t in ("Nous Contacter", "Contact Presse", "Write to us", "Service Client", "Email Me", "x" * 500)))
    entry = _mail(found, "contact@acme.example")
    assert "named" not in entry and not any(k.startswith("_") for k in entry)


def test_the_name_on_a_link_and_the_name_in_the_text_are_one():
    """A name is written with its title on a link, in capitals in a legal
    notice, family name first in a table: one person, under one writing."""
    found = _run('<p>Directrice : Mme Chantal Desmoulières</p>',
                 '<a href="mailto:direction@acme.example">Mme DESMOULIERES Chantal</a> <a href="mailto:c.desmoulieres@acme.example">Dr. Chantal Desmoulières, MBA</a>',
                 "<p>Présidente : CHANTAL DESMOULIÈRES</p><p>Directeur : M. Pierre Martin</p>", "<p>Trésorier : M. Martin Pierre</p>",
                 '<a href="mailto:service.comptabilite@acme.example">Service Comptabilité</a>')
    assert sorted(p["name"] for p in found["persons"]) == ["Chantal Desmoulières", "Martin Pierre", "Pierre Martin"]
    assert _mail(found, "direction@acme.example")["named"] == _mail(found, "c.desmoulieres@acme.example")["named"] == ["Chantal Desmoulières"]
    assert "named" not in _mail(found, "service.comptabilite@acme.example")


def test_what_is_kept_is_bounded_and_a_hostile_node_costs_nothing():
    t0 = time.perf_counter()
    found = _run(_ld(email=[f"a{i}@acme.example" for i in range(5000)] + ["x" * 100_000 + "@"], sameAs=["https://x.example/" + "a" * 5000] * 50, jobTitle={"name": {"name": None}},
                     worksFor=[[["x"]], 7, True, None]),
                 "".join(f'<a href="mailto:p.lefebvre@acme.example">Ab{chr(97 + i % 26)}{chr(97 + i // 26)} Lefebvre</a>' for i in range(600)))
    assert len(_person(found)["declared"]["email"]) == 10 and "url" not in _person(found)["declared"]
    assert len(_mail(found, "p.lefebvre@acme.example")["named"]) == 10
    assert time.perf_counter() - t0 < 5
