"""What the name of a file is allowed to say: leak, lead, or nothing."""
from __future__ import annotations

import pytest

from services.extractor import compute_highlights
from services.extractor.sensitive_names import archive_level, document_level, is_label, words_of
from tests.category_cases import DOMAIN, scan


def _levels(html: str, category: str) -> dict[str, list]:
    return {h["severity"]: h["values"] for h in compute_highlights(scan(html), DOMAIN) if h["category"] == category}


@pytest.mark.parametrize("name,words", [
    ("Liste_des-MotsDePasse2019", ["liste", "mots", "passe"]),
    ("contrase%C3%B1as-wifi", ["contrasenas", "wifi"]),
    ("Kundenübersicht", ["kundenubersicht"]),
])
def test_a_name_is_read_as_words(name, words):
    assert words_of(name) == words


@pytest.mark.parametrize("name", [
    # A strong word, in the common languages of Europe.
    "liste-mots-de-passe.pdf", "MotsDePasse.xlsx", "mdp.txt", "identifiants-serveurs.pdf", "codes-acces-batiment.pdf",
    "note-confidentielle-direction.pdf", "rapport-pentest.pdf", "staff-passwords.xlsx", "wifi-credentials.docx",
    "Passwortliste.xlsx", "Zugangsdaten_Homepage.txt", "contrase%C3%B1as-wifi.xlsx", "credenziali-ftp.txt",
    "documento-riservato.pdf", "lista-de-senhas.xls", "wachtwoorden.docx", "hasla-2019.txt", "losenord.xls",
    # A convincing pair.
    "export-clients-2019.pdf", "fichier-client-2019.pdf", "fichier_adherents.pdf", "liste-eleves-3eB.pdf",
    "student-list-2019.xlsx", "customer_database.csv", "listeclients.xls", "Kundenliste.xls", "elenco-clienti-2018.xls",
    "klantenlijst-2020.csv", "listado-alumnos.pdf", "liste-nominative-agents.pdf",
    # Rows named for people are a list of them.
    "clients_2019.csv", "employees.xlsx",
])
def test_a_strong_word_or_a_convincing_pair_is_a_leak(name):
    assert document_level(f"/files/{name}") == "LEAK"


@pytest.mark.parametrize("name", [
    "rib-societe.pdf", "cv-jean-dupont.pdf", "contrat-travail-martin.pdf", "releve-bancaire-2018.pdf",
    "fiches-de-paie-mars.pdf", "grille-salaires-2020.pdf", "audit-interne-2017.xlsx", "compte-rendu-codir.pdf",
    "plan-licenciement.pdf", "dossier-medical-durand.pdf", "passeport-scan.pdf", "note-interne-rh.docx",
    # A strong word in a document that explains, or asks for, the thing.
    "guide-mots-de-passe.pdf", "password-policy.pdf", "guia-contrasenas-seguras.pdf", "Passwort-vergessen.pdf",
    "modele-export-clients.pdf", "liste-membres-bureau.pdf",
    # A list for the pupils, not of them.
    "liste-fournitures-eleves-6eme.pdf", "liste_manuels_eleves.pdf",
])
def test_a_telling_name_is_a_lead_at_most(name):
    assert document_level(f"/files/{name}") != "LEAK"


@pytest.mark.parametrize("name", ["rib-societe.pdf", "audit-interne-2017.xlsx", "grille-salaires-2020.pdf"])
def test_a_telling_name_is_a_lead(name):
    assert document_level(f"/files/{name}") == "PIVOT"


@pytest.mark.parametrize("name", [
    "plaquette-clients.pdf", "temoignages-clients.pdf", "guide-sauvegarde.pdf", "catalogue-export-2021.pdf",
    "charte-clients.pdf", "satisfaction-clients-2019.pdf", "client-success-stories.pdf", "private-label.pdf",
    "Kundenmagazin-2019.pdf", "listino-prezzi-clienti.pdf", "politique-de-confidentialite.pdf",
    "liste-des-associations.pdf", "compte-rendu-conseil-municipal.pdf", "rapport-annuel-2020.pdf", "secretariat.pdf",
])
def test_what_is_published_on_purpose_is_nothing(name):
    assert document_level(f"/files/{name}") is None


