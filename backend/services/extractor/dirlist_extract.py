"""Directory listing detection in archived HTML pages."""
from __future__ import annotations

import re
from urllib.parse import unquote, urlparse

# A tag is read up to the next tag of the same name at most ("(?!<a)"): an
# unclosed "<a" or "<th" repeated was otherwise read to the end of the page
# from each occurrence.
DIRLIST_PATTERNS = [
    (re.compile(r"<h1>\s*Index of\s+/", re.IGNORECASE), "apache"),
    (re.compile(r"<title>\s*Index of\s+/", re.IGNORECASE), "apache"),
    (re.compile(r"Directory listing for\s+/", re.IGNORECASE), "python"),
    (re.compile(r'<a(?:(?!<a)[^>])*>\s*Parent Directory\s*</a>', re.IGNORECASE), "generic"),
]

SECONDARY_PATTERNS = [
    re.compile(r"<th(?:(?!<th)[^>])*>\s*Name\s*</th>\s*<th[^>]*>\s*Last modified", re.IGNORECASE),
    re.compile(r"<th(?:(?!<th)[^>])*>\s*Name</a>\s*</th>", re.IGNORECASE),
]

# One signal used to be enough, and each one is ordinary prose or markup
# somewhere: a blog post titled "Index of /my-favorite-movies", an article
# with a "Parent Directory" link, a download table with a "Last modified"
# column. A listing is now the server's header (title, h1 or h2) naming the
# page's own path, or such a header plus the structure of a listing, or that
# structure in full (parent link, columns and entries) without the header.

# Title or heading text, any attributes. Bounded: "<title" repeated with no
# ">" is read 200 characters at most from each.
_HEADER_RE = re.compile(
    r"<(title|h1|h2)(?:\s[^<>]{0,200})?>\s*(Index of|Directory listing for)\s+(/[^<]{0,300}?)\s*</\1\s*>",
    re.IGNORECASE,
)
_PARENT_LINK_RE = re.compile(
    r"<a\s[^<>]{0,300}>\s*(?:Parent Directory|\.\./?)\s*</a>", re.IGNORECASE)
_IIS_PARENT_RE = re.compile(r"<a\s[^<>]{0,300}>\s*\[To Parent Directory\]\s*</a>", re.IGNORECASE)
_LIGHTTPD_RE = re.compile(r"<table\s[^<>]{0,200}summary=\"Directory Listing\"", re.IGNORECASE)
_HREF_RE = re.compile(r"<a\s[^<>]{0,500}?href\s*=\s*[\"']([^\"'<>]{1,500})[\"']", re.IGNORECASE)

# Entries read per listing: the file names are the finding (db.sql.gz). How
# many a report keeps, and the count of the others, is in kept.py.
MAX_ENTRIES = 5_000
_SENSITIVE_ENTRY_RE = re.compile(
    r"\.(?:sql|bak|dump|old|orig|swp|env|ini|conf|cfg|ya?ml|log|zip|tar|tgz|gz|7z|rar"
    r"|kdbx|pfx|p12|pem|key|ppk|jks|htpasswd|mdb|accdb|sqlite3?|db|csv|xlsx?)$"
    r"|(?:^|[/_.\-])(?:backup|sauvegarde|dump|export|passwords?|secrets?|private|confidential)",
    re.IGNORECASE,
)


def _same_path(header_path: str, page_path: str) -> bool:
    def norm(p: str) -> str:
        return unquote(p).strip().rstrip("/") or "/"
    return norm(header_path) == norm(page_path)


def _entries(html: str) -> list[str]:
    """The relative links of the listing: its files and folders, without the
    parent link, the sort links (?C=N;O=D) and absolute or rooted paths."""
    out: list[str] = []
    seen: set[str] = set()
    for m in _HREF_RE.finditer(html):
        href = m.group(1).strip()
        if (not href or href[0] in "?#/." or "://" in href
                or href.lower().startswith(("mailto:", "javascript:", "data:"))):
            continue
        if href not in seen:
            seen.add(href)
            out.append(href)
            if len(out) >= MAX_ENTRIES:
                break
    return out


def detect_directory_listing(html: str, page_url: str, timestamp: str) -> dict | None:
    path = urlparse(page_url).path or "/"
    # Most pages carry none of these words: stop before any regex.
    low = html.lower()
    if not ("index of" in low or "directory listing" in low or "parent directory" in low):
        return None

    header = _HEADER_RE.search(html)
    iis = _IIS_PARENT_RE.search(html) is not None
    lighttpd = _LIGHTTPD_RE.search(html) is not None
    parent = iis or _PARENT_LINK_RE.search(html) is not None
    columns = any(p.search(html) for p in SECONDARY_PATTERNS)
    entries = _entries(html) if (header or parent or columns or lighttpd) else []
    structure = parent or columns or len(entries) >= 3

    if header and (_same_path(header.group(3), path) or structure):
        server_type = "python" if header.group(2).lower().startswith("directory") else "apache"
        if lighttpd:
            server_type = "lighttpd"
    elif lighttpd and entries:
        server_type = "lighttpd"
    elif iis and entries:
        server_type = "iis"
    elif parent and columns and entries:
        server_type = "unknown"
    else:
        return None

    result = {"path": path, "server_type": server_type, "timestamp": timestamp, "url": page_url,
              "entries": entries}
    sensitive = [e for e in entries if _SENSITIVE_ENTRY_RE.search(unquote(e).rstrip("/"))]
    if sensitive:
        result["sensitive_entries"] = sensitive
    return result
