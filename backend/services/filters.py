from __future__ import annotations

from typing import TYPE_CHECKING
from urllib.parse import urlparse

from loguru import logger

from config import settings

if TYPE_CHECKING:
    from models import ScanConfig

# Paths with high OSINT value ; diverse content likely
HIGH_PRIORITY_KEYWORDS = {
    "contact", "about", "team", "staff", "people", "privacy", "terms",
    "careers", "legal", "imprint", "impressum", "login", "admin", "blog",
    "jobs", "press", "partners", "investors", "security",
}

# The cap of the 'max' depth, the completeness-first mode: it skips the
# content-digest dedup and keeps whatever the domain actually has, up to
# this bound, which protects memory. Intended for incident response and
# deep-dive investigations where missing a snapshot has real cost.
_MAX_DEPTH_CAP = 10_000


def _compute_cap(unique_paths: int, html_count: int = 0) -> int:
    """Adaptive cap based on unique paths and available HTML snapshots.

    Tuned so a standard scan stays under ~500 pages for typical sites and
    under ~1500 for very large ones. Two or three snapshots per path is
    already enough to catch most temporal changes. the dedup pass on
    (path, digest) removes the rest.
    """
    if unique_paths <= 30:
        # Small site: cap at 100, no need to fetch everything
        base = min(html_count, 100)
    elif unique_paths <= 200:
        # Medium: ~3 snapshots per path, max 500
        base = min(unique_paths * 3, 500)
    elif unique_paths <= 1000:
        # Large: ~1.5 per path, max 1000
        base = min(int(unique_paths * 1.5), 1000)
    else:
        # Very large: flat 1500
        base = 1500

    # Never go below a reasonable minimum
    return max(base, min(html_count, 50))


def _normalize_path(url: str) -> str:
    """Extract and normalize the URL path."""
    try:
        parsed = urlparse(url)
        path = (parsed.path or "/").rstrip("/").lower() or "/"
        return path
    except ValueError:
        return "/"


def _score_path(path: str) -> int:
    """Score a path by OSINT value. Higher = more interesting."""
    path_lower = path.lower()
    for kw in HIGH_PRIORITY_KEYWORDS:
        if kw in path_lower:
            return 3  # high
    if path == "/":
        return 2  # medium (homepage)
    return 1  # low


def _apply_date_filter(snapshots: list[dict], config: ScanConfig | None) -> list[dict]:
    """Filter snapshots by date_from/date_to from config."""
    if config is None:
        return snapshots
    filtered = snapshots
    if config.date_from:
        # date_from is "YYYY-MM", timestamp is "YYYYMMDDhhmmss"
        from_ts = config.date_from.replace("-", "") + "01000000"
        filtered = [s for s in filtered if s["timestamp"] >= from_ts]
    if config.date_to:
        # date_to is "YYYY-MM", include the full month
        to_ts = config.date_to.replace("-", "") + "31235959"
        filtered = [s for s in filtered if s["timestamp"] <= to_ts]
    return filtered


def _evenly_spaced(items: list[dict], n: int) -> list[dict]:
    """Return *n* items spaced evenly across the original list order.

    Assumes *items* is sorted by timestamp. This gives temporal coverage
    rather than "first N" or "last N" bias. essential for capturing
    changes in analytics trackers, tech stack, favicons over time.
    """
    k = len(items)
    if n >= k:
        return list(items)
    if n <= 0:
        return []
    # Pick indices that cover start, end, and interior evenly.
    step = (k - 1) / (n - 1) if n > 1 else 0
    picked: list[dict] = []
    seen: set[int] = set()
    for i in range(n):
        idx = round(i * step)
        if idx in seen:
            # Under rounding degeneracy, advance to next free slot
            idx = next((j for j in range(idx, k) if j not in seen), idx)
        seen.add(idx)
        picked.append(items[idx])
    return picked


