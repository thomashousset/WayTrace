"""The URL inventory of a scan: every address the capture index lists, dated.

The index a scan reads has one row per capture: when, which URL, what the
server answered, the MIME type and a digest of the body. The scan keeps the
HTML pages answered 200, picks a few to download, and used to throw the rest
away: 30 to 55 % of rows that had already been paid for, and with them the
answer to "which addresses existed, when, and which ones went away".

Nothing here sends a request. The inventory is built from the rows the index
request has already brought back (services/cdx.py feeds them in as each page
of the index is parsed), kept with the cached index, and stored with the scan.

How it is built, and what it costs
----------------------------------
Rows are added one at a time and never kept: each one becomes 18 bytes in four
flat arrays (which address, when and what status, which digest, which MIME
type), and each address costs one entry in a dict keyed by a hash of its
normalised form plus a reference to the first URL seen for it. The rows
themselves, the parsed JSON, are freed by the index reader as before. The
per-address work (sorting its captures, compressing the statuses, deciding
its state) runs once, at the end.

The state of an address
-----------------------
The rule is written once, here, and in docs/API.md. It never claims a removal
without the capture that shows it:

* ``never_ok``    no capture of the address was answered 200.
* ``removed``     at least one capture was answered 200, and after the last of
                  them (and after any capture whose status the index does not
                  give) the archive came back and was answered 404 or 410
                  (``removed_by: "gone"``), or was redirected from that very
                  URL, same scheme and same host (``removed_by: "redirect"``).
                  A redirect from another form of the address (http to https,
                  the bare host to www) is the site pointing at the form that
                  answered 200, not a removal, and proves nothing. A 401, 403,
                  451 or 5xx proves nothing either. A 200 after a 404 is an
                  outage that ended, not a removal.
* ``live``        not removed, and the last 200 falls within the twelve months
                  that end with the latest capture the index holds for the
                  whole domain (``recent_since``).
* ``gone_quiet``  not removed, last answered 200 before that: either never
                  captured again, or captured with an answer that proves
                  nothing. The archive does not say it went away.

This mirrors what the report does for findings (extractor/presence.py): a
value is "removed" only when every page that carried it was captured again and
read without it, every reading since saying the same; the captures nobody read
after that day are counted beside it.

The index is a window: a capped number of rows, sorted by address, with one
capture per address and per month (``sampling: "monthly"``), or one capture
per address only when the index fell back to that query
(``"one_per_address"``), in which case no removal can be seen at all.

Addresses
---------
Two captures are of the same address when they differ only by the scheme, a
leading ``www.``, a default port (80, 443), a trailing dot on the host, the
case of the host, or tracking and session parameters (utm_*, fbclid, gclid,
PHPSESSID, ``;jsessionid=``...). Everything else is kept apart: the case of
the path (servers are case-sensitive), a trailing slash, the order and value
of any other parameter. This is the rule of extractor/finalize._page_address,
with the scheme and the noise of trackers taken out.
"""
from __future__ import annotations

import gzip
import heapq
import io
import json
import re
from array import array
from urllib.parse import unquote, urlsplit

# --- what an inventory holds ------------------------------------------------

STATES = ("live", "removed", "gone_quiet", "never_ok")
KINDS = ("page", "document", "archive", "script", "stylesheet", "image", "data", "other")

FORMAT_VERSION = 1

# The columns of a stored entry, in order. Timestamps are the index's own
# 14-digit numbers (YYYYMMDDhhmmss), as integers.
COLUMNS = (
    "key",          # the normalised address: host (no www, no default port) + path + query
    "urls",         # the archived URLs the links below point at, the last capture's first
    "kind",
    "sensitive",    # name of the rule its path matched, or None
    "state",
    "removed_by",   # "gone" or "redirect" when removed, else None
    "first",        # [timestamp, index in urls]
    "last",         # [timestamp, index in urls]
    "captures",
    "statuses",     # runs in time: [[status, first timestamp, last timestamp, captures], ...]
    "elided",       # runs left out at the start of `statuses` (MAX_RUNS)
    "codes",        # every status the address was answered, sorted (0: not given)
    "mimetypes",
    "versions",     # distinct content digests
    "size",         # largest `length` the index gave, None when it gives none
    "last_ok",      # [timestamp, index in urls] of the last 200, or None
    "gone",         # [timestamp, status, index in urls] of the capture that proves the removal
)
COL = {name: i for i, name in enumerate(COLUMNS)}

# Runs of statuses kept per address. An address that flips between two codes
# every month would otherwise store one run per capture. The state is decided
# on every capture, before this cut; only the display loses the oldest runs.
MAX_RUNS = 40
MAX_MIMETYPES = 6
# Archived URLs per address (forms of it: http/https, www or not, trackers).
# Captures of a further form are still counted, under the first one.
MAX_FORMS = 15
# Longer URLs are not kept: they are counted in rows_skipped. 2048 is also
# what a scan request accepts as a snapshot URL (models.WAYBACK_URL_RE).
MAX_URL_CHARS = 2048
# Distinct addresses one build holds in memory, whatever the setting. Rows of
# further addresses are counted in rows_skipped. A memory bound, not the
# setting: URL_INVENTORY_MAX (how many are stored) is applied when it ends.
BUILD_MAX_ADDRESSES = 250_000
# The window that makes an address "live": twelve months, the last one being
# the month of the latest capture of the domain.
RECENT_MONTHS = 12

