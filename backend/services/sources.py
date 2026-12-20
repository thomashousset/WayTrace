"""Which archives a scan reads, and how what they give is put together.

A scan reads the Wayback Machine, as it always has ("wayback", the default and
the only choice unless COMMONCRAWL_ENABLED is set), Common Crawl alone
("commoncrawl"), or both ("both"). A Wayback scan goes through none of this:
the pipeline checks the source and runs as before.

When both are read, one report comes out, and its figures keep their meaning:

  * Occurrences count captures. Before anything is downloaded, a Common Crawl
    capture of an address and a month the Wayback selection already holds is
    dropped (the Wayback one is kept: it has a replay link), so one capture of
    one page in one month is never counted twice.
  * The pages of each archive are extracted apart, into an accumulator each,
    and merged value by value afterwards: first_seen is the earlier of the
    two, last_seen the later, occurrences the sum, and the provenance link is
    that of the earliest capture, as within one archive. Each finding carries
    ``sources``, what each archive saw of it: {"wayback": {first_seen,
    last_seen, occurrences}, "commoncrawl": {...}}.
  * "Removed" (finalize.resolve_presence) is only ever proven by the Wayback
    Machine: every address that carried the value, in either archive, must
    have been captured again later by the Wayback Machine and read without
    it. A Common Crawl capture never proves an absence: one crawl a year, of
    pages its robot may have been served differently, cut past a megabyte.
    It can only prove a presence, which keeps a value from being called
    removed. A report from Common Crawl alone makes no claim of removal.
"""
from __future__ import annotations

import asyncio

from config import settings
from services.filters import _allocate_budget_by_year

WAYBACK = "wayback"
COMMONCRAWL = "commoncrawl"
BOTH = "both"
SCAN_SOURCES = (WAYBACK, COMMONCRAWL, BOTH)
_DATE_FIELDS = ("first_seen", "last_seen", "occurrences")


def scan_source(config) -> str:
    """The source a scan was asked for; "wayback" when none was."""
    value = getattr(config, "source", None) if config is not None else None
    return value if value in SCAN_SOURCES else WAYBACK


def reads_wayback(source: str) -> bool:
    return source in (WAYBACK, BOTH)


def reads_commoncrawl(source: str) -> bool:
    return source in (COMMONCRAWL, BOTH)


def available() -> list[str]:
    """The archives this instance offers, for /api/service-status."""
    return [WAYBACK, COMMONCRAWL] if settings.commoncrawl_enabled else [WAYBACK]


def archives_of(source: str) -> list[str]:
    """meta.sources of a report: the archives the scan read."""
    return [s for s in (WAYBACK, COMMONCRAWL)
            if (s == WAYBACK and reads_wayback(source)) or (s == COMMONCRAWL and reads_commoncrawl(source))]


# ---------------------------------------------------------------------------
# Selection
# ---------------------------------------------------------------------------

def _address(url: str) -> str:
    from services.extractor.finalize import _page_address
    return _page_address(url)


def cap_selection(selected: list[dict]) -> list[dict]:
    """At most cc_max_pages_per_scan Common Crawl captures, chosen year by
    year like the Wayback pages are under a cap."""
    cap = settings.cc_max_pages_per_scan
    if cap and cap > 0 and len(selected) > cap:
        return _allocate_budget_by_year(selected, cap)
    return selected


def drop_overlap(cc_selected: list[dict], wb_selected: list[dict]) -> tuple[list[dict], int]:
    """The Common Crawl captures whose address and month the Wayback
    selection does not already hold, and how many were dropped."""
    taken = {(_address(s["url"]), s["timestamp"][:6]) for s in wb_selected}
    kept = [s for s in cc_selected if (_address(s["url"]), s["timestamp"][:6]) not in taken]
    return kept, len(cc_selected) - len(kept)


# ---------------------------------------------------------------------------
# Download
# ---------------------------------------------------------------------------

