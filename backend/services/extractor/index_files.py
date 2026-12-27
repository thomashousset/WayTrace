"""What the capture index says of the files a report names.

A page names ``/.env`` and the report ranked it as a leak, when the index says
that the address never answered anything but 404. And the index listed a dump
of the database, a configuration backup, an export of the customers, each with
a copy in the archive, that no page read links to: they were in the URL
inventory only. The inventory of the scan is in memory; nothing is asked here.

* An address a page cites says what the index answers: ``index_answer`` is
  ``copy``, with the day and the address of the last capture answered 200
  (``copy_at``, ``copy_url``) and what it was served as (``copy_kind``), or
  ``never_ok``, with the statuses it was answered (``index_codes``). Nothing
  when the index does not list it: it is a window, not the whole archive.
* A file with a sensitive name the index has a copy of is a finding of
  sensitive_paths (``source: "index"``), with its own dates.
* A subdomain the index lists that no page read names is a finding of
  subdomains (``index_only``), dated by its captures in the index.
"""
from __future__ import annotations

import re
from urllib.parse import unquote

from services import url_inventory
from services.url_inventory import COL

from .url_credentials_extract import mask_url_passwords

COPY, NEVER_OK = "copy", "never_ok"
# Files known from the index alone kept in a report, the leaks first.
MAX_FILES = 1_000
# Names of rules (url_inventory.sensitive_of) whose files are pages, when they
# are there. Any other served as one is most often the site's error page.
_PAGES = frozenset({"info_page"})


def _day(ts: int) -> str:
    text = f"{ts:014d}"
    return f"{text[:4]}-{text[4:6]}-{text[6:8]}"


def _link(ts: int, url: str) -> str:
    return mask_url_passwords(url_inventory.WAYBACK.format(ts=f"{ts:014d}", url=url))


_HOST_RE = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+")


class IndexFiles:
    """The addresses of an inventory, as evidence. ``wanted(capture)`` tells
    whether the last copy of a file is part of what the scan was asked for,
    ``asked(capture)`` whether a capture is within its dates and keywords,
    and ``rows`` are the captures of the index within them, each with its
    date."""

    def __init__(self, inventory: dict, wanted=lambda capture: True, asked=lambda capture: True,
                 rows=()) -> None:
        summary = inventory.get("summary") or {}
        # One capture per address cannot say what the others were answered.
        self._every = summary.get("sampling") != "one_per_address"
        # From this month on, a last capture still speaks of today (presence.py).
        self._recent = summary.get("recent_since") or ""
        self._answers: dict[str, dict] = {}
        self._paths: dict[str, list[dict]] = {}
        self._files = []
        # host -> [first, last, captures], over the captures asked about.
        self._hosts: dict[str, list[int]] = {}
        partly = set()      # addresses with captures outside them
        for entry in inventory["entries"]:
            key = entry[COL["key"]]
            if not self._count_host(entry, asked):
                partly.add(key)
            answer = self._answer(entry)
            if answer:
                self._answers[unquote(key)] = answer
                host_end = key.find("/")
                self._paths.setdefault(key[host_end:].rstrip("/") or "/", []).append(answer)
            ok = entry[COL["last_ok"]]
            if entry[COL["sensitive"]] and ok and wanted(
                    {"url": entry[COL["urls"]][ok[1]], "timestamp": f"{ok[0]:014d}"}):
                self._files.append(entry)
        if partly:
            # A run of answers across the dates asked for says not which of
            # its captures are within them: the rows of the index do.
            for row in rows:
                key = url_inventory.address_of(row["url"])
                if key in partly and row["timestamp"].isdigit():
                    self._count(key, int(row["timestamp"]), int(row["timestamp"]), 1)
        self.left_out = 0       # files past MAX_FILES

    def _count_host(self, entry: list, asked) -> bool:
        """Count the captures of an address when its first and its last are
        within what was asked, and so all of them. False when not."""
        url, first, last = entry[COL["urls"]][0], entry[COL["first"]][0], entry[COL["last"]][0]
        if not (asked({"url": url, "timestamp": f"{first:014d}"}) and asked({"url": url, "timestamp": f"{last:014d}"})):
            return False
        self._count(entry[COL["key"]], first, last, entry[COL["captures"]])
        return True

    def _count(self, key: str, first: int, last: int, captures: int) -> None:
        host = url_inventory.split_address(key)[0].split(":", 1)[0]
        seen = self._hosts.get(host)
        if seen is None:
            self._hosts[host] = [first, last, captures]
        else:
            seen[0], seen[1], seen[2] = min(seen[0], first), max(seen[1], last), seen[2] + captures

    def _answer(self, entry: list) -> dict | None:
        ok, urls = entry[COL["last_ok"]], entry[COL["urls"]]
        if ok is not None:
            return {"index_answer": COPY, "copy_at": _day(ok[0]), "copy_url": _link(ok[0], urls[ok[1]]),
                    "copy_kind": entry[COL["kind"]]}
        codes = entry[COL["codes"]]
        # 0: a capture the index gives no status for, which may repeat a 200.
        return {"index_answer": NEVER_OK, "index_codes": codes} if self._every and codes and 0 not in codes else None

    # -- addresses the pages cite ----------------------------------------------

    def of_address(self, address: str) -> dict:
        """What the index answers for an address without its scheme."""
        return self._answers.get(unquote(address).removeprefix("www.")) or {}

    def of_path(self, path: str) -> dict:
        """The same for a path whose host is not known: something only when no
        host ever served it."""
        answers = self._paths.get(path) or ()
        if not answers or any(a["index_answer"] == COPY for a in answers):
            return {}
        return {"index_answer": NEVER_OK, "index_codes": sorted({c for a in answers for c in a["index_codes"]})}

    # -- files nobody cites -------------------------------------------------------

    def files(self, domain: str, cited=frozenset()) -> list[tuple[str, dict]]:
        """(value, finding) of each sensitive file with a copy, but those of
        ``cited``, which are findings already."""
        from .sensitive_paths_extract import file_level
        out = []
        for entry in self._files:
            if entry[COL["key"]] in cited:
                continue
            host, path = url_inventory.split_address(entry[COL["key"]])
            path = unquote(path.split("?", 1)[0])
            kind, level = file_level(path, entry[COL["sensitive"]])
            if entry[COL["kind"]] == "page" and entry[COL["sensitive"]] not in _PAGES and not path.endswith("/"):
                level = "PIVOT"
            out.append((level != "LEAK", -entry[COL["last_ok"]][0], path if host == domain else f"{host}{path}",
                        {"kind": kind, "tier": level, "source": "index", "host": host, **self._seen(entry)}))
        out.sort(key=lambda f: f[:3])
        self.left_out = max(0, len(out) - MAX_FILES)
        return [(value, {"value": value, **finding}) for _level, _at, value, finding in out[:MAX_FILES]]

    # -- hosts nobody names -------------------------------------------------------

    def subdomains(self, domain: str) -> list[tuple[str, dict]]:
        """(host, finding) of each subdomain of ``domain`` the index lists."""
        suffix = "." + domain
        out = []
        for host, (first, last, captures) in sorted(self._hosts.items()):
            # www.www.<domain> is keyed www.<domain>, which is the domain.
            if host.endswith(suffix) and host != "www" + suffix and _HOST_RE.fullmatch(host):
                out.append((host, {"value": host, "source": "cdx-url", "index_only": True,
                                   "first_seen": _day(first)[:7], "last_seen": _day(last)[:7],
                                   "occurrences": captures}))
        return out

    def _seen(self, entry: list) -> dict:
        """The dates of a file, and what became of it, by its own captures."""
        served = [run for run in entry[COL["statuses"]] if run[0] == 200]
        ok, urls, gone = entry[COL["last_ok"]], entry[COL["urls"]], entry[COL["gone"]]
        first = min([run[1] for run in served], default=ok[0])
        seen = {"first_seen": _day(first)[:7], "last_seen": _day(ok[0])[:7],
                "occurrences": sum(run[3] for run in served) or 1, **self._answer(entry)}
        seen["source_url"] = seen["copy_url"]
        # A redirect from its own address is no proof it went (presence.py).
        moved = gone is not None and 300 <= gone[1] < 400
        if gone is not None and not moved:
            seen.update(presence="page_gone", presence_at=_day(gone[0]), proof=_link(gone[0], urls[gone[2]]))
        elif entry[COL["last"]][0] == ok[0] or (
                moved and all(300 <= run[0] < 400 for run in entry[COL["statuses"]] if run[1] > ok[0])):
            # The last capture known of it is that one, or it only redirected since.
            seen.update(presence="present" if not moved and seen["copy_at"] >= self._recent else "quiet",
                        presence_at=seen["copy_at"], proof=seen["copy_url"])
        return seen