_REMOVAL_GONE = frozenset({404, 410})

# --- addresses ----------------------------------------------------------------

# Parameters that say who sent the visitor, or which session they were in,
# and nothing about what was served. Compared in lower case.
_TRACKING_PARAMS = frozenset({
    "fbclid", "gclid", "gclsrc", "dclid", "msclkid", "yclid", "twclid", "ttclid",
    "igshid", "mc_cid", "mc_eid", "_ga", "_gl", "_hsenc", "_hsmi", "hsctatracking",
    "mkt_tok", "oly_anon_id", "oly_enc_id", "vero_id", "wickedid", "li_fat_id",
    "phpsessid", "jsessionid", "cfid", "cftoken", "sessionid", "sid_hash",
})
_SESSION_PATH_PARAM = re.compile(r";(?:jsessionid|phpsessid|sessionid)=[^/?#;]*", re.I)
_DEFAULT_PORTS = (80, 443)


def _clean_query(query: str) -> str:
    kept = []
    for part in query.split("&"):
        if not part:
            continue
        name = part.split("=", 1)[0].lower()
        if name.startswith("utm_") or name.startswith("aspsessionid") or name in _TRACKING_PARAMS:
            continue
        kept.append(part)
    return "&".join(kept)


# scheme://netloc path ?query, the shape of every URL the index gives. Read
# with one expression rather than urlsplit, which costs three times as much
# and runs once per row; anything stranger goes through urlsplit.
_URL_PARTS = re.compile(r"[a-zA-Z][a-zA-Z0-9+.-]*://([^/?#\[\]@]*)(?=[/?#]|\Z)([^?#]*)(?:\?([^#]*))?")


def _netloc_parts(url: str):
    m = _URL_PARTS.match(url)
    if m is not None:
        netloc, path, query = m.group(1), m.group(2), m.group(3) or ""
        host, colon, port_text = netloc.partition(":")
        if colon:
            if not port_text.isdigit() or ":" in port_text:
                raise ValueError("port")
            port = int(port_text)
            if port > 65535:
                raise ValueError("port")
        else:
            port = None
        return host.lower(), port, path, query
    parts = urlsplit(url)
    return parts.hostname, parts.port, parts.path, parts.query


def address_of(url: str) -> str | None:
    """The normalised address of an archived URL (see the module docstring),
    or None when the URL cannot be read."""
    try:
        host, port, path, query = _netloc_parts(url)
    except ValueError:
        return None
    if not host:
        return None
    host = host.rstrip(".")
    if host.startswith("www."):
        host = host[4:]
    if port and port not in _DEFAULT_PORTS:
        host = f"{host}:{port}"
    path = path or "/"
    if ";" in path:
        path = _SESSION_PATH_PARAM.sub("", path) or "/"
    query = _clean_query(query) if query else ""
    return f"{host}{path}?{query}" if query else f"{host}{path}"


def split_address(key: str) -> tuple[str, str]:
    """(host, path and query) of a normalised address."""
    cut = key.find("/")
    if cut < 0:
        return key, "/"
    return key[:cut], key[cut:]


def _bare_host(key: str) -> str:
    return split_address(key)[0].split(":", 1)[0]


def on_domain(key: str, domain: str) -> bool:
    host = _bare_host(key)
    return host == domain or host.endswith("." + domain)


# --- what an address is -----------------------------------------------------

_GENERIC_MIMES = frozenset({"", "-", "unk", "unknown", "application/octet-stream",
                            "binary/octet-stream", "application/x-unknown", "warc/revisit",
                            "application/download", "application/force-download"})

_MIME_KINDS = (
    ("page", ("text/html", "application/xhtml+xml")),
    ("stylesheet", ("text/css",)),
    ("script", ("application/javascript", "text/javascript", "application/x-javascript",
                "application/ecmascript", "text/ecmascript", "application/wasm")),
    ("image", ("image/",)),
    ("archive", ("application/zip", "application/x-zip", "application/x-tar", "application/gzip",
                 "application/x-gzip", "application/x-7z-compressed", "application/x-rar",
                 "application/vnd.rar", "application/x-bzip2", "application/x-xz",
                 "application/sql", "application/x-sql")),
    ("data", ("application/json", "text/json", "application/xml", "text/xml", "text/csv",
              "application/rss+xml", "application/atom+xml", "application/ld+json",
              "application/x-yaml", "text/yaml", "application/geo+json")),
    ("document", ("application/pdf", "application/msword", "application/vnd.ms-",
                  "application/vnd.openxmlformats-officedocument", "application/vnd.oasis.opendocument",
                  "application/rtf", "text/rtf", "text/plain", "application/epub+zip")),
)