async def download_all(scrape, wb_selected: list[dict], cc_selected: list[dict], job_id: str, *,
                       on_page, wb_stats: dict, cc_stats: dict, deadline: float, budget) -> list[dict]:
    """Both downloads at once, each paced by its own archive's governor,
    into the same extraction queue. `scrape` is the Wayback scraper, passed
    in so the pipeline's own reference to it is the one called. Returns the
    Wayback pages, then the Common Crawl ones. If one of the two fails or
    the scan is cancelled, the other is stopped too."""
    from services import cc_fetch
    jobs = []
    if wb_selected:
        jobs.append(asyncio.ensure_future(scrape(wb_selected, job_id, on_page=on_page,
                                                 stats=wb_stats, deadline=deadline)))
    else:
        wb_stats.update({"budget_exhausted": False, "dropped": 0, "requested": 0,
                         "requests": 0, "connections": 0})
    if cc_selected:
        jobs.append(asyncio.ensure_future(cc_fetch.fetch_pages(
            cc_selected, job_id, on_page=on_page, stats=cc_stats, deadline=deadline,
            budget=budget, report_progress=not wb_selected)))
    else:
        cc_stats.update({"budget_exhausted": False, "dropped": 0, "requested": 0,
                         "requests": 0, "connections": 0, "stopped": None,
                         "failures": {}, "truncated": 0})
    try:
        done = await asyncio.gather(*jobs)
    except BaseException:
        for job in jobs:
            job.cancel()
        await asyncio.gather(*jobs, return_exceptions=True)
        raise
    return [page for pages in done for page in pages]


# ---------------------------------------------------------------------------
# Findings
# ---------------------------------------------------------------------------

def _detail(entry: dict) -> dict:
    return {k: entry[k] for k in _DATE_FIELDS if k in entry}


def _is_finding(entry) -> bool:
    return isinstance(entry, dict) and "first_seen" in entry and "occurrences" in entry


def tag_one_source(accum: dict, name: str) -> None:
    """A report read from one archive only: every finding says so. From
    Common Crawl alone, the record of when each address was last read is
    dropped, so no value is ever called removed."""
    from services.extractor.finalize import ALL_CATEGORIES
    for cat in ALL_CATEGORIES:
        for entry in (accum.get(cat) or {}).values():
            if _is_finding(entry):
                entry["sources"] = {name: _detail(entry)}
    if name == COMMONCRAWL:
        accum.pop("_captures", None)


def merge_accums(wb: dict, cc: dict) -> dict:
    """Merge the Common Crawl accumulator into the Wayback one, value by
    value (see the module docstring), before finalize. Returns `wb`.

    Of a value both archives saw, the fields other than the dates, the
    sightings and the provenance are the Wayback entry's: the extractors set
    them when a value is first met and leave them alone afterwards."""
    from services.extractor.finalize import ALL_CATEGORIES
    for cat in ALL_CATEGORIES:
        mine = wb.setdefault(cat, {})
        for entry in mine.values():
            if _is_finding(entry):
                entry["sources"] = {WAYBACK: _detail(entry)}
        for key, entry in (cc.get(cat) or {}).items():
            if not _is_finding(entry):
                continue
            seen = _detail(entry)
            base = mine.get(key)
            if not _is_finding(base):
                entry["sources"] = {COMMONCRAWL: seen}
                mine[key] = entry
                continue
            base["first_seen"] = min(base["first_seen"], entry["first_seen"])
            base["last_seen"] = max(base["last_seen"], entry["last_seen"])
            base["occurrences"] = base["occurrences"] + entry["occurrences"]
            # Where each archive saw it: a later Common Crawl sighting moves
            # the date a removal would have to be proven after.
            if entry.get("_seen_on"):
                on = base.setdefault("_seen_on", {})
                for addr, ts in entry["_seen_on"].items():
                    if ts > on.get(addr, ""):
                        on[addr] = ts
            if entry.get("_untracked"):
                base["_untracked"] = True
            # The link goes with the earliest capture, as finalize does.
            ts = entry.get("_source_ts")
            if ts and (not base.get("_source_ts") or ts < base["_source_ts"]):
                if "source_url" in base:
                    # What the Wayback scan alone would have linked to: the
                    # favicon hashing builds its archive.org address from it.
                    base.setdefault("_wb_source_url", base["source_url"])
                for k in ("source_url", "source_page_id", "_source_ts"):
                    if k in entry:
                        base[k] = entry[k]
            base["sources"][COMMONCRAWL] = seen
    # wb["_captures"] stays the Wayback one: Common Crawl proves no absence.
    return wb


