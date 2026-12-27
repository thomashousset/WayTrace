"""sensitive_paths: files of the target nobody publishes on purpose.

``/.git/config``, ``/.env.production``, ``/old/wp-config.php.bak``,
``/backup/site-2019.sql.gz``, ``/certs/server.key``, ``/phpinfo.php``: a page
links to one, a script names it. They used to land among thousands of
endpoints or assets, unranked. Each path is classified by one ordered list of
rules (``classify``), which gives its kind and its level: version control,
environment files and keys, configuration backups and dumps are leaks; logs,
editor and system leftovers, info pages, admin tools, the template of an
environment file and a public certificate leads; dependency manifests and
version files context.

Only the target domain and its subdomains count: a ``.sql`` on another site
is not the target's leak. ``wp-config.php`` alone runs, it is not read; its
``.bak`` copy is. ``keynote-2019.key`` is a presentation, not a key.
"""
from __future__ import annotations

import re
from urllib.parse import unquote, urlparse

from .helpers import is_on_domain, json_unescaped, page_links, update_entity
from .link_keys import base_of, resolve
from .registry import KEY, CategorySpec, Rule
from .sensitive_names import ARCHIVE_RE, archive_level, document_level

# (kind, level, rule), first rule that matches wins. A rule ends where the
# path does: at the end of the text, or before a space or a quote (a path read
# in a page). For a path alone, that is the end of the string.
RULES: tuple[tuple[str, str, re.Pattern], ...] = (
    ("vcs", "LEAK", re.compile(r"/\.(?:git|svn|hg|bzr)(?:/|(?![^\s\"'<>]))|/cvs/(?:entries|root|repository)(?![^\s\"'<>])|/\.git-credentials(?![^\s\"'<>])", re.I)),
    # The template of an environment file is published with the code; it
    # sometimes keeps a real value: a lead.
    ("env", "PIVOT", re.compile(r"/\.env\.(?:example|sample|dist|template)(?![^\s\"'<>])", re.I)),
    ("env", "LEAK", re.compile(
        r"/\.env(?:\.[\w.\-]{1,40})?(?![^\s\"'<>])|/\.(?:npmrc|pypirc|netrc|dockercfg|htpasswd|bash_history|pgpass|my\.cnf)(?![^\s\"'<>])"
        r"|/\.aws/credentials(?![^\s\"'<>])|/\.ssh/[\w.\-]{1,60}(?![^\s\"'<>])", re.I)),
    ("config_backup", "LEAK", re.compile(
        r"/(?:wp-config|config(?:uration)?|settings|database|db|local(?:settings)?|parameters|connect(?:ion)?|conn"
        r"|secrets?|web)\.(?:php|inc|ini|ya?ml|json|xml|config|cfg|conf|py|rb)"
        r"(?:\.(?:bak|old|orig|save|swp|txt|dist|backup|copy|\d)|~|\.\d{6,8})(?![^\s\"'<>])", re.I)),
    # The old copy of a page or of a configuration is its source, served as
    # text; config.inc and config.yml are read as they are.
    ("backup_file", "LEAK", re.compile(
        r"\.(?:php\d?|phtml|inc|aspx?|ashx|config|jsp|cfm|py|rb|pl|ini|ya?ml|conf|cfg|json|xml|properties)"
        r"\.(?:old|orig)(?![^\s\"'<>])", re.I)),
    ("config_file", "LEAK", re.compile(r"/config\.(?:inc|ya?ml)(?![^\s\"'<>])", re.I)),
    # A certificate, a chain or a public key is published on purpose: named
    # public, pub, chain, root or ca (classify refuses priv or key without pub).
    ("key_material", "PIVOT", re.compile(r"/[\w.\-]{0,120}(?:pub|chain|root|\bca\b)[\w.\-]{0,120}\.pem(?![^\s\"'<>])", re.I)),
    ("key_material", "LEAK", re.compile(
        r"\.(?:pem|pfx|p12|ppk|jks|keystore|kdbx?|ovpn)(?![^\s\"'<>])|/id_(?:rsa|dsa|ecdsa|ed25519)(?![^\s\"'<>])"
        r"|/[\w.\-]{0,60}(?:private|server|ssl|cert|domain)[\w.\-]{0,60}\.key(?![^\s\"'<>])", re.I)),
    ("db_dump", "LEAK", re.compile(r"\.(?:sql|sqlite3?|mdb|accdb|dump|dmp|bson)(?:\.(?:gz|zip|bz2|xz|7z))?(?![^\s\"'<>])", re.I)),
    ("backup_archive", "LEAK", re.compile(
        r"/[\w.\-]{0,60}(?:backup|bak|dump|sauvegarde|archive|site|www|public_html|htdocs|database|wordpress|full"
        r"|old)[\w.\-]{0,60}\.(?:zip|tar|tar\.gz|tgz|gz|bz2|rar|7z|bak)(?![^\s\"'<>])|\.bak(?![^\s\"'<>])", re.I)),
    ("htaccess", "PIVOT", re.compile(r"/\.htaccess(?![^\s\"'<>])|/web\.config(?![^\s\"'<>])", re.I)),
    ("logs", "PIVOT", re.compile(r"\.log(?:\.\d{1,3}|\.gz)?(?![^\s\"'<>])|/(?:error_log|access_log|ws_ftp\.log)(?![^\s\"'<>])", re.I)),
    ("os_artifacts", "PIVOT", re.compile(r"/(?:\.ds_store|thumbs\.db|desktop\.ini)(?![^\s\"'<>])", re.I)),
    ("editor_artifacts", "PIVOT", re.compile(r"\.(?:swp|swo|orig|rej)(?![^\s\"'<>])|[^/]~(?![^\s\"'<>])|/\.(?:idea|vscode)/|/nbproject/", re.I)),
    ("info_pages", "PIVOT", re.compile(r"/(?:phpinfo|php_info|info|test|pi)\.php(?![^\s\"'<>])|/server-(?:status|info)(?![^\s\"'<>])"
                                       r"|/(?:elmah|trace)\.axd(?![^\s\"'<>])", re.I)),
    ("admin_tools", "PIVOT", re.compile(r"/(?:phpmyadmin|pma|myadmin|adminer(?:-[\d.]{1,12})?\.php|webmin|mysql-?admin)"
                                        r"(?:/|(?![^\s\"'<>]))", re.I)),
    ("manifests", "CONTEXT", re.compile(
        r"/(?:composer\.(?:json|lock)|package(?:-lock)?\.json|yarn\.lock|gemfile(?:\.lock)?|requirements\.txt"
        r"|pipfile(?:\.lock)?|pom\.xml|build\.gradle|go\.(?:mod|sum)|dockerfile|docker-compose\.ya?ml|\.travis\.yml"
        r"|\.gitlab-ci\.yml|jenkinsfile|vagrantfile)(?![^\s\"'<>])", re.I)),
    ("version_files", "CONTEXT", re.compile(r"/(?:changelog|readme|license|install|upgrade|release[_\-]?notes)"
                                            r"(?:\.(?:txt|html?|md))?(?![^\s\"'<>])", re.I)),
)
# A quoted absolute path or URL in an inline script: fetch("/backup/db.sql"),
# "https://www.example.com/.env". _record keeps the target's.
_SCRIPT_PATH_RE = re.compile(r"""["'`]((?:https?:/)?/[A-Za-z0-9_\-./~]{2,200})["'`]""", re.I)
_MAX_SCRIPT_CHARS = 200_000