_EXT_KINDS = {
    "page": ("html", "htm", "xhtml", "shtml", "php", "php3", "php4", "php5", "phtml", "asp",
             "aspx", "jsp", "jspx", "cfm", "cgi", "pl"),
    "document": ("pdf", "doc", "docx", "xls", "xlsx", "xlsm", "ppt", "pptx", "pps", "ppsx",
                 "odt", "ods", "odp", "rtf", "txt", "epub", "pages", "numbers", "key"),
    "archive": ("zip", "tar", "gz", "tgz", "bz2", "xz", "7z", "rar", "sql", "bak", "dump",
                "backup", "sqlite", "sqlite3", "mdb", "war", "jar", "iso", "dmg"),
    "script": ("js", "mjs", "cjs", "map", "wasm", "ts"),
    "stylesheet": ("css", "scss", "less"),
    "image": ("png", "jpg", "jpeg", "gif", "svg", "ico", "webp", "bmp", "tif", "tiff", "avif"),
    "data": ("json", "xml", "csv", "rss", "atom", "yaml", "yml", "geojson", "kml", "ics", "vcf"),
}
_EXT_KIND = {ext: kind for kind, exts in _EXT_KINDS.items() for ext in exts}


def _kind_of_mime(mime: str) -> str | None:
    """The kind a MIME type names, None when it names none (see
    _GENERIC_MIMES). A prefix ending in "/" or "-" covers its family, and
    any prefix covers its "." subtypes (vnd.oasis.opendocument.text)."""
    mime = (mime or "").split(";", 1)[0].strip().lower()
    if mime in _GENERIC_MIMES:
        return None
    for kind, prefixes in _MIME_KINDS:
        for p in prefixes:
            if mime == p or mime.startswith(p + ".") or (p[-1] in "/-" and mime.startswith(p)):
                return kind
    return "other"


def _extension(path: str) -> str:
    name = path.split("?", 1)[0].rsplit("/", 1)[-1].lower()
    if "." not in name:
        return ""
    return name.rsplit(".", 1)[-1]


def kind_of(ok_mime: str | None, any_mime: str | None, path: str) -> str:
    """What the archive served at this address: the MIME type of the last
    capture answered 200, when it says something; else the extension of the
    path; else the MIME type of any capture (an error page is HTML whatever
    was asked for, so it comes last); else "other"."""
    kind = _kind_of_mime(ok_mime) if ok_mime else None
    if kind:
        return kind
    kind = _EXT_KIND.get(_extension(path))
    if kind:
        return kind
    kind = _kind_of_mime(any_mime) if any_mime else None
    return kind or ("page" if not _extension(path) else "other")


# Paths whose name alone says that the file should not have been public.
# Ordered: the first rule that matches names it. Matched on the path, decoded
# and in lower case, never on the content (nothing is downloaded for this).
# The archives and the documents, whose names are words, are read as the
# report reads them (extractor/sensitive_names.py).
_SENSITIVE_RULES: tuple[tuple[str, re.Pattern], ...] = (
    ("vcs", re.compile(r"/\.(?:git|svn|hg|bzr)(?:/|$)|/cvs/(?:entries|root)$")),
    ("env", re.compile(r"/\.env(?:\.[a-z0-9_-]+)?$|/\.htpasswd$|/\.npmrc$|/\.pgpass$|/\.netrc$"
                       r"|/\.aws/credentials$|/\.ssh/|/\.docker/config\.json$")),
    ("key_material", re.compile(r"\.(?:pem|pfx|p12|ppk|jks|keystore|kdbx|ovpn)$"
                                r"|/id_(?:rsa|dsa|ecdsa|ed25519)(?:\.pub)?$"
                                r"|/[^/]*(?:private|server|ssl|tls|cert|domain)[^/]*\.key$")),
    ("db_dump", re.compile(r"\.(?:sql|sqlite|sqlite3|mdb|accdb|dump)(?:\.(?:gz|zip|bz2|xz|7z))?$")),
    ("config_backup", re.compile(r"/[^/]*(?:config|configuration|settings|database|db|local|"
                                 r"web|app|wp-config|parameters|secrets?)[^/]*"
                                 r"\.(?:php|inc|ini|json|ya?ml|xml|conf|config|cfg|py|rb|js|env)"
                                 r"(?:\.(?:bak|old|orig|save|swp|backup|copy|tmp|dist|\d{6,8})|~)$")),
    ("backup_file", re.compile(r"\.(?:bak|old|orig|save|swp|backup)$|~$")),
    ("config_file", re.compile(r"/(?:web\.config|\.htaccess|php\.ini|\.user\.ini|settings\.py|"
                               r"appsettings(?:\.[a-z]+)?\.json|application\.(?:properties|ya?ml)|"
                               r"docker-compose\.ya?ml|\.gitlab-ci\.yml|config\.(?:ya?ml|ini|json))$")),
    ("logs", re.compile(r"\.log(?:\.\d+)?(?:\.gz)?$|/(?:error|access|debug)_log$")),
    ("info_page", re.compile(r"/(?:phpinfo|info|php_info)\.php$|/server-(?:status|info)$"
                             r"|/(?:elmah|trace)\.axd$")),
    ("os_artifact", re.compile(r"/\.ds_store$|/thumbs\.db$|/desktop\.ini$")),
)


