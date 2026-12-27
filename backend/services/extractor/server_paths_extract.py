"""server_paths: absolute paths of the server's or a developer's filesystem.

``/home/acmeweb/public_html/...`` names a shared-hosting account,
``/var/www/vhosts/example.com/httpdocs`` a Plesk panel,
``C:\\inetpub\\wwwroot\\shop\\`` an IIS server, ``/Users/marie/dev/acme/``
or ``C:\\Users\\jdupont\\...`` a developer's machine and login,
``\\\\fileserver01\\partage\\Compta`` an internal share, and
``file:///C:/Users/pmartin/...`` a page exported from Word. They come from
error messages, comments, source maps, exported documents.

Every pattern needs a root that only a filesystem has. A URL path is not
one: ``href="/home/about/team"`` has no publishing directory nor code file
under /home, and a match within 40 characters after ``href=``, ``src=``,
``action=``, ``content=``, ``value=`` or a ``data-*`` attribute is dropped.
The account name read from the path is shown as it is, never taken for a
person's name.
"""
from __future__ import annotations

import re

from .helpers import update_entity
from .registry import KEY, CategorySpec, Rule

_SEG = r"(?:/[\w.@\-+~]{1,80})"
_UNIX_HOME_RE = re.compile(
    r"(?<![\w/.\-:~])(/home\d?/[a-z_][\w.\-]{0,31}/(?:public_html|private_html|www|htdocs|httpdocs|html|web|domains"
    r"|sites|public|apps?|src|[\w\-]{1,60}\.(?:com|net|org|fr|de|uk|io|eu|be|ch|ca))" + _SEG + r"{0,12}"
    r"|/home\d?/[a-z_][\w.\-]{0,31}" + _SEG + r"{1,12}\.(?:php\d?|inc|py|rb|pl|cgi|conf|ini|log|sql|tpl|ya?ml|sh|phtml))"
    r"/?(?![\w.@\-+~/])"
)
# The roots are grouped by their first directory, so the pre-filter can tell
# from a dozen literals ("/var/", "/usr/"...) that a page holds none.
_UNIX_SYSTEM_RE = re.compile(
    r"(?<![\w/.\-:~])(/(?:var/(?:www|lib|log|vhosts)|usr/(?:local|share|lib)|srv|opt"
    r"|etc/(?:apache2|httpd|nginx|php\d?|mysql|ssl|passwd|hosts))" + _SEG + r"{1,12})"
)
_UNIX_HOSTING_RE = re.compile(
    r"(?<![\w/.\-:~])(/(?:www/htdocs|homepages/\d{1,4}|kunden/homepages|customers/\w|nfs/c\d{1,3}"
    r"|hsphere/local/home|data/web|mnt/(?:web|data|stor)\w{0,10})" + _SEG + r"{1,12})"
)
_UNIX_USERS_RE = re.compile(r"(?<![\w/.\-:~])(/Users/[A-Za-z][\w.\-]{0,31}(?:/[\w.@\-+~ ]{1,80}){1,12})")
# Windows roots, at most twenty so the pre-filter has a literal for each
# (":\\users", ":\\inetpub"...): one pattern for single backslashes, one for
# the doubled ones of a JSON or JavaScript string.
_WIN_ROOTS = (r"(?:inetpub|Users|Documents and Settings|Program Files(?: \(x86\))?|Windows|WINNT|xampp|wamp(?:64)?"
              r"|wwwroot|web|websites?|sites|www|htdocs|home|projects?|Domains|vhosts|HostingSpaces)")
