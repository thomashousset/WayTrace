"""One request per content, for a scan handed its captures.

The captures ticked on the scope page come as a list of dates and addresses.
A page that did not change for years is in it many times, and each copy used to
be asked of archive.org again, to read the same bytes. The index the scope page
read is in this server's cache and gives the digest of every capture: one of
each content is asked for, and the others count as read, at their date
(extractor/captures.CaptureLog.count_identical, as for the captures
filters.filter_snapshots leaves out). Without that index nothing is left out.

What counts as the same page
----------------------------
The same digest at the same URL, scheme and host included (``:80`` and ``:443``
set aside, which old captures write). A digest is that of the body: the same
bytes read from the same place, so every extractor finds in one what it finds
in the other.

Nothing wider, though the bytes would be the same:

* http and https, or the bare domain and ``www.``: a page gives the address of
  its icon, its feed or its sitemap relative to its own. Read once, on one
  form, it would give the others that form's. They can also be two servers.
* ``/`` and ``/index.html``, two hosts, two values of a parameter: relative
  links lead elsewhere, a host is a finding of its own, and what became of a
  value is judged page by page (presence.py).

Each costs one request per form and per content, not one per capture.

The headers of the answer are not in the digest. They are never taken for those
of another capture (captures.py), and the captures asked for are spread over the
hosts and the months, so that what the servers said of themselves is still
sampled all along.
"""
from __future__ import annotations

import re
from collections import Counter

_PLACE_RE = re.compile(r"(https?)://([^/?#]*)", re.IGNORECASE)
_DEFAULT_PORT = {"http": ":80", "https": ":443"}

# Errors after which nothing more is asked for: archive.org refuses this server,
# or this machine cannot reach it.
_STOPPED = ("blocked", "abandoned", "unreachable")
# An answer about the address, whichever capture of it is asked for.
_FINAL = ("excluded",)


def page_of(url: str) -> str:
    """The URL of a capture without its default port, its host in lower case:
    two captures with the same one were read from the same place."""
    m = _PLACE_RE.match(url)
    if m is None:
        return url
    scheme, host = m.group(1).lower(), m.group(2).lower()
    return f"{scheme}://{host.removesuffix(_DEFAULT_PORT[scheme])}{url[m.end():] or '/'}"


def content_of(url: str, digest: str | None) -> tuple[str, str] | None:
    """What two captures share when one of them is enough; None when nothing
    can be said."""
    return (page_of(url), digest) if digest and digest != "-" else None


def numbered(rows: list[dict]) -> list[int | None]:
    """For each capture of an index, the number of its content: the scope page
    counts those of a selection to say how many pages it will ask for."""
    numbers: dict[tuple, int] = {}
    out = []
    for row in rows:
        content = content_of(row["url"], row.get("digest"))
        out.append(None if content is None else numbers.setdefault(content, len(numbers) + 1))
    return out


def one_of_each(chosen: list[dict], index: dict | None) -> tuple[list[dict], list[list[dict]]]:
    """(the captures to ask for, the lists of those that share a content, the
    one asked for first), both in time order. ``chosen`` as it is without an
    index."""
    if not index:
        return chosen, []
    digests = {(r["timestamp"], r["url"]): r.get("digest") for r in index.get("snapshots") or ()}
    groups: dict = {}
    for capture in sorted(chosen, key=lambda s: s["timestamp"]):
        place = (capture["timestamp"], capture["url"])
        groups.setdefault(content_of(capture["url"], digests.get(place)) or place, []).append(capture)
    taken: Counter = Counter()

    def periods(capture: dict) -> list[tuple]:
        host = page_of(capture["url"]).split("/", 3)[2]
        return [(host, capture["timestamp"][:n]) for n in (6, 4)]     # its month, its year

    # Those that leave no choice first.
    for group in sorted(groups.values(), key=len):
        best = min(range(len(group)), key=lambda i: [taken[p] for p in periods(group[i])])
        taken.update(periods(group[best]))
        group.insert(0, group.pop(best))
    asked = sorted((g[0] for g in groups.values()), key=lambda s: s["timestamp"])
    return asked, [g for g in groups.values() if len(g) > 1]


async def download(scrape, asked: list[dict], groups: list[list[dict]], job_id: str, *,
                   on_page=None, stats: dict | None = None, deadline: float | None = None) -> list[dict]:
    """``scrape`` (scraper.scrape_snapshots) over ``asked``, then, for a
    content whose capture the archive did not give, over the next one that has
    it: it was only left out because of the first. ``asked`` is extended with
    them. Never more requests than for the captures handed to the scan, and
    none once archive.org refuses or the time is up."""
    stats = {} if stats is None else stats
    pages = latest = await scrape(asked, job_id, on_page=on_page, stats=stats, deadline=deadline)
    left = [g for g in groups if len(g) > 1]
    while left and not stats.get("budget_exhausted") and not any(p.get("error") in _STOPPED for p in latest):
        # By the date and the address asked for: a page dated otherwise is
        # another capture, given in its place.
        given = {(p["timestamp"], p["url"]) for p in latest if p["html"] is not None or p.get("error") in _FINAL}
        left = [g[1:] for g in left if (g[0]["timestamp"], g[0]["url"]) not in given]
        again = sorted((g[0] for g in left), key=lambda s: s["timestamp"])
        if not again:
            break
        more: dict = {}
        latest = await scrape(again, job_id, on_page=on_page, stats=more, deadline=deadline,
                              already=len(asked))
        for name, value in more.items():
            stats[name] = stats.get(name, 0) + value if type(value) is int else value
        asked += again
        pages = pages + latest
        left = [g for g in left if len(g) > 1]
    return pages
