"""Pages that were read and say nothing of what the site publishes.

An archived page can be the screen of an anti-robot service, the message of a
site that was down that day, the empty shell a JavaScript application fills
in the browser, or nothing at all: an empty body, a blank page, a redirection
written in a meta tag or a script. All of them answer 200 and are read
without an error, and each used to count as proof that a value had been taken
off the page: one Cloudflare screen, and every value of the page was
"removed". What such a page holds is still extracted; it only proves no
absence (finalize.process_page).

A page is only set aside on a mark that no ordinary page carries, or on a
common one ("maintenance", an empty ``<div id="root">``) when it has next to
no text of its own.
"""
from __future__ import annotations

import re

from selectolax.parser import HTMLParser

from .helpers import limit_nesting, remove_nodes

CHALLENGE, OUTAGE, SHELL, EMPTY = "challenge", "outage", "shell", "empty"

# Marks of the screen itself. Cloudflare also adds /cdn-cgi/ scripts to
# ordinary pages: not one of these.
_CHALLENGE_MARKS = (
    "_cf_chl_opt", "cf-browser-verification", "cf_chl_prog", "_incapsula_resource",
    "captcha-delivery.com", "px-captcha", "awswafcookiedomainlist", "sucuri_cloudproxy_js",
)
_CHALLENGE_TEXT = re.compile(
    r"just a moment\.\.\.|attention required! \| cloudflare|checking your browser before"
    r"|enable javascript and cookies to continue|verify(?:ing)? (?:that )?you are (?:a )?human"
    r"|are you a robot|pardon our interruption|request unsuccessful\. incapsula"
    r"|v[ée]rifi\w+ que vous (?:êtes humain|n.êtes pas un robot)", re.I)
_OUTAGE_TEXT = re.compile(
    r"error establishing a database connection|erreur lors de la connexion [àa] la base de donn[ée]es"
    r"|(?:can.t|could not|unable to) connect to (?:the )?(?:database|mysql)"
    r"|(?:unavailable|under|undergoing|down) (?:for )?(?:scheduled |routine |planned )?maintenance"
    r"|(?:site|page|serveur)\b.{0,30}\ben (?:cours de )?maintenance"
    r"|(?:site|page|service|server|serveur)\b.{0,30}\b(?:unavailable|indisponible)"
    r"|50[234] (?:bad gateway|service|gateway time)|bandwidth limit exceeded"
    r"|account (?:has been )?suspended|we.ll be (?:right )?back|bient[ôo]t de retour"
    r"|(?:fatal|parse) error\W{1,5}(?:uncaught|call to|syntax error|allowed memory)"
    r"|^\W*maintenance\W*$", re.I | re.M)
# One of these is in every text above: the page is not parsed without.
_TEXT_HINTS = (
    "moment...", "attention required", "your browser before", "javascript and cookies", "are human", "a human",
    "a robot", "un robot", "humain", "interruption", "request unsuccessful", "database", "mysql", "de données",
    "de donnees", "maintenance", "unavailable", "indisponible", "gateway", "bandwidth limit", "suspended",
    "ll be back", "ll be right back", "de retour", "fatal error", "parse error",
)
_CONTAINER_HINTS = tuple(
    f"id={quote}{name}{quote or end}" for name in ("root", "app", "__next", "__nuxt", "___gatsby", "svelte")
    for quote in ('"', "'", "") for end in ((">", " ") if not quote else ("",))) + ("<app-root",)

# Visible characters under which a page has "next to no text": the message of
# an outage or of a challenge runs to a few sentences, a shell to a title and
# "You need to enable JavaScript to run this app."
_LITTLE_TEXT = 700
_SHELL_TEXT = 200
# A message is a short document. A shell can carry a large script.
_MESSAGE_MAX_CHARS = 60_000
# A page that shows nothing: short, no text, and nothing a page is made of
# besides text (a link, an image, a frame, a form, a drawing, an element a
# script would fill).
_EMPTY_MAX_CHARS = 5_000
_EMPTY_FORBIDS = ("<a", "<img", "<frame", "<iframe", "<object", "<embed", "<form", "<svg", "<canvas",
                  "<video", "id=")


def _visible_text(html: str) -> str:
    try:
        tree = HTMLParser(limit_nesting(html))
        remove_nodes(tree.css("script, style, noscript, template"))
        root = tree.body
        return re.sub(r"\s+", " ", root.text(separator=" ", strip=True)).strip() if root is not None else ""
    except Exception:
        return ""


def _title(html: str) -> str:
    m = re.search(r"<title[^>]{0,200}>([^<]{0,300})", html, re.I)
    return m.group(1).strip() if m else ""


def said_not_the_page(text: str, title: str = "") -> str | None:
    """CHALLENGE or OUTAGE when the visible text of a capture, a short one,
    reads as one of the two; None otherwise."""
    if len(text) > _LITTLE_TEXT:
        return None
    said = f"{title}\n{text}"
    if _CHALLENGE_TEXT.search(said):
        return CHALLENGE
    return OUTAGE if _OUTAGE_TEXT.search(said) else None


def not_the_page(html: str) -> str | None:
    """CHALLENGE, OUTAGE, SHELL or EMPTY when this capture is not the page of
    the site, None when it is, or when nothing says otherwise."""
    low = (html or "").lower()
    if any(mark in low for mark in _CHALLENGE_MARKS):
        return CHALLENGE
    if len(low) <= _EMPTY_MAX_CHARS and not any(tag in low for tag in _EMPTY_FORBIDS) and not _visible_text(html):
        return EMPTY
    container = any(hint in low for hint in _CONTAINER_HINTS)
    if not container and (len(low) > _MESSAGE_MAX_CHARS or not any(hint in low for hint in _TEXT_HINTS)):
        return None
    text = _visible_text(html)
    # What a <noscript> says ("Enable JavaScript and cookies to
    # continue") is not visible text; the title names most of them.
    other = said_not_the_page(text, _title(html))
    if other:
        return other
    return SHELL if container and len(text) <= _SHELL_TEXT else None
