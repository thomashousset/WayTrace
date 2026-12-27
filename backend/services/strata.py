"""The history of a scan in a few hundred numbers.

The interface draws a site as strata: one layer per year of first
appearance, as thick as what was still on record later (frontend/strata.js).
All that takes is how many values were first seen in one month and last seen
in another, not the values themselves. This module counts them:

- while a scan runs, from the accumulator it is filling (`live`), so the
  page can draw the site as its pages are read;
- once it is over, from its results (`stored`), kept in the scan's meta so
  the history can show the outline of each scan without opening its report.

It reads what the extraction already holds and asks nothing of anyone.

A summary is {"from", "to", "step", "rows"}: the first and last month
("YYYY-MM"), the size of a cell in months, and [first cell, last cell,
number of values] rows, cells counted from the one `from` falls in. Cells are
calendar ones: with a step of 12, a year. Months are kept as they are when
there are few enough rows, and grouped by quarter, half-year or year
otherwise, so a summary stays small whatever the size of the scan.
"""
from __future__ import annotations

from collections import Counter
from collections.abc import Iterable

from services.extractor.finalize import ALL_CATEGORIES, live_view

# Rows at most in the answer of a running scan, asked for every second, and
# in the meta of a stored one, listed fifty at a time: about 12 KB and 2 KB.
LIVE_ROWS = 1200
STORED_ROWS = 200
_STEPS = (1, 3, 6, 12)


def month_index(month: object) -> int | None:
    """"YYYY-MM" as a number of months, None when it is not one."""
    if not isinstance(month, str) or len(month) < 7 or month[4] != "-":
        return None
    try:
        year, mon = int(month[:4]), int(month[5:7])
    except ValueError:
        return None
    return year * 12 + mon - 1 if 1 <= mon <= 12 else None


def _month(index: int) -> str:
    return f"{index // 12:04d}-{index % 12 + 1:02d}"


def summary(spans: Iterable[tuple[object, object]], max_rows: int,
            bounds: tuple[object, object] = (None, None)) -> dict | None:
    """The summary of (first month, last month) pairs, None without a date.

    `bounds` widens the period beyond the pairs: the months a running scan
    will read are known before any of them has been."""
    # Few distinct pairs however many values: only those are parsed.
    months: Counter = Counter()
    for (first, last), n in Counter(spans).items():
        a = month_index(first)
        if a is None:
            continue
        b = month_index(last)
        months[(a, b if b is not None and b >= a else a)] += n
    edges = [m for m in map(month_index, bounds) if m is not None]
    edges += [m for pair in months for m in pair]
    if not edges:
        return None
    lo, hi = min(edges), max(edges)
    cells = months
    for step in _STEPS:
        cells = Counter()
        for (a, b), n in months.items():
            cells[(a // step, b // step)] += n
        if len(cells) <= max_rows:
            break
    base = lo // step
    return {"from": _month(lo), "to": _month(hi), "step": step,
            "rows": [[a - base, b - base, n] for (a, b), n in sorted(cells.items())]}


def _span(entry: object) -> tuple[object, object]:
    return (entry.get("first_seen"), entry.get("last_seen")) if isinstance(entry, dict) else (None, None)


def _live_spans(accum: dict, other: dict | None, categories: list[str] | None = None):
    # The values the report will have (live_view), not those it folds into
    # others: the drawing and the count beside it agree.
    accum = live_view(accum, categories)
    other = live_view(other, categories) if other is not None else None
    for cat in ALL_CATEGORIES:
        mine = accum.get(cat) or {}
        theirs = (other or {}).get(cat) or {}
        for key, entry in mine.items():
            first, last = _span(entry)
            # A value both archives hold is one value, over both its spans.
            if key in theirs:
                f2, l2 = _span(theirs[key])
                first = min((m for m in (first, f2) if m), default=None)
                last = max((m for m in (last, l2) if m), default=None)
            yield first, last
        for key, entry in theirs.items():
            if key not in mine:
                yield _span(entry)


def live(accum: dict, other: dict | None = None,
         bounds: tuple[object, object] = (None, None),
         categories: list[str] | None = None) -> dict | None:
    """The summary of a running scan, from its accumulator (and from the one
    of the second archive, when the scan reads two), limited to the
    categories it asked for (None: all)."""
    return summary(_live_spans(accum, other, categories), LIVE_ROWS, bounds)


def stored(results: dict) -> dict | None:
    """The summary kept with a finished scan, from its results."""
    return summary((_span(item) for cat in ALL_CATEGORIES
                    for item in (results.get(cat) or [])), STORED_ROWS)
