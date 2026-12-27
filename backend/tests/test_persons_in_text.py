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


# A heading followed by a function is a person's card, unless the function
# names somebody else after a colon, or the line is a job offer.
@pytest.mark.parametrize("html", [
    "<h3>Protección de Datos</h3><p>Responsable: Cerámicas Olivares S.L.</p>",
    "<h3>Espaces Verts</h3><p>Responsable : M. Durand</p>",
    "<h3>Action Sociale</h3><p>Responsable : Menuiserie Dupont SARL</p>",
    "<h3>Ressources Humaines</h3><p>Responsable : 02 98 55 01 02</p>",
    "<h3>Marchés Publics</h3><p>Responsable du service</p>",
    "<h3>Nantes Atlantique</h3><p>Commercial H/F - CDI</p>",
    "<h3>Greater Manchester</h3><p>Sales Manager, full time</p>",
    "<h3>Hong Kong</h3><p>Manager</p>",
    "<h3>Rhône Alpes</h3><p>Commercial</p>",
    "<h3>Petit Déjeuner</h3><p>Responsable : 7h-10h</p>",
    "<p>Publisher: Penguin Random House</p>",
    "<p>Responsable del tratamiento: Cerámicas Olivares S.L.</p>",
])
def test_a_heading_or_a_company_is_nobody(html):
    assert values("persons", html) == []


@pytest.mark.parametrize("html,name", [
    ("<h3>Anne Tessier</h3><p>Responsable commerciale : 02 98 55 01 02</p>", "Anne Tessier"),
    ("<h3>Rainer Kranz</h3><p>Geschäftsführer: 0711 555010</p>", "Rainer Kranz"),
    ("<h3>Rainer Kranz</h3><p>Geschäftsführer: Telefon 0711 555010</p>", "Rainer Kranz"),
    ("<h3>Anne Tessier</h3><p>Avocate associée : Droit social</p>", "Anne Tessier"),
    ("<h3>Jean Dupont</h3><p>Directeur commercial : Région Ouest</p>", "Jean Dupont"),
    ("<h3>Jean Dupont</h3><p>Gérant : Tél. 01 42 68 53 00</p>", "Jean Dupont"),
    # The person the function names, not the heading of the service.
    ("<h3>Action Sociale</h3><p>Responsable : Jean Durand</p>", "Jean Durand"),
    # A particle and the family name it opens are one.
    ("<p>M. Marc Le Grand, gérant</p>", "Marc Le Grand"),
    ("<p>M. Paul Le Petit, gérant</p>", "Paul Le Petit"),
    ('<div class="team-member"><h4>Marie-Laure De La Tour</h4><p>Directrice</p></div>', "Marie-Laure De La Tour"),
    ("<p>Directeur de la publication : Marie de la Tour</p>", "Marie de la Tour"),
    # Common names, and letters of the whole Latin alphabet.
    ("<p>Me Julien Petit, avocat</p>", "Julien Petit"),
    ("<p>Me Fatou Camara, avocate</p>", "Fatou Camara"),
    ("<p>Jefe de Estudios: Julio Navarro</p>", "Julio Navarro"),
    ("<p>Directrice de la publication : Sophie Page</p>", "Sophie Page"),
    ("<p>Mme Olga Dvořáková, directrice</p>", "Olga Dvořáková"),
    ("<p>M. Paweł Dąbrowski, gérant</p>", "Paweł Dąbrowski"),
    ("<p>Mme Ștefania Ionescu, gérante</p>", "Ștefania Ionescu"),
    ("<p>Mme Nguyễn Thị Lan, gérante</p>", "Nguyễn Thị Lan"),
    ("<h3>Laura Hong</h3><p>Manager</p>", "Laura Hong"),
    ("<p>Mme Kong Li, gérante</p>", "Kong Li"),
    # The words of the page after the name are still taken off.
    ("<p>Mme Anne Tessier Directrice de la Communication</p>", "Anne Tessier"),
    ("<p>Responsable : Jean Dupont Accueil Contact Plan</p>", "Jean Dupont"),
])
def test_the_whole_name_of_a_person(html, name):
    assert values("persons", html) == [name]


# A legal form ends the name of a company; a capital after it opens something else.
@pytest.mark.parametrize("html,names", [
    ("<p>Geschäftsführer: Hans Müller, AG Stuttgart, HRB 123456</p>", ["Hans Müller"]),
    ("<p>Vorstand: Hans Müller, Anna Schmidt, AG Köln</p>", ["Hans Müller", "Anna Schmidt"]),
    ("<p>Directeur de la publication : Jean Dupont, SAS Acme au capital de 1000 €</p>", ["Jean Dupont"]),
    ("<p>Responsable del tratamiento: Cerámicas Olivares S.L. con domicilio en Madrid</p>", []),
])
def test_a_legal_form_after_a_name(html, names):
    assert values("persons", html) == names
