"""What was read and proves nothing about what it lacks.

A value is only called removed on a reading of its page without it. A page
whose transfer broke off half way, an anti-robot screen, a site down that day
and the empty shell of a JavaScript application were such readings: the report
said "removed" of a value the page still carried.
"""
import pytest

from services.extractor.finalize import extract_all
from services.extractor.not_the_page import CHALLENGE, EMPTY, OUTAGE, SHELL, not_the_page

D = "acme-atelier.fr"
URL = f"https://www.{D}/contact"
JANE = f"jane.doe@{D}"


def _page(ts: str, html: str, **more) -> dict:
    return {"timestamp": ts, "url": URL, "html": html, **more}


def _presence(later: dict) -> str | None:
    pages = [_page("20150101000000", f"<html><body>{JANE}</body></html>"), later]
    return extract_all(pages, D)["emails"][0].get("presence")


def test_a_full_reading_without_the_value_proves_it_left():
    assert _presence(_page("20240610000000", "<html><body>Contactez-nous</body></html>")) == "removed"


@pytest.mark.parametrize("how", ["size", "transfer"])
def test_a_page_kept_without_its_end_proves_nothing(how):
    assert _presence(_page("20240610000000", "<html><body><p>Contac", truncated=how)) != "removed"


CLOUDFLARE = ("<!doctype html><html><head><title>Just a moment...</title></head><body><noscript>Enable JavaScript and "
              "cookies to continue</noscript><script>window._cf_chl_opt={cvId:'3'};</script></body></html>")
NOT_PAGES = [
    (CLOUDFLARE, CHALLENGE),
    ("<html><head><title>Attention Required! | Cloudflare</title></head><body>Please complete the security check"
     "</body></html>", CHALLENGE),
    ("<html><body>Pardon Our Interruption. As you were browsing something made us think you were a bot.</body></html>",
     CHALLENGE),
    ("<html><head><title>Database Error</title></head><body><h1>Error establishing a database connection</h1></body>"
     "</html>", OUTAGE),
    ("<html><body>Erreur lors de la connexion à la base de données</body></html>", OUTAGE),
    ("<html><body>Notre site est en maintenance, merci de revenir plus tard.</body></html>", OUTAGE),
    ("<html><body>Briefly unavailable for scheduled maintenance. Check back in a minute.</body></html>", OUTAGE),
    ("<html><head><title>503 Service Unavailable</title></head><body>nginx</body></html>", OUTAGE),
    ('<html><head><title>Acme</title></head><body><div id="root"></div><script src="/m.js"></script></body></html>',
     SHELL),
    ("<html><body><noscript>You need to enable JavaScript to run this app.</noscript><div class=x id=app></div>"
     "</body></html>", SHELL),
    ("<html><body><b>Fatal error</b>: Uncaught Error: Call to undefined function mysql_connect() in "
     "/var/www/inc/db.php:12</body></html>", OUTAGE),
    # Nothing at all: an empty body, a blank page, a redirection to another address.
    ("", EMPTY),
    ("<html><head><title>Acme</title></head><body>\n</body></html>", EMPTY),
    ('<html><head><meta http-equiv="refresh" content="0; url=/fr/contact"></head><body></body></html>', EMPTY),
    ("<html><head><script>window.location.href='/fr/contact';</script></head><body></body></html>", EMPTY),
]


@pytest.mark.parametrize("html,what", NOT_PAGES)
def test_a_capture_that_is_not_the_page_proves_nothing(html, what):
    assert not_the_page(html) == what
    later = _page("20240610000000", html)
    assert _presence(later) != "removed" and later["not_the_page"] == what


PROSE = "Nous réparons les meubles anciens de toute la région depuis 1987, sur rendez-vous. " * 10
PAGES = [
    "<html><body>Contact</body></html>",
    # The same words on a page that has something else to say.
    f"<html><body><h1>Maintenance</h1><p>{PROSE}</p><p>Error establishing a database connection : que faire ?</p>"
    "</body></html>",
    "<html><body>Acme, spécialiste en maintenance industrielle. 01 42 68 53 00</body></html>",
    # Rendered on the server inside the container of the application.
    f'<html><body><div id="__next"><p>{PROSE}</p></div></body></html>',
    # Cloudflare's script on an ordinary page.
    f'<html><body><p>{PROSE}</p><script src="/cdn-cgi/challenge-platform/scripts/jsd/main.js"></script></body></html>',
    '<html><body><div id="application">Acme</div></body></html>',
    # No text, but something to show.
    '<html><body><img src="/plan.png"></body></html>',
    '<html><body><a href="/fr/"><img src="/fr.gif"></a></body></html>',
    "<html><frameset><frame src=/menu.html><frame src=/accueil.html></frameset></html>",
    "<html><body><p>Fatal error ou pas, on répare.</p></body></html>",
]


@pytest.mark.parametrize("html", PAGES)
def test_an_ordinary_page_is_left_alone(html):
    assert not_the_page(html) is None


def test_what_such_a_page_holds_is_still_extracted():
    html = f'<html><body><div id="root"></div><!-- {JANE} --></body></html>'
    assert extract_all([_page("20240610000000", html)], D)["emails"][0]["value"] == JANE


def test_the_inventory_does_not_count_them_as_readings_either():
    from services import url_inventory
    cut = _page("20240610000000", "<p>x", truncated="transfer")
    screen = _page("20240611000000", CLOUDFLARE, not_the_page=CHALLENGE)
    whole = _page("20150101000000", "<p>x</p>")
    seen = url_inventory.attach_pages({}, [whole, cut, screen])["pages"][f"{D}/contact"]
    # The latest downloaded, and the latest that says what the page lacked.
    assert seen == [20240611000000, 20150101000000]
