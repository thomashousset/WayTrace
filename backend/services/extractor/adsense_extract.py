"""Extractor for advertising publisher / ad-slot IDs.

Recognized patterns (each kept with its exact prefix so the value can be
pivoted on Shodan/Censys and displayed precisely):

  - ``adsense_publisher``  Google AdSense publisher   ``ca-pub-<10-16 digits>``
  - ``admob``              Google AdMob app publisher  ``ca-app-pub-<10-16 digits>``
  - ``ad_slot``            AdSense ad slot             ``data-ad-slot="<digits>"``

Google Ads conversion tags (``AW-...``) and the Meta/Facebook Pixel (``fbq``)
are captured as trackers in ``patterns.TRACKER_PATTERNS`` and surface under the
Analytics & trackers category, so they are not duplicated here.

An ads.txt or app-ads.txt of the site (file_reader.py) gives the same
publishers with ``relationship``: ``DIRECT`` (the account is the site's own, or
that of whom it gave the selling of its space to) or ``RESELLER``.
"""
from __future__ import annotations

import re

from .patterns import ADMOB_RE, ADSENSE_OLD_CLIENT_RE, ADSENSE_PUB_RE, ADSENSE_SLOT_RE

# A record of an ads.txt for Google: the account of the seller there, then
# DIRECT or RESELLER (IAB Tech Lab).
_ADS_TXT_GOOGLE_RE = re.compile(
    r"^[ \t]*google\.com[ \t]*,[ \t]*(?:ca-)?(?:app-)?pub-(\d{10,16})[ \t]*,[ \t]*(direct|reseller)\b", re.I | re.M)


def extract_adsense_ids(html: str) -> list[dict]:
    """Return a deduplicated list of advertising IDs found in *html*.

    Each entry is a dict with ``type`` (network label) and ``id`` (the raw
    prefixed identifier, e.g. ``ca-pub-1234567890123456``).
    """
    # Dedupe per (type, id): a publisher and a slot can share a numeric suffix,
    # so a single seen-set would silently drop one of them.
    seen: set[tuple[str, str]] = set()
    results: list[dict] = []

    def _add(kind: str, value: str) -> None:
        key = (kind, value)
        if value and key not in seen:
            seen.add(key)
            results.append({"type": kind, "id": value})

    # AdMob's "ca-app-pub-" is distinct from AdSense's "ca-pub-" (no overlap).
    for match in ADMOB_RE.finditer(html):
        _add("admob", match.group(0))
    for match in ADSENSE_PUB_RE.finditer(html):
        _add("adsense_publisher", match.group(0))
    # Before 2009 or so the same account was written without "ca-": the two
    # are one publisher, under the form every later page has.
    for match in ADSENSE_OLD_CLIENT_RE.finditer(html):
        _add("adsense_publisher", f"ca-{match.group(1)}")
    for match in ADSENSE_SLOT_RE.finditer(html):
        _add("ad_slot", match.group(1))

    return results


def extract_ads_txt(text: str, app: bool = False) -> list[dict]:
    """The Google publishers an ads.txt declares, an AdMob one for an
    app-ads.txt, each once with the first relationship written. An account
    of one digit repeated is that of a template."""
    found: dict[str, dict] = {}
    for match in _ADS_TXT_GOOGLE_RE.finditer(text):
        digits = match.group(1)
        if len(set(digits)) > 1:
            ident = f"ca-app-pub-{digits}" if app else f"ca-pub-{digits}"
            found.setdefault(ident, {"type": "admob" if app else "adsense_publisher", "id": ident,
                                     "relationship": match.group(2).upper()})
    return list(found.values())
