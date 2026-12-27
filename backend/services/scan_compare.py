"""What changed between two scans of one domain.

Two scans of a domain are two samples of its archive, not two photographs of
the site: they did not read the same pages, the later one may see captures
made since the first, and one may have read more than the other. So a value
found by one scan and not by the other is not "deleted". The comparison says,
for every such value, what it can about why the other scan lacks it, from
what each scan recorded of the pages it read (the `pages` map stored with its
URL inventory, see services/url_inventory.attach_pages):

* ``newer_than_scan``  only for a value the later scan found: it was first
                       seen after the latest capture the earlier scan could
                       see. The earlier scan could not have found it.
* ``not_reread``       the other scan did not read the page where the value
                       was last seen (where it was first found, for a scan
                       that kept no list of its captures). The absence says
                       nothing about the value.
* ``reread_before``    the other scan read that page, but only at captures
                       older than the last sighting of the value.
* ``reread_after``     the other scan read that page at a capture as late as
                       the last sighting of the value, or later, and did not
                       find it there. The closest this comparison comes to
                       "it was taken off that page".
* ``maybe_not_searched``  the other scan read that page, but may not have
                       looked for this value: it has nothing in the category
                       and does not say whether it searched it (a scan from
                       before that was recorded), or it did not search a
                       category that also fills this one (scan_scope.py).
* ``other_extractor``  the other scan read that page with another version of the
                       extraction (extractor/version.py): it may not know the
                       value, or no longer take it for one. No change of the
                       site is proved.
* ``unknown``          nothing to tell it by: the value has no source page, or
                       the other scan has no record of what it read (a scan
                       from before this record existed).

"Read" means downloaded and extracted in full; a page cut by a limit of the
extractor does not count (same rule as extractor/presence.py).

A category one of the two scans did not search is not compared: it is listed
in ``not_searched``, by scan, and nothing of its values is said or counted.

A scan made before the captures it read were kept with it (up to 3.0) dated a
value by the pages it downloaded alone, counted it several times a page, and
judged its presence without the index. Set against a later one, a quarter of
the values of one same archive had "changed". Between two such scans dates,
counts and presence are not compared (``dates_compared`` is false): a value has
changed only if a capture the earlier scan could not see says so, by showing
it still or by no longer showing it. The same holds between two versions of
the extraction, one of which may see a value on captures where the other did
not.

The URL inventories are compared the same way: an address one index lists
and the other does not was most often outside the other index's window (a
capped number of rows, sorted by address) or past its URL_INVENTORY_MAX cut,
since the archive seldom deletes captures. Nothing here sends a request.
"""
from __future__ import annotations

import re

from services import url_inventory as ui
from services import scan_scope
from services.extractor.captures import _from_headers, capture_address, last_page
from services.extractor.extract import _STAMP_RE
from services.extractor.finalize import ALL_CATEGORIES
from services.extractor.helpers import canonicalize_phone_key
from services.extractor.item_values import item_value
from services.extractor.link_keys import link_key, resolve
from services.extractor.names_in_text import person_key
from services.extractor.presence import PAGE_GONE, REMOVED

# Fields of a finding whose change is reported.
_FINDING_FIELDS = ("first_seen", "last_seen", "occurrences", "presence")
# Fields of an address whose change is reported, and where the entry holds them.
_URL_FIELDS = (("state", lambda e: e[ui.COL["state"]]),
               ("first_seen", lambda e: ui._date(e[ui.COL["first"]][0])),
               ("last_seen", lambda e: ui._date(e[ui.COL["last"]][0])),
               ("captures", lambda e: e[ui.COL["captures"]]),
               ("last_ok", lambda e: ui._date((e[ui.COL["last_ok"]] or (None,))[0])))

ABSENCES = ("newer_than_scan", "not_reread", "reread_before", "reread_after", "maybe_not_searched", "other_extractor", "unknown")


def _month(value) -> str | None:
    return value[:7] if isinstance(value, str) and len(value) >= 7 else None


