"""A password given without quotes: found when it is one, masked when it may
be one, and nothing touched when the page only speaks of a password."""
from __future__ import annotations

import html
import json
import time

import pytest

from routers.scan import _searchable_text
from services.extractor import compute_highlights
from services.extractor.assigned_secrets_extract import find_all, find_secrets, mask_secrets
from tests.category_cases import DOMAIN, scan
from tests.secrets_in_clear_cases import DOUBTFUL, GIVEN, NOT_ONE


def _ids(cases):
    return [c[0] for c in cases]


def test_there_are_enough_cases_and_no_two_are_alike():
    assert len(GIVEN) >= 40 and len(NOT_ONE) >= 40
    pages = [page for cases in (GIVEN, DOUBTFUL, NOT_ONE) for _, page, _ in cases]
    assert len(set(pages)) == len(pages)


@pytest.mark.parametrize("what,page,secret", GIVEN, ids=_ids(GIVEN))
def test_a_password_given_in_clear_is_found_and_shown_nowhere(what, page, secret):
    results = scan(page)
    assert secret in {s.secret for s in find_secrets(page)}
    assert results["assigned_secrets"]
    results["highlights"] = compute_highlights(results, DOMAIN)
    assert ("LEAK", "leak.assigned_secrets") in {(h["severity"], h["key"]) for h in results["highlights"]}
    assert secret not in json.dumps(results["assigned_secrets"] + results["highlights"], ensure_ascii=False)
    text = _searchable_text(page)
    assert secret not in text and "****" in text


@pytest.mark.parametrize("what,page,secret", DOUBTFUL, ids=_ids(DOUBTFUL))
def test_what_may_be_a_password_is_masked_and_not_a_finding(what, page, secret):
    assert scan(page)["assigned_secrets"] == []
    text = _searchable_text(page)
    assert html.unescape(secret) not in text and "****" in text


@pytest.mark.parametrize("what,page,kept", NOT_ONE, ids=_ids(NOT_ONE))
def test_a_page_that_speaks_of_a_password_is_left_as_it_is(what, page, kept):
    assert scan(page)["assigned_secrets"] == []
    text = _searchable_text(page)
    assert html.unescape(kept) in text
    # The stars of the page itself apart.
    assert text.count("****") == page.count("********") * 2


def test_a_finding_shows_the_name_it_was_given_under():
    def shown(page):
        return [(i["value"], i["kind"], i["name"]) for i in scan(page)["assigned_secrets"]]
    assert shown("<p>Mot&nbsp;de passe : Quercus75</p>") == [("Mot de passe: ****", "text", "Mot de passe")]
    assert shown("<pre>password=Ronce!2091\n</pre>") == [("password=****", "setting", "password")]
    assert shown("<pre>db_password: Ronce!2091\n</pre>") == [("db_password=****", "setting", "db_password")]
    assert shown("<pre>[DB_PASSWORD] => Ronce!2091\n</pre>") == [("DB_PASSWORD=****", "dump", "DB_PASSWORD")]


def test_a_doubtful_word_is_masked_where_it_stands_and_nowhere_else():
    """"tilleul" may be the password; it is also a tree of the page."""
    text = _searchable_text("<p>Identifiant : chorale<br>Mot de passe : tilleul</p><p>Le tilleul de la place</p>")
    assert text == "Identifiant : chorale\nMot de passe : ****\nLe tilleul de la place"


def test_a_password_is_masked_where_only_the_page_shows_that_its_line_ends():
    # The passwords are looked for in the text of the page on one line.
    text = _searchable_text("<p>Identifiant : chorale<br>Mot de passe : tilleul<br>Retour aux partitions</p>")
    assert "tilleul" not in text and text.endswith("****\nRetour aux partitions")


def test_other_categories_quote_it_masked():
    results = scan("<title>Accueil Quercus75</title><!-- partage : 192.168.4.22 Quercus75 --><p>Mot de passe : Quercus75</p>")
    assert "Quercus75" not in json.dumps(results, ensure_ascii=False)


def test_a_comment_stays_with_the_comments():
    results = scan("<!-- compte de test : admin / mdp : Quercus75 -->")
    assert results["assigned_secrets"] == [] and results["html_comments"][0]["has_credentials"] is True


@pytest.mark.parametrize("text", ["Password: required", "Mot de passe : obligatoire", "Password: must contain 8 characters",
                                  "password: 'Votre mot de passe'", "Mot de passe oublié : cliquez ici"])
def test_ordinary_text_is_quoted_as_it_is(text):
    assert mask_secrets(text) == text


@pytest.mark.parametrize("piece", [
    "password: ", "password:", "Password: a1b2c3d ", "mot de passe : ", "mot de passe <b>", "mot&nbsp;de&nbsp;passe&nbsp;",
    "password<b></b>", "password: <b></b>", "password: x1y2z3k</b>", "login: ", "login: password: ", "[password] => ", "[password] =&gt; a1b2c3d",
    "[\"password\"]=> string(9) \"", "db_password = ", "db_password=a1b2c3d", "db_password\t", "<script>password: x1y2z3k ",
    "<!-- password: x1y2z3k ", "<p password: x1y2z3k ", "a.b_password: c.d-e.f-1", "pass", "passe", "de passe", "senha: ", "&nbsp;",
    "password:\n", "password: \n\n", "password: 1-1-1-1-1", "password: a|b|c|d|e1",
])
def test_a_hostile_page_takes_linear_time(piece):
    def cost(n: int) -> float:
        text = piece * n
        best = float("inf")
        for _ in range(3):
            t = time.process_time()
            find_all(text)
            best = min(best, time.process_time() - t)
        return best
    assert cost(8000) < 6 * cost(2000) + 0.05


def test_a_hostile_run_after_a_name_takes_linear_time():
    """One name, then a run as long as the page of what a value, a space or a
    tag is made of."""
    def cost(run: str, n: int) -> float:
        text = "password: " + run * n
        t = time.process_time()
        for _ in range(3):
            find_all(text)
        return time.process_time() - t
    for run in ("a1", "a", " ", "&nbsp;", "<b>", "a.", "a-", "1-", "\n", "a|", "&amp;"):
        assert cost(run, 40_000) < 6 * cost(run, 10_000) + 0.05, run
