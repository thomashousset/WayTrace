"""The one place that knows where a category keeps its value.

Extractor accumulators are not uniform: favicons keep a URL, internal IPs
keep an ip, analytics trackers keep an id, endpoints keep a path. Anything
that has to turn an item back into a string has to know that, and for a long
time two callers knew it separately. The CSV export knew it here and the
highlight builder assumed `item["value"]` everywhere, so ten categories
produced highlights that announced a count and named none of it.

Everything that needs the canonical value of a finding calls item_value. Each
category declares where its value is (``value`` in registry.py, and in
core_categories.py for the older ones); a key that is no category, a grouping
or the key of an older scan, falls back to the item's ``value``.
"""
from __future__ import annotations

from .registry import REGISTRY


def item_value(category: str, item: dict) -> str | None:
    """Extract the canonical string value for an item."""
    spec = REGISTRY.get(category)
    if spec is None:
        return item.get("value")
    return spec.item_value(item)
