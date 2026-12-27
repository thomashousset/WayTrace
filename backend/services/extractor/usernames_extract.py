"""usernames: the login names of the site's own accounts.

Not the name shown, the account: ``/author/jdupont/`` and WordPress's body
class ``author-jdupont`` (the ``user_nicename``, usually the login),
``/~mmartin/`` (Apache home directories, everywhere on university sites of
1995-2010), a member path of the site, and the keywords version control left
in pages: ``$Id: index.php,v 1.14 2005/03/04 12:01:02 pmartin Exp $`` gives
an account, a file, a revision and a date.

Read on links of the target domain only, never another site's ``/author/``.
Routes (``/user/login``, ``/users/sign_in``, ``/profile/edit``) and numeric
ids are not names. Members of a forum are third parties and are not read.
Off unless the instance turns on the personal-data categories.
"""
from __future__ import annotations

import re
from urllib.parse import unquote, urlparse

from .helpers import is_on_domain, page_links, update_entity
from .registry import KEY, CategorySpec, Rule

_RESERVED = frozenset({
    "login", "logout", "register", "signup", "sign_in", "sign_up", "signin", "password", "edit", "new", "search",
    "settings", "me", "profile", "list", "all", "index", "page", "feed", "rss", "admin", "view", "add", "create",
    "delete", "reset", "forgot", "activate", "confirm", "account", "home", "dashboard", "default", "lost-password",
    "lostpassword", "subscribe", "unsubscribe", "about", "contact",
})
_PATHS = (
    ("wp_author", re.compile(r"^/(?:[a-z]{2}(?:-[a-zA-Z]{2})?/)?(?:blog/)?(?:author|auteur|autor|autore)/"
                             r"([A-Za-z0-9][A-Za-z0-9._\-]{1,58})/?$")),
    ("userdir", re.compile(r"^/~([A-Za-z][A-Za-z0-9._\-]{1,31})(?:/|$)")),
    ("profile_path", re.compile(r"^/(?:users?|members?|profiles?|people|u|membres?|utilisateurs?|profil)/"
                                r"([A-Za-z][A-Za-z0-9._\-]{2,39})/?$")),
)
_BODY_AUTHOR_RE = re.compile(r"(?:^|\s)author-([a-z][a-z0-9_\-]{1,58})(?=\s|$)")
_VCS_RE = re.compile(
    r"\$(?:Id|Header):\s{1,3}(\S{1,200}?)(?:,v)?\s{1,3}(\d[\d.]{0,20})\s{1,3}(\d{4}[-/]\d{2}[-/]\d{2})\s{1,3}"
    r"[\d:]{5,8}Z?\s{1,3}([A-Za-z][\w.\-]{1,31})\s(?:Exp\s|[A-Za-z]{1,12}\s)?\$"
    r"|\$Author:\s{1,3}([A-Za-z][\w.\-]{1,31})\s{0,3}\$")


def _record(ctx, source: str, username: str, extra: dict | None = None) -> None:
    if username.lower() in _RESERVED or username.isdigit():
        return
    update_entity(ctx.accum["usernames"], f"{source}:{username.lower()}", ctx.month,
                  {"value": username, "source": source, **(extra or {})})


def extract_usernames(ctx) -> None:
    for tag, url, _node in page_links(ctx):
        if tag not in ("a", "area"):
            continue
        try:
            parsed = urlparse(url)
        except ValueError:
            continue
        if parsed.hostname and not is_on_domain(parsed.hostname, ctx.domain):
            continue
        if parsed.scheme and parsed.scheme not in ("http", "https"):
            continue
        path = unquote(parsed.path or "")
        for source, pattern in _PATHS:
            m = pattern.match(path)
            if m:
                _record(ctx, source, m.group(1))
                break
    # The page itself may be in somebody's home directory, and link to none.
    try:
        own = urlparse(ctx.page_url or "")
        home = _PATHS[1][1].match(unquote(own.path or "")) if is_on_domain(own.hostname or "", ctx.domain) else None
    except ValueError:
        home = None
    if home:
        _record(ctx, "userdir", home.group(1))
    body = ctx.tree.css_first("body")
    if body is not None:
        for m in _BODY_AUTHOR_RE.finditer(body.attributes.get("class") or ""):
            _record(ctx, "wp_body_class", m.group(1))
    for m in _VCS_RE.finditer(ctx.raw_text):
        if m.group(4):
            _record(ctx, "vcs_keyword", m.group(4), {"file": m.group(1), "revision": m.group(2), "date": m.group(3)})
        else:
            _record(ctx, "vcs_keyword", m.group(5))


CATEGORY = CategorySpec(
    name="usernames", level="PIVOT", group="identity",
    label={"en": "Account names", "fr": "Identifiants de comptes"},
    description={
        "en": "Login names of the site's own accounts: WordPress author slugs, ~user home directories, member "
              "paths, version-control keywords ($Id$, $Author$). Off unless this instance collects personal data.",
        "fr": "Identifiants de connexion des comptes du site : identifiants d'auteur WordPress, répertoires "
              "personnels ~utilisateur, chemins de membres, mots-clés de gestion de versions ($Id$, $Author$). "
              "Désactivée, sauf si cette instance collecte les données personnelles.",
    },
    fields=(("value", KEY), ("source", "")),
    value=("value",),
    extract=extract_usernames,
    personal=True,
    rules=(
        Rule("PIVOT", "{count} account name(s) of the site",
             "A login is not a display name: the same one on another site, in a breach or in a commit history "
             "ties them to one person", key="pivot.usernames"),
    ),
    other_fields="`file`, `revision`, `date`",
)
