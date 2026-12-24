"""Which categories a scan searched, recorded with it and read back.

A scan can be limited to some categories, by its launch or by the instance
(DEFAULT_CATEGORIES), and leaves out those that collect personal data unless
the instance turns them on (PERSONAL_DATA_CATEGORIES). Its results hold an
empty list for a category it did not search, the same as for one it searched
and found nothing in. ``meta.categories_searched`` tells the two apart.

A scan saved before that record is read from what it does hold (``searched``):
the values it found, the categories it was launched with when it names them,
and the categories its version knew, each of which has a list in its results.
Whatever these do not tell is not known, and is said so.
"""
from __future__ import annotations

from services.extractor import registry

# The categories that are also filled by another one's extractor: searched
# without it they show less, or more (a link to a social network goes from
# outgoing_links to social_profiles when both are searched).
# test_scan_scope.py measures it.
FILLED_WITH = {
    "analytics_trackers": ("analytics_ids",),
    "assets": ("endpoints",),
    "html_titles": ("meta_info",),
    "outgoing_links": ("social_profiles",),
    "social_profiles": ("outgoing_links",),
}


def categories_searched(asked: list[str] | None) -> list[str]:
    """Of the categories a scan is asked for (None: all of them), those this
    instance runs, in the order of the registry."""
    off = registry.switched_off()
    return [name for name in registry.names() if (asked is None or name in asked) and name not in off]


def searched(scan: dict, category: str) -> bool | None:
    """Whether a scan (as scan_compare.compare reads it) searched a category.
    None when nothing it recorded tells."""
    results = scan.get("results") or {}
    found = bool(results.get(category))
    recorded = (scan.get("meta") or {}).get("categories_searched")
    if isinstance(recorded, list):
        # Values in a category that is not recorded: it was turned on or off
        # while the scan ran.
        return True if category in recorded else (None if found else False)
    if found:
        return True
    if results and category not in results:
        return False    # the version that made this scan did not have it
    asked = scan.get("categories_asked")
    if not asked:
        return None
    if category not in asked:
        return False
    return None if category in registry.personal() else True


def searched_alike(before: dict, after: dict, category: str) -> bool:
    """False when only one of the two scans searched a category that also
    fills this one."""
    return not any({searched(before, other), searched(after, other)} == {True, False}
                   for other in FILLED_WITH.get(category, ()))