def test_a_folder_counts_when_it_is_named_for_it():
    assert document_level("/confidentiel/plan.pdf") == "LEAK"
    assert document_level("/interne/plan.pdf") == "PIVOT"
    assert document_level("/api/v2/export/orders.csv") == "PIVOT"
    assert document_level("/clients/plan.pdf") is None


@pytest.mark.parametrize("path", [
    "/backup/site.zip", "/www-2016-03.zip", "/old/site.zip", "/prod_db.gz", "/dump.tar.gz", "/www-acme.tar.gz",
    "/copias/copia-seguridad-web-2017.zip", "/Sicherung-2017-04.zip", "/sauvegarde/2019-03.tgz", "/export-clients.zip",
    # The dump of a database, wherever it sits.
    "/downloads/prod.sql.gz",
])
def test_an_archive_named_for_a_backup_is_a_leak(path):
    assert archive_level(path) == "LEAK"


@pytest.mark.parametrize("path", [
    "/downloads/app-2.4.1.zip", "/presse/kit-presse.zip", "/wp-content/uploads/logo-hd.zip", "/releases/v3.tgz",
    "/feed.gz", "/themes/www-acme-theme.zip", "/images/galerie.zip", "/webfonts.zip", "/files/sql-toolkit.zip",
    # "bak", "old", "site" and "full" inside another word, or next to one.
    "/bakery-menu.zip", "/golden-photos.zip", "/site-plan.zip", "/full-album.zip", "/save-the-date.zip",
    # A product named for backups is not one.
    "/downloads/acme-backup-2.4.1.zip",
])
def test_another_archive_is_not(path):
    assert archive_level(path) is None


def test_a_label_of_the_blog_is_recognised():
    assert is_label("/tag/backup/") and is_label("/blog/category/sauvegarde") and is_label("/etiquette/dump")
    assert not is_label("/backup/") and not is_label("/tag/")


def test_the_report_ranks_each_document_by_its_name():
    html = ('<a href="/f/mots-de-passe.xlsx">a</a><a href="/f/audit-interne-2017.xlsx">b</a>'
            '<a href="/f/plaquette-clients.pdf">c</a>')
    assert _levels(html, "linked_documents") == {
        "LEAK": ["/f/mots-de-passe.xlsx"], "PIVOT": ["/f/audit-interne-2017.xlsx"],
        "CONTEXT": ["/f/plaquette-clients.pdf"]}


def test_sensitive_paths_and_assets_agree_on_an_archive():
    html = '<a href="/www-2016-03.zip">a</a><a href="/themes/www-acme-theme.zip">b</a><a href="/bakery-menu.zip">c</a>'
    assert _levels(html, "assets") == {"LEAK": ["/www-2016-03.zip"]}
    assert _levels(html, "sensitive_paths") == {"LEAK": ["/www-2016-03.zip"]}


def test_a_press_kit_in_a_bucket_is_not_a_leak():
    html = ('<a href="https://acme-site.s3.amazonaws.com/media/press-kit.zip">k</a>'
            '<a href="https://acme-site.s3.amazonaws.com/site/backup-2019.zip">b</a>')
    levels = _levels(html, "cloud_buckets")
    assert levels["LEAK"] == ["acme-site.s3.amazonaws.com/site/backup-2019.zip"]


def test_titles_say_linked_not_archived():
    """A link proves the page named the file, not that the archive holds it."""
    for h in compute_highlights(scan('<a href="/.env">e</a><a href="/www-2016.zip">z</a><a href="/admin/">a</a>'), DOMAIN):
        if h["category"] in ("endpoints", "assets"):
            assert "archived" not in h["title"] and "linked" in h["title"]