# Every rule above needs one of these in the last segment of the path, or a
# dot-directory ("/.git/", "/.ssh/") before it. Checked first, so the rules
# run on a few paths only: they cost several microseconds each, and the
# inventory asks once per address.
_GATE_EXTENSIONS = frozenset((
    "pem pfx p12 ppk jks keystore kdbx ovpn key pub sql sqlite sqlite3 mdb accdb dump "
    "gz zip bz2 xz 7z rar tar tgz bak old orig save swp backup copy tmp dist log "
    "csv tsv xls xlsx json xml txt ini config yml yaml py properties inc conf cfg rb js "
    "env db axd php pdf doc docx ods odt rtf ppt pptx").split())
_DOCUMENT_EXTENSIONS = frozenset("csv tsv xls xlsx ods json xml txt pdf doc docx odt rtf ppt pptx".split())
_GATE_NAMES = frozenset(("id_rsa id_dsa id_ecdsa id_ed25519 error_log access_log debug_log "
                         "server-status server-info entries root").split())


def sensitive_of(path: str) -> str | None:
    """Name of the rule a path matches, or None. Only obvious names: a flag
    that fires on half the site says nothing."""
    try:
        name = unquote(path.split("?", 1)[0])
        p = name.lower()
    except Exception:          # a path unquote cannot read is not flagged
        return None
    if not p or p == "/":
        return None
    last = p.rstrip("/").rsplit("/", 1)[-1]
    ext = last.rsplit(".", 1)[-1] if "." in last else ""
    if not ("/." in p or last.endswith("~") or last in _GATE_NAMES
            or ext in _GATE_EXTENSIONS or ext.isdigit()):
        return None
    for rule, pattern in _SENSITIVE_RULES:
        if pattern.search(p):
            return rule
    # Imported here: the package reads this module while it is being loaded.
    from services.extractor import sensitive_names
    if sensitive_names.ARCHIVE_RE.search(p):
        return "backup_archive" if sensitive_names.archive_level(name) == "LEAK" else None
    return "export" if ext in _DOCUMENT_EXTENSIONS and sensitive_names.is_sensitive_document(name) else None


# --- building ---------------------------------------------------------------

def _status_code(status) -> int:
    """The index's status as a number, 0 when it gives none ("-", empty, or a
    revisit record, which repeats an earlier answer without saying which)."""
    if isinstance(status, int):
        return status if 100 <= status <= 999 else 0
    if isinstance(status, str) and len(status) == 3 and status.isdigit():
        return int(status)
    return 0


def _ts14(ts) -> int | None:
    if not isinstance(ts, str) or not ts.isdigit() or not 4 <= len(ts) <= 14:
        return None
    return int(ts.ljust(14, "0"))


def _month_of(ts: int) -> int:
    """YYYYMM of a 14-digit timestamp."""
    return ts // 100_000_000