def _allocate_budget_by_score(selected: list[dict], cap: int) -> list[dict]:
    """Allocate *cap* snapshots across path groups, weighted by path score.

    The cap is distributed so higher-OSINT-value paths (/admin, /login,
    /contact …) get more temporal coverage than long-tail paths, even
    when the long tail dominates by snapshot count. Within each path,
    picks are evenly spaced across the timeline.

    Uses the Hamilton (largest remainder) method for rounding so the
    total budget is hit exactly without drift.
    """
    if cap >= len(selected):
        return selected

    # Group by path, preserving the (already timestamp-sorted) order.
    groups: dict[str, list[dict]] = {}
    for snap in selected:
        path = _normalize_path(snap["url"])
        groups.setdefault(path, []).append(snap)

    paths = list(groups)

    # When the cap is tighter than the number of unique paths we can't
    # give each path at least one representative. Score-sort the paths
    # and take the top `cap` paths, one snapshot each (the earliest
    # timestamp is arbitrary. keep the first in time).
    if cap < len(paths):
        ranked = sorted(
            paths,
            key=lambda p: (-_score_path(p), -len(groups[p]), p),
        )
        picked: list[dict] = [groups[p][0] for p in ranked[:cap]]
        picked.sort(key=lambda s: s["timestamp"])
        return picked

    # Otherwise run the weighted allocation. Raw weight = path_score ×
    # len(group) so a long-tail path still gets proportional coverage
    # while /admin gets its score multiplier boost.
    weights: dict[str, float] = {
        path: _score_path(path) * len(items) for path, items in groups.items()
    }
    total_weight = sum(weights.values()) or 1.0

    floats: dict[str, float] = {}
    floors: dict[str, int] = {}
    for path, w in weights.items():
        raw = cap * w / total_weight
        # Floor of at least 1. every path in the weighted branch is
        # guaranteed at least one representative (we've checked the
        # cap ≥ len(paths) invariant above).
        f = max(1, int(raw))
        floats[path] = raw
        floors[path] = f

    assigned = sum(floors.values())
    remainder = cap - assigned
    if remainder > 0:
        fracs = sorted(
            ((floats[p] - floors[p], p) for p in paths),
            reverse=True,
        )
        for _, p in fracs[:remainder]:
            floors[p] += 1
    elif remainder < 0:
        surplus = -remainder
        by_low = sorted(paths, key=lambda p: weights[p])
        for p in by_low:
            while surplus > 0 and floors[p] > 1:
                floors[p] -= 1
                surplus -= 1
            if surplus == 0:
                break

    # A path can have fewer snapshots than its allocated floor. clamp and
    # redistribute the spare budget to paths that still have headroom,
    # ranked by fractional share. Repeat until stable or no donor has slack.
    def _clamp_and_redistribute() -> None:
        while True:
            spare = 0
            for p in paths:
                avail = len(groups[p])
                if floors[p] > avail:
                    spare += floors[p] - avail
                    floors[p] = avail
            if spare == 0:
                break
            donors = sorted(
                (
                    (floats[p] - floors[p], p)
                    for p in paths
                    if floors[p] < len(groups[p])
                ),
                reverse=True,
            )
            if not donors:
                break
            bumped = 0
            for _, p in donors:
                if bumped >= spare:
                    break
                floors[p] += 1
                bumped += 1
            if bumped == 0:
                break

    _clamp_and_redistribute()

    picked: list[dict] = []
    for path, items in groups.items():
        picked.extend(_evenly_spaced(items, floors[path]))
    picked.sort(key=lambda s: s["timestamp"])
    return picked


# Minimum snapshots kept per archived year when the budget is tight. Keeps
# the timeline honest: a sparse early year still shows up instead of being
# crowded out by a recent year that dominates by volume.
_YEAR_FLOOR = 3


def _spread_small_budget(years: dict[str, list[dict]], cap: int) -> list[dict]:
    """*cap* snapshots when there are not enough for the floor of every year:
    the same number in each year, and what is left in years evenly spaced from
    the first to the last. The floors used to be served oldest first: 25 pages
    of a site archived from 2004 to 2025 all came from before 2013.

    One page a year would be the same one every year, the best scored: a path
    already taken comes after those that are not."""
    ykeys = sorted(years)
    alloc = dict.fromkeys(ykeys, 0)
    left = cap
    while left > 0:
        room = [y for y in ykeys if alloc[y] < len(years[y])]
        for y in _evenly_spaced(room, left):
            alloc[y] += 1
            left -= 1

    picked: list[dict] = []
    taken: dict[str, int] = {}
    for y in ykeys:
        groups: dict[str, list[dict]] = {}
        for snap in years[y]:
            groups.setdefault(_normalize_path(snap["url"]), []).append(snap)
        for _ in range(alloc[y]):
            path = min((p for p in groups if groups[p]),
                       key=lambda p: (taken.get(p, 0), -_score_path(p), -len(groups[p]), p))
            taken[path] = taken.get(path, 0) + 1
            picked.append(groups[path].pop(0))
    return picked


def _with_both_ends(selected: list[dict], picked: list[dict]) -> list[dict]:
    """*picked* in time order, its first and last snapshots being those of
    *selected*: how far a report sees is the period the site was archived."""
    picked = sorted(picked, key=lambda s: s["timestamp"])
    if len(picked) > 1:
        for end in (0, -1):
            if picked[end]["timestamp"] != selected[end]["timestamp"]:
                picked[end] = selected[end]
    return picked


# The captures a year the 'standard' depth reads at most, as the Standard of
# the interface does (SCOPE_DEPTHS in frontend/app.js).
_STANDARD_PER_YEAR = 50