def _source_address(item: dict, table: list | None) -> tuple[str | None, str | None, str]:
    """(address, day, url) of the page a finding was last seen on, from the
    captures of its scan; or that of its first capture, and no day."""
    src = capture_address(table, last_page(item.get("pages"))) or item.get("source_url")
    if not isinstance(src, str) or "/web/" not in src:
        return None, None, ""
    stamp, _, original = src.split("/web/", 1)[1].partition("/")
    day = ui._date(ui._ts14(stamp)) if item.get("pages") and table else None
    return (ui.address_of(original) if original else None), day, original


def _www(url: str) -> bool:
    return url.partition("://")[2].lower().startswith("www.")


def _reads(table) -> dict[tuple[str | None, bool], str] | None:
    """The last day each page was read in the captures of a scan, by its
    address and the form of its host; None for a scan that kept no captures
    (up to 3.0). Worked out once a scan: the table holds every capture."""
    if not isinstance(table, list) or not table:
        return None
    out: dict[tuple[str | None, bool], str] = {}
    for row in table:
        if not isinstance(row, (list, tuple)) or len(row) < 2 or not isinstance(row[1], str):
            continue
        read = ui._date(ui._ts14(row[0]))
        where = (ui.address_of(row[1]), _www(row[1]))
        if read and read > out.get(where, ""):
            out[where] = read
    return out


def _read_there(reads, address: str, url: str, last: str) -> bool:
    """Whether the captures of the other scan (`reads`, from _reads) hold that
    page, under the same form of its host, as late as `last`. The address of
    a page is the same with or without "www.", the site often is not:
    acme.example may be a page for sale where www.acme.example was the site.
    A scan that kept no captures is taken at its word."""
    return reads is None or reads.get((address, _www(url)), "")[:len(last)] >= last


def _index_last_month(scan: dict) -> str | None:
    """The latest month the scan's index could show: its inventory says it,
    else the meta's last capture month."""
    inv = scan.get("inventory")
    if inv:
        last = (inv.get("summary") or {}).get("index_last")
        if last:
            return last
    return _month((scan.get("meta") or {}).get("date_last_seen"))


def _by_capture(scan: dict) -> bool:
    """Whether the scan dated and counted its values by the captures it read,
    which are then kept with it (db.scan_captures)."""
    return scan.get("pages") is not None or "last_read" in (scan.get("meta") or {})


def _extractor(scan: dict) -> int | None:
    """The version of the extraction; None up to 3.1, which did not say."""
    version = (scan.get("meta") or {}).get("extractor")
    return version if isinstance(version, int) and not isinstance(version, bool) else None


def _dated_alike(before: dict, after: dict) -> bool:
    if _by_capture(before) == _by_capture(after) and _extractor(before) == _extractor(after):
        return True
    # One that found nothing (no page to read) has nothing dated otherwise.
    return not all(any((side.get("results") or {}).get(c) for c in ALL_CATEGORIES) for side in (before, after))


def _latest_it_could_see(scan: dict) -> str | None:
    """The month of the last capture in the index of the scan; the month it
    was made when it kept none, since no capture it saw can be later."""
    last = ((scan.get("inventory") or {}).get("summary") or {}).get("index_last")
    return last or _month(scan.get("created_at"))


def _changes(earlier: dict, item: dict, alike: bool, cutoff: str | None) -> dict:
    """{field: [before, after]} of what changed in a value both scans have."""
    if alike:
        return {f: [earlier.get(f), item.get(f)] for f in _FINDING_FIELDS if earlier.get(f) != item.get(f)}
    changes: dict = {}
    if not cutoff:
        return changes
    if (_month(item.get("last_seen")) or "") > cutoff:
        changes["last_seen"] = [earlier.get("last_seen"), item.get("last_seen")]
    if (item.get("presence") in (REMOVED, PAGE_GONE) and earlier.get("presence") != REMOVED
            and (_month(item.get("presence_at")) or "") > cutoff):
        changes["presence"] = [earlier.get("presence"), item["presence"]]
    return changes