def _months_back(yyyymm: int, months: int) -> int:
    y, m = divmod(yyyymm, 100)
    total = y * 12 + (m - 1) - months
    return (total // 12) * 100 + total % 12 + 1


class Builder:
    """Collects index rows, one at a time, and turns them into an inventory.

    Not thread-safe, and not meant to be: one index read feeds one builder,
    from one thread at a time."""

    def __init__(self, domain: str):
        self.domain = (domain or "").lower()
        self._ids: dict[int, int] = {}       # hash of the address -> its number
        self._urls: list[str] = []           # number -> first archived URL of it
        self._forms: dict[int, list[str]] = {}   # number -> further archived URLs
        self._lengths: dict[int, int] = {}
        # One slot per row: address number; timestamp << 16 | status << 4 |
        # form; digest hash; MIME type number.
        self._ev_addr = array("I")
        self._ev = array("Q")
        self._ev_digest = array("I")
        self._ev_mime = array("H")
        self._mime_ids: dict[str, int] = {}
        self._mime_names: list[str] = []
        self.rows = 0
        self.rows_skipped = 0
        self._first_ts: int | None = None
        self._last_ts: int | None = None
        self._memo_url: str | None = None
        self._memo_key: str | None = None

    def add(self, row: dict) -> None:
        self.add_rows((row,))

    def add_rows(self, rows) -> None:
        """Rows as services.cdx.parse_cdx_rows gives them. The loop that runs
        once per index row: names are bound locally on purpose."""
        ids, urls, forms_of, lengths = self._ids, self._urls, self._forms, self._lengths
        ev_addr, ev, ev_digest, ev_mime = (self._ev_addr.append, self._ev.append,
                                           self._ev_digest.append, self._ev_mime.append)
        mime_ids, mime_names = self._mime_ids, self._mime_names
        domain, dotted = self.domain, "." + self.domain
        memo_url, memo_key = self._memo_url, self._memo_key
        first_ts, last_ts = self._first_ts, self._last_ts
        count = skipped = 0
        for row in rows:
            count += 1
            url = row.get("url")
            ts = _ts14(row.get("timestamp"))
            if not isinstance(url, str) or ts is None or len(url) > MAX_URL_CHARS:
                skipped += 1
                continue
            # Consecutive rows are often the same URL at another month: the
            # index is sorted by address.
            if url == memo_url:
                key = memo_key
            else:
                key = address_of(url)
                memo_url, memo_key = url, key
            if key is None:
                skipped += 1
                continue
            host = key[:key.find("/")] if "/" in key else key
            if ":" in host:
                host = host.split(":", 1)[0]
            if host != domain and not host.endswith(dotted):
                skipped += 1
                continue
            h = hash(key)
            n = ids.get(h)
            if n is None:
                if len(urls) >= BUILD_MAX_ADDRESSES:
                    skipped += 1
                    continue
                n = len(urls)
                ids[h] = n
                urls.append(url)
                form = 0
            elif urls[n] == url:
                form = 0
            else:
                forms = forms_of.get(n)
                if forms is None:
                    forms = forms_of[n] = []
                try:
                    form = forms.index(url) + 1
                except ValueError:
                    if len(forms) < MAX_FORMS - 1:
                        forms.append(url)
                        form = len(forms)
                    else:
                        form = MAX_FORMS      # one more form: counted, never linked
            status = row.get("status")
            status = int(status) if (isinstance(status, str) and len(status) == 3
                                     and status.isdigit()) else _status_code(status)
            mime = row.get("mimetype") or ""
            m = mime_ids.get(mime)
            if m is None:
                if len(mime_names) < 4000:
                    m = mime_ids[mime] = len(mime_names)
                    mime_names.append(mime)
                else:
                    m = 0xFFFF
            digest = row.get("digest")
            ev_addr(n)
            ev((ts << 16) | (status << 4) | form)
            ev_digest(((hash(digest) & 0xFFFFFFFF) or 1) if digest and digest != "-" else 0)
            ev_mime(m)
            length = row.get("length")
            if length is not None:
                try:
                    size = int(length)
                except (TypeError, ValueError):
                    size = -1
                if size > lengths.get(n, -1):
                    lengths[n] = size
            if first_ts is None or ts < first_ts:
                first_ts = ts
            if last_ts is None or ts > last_ts:
                last_ts = ts
        self.rows += count
        self.rows_skipped += skipped
        self._memo_url, self._memo_key = memo_url, memo_key
        self._first_ts, self._last_ts = first_ts, last_ts

    # --- the end ---------------------------------------------------------

    def _form_url(self, n: int, form: int) -> str:
        if form == 0 or form >= MAX_FORMS:
            return self._urls[n]
        return self._forms[n][form - 1]

    def _grouped(self) -> tuple[array, array]:
        """Row numbers grouped by address (a counting sort: two passes over
        the rows, no tuple per row), and where each address's rows start."""
        count = len(self._urls)
        starts = array("I", bytes(4 * (count + 1)))
        for n in self._ev_addr:
            starts[n + 1] += 1
        for n in range(count):
            starts[n + 1] += starts[n]
        fill = array("I", starts[:-1]) if count else array("I")
        order = array("I", bytes(4 * len(self._ev_addr)))
        for i, n in enumerate(self._ev_addr):
            order[fill[n]] = i
            fill[n] += 1
        return order, starts

    def _describe(self, n: int, rows: list[int], recent_since: int, full: bool):
        """Everything the inventory says about one address, from its rows.
        With full=False only what decides its place when the list is cut."""
        ev = self._ev
        rows.sort(key=ev.__getitem__)
        packed = [ev[i] for i in rows]
        mimes = self._ev_mime
        names = self._mime_names

        def mime(i):
            m = mimes[i]
            return names[m] if m < len(names) else ""
        last_ok = last_maybe = -1
        for j, p in enumerate(packed):
            st = (p >> 4) & 0x3FF
            if st == 200:
                last_ok = last_maybe = j
            elif st == 0:
                last_maybe = j
        key = address_of(self._urls[n]) or self._urls[n]
        path = split_address(key)[1]
        sensitive = sensitive_of(path)
        # A file nobody publishes on purpose, answered later with a page: the
        # error page of the site, or an application that serves its home for
        # every address. The file is the last copy that was not a page.
        if (last_ok > 0 and sensitive is not None and sensitive != "info_page"
                and _kind_of_mime(mime(rows[last_ok])) == "page"):
            for j in range(last_ok - 1, -1, -1):
                if (packed[j] >> 4) & 0x3FF == 200 and _kind_of_mime(mime(rows[j])) != "page":
                    last_ok = last_maybe = j
                    break
        state, removed_by, gone = "never_ok", None, None
        if last_ok >= 0:
            ok_form = packed[last_ok] & 0xF
            for j in range(last_maybe + 1, len(packed)):
                st = (packed[j] >> 4) & 0x3FF
                if st in _REMOVAL_GONE:
                    state, removed_by, gone = "removed", "gone", j
                    break
                # A redirect may be the site moving that address to another
                # form the index left out (one capture per month): a 404 or
                # a 410 after it says more, and takes its place.
                if (gone is None and 300 <= st < 400 and (packed[j] & 0xF) == ok_form
                        and ok_form < MAX_FORMS):
                    state, removed_by, gone = "removed", "redirect", j
            if gone is None:
                ok_month = _month_of(packed[last_ok] >> 16)
                state = "live" if ok_month >= recent_since else "gone_quiet"
        ok_mime = mime(rows[last_ok]) if last_ok >= 0 else None
        any_mime = mime(rows[-1])
        kind = kind_of(ok_mime, any_mime, path)
        if (kind == "page" and ok_mime is not None and sensitive is not None and sensitive != "info_page"
                and _kind_of_mime(ok_mime) != "page"):
            # Its copy says nothing of its type, and the page is that of an
            # error, served after it.
            kind = "other"
        first_ts, last_ts = packed[0] >> 16, packed[-1] >> 16
        if not full:
            return (key, kind, sensitive, state, len(packed), first_ts,
                    packed[last_ok] >> 16 if last_ok >= 0 else None,
                    packed[gone] >> 16 if gone is not None else None)
        # The archived URLs the links use: the last capture's form first.
        forms: list[int] = []

        def form_index(p) -> int:
            f = p & 0xF
            if f not in forms:
                forms.append(f)
            return forms.index(f)
        last = [last_ts, form_index(packed[-1])]
        first = [first_ts, form_index(packed[0])]
        ok = [packed[last_ok] >> 16, form_index(packed[last_ok])] if last_ok >= 0 else None
        gone_at = None
        if gone is not None:
            gone_at = [packed[gone] >> 16, (packed[gone] >> 4) & 0x3FF, form_index(packed[gone])]
        urls = [self._form_url(n, f) for f in forms]
        runs: list[list[int]] = []
        for p in packed:
            st, t = (p >> 4) & 0x3FF, p >> 16
            if runs and runs[-1][0] == st:
                runs[-1][2] = t
                runs[-1][3] += 1
            else:
                runs.append([st, t, t, 1])
        elided = max(0, len(runs) - MAX_RUNS)
        if elided:
            runs = runs[elided:]
        codes = sorted({(p >> 4) & 0x3FF for p in packed})
        seen_mimes: list[str] = []
        for i in reversed(rows):
            name = mime(i)
            if name and name not in seen_mimes:
                seen_mimes.append(name)
                if len(seen_mimes) >= MAX_MIMETYPES:
                    break
        digests = {self._ev_digest[i] for i in rows}
        digests.discard(0)
        return [key, urls, kind, sensitive, state, removed_by, first, last, len(packed),
                runs, elided, codes, seen_mimes, len(digests), self._lengths.get(n),
                ok, gone_at]

    def finish_packed(self, cap: int, sampling: str) -> bytes:
        """The inventory, compressed (see pack/unpack): what is said about
        every address (`summary`, counted over all of them) and the `cap`
        addresses that matter most (`entries`, in address order, see
        priority()). Each entry is written to the compressed stream as soon
        as it is described, so the whole list is never held in memory: for
        a 37 500-row index, that list alone weighed 20 MB."""
        count = len(self._urls)
        index_last_month = _month_of(self._last_ts) if self._last_ts else None
        recent_since = _months_back(index_last_month, RECENT_MONTHS - 1) if index_last_month else 0
        order, starts = self._grouped()
        summary = _empty_summary()
        summary.update({
            "rows_read": self.rows,
            "rows_skipped": self.rows_skipped,
            "sampling": sampling,
            "index_first": _month_text(_month_of(self._first_ts)) if self._first_ts else None,
            "index_last": _month_text(index_last_month) if index_last_month else None,
            "recent_since": _month_text(recent_since) if recent_since else None,
        })
        years = summary["years"]
        per_year: dict[int, int] = {}
        for p in self._ev:
            y = (p >> 16) // 10_000_000_000
            per_year[y] = per_year.get(y, 0) + 1
        for y, n in per_year.items():
            years.setdefault(f"{y:04d}", _empty_year())["captures"] = n

        def rows_of(n: int) -> list[int]:
            return list(order[starts[n]:starts[n + 1]])

        full = count <= cap
        if full:
            # Every address is kept: described once, in address order.
            keep = sorted(range(count), key=lambda n: address_of(self._urls[n]) or self._urls[n])
        else:
            # More addresses than may be kept: every one is counted here,
            # only the first `cap` in priority order are described in full.
            # A heap of `cap` entries at most, never one per address.
            def ranked():
                for n in range(count):
                    key, kind, sensitive, state, captures, first_ts, ok_ts, gone_ts = \
                        self._describe(n, rows_of(n), recent_since, False)
                    _count(summary, kind, sensitive, state, first_ts, ok_ts, gone_ts)
                    yield (priority(kind, sensitive, state), -captures, key, n)
            if cap > 0:
                chosen = heapq.nsmallest(cap, ranked())
            else:
                chosen = []
                for _ in ranked():
                    pass
            keep = [n for *_r, n in sorted(chosen, key=lambda r: r[2])]
        buf = io.BytesIO()
        with gzip.GzipFile(fileobj=buf, mode="wb", compresslevel=6, mtime=0) as out:
            # Nothing random, no clock: the same rows give the same bytes.
            head = {"v": FORMAT_VERSION, "domain": self.domain,
                    "columns": list(COLUMNS)}
            out.write(json.dumps(head, separators=(",", ":"))[:-1].encode("utf-8"))
            out.write(b',"entries":[')
            for i, n in enumerate(keep):
                d = self._describe(n, rows_of(n), recent_since, True)
                if full:
                    _count(summary, d[2], d[3], d[4], d[6][0], (d[15] or (None,))[0],
                           (d[16] or (None,))[0])
                out.write((b"," if i else b"") + json.dumps(d, separators=(",", ":")).encode("utf-8"))
            summary["addresses"] = count
            summary["kept"] = len(keep)
            summary["dropped"] = count - len(keep)
            summary["most_active_years"] = _most_active(years)
            # A list in year order, one row per year that has anything: what
            # a histogram is drawn from.
            summary["years"] = [{"year": y, **years[y]} for y in sorted(years)]
            out.write(b'],"summary":' + json.dumps(summary, separators=(",", ":")).encode("utf-8") + b"}")
        return buf.getvalue()

    def finish(self, cap: int, sampling: str) -> dict:
        """finish_packed, read back: the inventory as a dict."""
        return unpack(self.finish_packed(cap, sampling))


def priority(kind: str, sensitive: str | None, state: str) -> int:
    """Which addresses are kept first when there are more than the setting
    allows (lower is kept first):

    0. a sensitive name (a backup, a key, a configuration file, an export);
    1. removed, with the capture that proves it;
    2. documents, archives and data files;
    3. pages that answered 200 at some point;
    4. scripts and style sheets;
    5. the rest: pages that never answered 200, images, other files.

    Within a level, the most captured first, then by address."""
    if sensitive:
        return 0
    if state == "removed":
        return 1
    if kind in ("document", "archive", "data"):
        return 2
    if kind == "page" and state != "never_ok":
        return 3
    if kind in ("script", "stylesheet"):
        return 4
    return 5


def _empty_year() -> dict:
    return {"captures": 0, "appeared": 0, "removed": 0, "went_quiet": 0}


def _empty_summary() -> dict:
    return {
        "addresses": 0, "kept": 0, "dropped": 0,
        "by_state": {s: 0 for s in STATES},
        "by_kind": {k: 0 for k in KINDS},
        "sensitive": 0,
        "years": {},
    }


def _count(summary: dict, kind, sensitive, state, first_ts, ok_ts, gone_ts) -> None:
    summary["by_state"][state] += 1
    summary["by_kind"][kind] += 1
    if sensitive:
        summary["sensitive"] += 1
    years = summary["years"]
    years.setdefault(str(first_ts)[:4], _empty_year())["appeared"] += 1
    if state == "removed" and gone_ts:
        years.setdefault(str(gone_ts)[:4], _empty_year())["removed"] += 1
    elif state == "gone_quiet" and ok_ts:
        years.setdefault(str(ok_ts)[:4], _empty_year())["went_quiet"] += 1


def _most_active(years: dict) -> list[str]:
    ranked = sorted(years.items(), key=lambda kv: (-kv[1]["captures"], kv[0]))
    return [year for year, counts in ranked[:3] if counts["captures"]]


def _month_text(yyyymm: int) -> str:
    return f"{yyyymm // 100:04d}-{yyyymm % 100:02d}"


def build_packed(domain: str, rows, cap: int, sampling: str = "monthly") -> bytes:
    """An inventory from rows held in one list (an index answer that came
    without one, a test), compressed."""
    builder = Builder(domain)
    builder.add_rows(rows)
    return builder.finish_packed(cap, sampling)


def build(domain: str, rows, cap: int, sampling: str = "monthly") -> dict:
    return unpack(build_packed(domain, rows, cap, sampling))


def sampling_of(collapse: str | None) -> str:
    if collapse == "urlkey":
        return "one_per_address"
    if collapse == "timestamp:6":
        return "monthly"
    return collapse or "every_capture"


# --- storing ----------------------------------------------------------------

def pack(inventory: dict) -> bytes:
    return gzip.compress(json.dumps(inventory, separators=(",", ":")).encode("utf-8"), 6, mtime=0)


def unpack(blob: bytes) -> dict:
    data = json.loads(gzip.decompress(blob))
    if not isinstance(data, dict) or data.get("v") != FORMAT_VERSION or "entries" not in data:
        raise ValueError("not an inventory this version can read")
    return data


def attach_pages(inventory: dict, pages: list[dict], identical=()) -> dict:
    """What the scan did with each address: which ones it downloaded, and the
    latest capture of each it read through to the end. Read means downloaded
    whole, extracted, not cut by a limit of the extractor, and the page
    itself rather than an anti-robot screen or an outage: only such a reading
    says what a page did not carry (same rule as extractor.process_page).

    `identical` are the (url, timestamp) of captures nobody downloaded, whose
    content is that of one that was read: read too, at their date.

    `pages` maps address -> [latest capture downloaded, latest capture read or
    None]; it covers every page of the scan, kept in the list or not."""
    seen: dict[str, list] = {}
    for p in pages or ():
        if p.get("html") is None:
            continue
        key = address_of(p.get("url") or "")
        ts = _ts14(p.get("timestamp"))
        if key is None or ts is None:
            continue
        mark = seen.setdefault(key, [0, None])
        if ts > mark[0]:
            mark[0] = ts
        if not any(p.get(k) for k in ("unextracted", "extraction", "truncated", "not_the_page")):
            if mark[1] is None or ts > mark[1]:
                mark[1] = ts
    for url, timestamp in identical:
        mark, ts = seen.get(address_of(url)), _ts14(timestamp)
        if mark is not None and ts is not None and ts > (mark[1] or 0):
            mark[1] = ts
    inventory["pages"] = seen
    summary = inventory.setdefault("summary", _empty_summary())
    summary["downloaded"] = sum(1 for e in inventory.get("entries") or () if e[0] in seen)
    summary["downloaded_total"] = len(seen)
    return inventory


# --- reading, for the API -----------------------------------------------------

WAYBACK = "https://web.archive.org/web/{ts}/{url}"


def _date(ts: int | None) -> str | None:
    if not ts:
        return None
    s = f"{ts:014d}"
    return f"{s[:4]}-{s[4:6]}-{s[6:8]}"


def _link(ts: int, url: str) -> str:
    return WAYBACK.format(ts=f"{ts:014d}", url=url)


def entry_view(e: list, pages: dict | None = None) -> dict:
    """One stored entry as the API gives it."""
    key, urls = e[0], e[1]
    host, path = split_address(key)
    first, last, ok, gone = e[6], e[7], e[15], e[16]
    mark = (pages or {}).get(key)
    view = {
        "address": key,
        "url": urls[0],
        "host": host,
        "path": path,
        "kind": e[2],
        "sensitive": e[3],
        "state": e[4],
        "removed_by": e[5],
        "first_seen": _date(first[0]),
        "last_seen": _date(last[0]),
        "captures": e[8],
        "statuses": [{"status": st or None, "from": _date(a), "to": _date(b), "captures": c}
                     for st, a, b, c in e[9]],
        "statuses_elided": e[10],
        "codes": [c or None for c in e[11]],
        "mimetypes": e[12],
        "versions": e[13],
        "size": e[14],
        "last_ok": _date(ok[0]) if ok else None,
        "gone": ({"date": _date(gone[0]), "status": gone[1], "capture_url": _link(gone[0], urls[gone[2]])}
                 if gone else None),
        "downloaded": mark is not None,
        "read_last": _date(mark[1]) if mark and mark[1] else None,
        "first_capture_url": _link(first[0], urls[first[1]]),
        "last_capture_url": _link(last[0], urls[last[1]]),
        "last_ok_capture_url": _link(ok[0], urls[ok[1]]) if ok else None,
    }
    return view


_DATE_RE = re.compile(r"^([0-9]{4})(?:-([0-9]{2})(?:-([0-9]{2}))?)?\Z")


def parse_bound(text: str | None, upper: bool) -> int | None:
    """YYYY, YYYY-MM or YYYY-MM-DD as a 14-digit timestamp bound: the start
    of that period, or its end when `upper`. Raises ValueError."""
    if not text:
        return None
    m = _DATE_RE.match(text.strip())
    if not m:
        raise ValueError("dates are YYYY, YYYY-MM or YYYY-MM-DD")
    y, mo, d = m.group(1), m.group(2), m.group(3)
    if upper:
        return int(y + (mo or "12") + (d or "31") + "235959")
    return int(y + (mo or "01") + (d or "01") + "000000")


SORTS = {
    "first_seen": lambda e: (e[6][0], e[0]),
    "last_seen": lambda e: (e[7][0], e[0]),
    "captures": lambda e: (e[8], e[0]),
    "address": lambda e: e[0],
}


def parse_status(text: str | None) -> tuple[int, int] | None:
    """A status filter: one code (404) or a class (4xx), as an inclusive
    range. Raises ValueError."""
    if not text:
        return None
    t = text.strip().lower()
    if len(t) == 3 and t[0] in "12345" and t[1:] == "xx":
        base = int(t[0]) * 100
        return base, base + 99
    if len(t) == 3 and t.isdigit() and 100 <= int(t) <= 999:
        return int(t), int(t)
    raise ValueError("status is a code (404) or a class (4xx)")


def select(inventory: dict, *, states=None, kinds=None, status: tuple[int, int] | None = None,
           q: str | None = None, date_from: int | None = None, date_to: int | None = None,
           sensitive: bool | None = None, downloaded: bool | None = None,
           sort: str = "first_seen") -> list[list]:
    """The entries that pass every filter given, in the order asked for.
    `sort` is a key of SORTS, "-" in front for the reverse order. `status`
    keeps the addresses answered at least once with a code in that range;
    `date_from`/`date_to`, those whose captures span overlaps the period."""
    pages = inventory.get("pages") or {}
    needle = (q or "").strip().lower()
    out = []
    for e in inventory.get("entries") or ():
        if states and e[4] not in states:
            continue
        if kinds and e[2] not in kinds:
            continue
        if status is not None and not any(status[0] <= c <= status[1] for c in e[11]):
            continue
        if sensitive is not None and bool(e[3]) != sensitive:
            continue
        if downloaded is not None and (e[0] in pages) != downloaded:
            continue
        if date_from is not None and e[7][0] < date_from:
            continue
        if date_to is not None and e[6][0] > date_to:
            continue
        if needle and needle not in e[0].lower():
            continue
        out.append(e)
    reverse = sort.startswith("-")
    out.sort(key=SORTS[sort.lstrip("-")], reverse=reverse)
    return out
