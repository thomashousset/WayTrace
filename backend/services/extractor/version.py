"""Which extraction made a report (``meta.extractor``).

Two scans that read the same pages do not find the same values when the
extractors changed in between: more names, fewer inventions, a category that
reads another place. Set side by side, that would pass for a change of the
site. scan_compare.py reads this number, and says so instead.

Raise it in a release that changes what a page gives. A report without it was
made by 3.1 or before.
"""
from __future__ import annotations

EXTRACTOR = 2
