"""error_messages: error pages and stack traces the archive kept.

A page archived the day the database was down: ``Warning: mysql_connect():
Access denied for user 'acme_prod'@'10.0.3.12' in
/home/acmeweb/public_html/inc/db.php on line 12``. It gives the SQL user, an
internal host, the web root, the hosting account and the engine's version.
Each family is one pattern anchored on a phrase the software always writes.

The risk is the forum post, the blog or the documentation that quotes an
error. A message is kept as ``rendering: quoted``, and ranks as a leak only
when the file it names carries a label of the target domain, when it stands
in code (``<pre>``, ``<code>``, ``<samp>``...), in a quotation, in a title, an
attribute or the structured data of the page, after words of its paragraph,
or on a page that presents text (a post of a forum, a block of coloured code,
a generated manual). The page of a server that failed (Tomcat, mod_python,
ASP.NET, the debug pages of Rails, Symfony and Laravel) shows its own: there
every message is a leak, and so is the markup PHP writes itself
(``<b>Warning</b>``). A message shown by one capture is a leak whatever the
others quote. One finding per (family, file and line) or (family, message):
an error banner repeated on 300 pages is one row.
"""
from __future__ import annotations

import bisect
import re

from . import prefilter
from .assigned_secrets_extract import mask_secrets
from .helpers import update_entity
from .registry import KEY, CategorySpec, Rule

_QUOTING = ("pre", "code", "blockquote", "textarea", "xmp", "samp", "kbd", "tt", "q")
_INLINE = ("samp", "kbd", "tt", "q")
# What only a page that presents text has: a post, a thread, a manual, a block
# of coloured code. An error there is what the page speaks of.
_PUBLISHED_RE = re.compile(
    r"\bclass=[\"'][^\"'<>]{0,200}\b(?:postbody|crayon-|syntaxhighlighter|codebox|bbcode|blob-code|s-prose"
    r"|md-content|comment-copy"
    # a block of Sphinx, not any class of a theme that starts with "highlight-"
    r"|highlight-[\w+-]{1,40}(?: notranslate)?[\"']>\s{0,20}<div class=[\"']highlight[\"'])"
    r"|\bid=[\"'](?:post_message_|msg_)\d|\bcontent=[\"'](?:Docutils|mkdocs|Jekyll|Hugo|MediaWiki|DokuWiki)", re.IGNORECASE)
# The page of a server that failed: what it puts in <pre> is its own.
_ERROR_PAGE_RE = re.compile(
    r"<title>[^<]{0,200}Error report</title>|<h1>\s{0,5}HTTP Status \d{3}|<h1>Software error:</h1>|\bMOD_PYTHON ERROR\b"
    r"|<h1>\s{0,5}Server Error in '"
    # the debug pages of Rails, Symfony and Laravel, which put the message in their <h1> or <title>
    r"|\bRails\.root: |\bRAILS_ROOT: |<title>Action Controller: Exception caught|\bclass=\"[^\"<>]{0,80}\b(?:exception-message|exc-message)\b",
    re.IGNORECASE)
_BLOCK_RE = re.compile(r"<(/?)(p|li|dd|h[1-6]|title|div|td|th|body|br|hr|table)\b[^<>]{0,300}>", re.IGNORECASE)
# What the page says of itself to a search engine.
_LD_RE = re.compile(r"<script[^<>]{0,200}application/ld\+json[^<>]{0,200}>[^<]{0,20000}", re.IGNORECASE)
_TAG_RE = re.compile(r"<[^<>]{0,200}>")
_SPACES_RE = re.compile(r"\s+")
_MESSAGE = 300
_TAIL = r"(?:[^\s<>\"|–—.]|\.(?=\S)|[ \t](?![-–—|][ \t])){0,120}"