def classify(path: str) -> tuple[str, str] | None:
    """``(kind, level)`` of a URL path, or None when it is no sensitive file."""
    path = path.split("?", 1)[0].split("#", 1)[0]
    low = path.lower()
    for kind, level, rule in RULES:
        # The pre-filter gate of the rule knows literals one of which every
        # match holds; a path is too short for the gate to test them itself.
        literals = getattr(rule, "literals", None)
        if literals and not any(literal in low for literal in literals):
            continue
        if rule.search(path):
            # The rule only spots a word in the name of an archive: "bak" is
            # also in bakery-menu.zip, and "www" in a theme to download.
            if kind == "backup_archive" and ARCHIVE_RE.search(path) and archive_level(path) != "LEAK":
                continue
            # ca-key.pem, root-key.pem: the private key of an authority.
            if kind == "key_material" and level == "PIVOT":
                name = low.rsplit("/", 1)[-1]
                if ("priv" in name or "key" in name) and "pub" not in name:
                    continue
            return kind, level
    return None


def file_level(path: str, rule: str) -> tuple[str, str]:
    """``(kind, level)`` of a file the capture index lists under a sensitive
    name, ``rule`` being the one it matched (url_inventory.sensitive_of): a
    document counts here too, where the report has linked_documents for those
    a page links to."""
    found = classify(path)
    if found is not None and found[1] != "CONTEXT":
        return found
    return rule, "PIVOT" if rule != "export" else document_level(path) or "PIVOT"