def _by_year_at_most(selected: list[dict], most: int) -> list[dict]:
    """At most *most* snapshots of each calendar year, evenly spaced through
    the year as the interface spaces them (_scopeEvenlySpaced), its first and
    last kept. By path score, fifty pages of a year all came from January."""
    years: dict[str, list[dict]] = {}
    for snap in selected:                 # in time order
        years.setdefault(snap["timestamp"][:4], []).append(snap)
    return [s for y in sorted(years) for s in _evenly_spaced(years[y], most)]


def _allocate_budget_by_year(
    selected: list[dict], cap: int, floor: int = _YEAR_FLOOR
) -> list[dict]:
    """Distribute *cap* snapshots across calendar years, proportional to each
    year's volume but with a per-year floor, then pick within each year by
    path score (``_allocate_budget_by_score``).

    Why two levels: proportional-by-year gives temporal coverage without a
    recency bias (a year with 8000 captures doesn't eat the whole budget),
    while the floor guarantees rare/old years stay represented. Inside a year
    the existing score allocation still favours high-OSINT paths. A cap too
    small for the floors is spread over the whole period instead
    (``_spread_small_budget``). The first and last snapshots are always kept.
    """
    if cap >= len(selected):
        return selected

    # By address at the same instant: the choice must not depend on the order
    # the index gave its rows in.
    selected = sorted(selected, key=lambda s: (s["timestamp"], s["url"]))
    years: dict[str, list[dict]] = {}
    for snap in selected:
        years.setdefault(snap["timestamp"][:4], []).append(snap)
    if len(years) <= 1:
        return _with_both_ends(selected, _allocate_budget_by_score(selected, cap))

    ykeys = sorted(years)
    counts = {y: len(years[y]) for y in ykeys}

    # Pass 1: reserve the floor per year.
    alloc = {y: min(counts[y], floor) for y in ykeys}
    budget = cap - sum(alloc.values())
    if budget < 0:
        return _with_both_ends(selected, _spread_small_budget(years, cap))

    # Pass 2: hand out the rest proportional to each year's remaining headroom
    # (Hamilton / largest-remainder so the total lands exactly on the budget).
    if budget > 0:
        headroom = {y: counts[y] - alloc[y] for y in ykeys}
        total_hr = sum(headroom.values())
        if total_hr > 0:
            ideal = {y: budget * headroom[y] / total_hr for y in ykeys}
            base = {y: min(headroom[y], int(ideal[y])) for y in ykeys}
            for y in ykeys:
                alloc[y] += base[y]
            budget -= sum(base.values())
            if budget > 0:
                fr = sorted(
                    ((ideal[y] - int(ideal[y]), y) for y in ykeys if alloc[y] < counts[y]),
                    reverse=True,
                )
                for _, y in fr:
                    if budget <= 0:
                        break
                    alloc[y] += 1
                    budget -= 1

    picked: list[dict] = []
    for y in ykeys:
        if alloc[y] > 0:
            picked.extend(_allocate_budget_by_score(years[y], alloc[y]))
    return _with_both_ends(selected, picked)


# Distinct paths per 1000 usable captures, below which what we fetched is a
# narrow slice of a few addresses rather than a view of the domain.
#
# Measured on three real preflights, all of which fetched the same 37 500-row
# window:
#     domain A   26 175 paths / 36 894 captures = 709 per 1000
#     domain B    3 546 / 27 737                = 128 per 1000
#     domain C        8 / 20 298                = 0.4 per 1000
# Domain C has an index of 55 655 pages; the window covers a thin alphabetical
# slice of it. 10 sits 25x above the pathological case and an order of magnitude
# below the lowest healthy one, so the threshold is not load-bearing.
#
# It is a RATIO on purpose. A site that genuinely has five pages is small, not
# narrow, and an absolute path count would flag it wrongly.
NARROW_SAMPLE_PATHS_PER_1000 = 10.0


def is_narrow_sample(unique_paths: int, capture_count: int) -> bool:
    """True when the captures we hold cover too few distinct addresses to be
    presented as a view of the domain.

    Guards the coverage figure. That figure compares processed pages to selected
    pages, which is informative when the download budget cut the run short and a
    tautology when the selection itself is tiny: on a very large domain the cap
    came out at 100 because only 8 paths were visible, so the report would have announced
    100 % coverage of a domain it had barely seen.
    """
    if capture_count <= 0:
        return False
    return (1000.0 * unique_paths / capture_count) < NARROW_SAMPLE_PATHS_PER_1000


