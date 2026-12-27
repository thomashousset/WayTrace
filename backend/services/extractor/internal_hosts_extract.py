"""internal_hosts: names of machines that only exist inside a network.

``internal_ips`` gives the private addresses a page lets out; the names were
lost: ``srv-files01`` in a link of an intranet archived by accident,
``GMSQL01.corp.acme.local`` in a SQL Server error, ``http://print02:631/``,
``redis-master.prod.svc.cluster.local`` in the configuration of an
application. A name says what the machine does, how the company numbers its
servers, and often the name of its Active Directory domain.

Three shapes, each with its own proof (``kind``):

* ``suffix``: a name under a suffix the public DNS does not serve (.local,
  .lan, .corp, .internal, .intra...). ``window.local`` is one too, so the name
  must be written as a host is: after ``//``, ``@`` or a quote, or outside of
  scripts with three labels.
* ``url``: ``http://name/`` with no dot. A mistyped link has that shape
  (``http://contact/``): kept with a digit or a hyphen in the name, a port, or
  a name servers are given.
* ``share``: the server of a Windows share, ``\\\\server\\folder`` or
  ``file://server/folder``.
"""
from __future__ import annotations

import bisect
import re

from .helpers import update_entity
from .registry import KEY, CategorySpec, Rule

_SUFFIXES = r"(?:local|lan|intra|intranet|corp|internal|localdomain|private|priv|localnet|home\.arpa|lokal)"
# Read from the dot of the suffix backwards, and from the "//" of a link: a
# script has a word at every step and few of those.
_SUFFIX_RE = re.compile(r"\." + _SUFFIXES + r"(?![\w\-(\[]|\.\w)", re.IGNORECASE)
_NAME_BEFORE_RE = re.compile(r"(?<![\w.\-])[A-Za-z0-9_][A-Za-z0-9_\-]{0,62}(?:\.[A-Za-z0-9_][A-Za-z0-9_\-]{0,62}){0,5}$")
_URL_RE = re.compile(r"//([A-Za-z0-9][A-Za-z0-9_\-]{1,62})(:\d{2,5})?(?=[/\"'<>\s?#)\\]|$)")
# As server_paths reads them: two backslashes, or the four of a JSON string.
_SHARE_RE = re.compile(
    r"\\\\(?<![\\\w:]\\\\)\\{0,2}([A-Za-z0-9][A-Za-z0-9._\-]{2,62})\\{1,2}[A-Za-z0-9$][\w$.\-]")
_FILE_RE = re.compile(r"file:(?:/{2}|/{4,5}|\\\\)([A-Za-z0-9][A-Za-z0-9._\-]{2,62})[/\\]", re.IGNORECASE)
_SCRIPT_RE = re.compile(r"<(/?)script", re.IGNORECASE)
_XITI_HOST_RE = re.compile(r"log[a-z]\d{1,5}", re.IGNORECASE)

# Names servers are given when they have neither a digit nor a hyphen.
_SERVER_NAMES = frozenset("""
    intranet extranet portal sharepoint exchange mail webmail smtp imap ldap proxy gateway backup jenkins gitlab git svn
    jira confluence wiki redmine glpi nagios zabbix grafana kibana elasticsearch mysql postgres mssql oracle mongodb redis
    rabbitmq kafka tomcat nexus sonar sonarqube vcenter citrix erp crm sap ged compta storage nas fileserver printserver
    devserver testserver staging preprod recette
""".split())
# What a documentation or a template writes where the name goes.
_NOBODY = frozenset("""
    localhost host hostname myhostname your-host yourhost your-server yourserver your-domain yourdomain server servername
    server-name my-server myserver my-host myhost server1 server2 host1 host2 domain domain-name example your-site
    yoursite my-site mysite ip-address some-host site-url base-url api-url
    serveur monserveur mon-serveur votre-serveur nomserveur nom-serveur nomduserveur nom-du-serveur
    raspberrypi.local homeassistant.local octopi.local kubernetes.default.svc.cluster.local
    my-svc.my-namespace.svc.cluster.local
""".split())
# The companies of Microsoft's documentation, and the domain of a template.
_NO_COMPANY = frozenset(("contoso", "fabrikam", "northwind", "adatum", "example", "exemple", "mydomain", "yourdomain",
                         "mondomaine", "votredomaine"))
# The first word of a package or a namespace: io.netty.util.internal.
_NAMESPACES = frozenset(("io", "java", "javax", "jdk", "sun", "kotlin", "scala", "microsoft", "system", "windows"))
# The first word of a chain of properties, in a script.
_CODE_WORDS = frozenset("""
    this self window document module exports config options settings props state data event console process env app
    location navigator angular jquery angularjs vue react store local
""".split())
_FILE_NAMES = frozenset(("env", "docker-compose", "settings", "config", "application", "appsettings", "conf", "php"))


def _script_marks(ctx) -> tuple[list[int], list[bool]]:
    marks = ctx.cache.get("script_marks")
    if marks is None:
        found = [(m.start(), not m.group(1)) for m in _SCRIPT_RE.finditer(ctx.raw_text)]
        marks = ctx.cache["script_marks"] = ([a for a, _ in found], [b for _, b in found])
    return marks