# family -> pattern. Named groups, when the family has them: file, line,
# db_user, db_host, version.
_FAMILIES: dict[str, re.Pattern] = {
    "php": re.compile(
        r"<b>(?:Warning|Fatal error|Parse error|Notice|Deprecated|Strict Standards|Catchable fatal error)</b>:"
        r"\s{0,8}[^\n]{5,400}?\sin\s{1,4}<b>(?P<file>[^<>\n]{3,260})</b>\s{1,4}on line\s{1,4}<b>(?P<line>\d{1,6})</b>"
        r"|(?:PHP )?(?:Warning|Fatal error|Parse error|Notice|Deprecated):\s+[^\n<>]{5,300}?"
        r" in (?P<file2>(?:/|[A-Za-z]:\\)[^\s<>:]{3,260}) on line (?:<i>)?(?P<line2>\d{1,6})"),
    "mysql": re.compile(
        r"You have an error in your SQL syntax; check the manual that corresponds to your (?P<version>MySQL|MariaDB)"
        r" server version"
        r"|Access denied for user '(?P<db_user>[^'\n]{1,64})'@'(?P<db_host>[^'\n]{1,255})'"
        r"|Table '[\w.$\-]{1,128}' doesn't exist|Unknown column '[^'\n]{1,64}' in '"),
    "postgres": re.compile(
        r"pg_(?:query|exec|connect)\(\)[^<\n]{0,120}(?:ERROR|failed)|PG::\w{1,40}Error"
        r"|ERROR:\s+(?:syntax error at or near|relation \"[^\"\n]{1,128}\" does not exist)"),
    "mssql": re.compile(
        r"Microsoft OLE DB Provider for (?:SQL Server|ODBC Drivers)|\[Microsoft\]\[ODBC [^\]\n]{1,60}\]"
        r"|Unclosed quotation mark after the character string|System\.Data\.SqlClient\.SqlException"
        r"|Incorrect syntax near '"),
    # The text of the message, to the end of its line or sentence: not the
    # name of the blog after it ("ORA-00942: ... | Carnet DBA").
    "oracle": re.compile(r"\bORA-\d{5}:" + _TAIL),
    # "SQLSTATE[42S02]: ..." or "SQLSTATE[HY000] [2002] ...", never the code
    # a sentence explains.
    "sqlstate": re.compile(r"SQLSTATE\[[0-9A-Z]{5}\](?::|\s?\[)" + _TAIL),
    "java": re.compile(
        r"\b(?:java|javax|org|com|net|io)\.[\w.$]{3,120}(?:Exception|Error)\b[^\n<]{0,200}"
        r"(?:\s|<br\s{0,3}/?>|&#9;|&nbsp;){1,20}at\s{1,3}[\w.$<>]{3,200}\([\w$]{1,80}\.java:(?P<line>\d{1,6})\)"),
    "dotnet": re.compile(
        r"Server Error in '[^'\n]{0,120}' Application\."
        r"|Version Information:(?:&nbsp;|\s){0,10}Microsoft \.NET Framework Version:\s{0,3}(?P<version>[\d.]{3,30});"),
    "python": re.compile(
        r"Traceback \(most recent call last\):(?:\s|<[^<>\n]{1,40}>){0,20}File (?:\"|&quot;)(?P<file>[^\"&\n]{3,260})"
        r"(?:\"|&quot;), line (?P<line>\d{1,6})"),
    "django_debug": re.compile(r"You're seeing this error because you have <code>DEBUG = True</code>"),
    "rails": re.compile(r"\b(?:ActionController::RoutingError|ActiveRecord::\w{3,60}|ActionView::Template::Error)\b"),
    "node": re.compile(r"\bat (?:[\w.$<>\[\] ]{1,80} )?\((?P<file>/[^\s():]{3,200}\.(?:js|ts|mjs|cjs)):(?P<line>\d{1,6}):\d{1,6}\)"),
    "laravel": re.compile(r"Whoops, looks like something went wrong\.|Illuminate\\{1,2}[A-Z]\w{1,40}\\{1,2}[A-Z]\w{1,60}Exception"),
    "wordpress_db": re.compile(r"WordPress database error:?\s{0,5}(?:</?\w{1,10}>\s{0,5}){0,4}\[[^\]\n]{5,200}\]"),
    "coldfusion": re.compile(
        r"ColdFusion was looking at the following text|coldfusion\.runtime\.\w{3,60}"
        r"|The error occurred in <b>(?P<file>[^<>:\n]{3,200}\.cf[mc])"),
    "tomcat": re.compile(r"Apache Tomcat/(?P<version>\d{1,2}\.\d{1,3}(?:\.\d{1,4})?)(?: - Error report|</h3>)"),
    "asp_classic": re.compile(
        r"Microsoft VBScript (?:runtime|compilation)\s{0,5}(?:</font>)?\s{0,5}(?:<font[^<>]{0,100}>)?\s{0,5}error '800a[0-9a-f]{4}'"
        r"|ADODB\.\w{3,30}\s{0,5}(?:</font>)?\s{0,5}(?:<font[^<>]{0,100}>)?\s{0,5}error '800a[0-9a-f]{4}'"),
    "perl": re.compile(r"<h1>Software error:</h1>| at (?P<file>/[^\s<>]{3,200}\.(?:pl|pm|cgi)) line (?P<line>\d{1,6})\."),
    "go": re.compile(r"\bgoroutine \d{1,6} \[running\]:|panic: runtime error:"),
}


def _quoted_spans(text: str) -> tuple[list[int], list[tuple[int, int]]]:
    low = prefilter.lowered(text)
    if len(low) != len(text):
        low = text
    spans: list[tuple[int, int]] = [m.span() for m in _LD_RE.finditer(text)]
    for name in _QUOTING:
        opening, closing = f"<{name}", f"</{name}"
        i = low.find(opening)
        while i != -1:
            after = i + len(opening)
            if after < len(low) and (low[after].isalnum() or low[after] in "-_"):
                i = low.find(opening, after)
                continue
            end = low.find(closing, after)
            if end == -1:
                # An unclosed <pre> runs to the end of the page; a "<q" or a
                # "<tt" without its end tag is a comparison of a script.
                if name not in _INLINE:
                    spans.append((i, len(text)))
                break
            spans.append((i, end))
            i = low.find(opening, end)
    # One span per passage: a <kbd> in a <pre> would hide the <pre> from _quoted.
    merged: list[tuple[int, int]] = []
    for start, end in sorted(spans):
        if merged and start < merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return [s for s, _ in merged], merged


