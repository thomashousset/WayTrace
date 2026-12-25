"""An HTML comment is a leak when it gives a credential, not when it names one."""
from __future__ import annotations

import json

import pytest

from services.extractor import compute_highlights
from services.extractor.comment_credentials import read_comment
from tests.category_cases import DOMAIN, scan


@pytest.mark.parametrize("comment,masked", [
    ("acces ftp : ftp.acme.fr / login acmeftp / pass Bois2014!", "acces ftp : ftp.acme.fr / login acmeftp / pass ****"),
    ("compte de test : admin / mdp : azerty44", "compte de test : admin / mdp : ****"),
    ("Mot de passe de la page : Quercus75", "Mot de passe de la page : ****"),
    ("identifiants prod : root / Tilleul!92", "identifiants prod : root / ****"),
    ("login: admin / mdp: tilleul", "login: admin / mdp: ****"),
    ('password="Zt8!kLmq"', 'password="****"'),
    ("Benutzer admin, Passwort: Eiche_2015", "Benutzer admin, Passwort: ****"),
    ("usuario web contraseña: Roble2016", "usuario web contraseña: ****"),
    ("api_key = 9f8e7d6c5b4a39281706f5e4d3c2b1a0", "api_key = ****"),
])
def test_a_credential_is_found_and_masked(comment, masked):
    text, sha8 = read_comment(comment)
    assert text == masked and len(sha8) == 8
    results = scan(f"<!-- {comment} -->")
    results["highlights"] = compute_highlights(results, DOMAIN)
    [h] = [h for h in results["highlights"] if h["category"] == "html_comments"]
    assert (h["severity"], h["values"]) == ("LEAK", [masked])


@pytest.mark.parametrize("comment", [
    "Début formulaire mot de passe oublié", "Fin mot de passe oublié", "TODO: hasher le mot de passe",
    "token : généré côté serveur, voir doc", "champ password: masqué en CSS",
    "mot de passe : 8 caractères minimum", "Password: required", "token: {{ csrf_token }}",
    "secret : ne pas publier avant le salon", "password: sha256 hashed", "pass HTML5 validation",
    "identifiants : voir avec Paul", '<input type="password" name="pass" value="">',
    '<a href="/reset?token=abc123def456ghi7">reset</a>', "password: tilleul", "login: 12/03/2019 par Paul",
    "maps api key: AIzaSyA1234567890abcdefghijklmnopqrstuv",
])
def test_a_comment_that_gives_none_is_left_alone(comment):
    assert read_comment(comment) == (comment, "")
    results = scan(f"<!-- {comment} -->")
    assert not [h for h in compute_highlights(results, DOMAIN)
                if h["category"] == "html_comments" and h["severity"] == "LEAK"]


def test_the_password_stays_out_of_the_whole_report():
    results = scan("<!-- ftp acme / pass Bois2014! puis mdp : Quercus75 -->")
    results["highlights"] = compute_highlights(results, DOMAIN)
    dumped = json.dumps(results)
    assert "Bois2014" not in dumped and "Quercus75" not in dumped
    assert results["html_comments"][0]["has_credentials"] is True