def _record(ctx, raw: str, source: str) -> None:
    raw = raw.strip()
    if not raw or raw.startswith(("#", "javascript:", "mailto:", "tel:", "data:")):
        return
    # On the host of the page, and from its folder: "backup/site.sql" too.
    candidate = resolve(base_of(ctx), raw) or raw
    try:
        parsed = urlparse(candidate)
    except ValueError:
        return
    host = (parsed.hostname or "").lower()
    if host and not is_on_domain(host, ctx.domain):
        return
    if parsed.scheme and parsed.scheme not in ("http", "https"):
        return
    path = unquote(parsed.path or "")
    if not path.startswith("/"):
        return
    found = classify(path)
    if found is None:
        return
    kind, level = found
    main = not host or host in (ctx.domain, f"www.{ctx.domain}")
    value = path if main else f"{host}{path}"
    update_entity(ctx.accum["sensitive_paths"], value, ctx.month,
                  {"value": value, "kind": kind, "tier": level, "source": source,
                   "host": ctx.domain if main else host})


def extract_sensitive_paths(ctx) -> None:
    for tag, url, _node in page_links(ctx):
        _record(ctx, url, "link" if tag in ("a", "area") else "form" if tag == "form" else "resource")
    for node in ctx.tree.css("script"):
        if node.attributes.get("src"):
            continue
        body = json_unescaped(node.text() or "")
        if len(body) > _MAX_SCRIPT_CHARS or "/" not in body:
            continue
        for m in _SCRIPT_PATH_RE.finditer(body):
            _record(ctx, m.group(1), "script")


def _at(level: str):
    return lambda item: item.get("tier") == level


CATEGORY = CategorySpec(
    name="sensitive_paths", level="LEAK", group="sensitive",
    label={"en": "Sensitive files", "fr": "Fichiers sensibles"},
    description={
        "en": "Links of the site to files nobody publishes on purpose: version control (/.git/), environment files "
              "(.env), configuration backups, database dumps, keys, logs, info pages, admin tools.",
        "fr": "Liens du site vers des fichiers que personne ne publie exprès : gestion de versions (/.git/), fichiers "
              "d'environnement (.env), copies de configuration, sauvegardes de base, clés, journaux, pages "
              "d'information, outils d'administration.",
    },
    fields=(("value", KEY), ("kind", ""), ("tier", ""), ("source", ""), ("host", "")),
    value=("value",),
    other_fields="`index_answer` (`copy` or `never_ok`), `copy_at`, `copy_url`, `copy_kind`, `index_codes` "
                 "([what the index answers](#what-the-index-answers))",
    extract=extract_sensitive_paths,
    rules=(
        Rule("LEAK", "{count} link(s) to a secret or backup file (repository, .env, dump, key)",
             "Check whether the archive holds a copy of the file itself",
             where=_at("LEAK"), key="leak.sensitive_paths"),
        Rule("PIVOT", "{count} link(s) to a log, leftover or admin page",
             "Logs, editor leftovers, phpinfo and admin tools describe the server at the dates of the captures",
             where=_at("PIVOT"), key="pivot.sensitive_paths"),
        Rule("CONTEXT", "{count} link(s) to a manifest or version file",
             "Dependency manifests and changelogs give versions; date them with the captures",
             where=_at("CONTEXT"), key="context.sensitive_paths"),
    ),
)