def _quoted(starts, spans, pos: int) -> bool:
    k = bisect.bisect_right(starts, pos) - 1
    return k >= 0 and spans[k][0] < pos < spans[k][1]


def _spoken_of(text: str, m: re.Match, kind: str) -> bool:
    """The page speaks of the message: it stands in an attribute, a title, or
    after words of the same paragraph."""
    pos = m.start()
    before = text[max(0, pos - 400):pos]
    if before.rfind("<") > before.rfind(">"):
        return True
    blocks = list(_BLOCK_RE.finditer(before))
    if not blocks or blocks[-1].group(1):
        return False
    block, words = blocks[-1].group(2).lower(), len(_TAG_RE.sub(" ", before[blocks[-1].end():]).split())
    if block == "title" or block[0] == "h" and block != "hr":
        return kind not in ("tomcat", "dotnet")
    # After "Warning: mysql_connect():" or "WordPress database error: [", the
    # message is the one the software prints, not words about it.
    return block in ("p", "li", "dd") and words >= 2 and not _TAG_RE.sub(" ", before).rstrip().endswith((":", "["))


def _labels(domain: str) -> list[str]:
    # "acme-corp.fr" -> ["acme-corp", "acmecorp"]: what a path of the site
    # names it by (/home/acmecorp/, /var/www/acme-corp.fr/).
    head = domain.lower().split(".")[0]
    return [label for label in {head, head.replace("-", "")} if len(label) >= 4]


def _group(m: re.Match, *names: str) -> str:
    groups = m.groupdict()
    for name in names:
        if groups.get(name):
            return groups[name]
    return ""


def extract_error_messages(ctx) -> None:
    text = ctx.raw_text
    starts = spans = published = failed = None
    own: list[tuple[int, int]] = []   # the messages in PHP's own markup: what they hold is theirs
    labels = _labels(ctx.domain)
    store = ctx.accum["error_messages"]
    for kind, pattern in _FAMILIES.items():
        for m in pattern.finditer(text):
            if spans is None:
                starts, spans = _quoted_spans(text)
                failed = _ERROR_PAGE_RE.search(text) is not None
                published = not failed and _PUBLISHED_RE.search(text) is not None
            message = mask_secrets(_SPACES_RE.sub(" ", _TAG_RE.sub(" ", m.group(0))).strip())[:_MESSAGE]
            file = _group(m, "file", "file2")
            line = _group(m, "line", "line2")
            if _quoted(starts, spans, m.start()):
                quoted = not failed
            else:  # the markup a software writes itself (PHP's <b>Warning</b>) is no quotation
                if m.group(0).startswith("<"):
                    bisect.insort(own, m.span())
                k = bisect.bisect_right(own, (m.start(), len(text))) - 1
                mine = k >= 0 and own[k][0] <= m.start() < own[k][1]
                quoted = not mine and not failed and (published or _spoken_of(text, m, kind))
            rendering = "quoted" if quoted else "rendered"
            on_target = bool(file) and any(label in file.lower() for label in labels)
            info = {"value": f"{kind}: {message[:200]}", "kind": kind, "message": message,
                    "rendering": rendering, "leak": rendering == "rendered" or on_target}
            if file:
                info["file"] = file
            if line:
                info["line"] = line
            for name in ("db_user", "db_host", "version"):
                if _group(m, name):
                    info["product_version" if name == "version" else name] = _group(m, name)
            key = f"{kind}|{file}:{line}" if file else f"{kind}|{message[:160]}"
            update_entity(store, key, ctx.month, info)
            if info["leak"] and not store[key]["leak"]:  # quoted on one page, shown by another: shown
                store[key].update(rendering=info["rendering"], leak=True)


CATEGORY = CategorySpec(
    name="error_messages", level="LEAK", group="sensitive",
    label={"en": "Error messages", "fr": "Messages d'erreur"},
    description={
        "en": "Error pages and stack traces archived as the server showed them (PHP, SQL engines, Java, .NET, "
              "Python, Rails, Node, Tomcat…): file paths, database users and hosts, software versions.",
        "fr": "Pages d'erreur et traces de pile archivées telles que le serveur les affichait (PHP, moteurs SQL, Java, "
              ".NET, Python, Rails, Node, Tomcat…) : chemins de fichiers, utilisateurs et hôtes de base de données, "
              "versions des logiciels.",
    },
    fields=(("value", KEY), ("kind", ""), ("message", ""), ("rendering", ""), ("leak", False)),
    value=("value",),
    extract=extract_error_messages,
    rules=(
        Rule("LEAK", "{count} error message(s) shown by the site's own pages",
             "The message names files, accounts and versions of the server at that date",
             where=lambda item: bool(item.get("leak")), key="leak.error_messages"),
        Rule("CONTEXT", "{count} error message(s) quoted in a page",
             "Quoted in a post or a documentation page: about the software, not necessarily this server",
             where=lambda item: not item.get("leak"), key="context.error_messages.quoted"),
    ),
    run_first=True,
    other_fields="`file`, `line`, `db_user`, `db_host`, `product_version`",
)