def _absence(item: dict, scan: dict, other: dict, *, later_side: bool, sure: bool = True, category: str = "",
             reads: dict | None = None) -> str:
    """Why `other` lacks this finding of `scan`, as far as can be told (see
    the module docstring). `sure`: `other` is known to have looked for it;
    `reads`: what _reads gives for `other`."""
    if later_side:
        cutoff = _index_last_month(other)
        first = _month(item.get("first_seen"))
        if cutoff and first and first > cutoff:
            return "newer_than_scan"
    pages = (other.get("inventory") or {}).get("pages")
    if pages is None:
        return "unknown"
    address, day, url = _source_address(item, scan.get("pages"))
    if address is None:
        return "unknown"
    mark = pages.get(address)
    if not mark or not mark[1]:
        return "not_reread"
    if not sure:
        return "maybe_not_searched"
    if _extractor(scan) != _extractor(other):
        return "other_extractor"
    # The headers of a capture are never those of another whose content it
    # has (same_content.py): only what was downloaded tells of them.
    read = ui._date(min(mark[0] or mark[1], mark[1]) if _from_headers(category, item) else mark[1])
    last = day or _month(item.get("last_seen"))
    if read and last and read[:len(last)] >= last:
        return "reread_after" if _read_there(reads, address, url, last) else "not_reread"
    return "reread_before"


def _finding_view(item: dict, value: str) -> dict:
    view = {"value": value}
    for field in _FINDING_FIELDS:
        view[field] = item.get(field)
    view["presence_at"] = item.get("presence_at")
    view["source_url"] = item.get("source_url")
    return view


# Categories whose findings are known by the address they lead to.
_ADDRESSES = frozenset({"linked_documents", "outgoing_links", "iframe_sources", "js_urls", "rss_feeds", "meta_info"})


def _known_by(category: str, item: dict, value: str, domain: str, judged: bool) -> str:
    """What the extraction knows this value by. A finding shows the first
    writing it was met in, which depends on the pages a scan read: the same
    link in http then in https, "0033 1..." then "+33 1...", would be one value
    gone and another come."""
    if category in _ADDRESSES and ("://" in value or value.startswith("/")):
        # "/robots.txt" was one document on whatever host, up to 3.0: there, a
        # document is known by its link as written, which its value no longer is.
        where = (item.get("address") if judged else item.get("url") if category == "linked_documents" else None) or value
        return link_key(resolve(f"http://{domain}/", where) or value).lower()
    if category == "persons":
        return person_key(value)
    if category == "phones":
        return canonicalize_phone_key(re.sub(r"[^\d]", "", value)) or value
    if category == "html_comments":
        return value[:80].lower() + _STAMP_RE.sub("#", value[80:].lower())
    if category == "jwt_tokens" and not judged:
        # Its fingerprint is not in the scans up to 3.0.
        return value.partition(" #")[0]
    if category == "addresses":
        # Older scans wrote a structured address in lower case.
        return value.lower()
    if category == "auth_providers":
        # Older scans showed an address of the provider's console made up from
        # the tenant: the platform and the tenant are what was found.
        known = "/".join(x for x in (str(item.get("platform") or ""), str(item.get("tenant") or "").lower()) if x)
        return known or value
    return value


def _by_value(category: str, items, domain: str = "", judged: bool = True) -> dict[str, tuple[str, dict]]:
    """What each finding is known by -> (the value it shows, the finding)."""
    out: dict[str, tuple[str, dict]] = {}
    for item in items or ():
        if not isinstance(item, dict):
            continue
        value = item_value(category, item)
        if value is None or value == "":
            continue
        out.setdefault(_known_by(category, item, str(value), domain, judged), (str(value), item))
    return out


def _empty_totals() -> dict:
    return {"appeared": 0, "disappeared": 0, "changed": 0, "unchanged": 0,
            "absence": {"appeared": {a: 0 for a in ABSENCES},
                        "disappeared": {a: 0 for a in ABSENCES if a != "newer_than_scan"}}}


def _add_totals(into: dict, part: dict) -> None:
    for key in ("appeared", "disappeared", "changed", "unchanged"):
        into[key] += part[key]
    for side in ("appeared", "disappeared"):
        for k, n in part["absence"][side].items():
            into["absence"][side][k] += n


