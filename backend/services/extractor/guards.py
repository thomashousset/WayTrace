"""Limits on what one archived page may cost, and how a page says it hit one.

A page is written by a third party and can be anything: 10 MB of script, a
single line with 20 000 links, text built to be slow. Without limits one page
sets the memory and the duration of the whole scan. Three limits apply, per
page:

* the regexes read at most ``MAX_REGEX_TEXT_CHARS`` characters of a text;
* a page adds at most ``MAX_NEW_VALUES_PER_CATEGORY`` values to a category;
* past its time budget, the categories not yet run are skipped.

A limit never cuts in silence. The page being read carries a ``PageGuard``;
``process_page`` copies what it recorded onto the page as
``page["extraction"]`` (absent when nothing was cut), and
``summarize_extraction_limits`` adds the pages of a scan up.

The four constants are read at call time: assigning to them (from a setting,
from a test) takes effect on the next page.
"""
from __future__ import annotations

import time
from contextlib import contextmanager
from contextvars import ContextVar

# Characters of one text handed to the regexes. Regex time is proportional to
# it (about 1 s per MB, more on a slow host); the DOM extractors are not
# concerned and still read the whole tree. The scraper keeps up to 10 MB.
MAX_REGEX_TEXT_CHARS = 2_000_000

# New values one page may add to one category. A sitemap page or a product
# catalogue lists a few thousand paths; a 1 MB page of generated addresses
# used to store 40 000 values and 8 MB of report.
MAX_NEW_VALUES_PER_CATEGORY = 5_000

# Soft time budget of a page: a fixed part plus a part per megabyte of text
# read (capped as above, so 15 s at most). Checked between two categories: a
# regex already running cannot be interrupted, which is why every pattern is
# kept linear. An ordinary page takes a few milliseconds to a few seconds.
PAGE_TIME_BUDGET_SECONDS = 5.0
PAGE_TIME_BUDGET_SECONDS_PER_MB = 5.0

# Monotonic, and replaceable: tests move time by hand instead of waiting.
_clock = time.monotonic


class PageGuard:
    """The limits of the page being read, and what they cut so far."""

    __slots__ = ("truncated", "skipped", "dropped", "_deadline")

    def __init__(self, page_chars: int) -> None:
        # The regex text of the page was cut at MAX_REGEX_TEXT_CHARS.
        self.truncated = False
        # Categories not run because the time budget was spent, in the order
        # they would have run.
        self.skipped: list[str] = []
        # category -> new values of this page that were not kept.
        self.dropped: dict[str, int] = {}
        megabytes = min(page_chars, MAX_REGEX_TEXT_CHARS) / 1_000_000
        self._deadline = _clock() + PAGE_TIME_BUDGET_SECONDS + PAGE_TIME_BUDGET_SECONDS_PER_MB * megabytes

    def out_of_time(self) -> bool:
        return _clock() > self._deadline

    def report(self) -> dict | None:
        """What was cut, as plain data, or None when nothing was.

        ``{"truncated": bool, "partial": bool, "skipped_categories": [str],
        "dropped_values": {str: int}}``; ``partial`` is true when the time
        budget ran out.
        """
        if not (self.truncated or self.skipped or self.dropped):
            return None
        return {
            "truncated": self.truncated,
            "partial": bool(self.skipped),
            "skipped_categories": list(self.skipped),
            "dropped_values": dict(self.dropped),
        }


# The guard of the page being extracted on this thread, None between pages.
_CURRENT: ContextVar[PageGuard | None] = ContextVar("wt_page_guard", default=None)


def begin_page(page_chars: int):
    """Open the guard of a page; returns it with the token ``end_page`` needs.
    The page's time budget starts now."""
    guard = PageGuard(page_chars)
    return guard, _CURRENT.set(guard)


def end_page(token) -> None:
    _CURRENT.reset(token)


@contextmanager
def page_guard(page_chars: int):
    """The guard of the current page: the one already open (``process_page``
    opens it around the whole page), else a new one for the block."""
    guard = _CURRENT.get()
    if guard is not None:
        yield guard
        return
    guard, token = begin_page(page_chars)
    try:
        yield guard
    finally:
        end_page(token)


def regex_text(text: str) -> str:
    """``text``, cut to what the regexes may read. The cut is recorded on the
    page being read."""
    if len(text) <= MAX_REGEX_TEXT_CHARS:
        return text
    guard = _CURRENT.get()
    if guard is not None:
        guard.truncated = True
    return text[:MAX_REGEX_TEXT_CHARS]


def summarize_extraction_limits(pages, files_left_out: int = 0) -> dict:
    """Add up ``page["extraction"]`` over the pages of a scan, and the
    sensitive files of the capture index past the number a report keeps
    (index_files.MAX_FILES).

    ``{"pages_truncated": int, "pages_partial": int, "pages_capped": int,
    "skipped_categories": {category: pages}, "dropped_values": {category:
    values}}``. All zero and empty when no page hit a limit: meant to be stored
    in the scan's meta so the report can say that something was cut.
    """
    summary = {
        "pages_truncated": 0, "pages_partial": 0, "pages_capped": 0,
        "skipped_categories": {}, "dropped_values": {},
    }
    for page in pages:
        cut = page.get("extraction")
        if not cut:
            continue
        summary["pages_truncated"] += bool(cut.get("truncated"))
        summary["pages_partial"] += bool(cut.get("partial"))
        summary["pages_capped"] += bool(cut.get("dropped_values"))
        for category in cut.get("skipped_categories") or ():
            summary["skipped_categories"][category] = summary["skipped_categories"].get(category, 0) + 1
        for category, count in (cut.get("dropped_values") or {}).items():
            summary["dropped_values"][category] = summary["dropped_values"].get(category, 0) + count
    if files_left_out:
        dropped = summary["dropped_values"]
        dropped["sensitive_paths"] = dropped.get("sensitive_paths", 0) + files_left_out
    return summary