def fill_missing_sources(results: dict) -> None:
    """A finding built after the merge (a social profile taken out of the
    outgoing links, a merged analytics id) has no ``sources``: it gets the
    archive its link points into."""
    from services.extractor.finalize import ALL_CATEGORIES
    for cat in ALL_CATEGORIES:
        for item in results.get(cat) or []:
            if isinstance(item, dict) and "sources" not in item and "first_seen" in item:
                url = item.get("source_url") or ""
                name = WAYBACK if (not url or url.startswith("https://web.archive.org/")) else COMMONCRAWL
                item["sources"] = {name: _detail(item)}


def wayback_favicons(favicons: list[dict]) -> list[dict]:
    """What the favicon hashing is given in a scan of both archives: the
    favicons a Wayback page carried, each as the Wayback scan alone would
    have it (its Wayback dates and link). The hashing builds its archive.org
    address from those, so it sends archive.org exactly the requests of a
    Wayback scan of the same pages. Copies: keep_favicon_hashes() brings the
    hashes back onto the findings."""
    out = []
    for f in favicons:
        seen = (f.get("sources") or {}).get(WAYBACK)
        if seen is None:
            continue
        proxy = {**f, **seen, "_of": f}
        if "_wb_source_url" in f:
            proxy["source_url"] = f["_wb_source_url"]
        out.append(proxy)
    return out


_HASH_FIELDS = ("md5", "sha256", "shodan")


def keep_favicon_hashes(proxies: list[dict], results: dict) -> None:
    """The hashes found on the copies, onto the findings; then the private
    keys of the merge are dropped from the report."""
    for proxy in proxies:
        original = proxy.get("_of")
        if isinstance(original, dict):
            for k in _HASH_FIELDS:
                if k in proxy:
                    original[k] = proxy[k]
    from services.extractor.finalize import ALL_CATEGORIES
    for cat in ALL_CATEGORIES:
        for item in results.get(cat) or []:
            if isinstance(item, dict):
                item.pop("_wb_source_url", None)


# ---------------------------------------------------------------------------
# Coverage
# ---------------------------------------------------------------------------

def coverage(snapshots: list[dict]) -> dict:
    """What one archive's index holds, for the preflight: HTML captures,
    distinct addresses, hosts, months covered."""
    from services.filters import is_usable_capture
    html = [s for s in snapshots if is_usable_capture(s)]
    stamps = sorted(s["timestamp"] for s in html)
    hosts = set()
    for s in html:
        addr = _address(s["url"])
        hosts.add(addr.split("/", 1)[0])
    return {
        "html_snapshots": len(html),
        "unique_paths": len({_address(s["url"]) for s in html}),
        "hosts": len(hosts),
        "date_range": {"first": f"{stamps[0][:4]}-{stamps[0][4:6]}" if stamps else None,
                       "last": f"{stamps[-1][:4]}-{stamps[-1][4:6]}" if stamps else None},
    }


def commoncrawl_coverage(cc_result: dict | None, error: str | None = None) -> dict:
    """The preflight's and the report's view of Common Crawl's index."""
    if cc_result is None:
        return {"available": False, "error": error, "html_snapshots": 0, "unique_paths": 0,
                "hosts": 0, "date_range": {"first": None, "last": None}, "crawls": [],
                "partial": True, "stopped": None}
    return {"available": True, "error": error, **coverage(cc_result.get("snapshots") or []),
            "crawls": cc_result.get("crawls") or [], "partial": bool(cc_result.get("partial")),
            "stopped": cc_result.get("stopped")}