def _compare_findings(before: dict, after: dict, limit: int, only: str | None) -> dict:
    results_b = before.get("results") or {}
    results_a = after.get("results") or {}
    totals = _empty_totals()
    domain = (before.get("meta") or {}).get("domain") or (after.get("meta") or {}).get("domain") or ""
    dated_alike, cutoff = _dated_alike(before, after), _latest_it_could_see(before)
    judged = _by_capture(before) and _by_capture(after)
    reads_b, reads_a = _reads(before.get("pages")), _reads(after.get("pages"))
    categories: dict[str, dict] = {}
    not_searched: dict[str, list[str]] = {"before": [], "after": []}
    compared = 0
    for cat in ALL_CATEGORIES:
        if only and cat != only:
            continue
        looked_b, looked_a = scan_scope.searched(before, cat), scan_scope.searched(after, cat)
        if looked_b is False or looked_a is False:
            not_searched["before"] += [cat] if looked_b is False else []
            not_searched["after"] += [cat] if looked_a is False else []
            continue
        compared += 1
        alike = scan_scope.searched_alike(before, after, cat)
        old, new = (_by_value(cat, results.get(cat), domain, judged) for results in (results_b, results_a))
        if not old and not new:
            continue
        part = _empty_totals()
        appeared, disappeared, changed = [], [], []
        for known, (value, item) in new.items():
            if known in old:
                diff = _changes(old[known][1], item, dated_alike, cutoff)
                if diff:
                    part["changed"] += 1
                    if len(changed) < limit:
                        changed.append({"value": value, "changes": diff,
                                        "source_url": item.get("source_url")})
                else:
                    part["unchanged"] += 1
                continue
            why = _absence(item, after, before, later_side=True, sure=alike and looked_b is True, category=cat,
                           reads=reads_b)
            part["appeared"] += 1
            part["absence"]["appeared"][why] += 1
            if len(appeared) < limit:
                appeared.append({**_finding_view(item, value), "absence": why})
        for known, (value, item) in old.items():
            if known in new:
                continue
            why = _absence(item, before, after, later_side=False, sure=alike and looked_a is True, category=cat,
                           reads=reads_a)
            part["disappeared"] += 1
            part["absence"]["disappeared"][why] += 1
            if len(disappeared) < limit:
                disappeared.append({**_finding_view(item, value), "absence": why})
        categories[cat] = {
            "totals": part, "appeared": appeared, "disappeared": disappeared, "changed": changed,
            "truncated": (part["appeared"] > len(appeared) or part["disappeared"] > len(disappeared)
                          or part["changed"] > len(changed)),
        }
        _add_totals(totals, part)
    return {"totals": totals, "compared": compared, "dates_compared": dated_alike, "not_searched": not_searched, "categories": categories}


def _url_view(e: list) -> dict:
    return {"address": e[ui.COL["key"]], "url": e[ui.COL["urls"]][0], "kind": e[ui.COL["kind"]],
            "sensitive": e[ui.COL["sensitive"]], "state": e[ui.COL["state"]],
            "first_seen": ui._date(e[ui.COL["first"]][0]), "last_seen": ui._date(e[ui.COL["last"]][0]),
            "captures": e[ui.COL["captures"]]}


def _url_rank(e: list) -> tuple:
    return (ui.priority(e[ui.COL["kind"]], e[ui.COL["sensitive"]], e[ui.COL["state"]]),
            e[ui.COL["key"]])


