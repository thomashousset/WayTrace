"""People named in the text of a page: a reason beside the name, or nothing."""
from __future__ import annotations

import pytest

from tests.category_cases import found, values


@pytest.mark.parametrize("html,reason,expected", [
    ("Votre interlocuteur : M. Gérard VAUQUELIN, maître verrier", "civility", {"Gérard VAUQUELIN"}),
    ("Mme Marie-Pierre Le Goarant (voirie)", "civility", {"Marie-Pierre Le Goarant"}),
    ("Frau Dr. Ulrike Pfannenschmidt, Einkauf", "civility", {"Ulrike Pfannenschmidt"}),
    ("Directrice de la publication : Odile Ferradou", "role", {"Odile Ferradou"}),
    ("Geschäftsführer: Tischlermeister Jürgen Oberkamp", "role", {"Jürgen Oberkamp"}),
    ("Owners: Wendell Crabtree and Lorraine Crabtree", "role", {"Wendell Crabtree", "Lorraine Crabtree"}),
    ("<table><tr><th>Nom</th><th>Poste</th></tr><tr><td>Nadège Ravanel</td><td>4218</td></tr></table>", "table",
     {"Nadège Ravanel"}),
    ("<table><tr><th>Name</th><th>Office</th></tr><tr><td>Strickland, Eleanor</td><td>4</td></tr></table>", "table",
     {"Eleanor Strickland"}),
    ("<h4>Imogen Tarrant</h4><p>Co-founder &amp; CEO</p>", "card", {"Imogen Tarrant"}),
    ('<div class="team-member"><h3>Titouan <b>Kermadec</b></h3></div>', "card", {"Titouan Kermadec"}),
    ('<li id="comment-8"><cite>Mathilde Ferrand</cite> dit :</li>', "comment", {"Mathilde Ferrand"}),
    ('<a href="/author/solenn/">Solenn Kerbiriou</a>', "author", {"Solenn Kerbiriou"}),
    ('<script type="application/json">{"team":[{"name":"Idris Quartey","jobTitle":"Engineer"}]}</script>', "data",
     {"Idris Quartey"}),
    ("<!-- by Martin Thornbury <mthornbury@acme.fr> -->", "sender", {"Martin Thornbury"}),
    ("<p>bernardin.kolb@acme.fr</p><p>Bernardin Kolb, collectionneur</p>", "mailbox", {"Bernardin Kolb"}),
])
def test_a_person_and_the_reason(html, reason, expected):
    items = found("persons", html)
    assert {i["name"] for i in items} == expected
    assert {i["context"] for i in items} == {f"text:{reason}"}


@pytest.mark.parametrize("html", [
    "<h1>Mentions Légales</h1><h2>Nos Partenaires</h2><p>Mairie d'Orvillac, 1 place du Général Leclerc</p>",
    "<p>12 rue du Dr Jean Vasseur</p>",
    "<p>William M. Jones Avenue</p>",
    "<p>Responsable : Service Urbanisme</p>",
    "<table><tr><th>Name</th><th>Price</th></tr><tr><td>Boston Whaler</td><td>12</td></tr></table>",
    "<h3>Quarry Lane</h3><p>A short walk from the station, where the manager lives.</p>",
    "<p>service.client@acme.fr</p><p>Service Client</p>",
    "<p>Bernardin Kolb</p>",
])
def test_a_phrase_without_a_reason_is_nobody(html):
    assert values("persons", html) == []