_WIN_BACKSLASH_RE = re.compile(
    r"(?<![A-Za-z0-9/\\])([A-Za-z]:\\" + _WIN_ROOTS + r"(?:\\[\w .\-$()&@]{1,80}){1,12})",
    re.IGNORECASE,
)
_WIN_DOUBLED_RE = re.compile(
    r"(?<![A-Za-z0-9/\\])([A-Za-z]:\\\\" + _WIN_ROOTS + r"(?:\\\\[\w .\-$()&@]{1,80}){1,12})",
    re.IGNORECASE,
)
_WIN_SLASH_RE = re.compile(
    r"(?<![A-Za-z0-9/])([A-Za-z]:/(?:inetpub|Users|Documents and Settings|Program Files|xampp|wamp|wwwroot"
    r"|HostingSpaces|Domains|vhosts)(?:/[\w .\-$()&@]{1,80}){1,12})",
    re.IGNORECASE,
)
# Two backslashes first, so the regex engine jumps from one to the next; the
# character before them is checked after (a backslash, a letter or a colon
# there: an escape sequence or a drive path, not a share).
_UNC_RE = re.compile(
    r"(\\\\(?<![\\\w:]\\\\)\\{0,2}([A-Za-z0-9][A-Za-z0-9._\-]{2,62})\\{1,2}([A-Za-z0-9$][\w$.\-]{1,62})"
    r"(?:\\{1,2}[\w$ .\-]{1,80}){0,8})"
)
_FILE_URI_RE = re.compile(
    r"(file:/{2,3}(?:[A-Za-z](?::|%7C|\|)/|[A-Za-z0-9.\-]{1,60}/)?(?:[^\s\"'<>&`]|&(?!(?:quot|lt|gt|#0?39|#x27);)){3,300})",
    re.IGNORECASE,
)
# An attribute holding a URL just before: the path is a URL's.
_ATTR_BEFORE_RE = re.compile(
    r"(?:href|src|action|data-[\w\-]{1,40}|content|poster|srcset|value|formaction|codebase|background)"
    r"\s{0,3}=\s{0,3}[\"']?[^\"'\s<>]{0,40}",
    re.IGNORECASE,
)


def _after_attribute(text: str, start: int) -> bool:
    """The text just before ``start`` opens an attribute whose value runs
    into the match."""
    window = text[max(0, start - 60):start]
    return any(m.end() == len(window) for m in _ATTR_BEFORE_RE.finditer(window))
_USER_RE = re.compile(
    r"^(?:/home\d?/|/Users/|[A-Za-z]:(?:\\{1,2}|/)(?:Users|Documents and Settings)(?:\\{1,2}|/)|file:/{2,3}[A-Za-z](?::|%7C|\|)/(?:Users|Documents%20and%20Settings|Documents and Settings)/)([^/\\]{1,40})",
    re.IGNORECASE,
)
# Accounts that name no one.
_NO_USER = frozenset({"public", "default", "all users", "shared", "administrator", "admin", "www", "www-data",
                      "user", "username", "you", "yourname", "name",
                      # the account of a machine image, the name of a tutorial
                      "pi", "ubuntu", "debian", "centos", "ec2-user", "vagrant", "node", "app", "user1", "myuser",
                      "myname", "youruser", "yourusername", "your-username", "utilisateur", "monsite", "moncompte",
                      "jdoe", "johndoe", "foo"})
_TRAILING = " .,;:)]}'\""
# What follows the file in a message or a sentence, a space being allowed in
# those paths: "index.php on line 12", "db.php(5): PDO".
_AFTER_FILE_RE = re.compile(
    r"(\.(?:php\d?|phtml|inc|tpl|aspx?|ascx|ashx|asmx|cs|vb|py|rb|pl|cgi|[jt]sx?|html?|java|jsp|cfm|ini|conf|config|xml"
    r"|json|ya?ml|log|txt|sql|exe|dll|bat|cmd|ps1|sh|csv|docx?|xlsx?|pdf))(?=[ (]).*$", re.IGNORECASE)
_FILE_END_RE = re.compile(r"\.\w{1,5}$")
# A last folder followed by a sentence: "etc et relancez le service".
_PROSE_RE = re.compile(r"([\\/][^\\/ ]+)(?: [^\\/ ]+){4,}$")