def _compare_urls(before: dict, after: dict, limit: int) -> dict:
    inv_b, inv_a = before.get("inventory"), after.get("inventory")
    if not inv_b or not inv_a:
        missing = "both" if not inv_b and not inv_a else ("before" if not inv_b else "after")
        return {"available": False, "missing": missing}
    old = {e[0]: e for e in inv_b.get("entries") or ()}
    new = {e[0]: e for e in inv_a.get("entries") or ()}
    cutoff = (inv_b.get("summary") or {}).get("index_last")
    totals = {"appeared": 0, "disappeared": 0, "changed": 0, "unchanged": 0,
              "appeared_newer_than_scan": 0, "appeared_not_listed": 0}
    transitions: dict[str, int] = {}
    appeared, disappeared, changed = [], [], []
    for key, e in new.items():
        if key in old:
            diff = {name: [get(old[key]), get(e)] for name, get in _URL_FIELDS if get(old[key]) != get(e)}
            if diff:
                totals["changed"] += 1
                if "state" in diff:
                    move = f"{diff['state'][0]}->{diff['state'][1]}"
                    transitions[move] = transitions.get(move, 0) + 1
                changed.append((0 if "state" in diff else 1, _url_rank(e), {"address": key, "changes": diff}))
            else:
                totals["unchanged"] += 1
            continue
        first = ui._date(e[ui.COL["first"]][0])
        why = "newer_than_scan" if cutoff and first and first[:7] > cutoff else "not_listed"
        totals["appeared"] += 1
        totals["appeared_" + why] += 1
        appeared.append((_url_rank(e), {**_url_view(e), "absence": why}))
    for key, e in old.items():
        if key not in new:
            totals["disappeared"] += 1
            disappeared.append((_url_rank(e), {**_url_view(e), "absence": "not_listed"}))
    appeared.sort(key=lambda t: t[0])
    disappeared.sort(key=lambda t: t[0])
    changed.sort(key=lambda t: (t[0], t[1]))
    summary_b, summary_a = inv_b.get("summary") or {}, inv_a.get("summary") or {}
    return {
        "available": True,
        "totals": totals,
        "transitions": dict(sorted(transitions.items())),
        "appeared": [v for _r, v in appeared[:limit]],
        "disappeared": [v for _r, v in disappeared[:limit]],
        "changed": [v for _a, _b, v in changed[:limit]],
        "truncated": max(len(appeared), len(disappeared), len(changed)) > limit,
        # What each index was: a difference in these is a difference in the
        # sample, not in the site.
        "index": {side: {k: s.get(k) for k in ("rows_read", "addresses", "dropped", "sampling",
                                                "index_first", "index_last")}
                  for side, s in (("before", summary_b), ("after", summary_a))},
    }


def _side(scan: dict) -> dict:
    meta = scan.get("meta") or {}
    inv = scan.get("inventory")
    return {
        "url_id": scan.get("url_id"),
        "created_at": scan.get("created_at"),
        "completed_at": scan.get("completed_at"),
        "pages_scraped": meta.get("pages_scraped"),
        "snapshots_analyzed": meta.get("snapshots_analyzed"),
        "date_first_seen": meta.get("date_first_seen"),
        "date_last_seen": meta.get("date_last_seen"),
        "index_last": _index_last_month(scan),
        # Whether this scan recorded which pages it read: without it, the
        # absences on the other side are "unknown".
        "reads_recorded": bool(inv) and inv.get("pages") is not None,
        # Whether it kept the captures it read, by which it dates and counts.
        "captures_recorded": _by_capture(scan),
        # The version of the extraction, None up to 3.1.
        "extractor": _extractor(scan),
        # Whether it recorded which categories it searched.
        "categories_recorded": isinstance(meta.get("categories_searched"), list),
        # Read from a file: what it says is not proved (scan_archive.py).
        "imported": bool(meta.get("imported")),
    }


def _coverage(before: dict, after: dict) -> dict:
    pb = (before.get("inventory") or {}).get("pages")
    pa = (after.get("inventory") or {}).get("pages")
    if pb is None or pa is None:
        return {"known": False}
    read_b = {k for k, m in pb.items() if m and m[1]}
    read_a = {k for k, m in pa.items() if m and m[1]}
    return {"known": True, "read_by_both": len(read_b & read_a),
            "read_only_before": len(read_b - read_a), "read_only_after": len(read_a - read_b)}


def compare(before: dict, after: dict, *, limit: int = 50, only: str | None = None) -> dict:
    """The comparison of two completed scans of one domain, `before` being
    the older. Each is {url_id, created_at, completed_at, meta, results,
    pages (the captures it read, or None), inventory (dict or None),
    categories_asked (those it was launched with, for a scan that did not
    record what it searched; None when it names none)}. `only` restricts it to
    one category, or to "urls" for the inventories alone; each list holds
    `limit` items at most, the totals count them all."""
    out = {
        "domain": (before.get("meta") or {}).get("domain") or (after.get("meta") or {}).get("domain"),
        "before": _side(before),
        "after": _side(after),
        "coverage": _coverage(before, after),
    }
    if only != "urls":
        out["findings"] = _compare_findings(before, after, limit, only)
    if only in (None, "urls"):
        out["urls"] = _compare_urls(before, after, limit)
    return out