def _in_script(ctx, at: int) -> bool:
    if ctx.file is not None:
        return ctx.file == "script"
    starts, opens = _script_marks(ctx)
    i = bisect.bisect_right(starts, at) - 1
    return i >= 0 and opens[i]


def _xiti_collector(ctx, m) -> bool:
    """xtsd = "http://logc5" in a Xiti tag: the start of a host of the
    service, which the script completes with ".xiti.com"."""
    text = ctx.raw_text
    if m.group(2) or text[m.end():m.end() + 1] not in ("'", '"') or not _XITI_HOST_RE.fullmatch(m.group(1)):
        return False
    if ctx.file is not None:
        return ctx.file == "script" and "xtsite" in text
    starts, opens = _script_marks(ctx)
    i = bisect.bisect_right(starts, m.start()) - 1
    return i >= 0 and opens[i] and "xtsite" in text[starts[i]:starts[i + 1] if i + 1 < len(starts) else len(text)]


def _record(ctx, name: str, kind: str) -> None:
    name = name.strip(".-_")
    if len(name) < 3 or name.lower() in _NOBODY or name.isdigit():
        return
    update_entity(ctx.accum["internal_hosts"], name.lower(), ctx.month, {"value": name, "kind": kind})


def _is_host(ctx, name: str, start: int) -> bool:
    labels = name.lower().split(".")
    if labels[0] in _CODE_WORDS or labels[0] in _FILE_NAMES or labels[0] in ("www", "example", "domain", "org", "com", "net"):
        return False
    if len(labels) > 1 and labels[-2] in _NO_COMPANY:
        return False
    # A service announced on the local network (_ipp._tcp.local), not a
    # machine; nor is the id of an element (opt-networking.sits._name_.local).
    if any(label.startswith("_") or label in ("tcp", "udp") for label in labels):
        return False
    text = ctx.raw_text
    before = text[max(0, start - 2):start]
    if before == "//" or before[-1:] in ("@", "\\"):
        return True
    if labels[0] in _NAMESPACES:
        return False
    named = any(c.isdigit() or c == "-" for c in labels[0]) or len(labels) > 3
    if before[-1:] in ("'", '"', "`"):
        # A quoted string of a script may be a key ("app.settings.local").
        return len(labels) > 2 and named
    return len(labels) > 2 and named and not _in_script(ctx, start)


def extract_internal_hosts(ctx) -> None:
    text = ctx.raw_text
    for m in _SUFFIX_RE.finditer(text):
        before = text[max(0, m.start() - 200):m.start()]
        name = _NAME_BEFORE_RE.search(before, max(0, len(before) - 130))
        if name and _is_host(ctx, name.group() + m.group(), m.start() - len(name.group())):
            _record(ctx, name.group() + m.group(), "suffix")
    for m in _URL_RE.finditer(text):
        if text[max(0, m.start() - 6):m.start()].lower().rpartition("http")[2] not in (":", "s:"):
            continue
        name = m.group(1).lower()
        if name in _NOBODY or not any(c.isalpha() for c in name) or _xiti_collector(ctx, m):
            continue
        if name in _SERVER_NAMES or any(c.isdigit() or c == "-" for c in name) or m.group(2):
            _record(ctx, m.group(1), "url")
    for pattern in (_SHARE_RE, _FILE_RE):
        for m in pattern.finditer(text):
            name = m.group(1)
            # "\\d+\\w" of a script is not a share; an address is internal_ips'.
            if re.fullmatch(r"[\d.]+", name) or (pattern is _SHARE_RE and _in_script(ctx, m.start())
                                                 and not any(c.isdigit() or c == "-" for c in name)):
                continue
            _record(ctx, name, "share")


CATEGORY = CategorySpec(
    name="internal_hosts", level="LEAK", group="sensitive",
    label={"en": "Internal host names", "fr": "Noms de machines internes"},
    description={
        "en": "Names of machines that only exist inside a network (srv-files01, sql01.corp.acme.local, "
              "http://print02:631/, \\\\server\\share), left in links, errors, comments and configurations: what "
              "each machine does, how servers are named, the Active Directory domain.",
        "fr": "Noms de machines qui n'existent qu'à l'intérieur d'un réseau (srv-files01, sql01.corp.acme.local, "
              "http://print02:631/, \\\\serveur\\partage), laissés dans des liens, des erreurs, des commentaires et des "
              "configurations : le rôle de chaque machine, la façon de nommer les serveurs, le domaine Active Directory.",
    },
    fields=(("value", KEY), ("kind", "")),
    value=("value",),
    extract=extract_internal_hosts,
    rules=(
        Rule("LEAK", "{count} internal host name(s)",
             "The name of a machine nobody reaches from outside: its role, and the internal domain, which certificates "
             "and other leaks may show too", key="leak.internal_hosts"),
    ),
    run_first=True,
)
