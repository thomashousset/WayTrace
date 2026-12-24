"""What a finding keeps of a long text, and of a value met in several ways.

A finding had room for one of everything: a comment was cut at 300 characters
without a word, an address of the internal network read in two configurations
kept the first, a hidden field in two forms the first form, a folder listed at
two dates the names of the first. A report has to stop somewhere, and says so:

* ``cut`` ends a shortened text with "…" and gives the finding its
  ``full_length``;
* ``keep_also`` and ``add_names`` give a finding the other contexts, forms or
  names it was met with, up to a number; ``variants_left_out`` counts the
  distinct ones past it.

``left_out`` adds both up over the scan (in ``meta.extraction``).
"""
from __future__ import annotations

FULL_LENGTH = "full_length"
LEFT_OUT = "variants_left_out"
# While the scan runs: the variants past the limit, by hash, so that each is
# counted once however many pages repeat it (``settle_kept`` takes them off).
_MORE = "_more"
_MORE_MAX = 10_000
# And which of its variants a finding with room for one text shows.
SHOWN = "_shown"

# category -> the field that holds the first of them; the list of all of them,
# once there are two, is that name with an "s"; and how many are kept.
ALSO = {"internal_ips": ("context", 10), "hidden_fields": ("form_action", 20)}
# category -> the lists its findings have, and how long they may be.
LISTS = {"directory_listings": {"entries": 500, "sensitive_entries": 100}}


def cut(field: str, text: str, limit: int) -> dict:
    """``{field: text}``, shortened to ``limit`` characters."""
    if len(text) <= limit:
        return {field: text}
    return {field: text[:limit].rstrip() + "…", FULL_LENGTH: len(text)}


def count_variant(entry: dict, variant) -> None:
    """``variant`` was met and is not kept."""
    more = entry.setdefault(_MORE, set())
    if len(more) < _MORE_MAX:
        more.add(hash(variant))


def _add(entry: dict, field: str, values, limit: int) -> None:
    kept = entry.setdefault(field, [])
    known = set(kept)
    for value in values:
        if value in known:
            continue
        if len(kept) < limit:
            kept.append(value)
            known.add(value)
        else:
            count_variant(entry, value)


def keep_also(category: str, entry: dict, values) -> None:
    """The finding was met with these too."""
    field, limit = ALSO[category]
    for value in values:
        first = entry.get(field)
        if not value or value == first:
            continue
        if not first:
            entry[field] = value
            continue
        entry.setdefault(field + "s", [first])
        _add(entry, field + "s", (value,), limit)


def add_names(category: str, entry: dict, found: dict) -> None:
    """What another reading of the same finding lists."""
    for field, limit in LISTS[category].items():
        if found.get(field):
            _add(entry, field, found[field], limit)


def merge_kept(category: str, into: dict, entry: dict) -> None:
    """Two entries that are one value: what ``entry`` was met with, ``into``
    was met with."""
    if category in ALSO:
        field = ALSO[category][0]
        keep_also(category, into, entry.get(field + "s") or (entry.get(field),))
    if category in LISTS:
        add_names(category, into, entry)
    if entry.get(_MORE):
        into.setdefault(_MORE, set()).update(entry[_MORE])


def settle_kept(accum: dict, categories: list[str]) -> None:
    """At the end of the scan: how many were left out, in place of their
    hashes."""
    for category in categories:
        for entry in (accum.get(category) or {}).values():
            if isinstance(entry, dict):
                entry.pop(SHOWN, None)
                if _MORE in entry:
                    entry[LEFT_OUT] = len(entry.pop(_MORE))


def left_out(results: dict) -> dict:
    """Of a finished report: findings whose text was cut and variants not
    kept, by category, and the icons without a hash (favicon_hash.py asks
    archive.org for a few of them only)."""
    from .favicon_extract import is_image
    out: dict = {"shortened": {}, "variants_left_out": {}}
    for category, items in results.items():
        if category == "highlights" or not isinstance(items, list):
            continue
        items = [i for i in items if isinstance(i, dict)]
        for name, count in (("shortened", sum(FULL_LENGTH in i for i in items)),
                            ("variants_left_out", sum(i.get(LEFT_OUT, 0) for i in items))):
            if count:
                out[name][category] = count
    out["favicons_not_hashed"] = sum(is_image(f) and not f.get("md5") for f in results.get("favicons") or ())
    return out