def is_usable_capture(snap: dict) -> bool:
    """A capture archive.org can actually serve as a page: HTML, and fetched OK.

    This pair of conditions used to be enforced by archive.org itself, through
    ``filter=statuscode:200`` and ``filter=mimetype:text/html`` on the CDX query.
    Measured on 2026-09-06: those two filters force a full walk of the domain
    index because the limit can never short-circuit, taking a small index from 8.7 s
    to over 50 s, past the deadline the scan allows itself. They were dropped
    from the query and the same selection is made here instead.

    A missing status is treated as usable rather than dropped: CDX is the only
    producer of these rows and always sends the column, so an absent value means
    an unexpected shape, and silently discarding captures is the worse failure.
    """
    if snap.get("mimetype") != "text/html":
        return False
    status = snap.get("status")
    return status is None or status == "200"


def in_scope(snapshots: list[dict], config: ScanConfig | None) -> list[dict]:
    """The captures the scan was asked about: without the URLs that hold an
    excluded keyword, within the dates asked for."""
    if config and config.exclude_keywords:
        kws = config.exclude_keywords
        snapshots = [
            s for s in snapshots
            if not any(kw in (s.get("url") or "").lower() for kw in kws)
        ]
    return _apply_date_filter(snapshots, config)


def filter_snapshots(snapshots: list[dict], config: ScanConfig | None = None,
                     apply_ceiling: bool = True) -> dict:
    # Keywords and dates before anything else, so the cap budget is spent
    # only on wanted pages.
    html_only = in_scope([s for s in snapshots if is_usable_capture(s)], config)

    if not html_only:
        return {
            "selected": [],
            "total_snapshots_found": len(snapshots),
            "snapshots_selected": 0,
            "pages_deduped": 0,
            "date_first_seen": None,
            "date_last_seen": None,
            "unique_paths": 0,
            "narrow_sample": False,
        }

    html_only.sort(key=lambda s: s["timestamp"])

    first = html_only[0]
    last = html_only[-1]

    selected = list(html_only)
    dedup_saved = 0

    # In 'max' mode we skip digest dedup even if the user didn't disable
    # it explicitly. the preset's whole point is "don't drop anything".
    is_max_mode = config is not None and config.depth == "max"
    smart_dedup = (config is None) or (config.smart_dedup and not is_max_mode)
    if smart_dedup:
        seen_content: dict[tuple, None] = {}
        deduped: list[dict] = []
        for snap in selected:
            digest = snap.get("digest")
            if digest:
                path = _normalize_path(snap["url"])
                key = (path, digest)
                if key in seen_content:
                    continue
                seen_content[key] = None
            deduped.append(snap)
        dedup_saved = len(selected) - len(deduped)
        selected = deduped

    cap = None
    depth = config.depth if config is not None else "standard"
    if config and config.cap is not None:
        cap = config.cap
    elif depth == "quick":
        cap = 500
    elif depth == "standard":
        # What Standard reads in the interface. The same word read every
        # capture up to the ceiling here, on the command line and in the API.
        selected = _by_year_at_most(selected, _STANDARD_PER_YEAR)
    elif is_max_mode:
        # 'max' depth: keep everything up to its upper bound.
        cap = _MAX_DEPTH_CAP

    # The instance's snapshot ceiling bounds every depth, and only bounds it:
    # it used to stand in for a missing cap, so a 'quick' scan on an instance
    # with a 3000 ceiling read up to 3000 pages instead of its 500.
    ceiling = settings.hosted_snapshot_ceiling if apply_ceiling else 0
    if ceiling and ceiling > 0 and (cap is None or cap > ceiling):
        cap = ceiling

    if cap is not None and len(selected) > cap:
        # Year-proportional + floor (temporal coverage, no recency bias),
        # with the score allocation applied within each year.
        selected = _allocate_budget_by_year(selected, cap)

    if dedup_saved > 0:
        logger.info(
            "Content dedup removed {} duplicate snapshots ({} → {})",
            dedup_saved,
            dedup_saved + len(selected),
            len(selected),
        )

    date_first = f"{first['timestamp'][:4]}-{first['timestamp'][4:6]}"
    date_last = f"{last['timestamp'][:4]}-{last['timestamp'][4:6]}"

    unique_paths = len({_normalize_path(s["url"]) for s in html_only})
    logger.info(
        "Filtered {} HTML snapshots down to {} across {} unique paths (range: {} to {})",
        len(html_only),
        len(selected),
        unique_paths,
        date_first,
        date_last,
    )

    return {
        "selected": selected,
        "total_snapshots_found": len(snapshots),
        "snapshots_selected": len(selected),
        "pages_deduped": dedup_saved,
        "date_first_seen": date_first,
        "date_last_seen": date_last,
        # How wide the view is, next to how deep it goes. Computed on the whole
        # usable pool, not on the selection: the cap changes how much we
        # download, not how much of the domain we actually saw.
        "unique_paths": unique_paths,
        "narrow_sample": is_narrow_sample(unique_paths, len(html_only)),
    }