def apply(accum: dict, index: IndexFiles, domain: str) -> None:
    """Write on the findings what the index says of them, and add the files it
    lists. After captures.settle: a file known from the index has dates and a
    state of its own."""
    from .link_keys import link_key
    documents = set()
    for entry in (accum.get("linked_documents") or {}).values():
        address = entry.get("address") or entry.get("url") or ""
        if address.startswith("/") and not address.startswith("//"):
            address = f"http://{domain}{address}"
        key = link_key(address).split("?", 1)[0]
        documents.add(key)
        entry.update(index.of_address(key))
    sensitive = accum.get("sensitive_paths")
    if sensitive is not None:
        for value, entry in sensitive.items():
            entry.update(index.of_address(value if not value.startswith("/") else f"{domain}{value}"))
            # Never served, or only as a page: most often the error page of the site.
            page = entry.get("copy_kind") == "page" and not value.endswith("/")
            if entry.get("tier") == "LEAK" and (entry.get("index_answer") == NEVER_OK or page):
                entry["tier"] = "PIVOT"
        for value, finding in index.files(domain, documents):
            sensitive.setdefault(value, finding)
    # Named by the index only: what a page names keeps what the page says of it.
    subdomains = accum.get("subdomains")
    if subdomains is not None:
        for host, finding in index.subdomains(domain):
            if host not in subdomains and f"www.{host}" not in subdomains:
                subdomains[host] = finding
    for category in ("endpoints", "assets"):
        for path, entry in (accum.get(category) or {}).items():
            if entry.get("host"):
                # On a host of its own, its address is known (a route has no
                # final slash): as for a path, what is said is "never served".
                address = f"{entry['host']}{entry['path']}"
                answer = index.of_address(address) or index.of_address(address + "/")
                if answer.get("index_answer") == NEVER_OK:
                    entry.update(answer)
            else:
                entry.update(index.of_path(path))