def _panel(path: str) -> str:
    low = path.lower().replace("\\\\", "\\")
    if "/var/www/vhosts/" in low or "httpdocs" in low:
        return "plesk"
    if low.startswith("/home") and ("/public_html" in low or "/private_html" in low):
        return "cpanel"
    if "inetpub" in low or "wwwroot" in low:
        return "iis"
    if "xampp" in low:
        return "xampp"
    if "wamp" in low:
        return "wamp"
    if "/homepages/" in low or "kunden/homepages" in low:
        return "ionos"
    return ""


def _record(ctx, path: str, os_name: str) -> None:
    path = path.rstrip(_TRAILING)
    if os_name in ("windows", "unix"):
        path = _AFTER_FILE_RE.sub(r"\1", path)
        # "Compte rendu de la reunion du 12 mars.doc" is one file's name
        if not _FILE_END_RE.search(path):
            path = _PROSE_RE.sub(r"\1", path)
        path = path.rstrip(_TRAILING)
    if len(path) < 6:
        return
    info = {"value": path, "os": os_name, "panel": _panel(path)}
    user = _USER_RE.match(path)
    if user and user.group(1).lower() not in _NO_USER:
        info["os_user"] = user.group(1)
    update_entity(ctx.accum["server_paths"], path, ctx.month, info)


def extract_server_paths(ctx) -> None:
    text = ctx.raw_text
    for pattern, os_name in ((_UNIX_HOME_RE, "unix"), (_UNIX_SYSTEM_RE, "unix"), (_UNIX_HOSTING_RE, "unix"),
                             (_UNIX_USERS_RE, "unix"),
                             (_WIN_BACKSLASH_RE, "windows"), (_WIN_DOUBLED_RE, "windows"),
                             (_WIN_SLASH_RE, "windows")):
        for m in pattern.finditer(text):
            if _after_attribute(text, m.start()):
                continue  # a URL path in an attribute, not a filesystem path
            _record(ctx, m.group(1), os_name)
    for m in _UNC_RE.finditer(text):
        _record(ctx, m.group(1), "unc")
    for m in _FILE_URI_RE.finditer(text):
        _record(ctx, m.group(1), "file_uri")


# What every Linux has: a tutorial that says to open /etc/apache2/apache2.conf
# or read /var/log/nginx/error.log tells nothing of the site's server. Such a
# path stays listed, no lead.
_EVERYWHERE_RE = re.compile(r"/(?:usr/(?:share|lib)|etc|var/(?:lib|log))/")


CATEGORY = CategorySpec(
    name="server_paths", level="LEAK", group="sensitive",
    label={"en": "Server paths", "fr": "Chemins serveur"},
    description={
        "en": "Absolute filesystem paths left in pages (/home/<account>/public_html, /var/www, C:\\inetpub, "
              "/Users/<name>, \\\\server\\share, file:///): the hosting panel, the stack, often an account name.",
        "fr": "Chemins absolus du système de fichiers laissés dans les pages (/home/<compte>/public_html, /var/www, "
              "C:\\inetpub, /Users/<nom>, \\\\serveur\\partage, file:///) : le panneau d'hébergement, la pile, souvent "
              "un nom de compte.",
    },
    fields=(("value", KEY), ("os", ""), ("panel", "")),
    value=("value",),
    extract=extract_server_paths,
    rules=(
        Rule("LEAK", "{count} server path(s) naming an account",
             "The account name of a hosting plan or a developer's machine: look it up with the host name, in "
             "breaches and code history", where=lambda item: bool(item.get("os_user")), key="leak.server_paths.accounts"),
        Rule("PIVOT", "{count} server path(s)",
             "The layout of the server: its panel, its web root, where its files are",
             where=lambda item: not item.get("os_user") and not _EVERYWHERE_RE.match(str(item.get("value") or "")),
             key="pivot.server_paths"),
    ),
    run_first=True,
    other_fields="`os_user`",
)
