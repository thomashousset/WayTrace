"""Accumulator finalization and high-level extract_all entry point."""
from __future__ import annotations

import re
from itertools import islice
from urllib.parse import urlparse

from loguru import logger

from . import guards, prefilter, registry
from . import captures   # after the registry, which loads the module it masks with
from .captures import capture_table  # noqa: F401
from .extract import extract_page
from .highlights import compute_highlights
from .jwt_extract import extract_jwts
from .not_the_page import not_the_page
from .dirlist_extract import detect_directory_listing
from .helpers import TOUCHED, ts_to_month, update_entity
from .patterns import SOCIAL_PATTERNS
from .url_credentials_extract import mask_strings

# Every category, in the order of the report (registry.py declares them).
ALL_CATEGORIES = registry.names()
# The categories that mask the passwords they show themselves.
_MASK_THEIR_OWN = frozenset({"url_credentials", "connection_strings"})


def extract_page_safe(
    html: str, url: str, timestamp: str, domain: str, accum: dict,
    categories: set[str] | None = None,
    response_headers: dict | None = None,
) -> bool:
    """Extract data from a single page, returning True on success."""
    try:
        extract_page(
            html, url, timestamp, domain, accum,
            categories=categories,
            response_headers=response_headers,
        )
        return True
    except Exception as exc:
        logger.warning("Extraction error on {} ({}): {}", url, type(exc).__name__, exc)
        return False


# First path segments that are routes, not accounts, on the platforms that
# have no pattern of their own and are promoted from outgoing links.
_PROMOTED_RESERVED = {
    "twitch": {"directory", "videos", "p", "downloads", "jobs", "store", "settings", "search", "subscriptions"},
    "reddit": {"search", "settings", "submit", "login", "register", "wiki", "prefs"},
    "medium": {"tag", "topic", "search", "plans", "membership", "about", "m"},
    "tumblr": {"tagged", "search", "explore", "dashboard", "login", "register"},
    "vimeo": {"channels", "groups", "categories", "search", "watch", "ondemand", "blog", "upgrade", "join"},
}


def _handle_from_social_url(url: str, service: str = "") -> str:
    """The profile handle of a social URL: its first path segment, except
    where the platform puts the account deeper (reddit.com/r/<community>,
    /user/<name>) or writes it with an "@" (mastodon, threads, medium).
    "" when the segment is a route of the platform, not an account: Reddit
    links used to give the handles "r" and "user", twitch.tv/directory the
    handle "directory"."""
    try:
        after = url.split("://", 1)[-1]
        path = after.split("/", 1)[1] if "/" in after else ""
        parts = [p for p in path.split("?")[0].split("#")[0].split("/") if p]
    except (IndexError, AttributeError):
        return ""
    if not parts:
        return ""
    if service == "reddit" and parts[0] in ("r", "u", "user"):
        return f"{'r' if parts[0] == 'r' else 'u'}/{parts[1]}" if len(parts) > 1 else ""
    handle = parts[0]
    if service in ("mastodon", "threads", "medium"):
        handle = handle.lstrip("@")
    if handle.lower() in _PROMOTED_RESERVED.get(service, ()):
        return ""
    return handle


def _reconcile_social_outgoing(accum: dict) -> None:
    """De-duplicate social links between Outgoing links and Social profiles.

    Social profiles is the single source of truth for social platforms.
      - A social outgoing link already recognised as a profile (caught by
        SOCIAL_PATTERNS) is removed from outgoing_links: it is not repeated.
      - A social outgoing link on a platform SOCIAL_PATTERNS does not cover
        (e.g. pinterest, reddit) is promoted into social_profiles and removed
        from outgoing so it still surfaces under Social profiles.
      - A social-domain link that is a non-profile route (github.com/features,
        a facebook pixel, ...) is left in outgoing untouched: SOCIAL_PATTERNS
        deliberately filtered it out of Social profiles, so it is not a profile.
    """
    covered = set(SOCIAL_PATTERNS)
    outgoing = accum.get("outgoing_links") or {}
    social = accum.setdefault("social_profiles", {})
    drop: list[str] = []
    for url_key, entry in outgoing.items():
        if entry.get("category") != "social":
            continue
        service = entry.get("service") or "social"
        url = entry.get("url", url_key)
        handle = _handle_from_social_url(url, service)
        # twitter.com and x.com profiles share one key (see _cat_social_profiles).
        key_service = "twitter" if service == "x" else service
        skey = f"{key_service}:{handle.lower()}" if handle else f"{key_service}:{url.lower()}"
        if skey in social:
            # Already a known profile, dedup out of outgoing. The captures
            # that showed the link showed the profile.
            captures.merge_marks(social[skey], entry)
            drop.append(url_key)
        elif service not in covered and handle:
            social[skey] = {
                "first_seen": entry.get("first_seen"),
                "last_seen": entry.get("last_seen"),
                "occurrences": entry.get("occurrences", 1),
                "platform": service,
                "handle": handle,
                "url": url,
            }
            captures.merge_marks(social[skey], entry)
            drop.append(url_key)
        # else: covered platform but not a profile (filtered) -> keep in outgoing
    for k in drop:
        outgoing.pop(k, None)


def _page_address(url: str) -> str:
    """The archived address a capture belongs to: host without www, path and
    query. Two captures of the same address are the same page at two dates."""
    try:
        u = urlparse(url)
    except ValueError:
        return url
    host = (u.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    return f"{host}{u.path or '/'}{('?' + u.query) if u.query else ''}"


def resolve_presence(accum: dict) -> None:
    """Mark the values that were removed, as opposed to merely not seen again.

    A value's last_seen alone cannot tell the two apart: a page that was simply
    never archived again looks the same as a page that dropped the value. The
    report used to call everything that stopped before the scan's last month
    "disappeared", which on a real scan was most of it. A value is "removed"
    only when every page that carried it was captured again later, and that
    later capture was read without the value. Anything else carries no claim.
    """
    last_capture = accum.get("_captures") or {}
    for cat in ALL_CATEGORIES:
        for entry in (accum.get(cat) or {}).values():
            if not isinstance(entry, dict):
                continue
            seen = entry.pop("_seen_on", None)
            untracked = entry.pop("_untracked", False)
            if not seen or untracked:
                continue
            if all(last_capture.get(addr, "") > ts for addr, ts in seen.items()):
                entry["presence"] = "removed"


def finalize_accum(accum: dict, categories: list[str] | None = None) -> dict:
    """Convert accumulator dicts to sorted result lists.

    If *categories* is provided, only included categories are populated;
    excluded categories return empty lists. The captures the ``pages`` of the
    findings number are then given by capture_table(accum).
    """
    resolve_presence(accum)
    _reconcile_social_outgoing(accum)
    captures.settle(accum, ALL_CATEGORIES)
    # What a category computes from the whole scan (registry ``post``).
    for spec in registry.REGISTRY.values():
        if spec.post is not None:
            spec.post(accum)

    def _sort_list(items: list[dict]) -> list[dict]:
        return sorted(items, key=lambda x: x["occurrences"], reverse=True)

    def _cat(key: str, items: list[dict]) -> list[dict]:
        if categories is not None and key not in categories:
            return []
        return _sort_list(items)

    # The declared fields of each category first, with their defaults, then
    # whatever else its extractor stored (registry.CategorySpec.finalize), in
    # the order stored reports have their categories in.
    result = {
        name: _cat(name, registry.REGISTRY[name].finalize(accum.get(name) or {}))
        for name in registry.result_order()
    }
    # The password of a login written in a URL is masked wherever the URL
    # shows up (an outgoing link, a script URL, a comment, a hidden field),
    # as url_credentials and connection_strings show it themselves.
    for name, items in result.items():
        if name not in _MASK_THEIR_OWN:
            for item in items:
                mask_strings(item)

    return result


def _merge_captures(existing: dict, a: dict) -> None:
    """The captures that showed ``a`` showed ``existing``: one value the two
    extractors read. Its count is that of the captures, its link the first."""
    if not a.get("pages"):
        return
    first, other = existing.get("source_page_id"), a.get("source_page_id")
    if first is None or (other is not None and other < first):
        existing["source_url"], existing["source_page_id"] = a.get("source_url"), other
    existing["pages"] = captures.union_pages(existing.get("pages"), a["pages"])
    existing["occurrences"] = captures.count_pages(existing["pages"])


def merge_analytics_ids(result: dict) -> None:
    """Fold result['analytics_ids'] into result['analytics_trackers'] in place,
    deduping by normalized ID and emptying analytics_ids.

    Called once on the assembled scan results (not inside extract_all) so the
    two extractors stay independently testable while the UI sees a single
    deduped 'Analytics & trackers' category. The two routinely surface the same
    value (gtm:GTM-X vs GTM-X), which reads as noise."""
    ids = result.get("analytics_ids") or []
    if not ids:
        return
    trackers = list(result.get("analytics_trackers") or [])

    def _norm(s: str) -> str:
        return (s or "").strip().upper()

    by_id: dict[str, dict] = {}
    for t in trackers:
        by_id.setdefault(_norm(t.get("id")), t)

    for a in ids:
        nid = _norm(a.get("id_value"))
        existing = by_id.get(nid)
        if existing is not None:
            if not existing.get("pivot_url") and a.get("pivot_url"):
                existing["pivot_url"] = a["pivot_url"]
            if not existing.get("platform") and a.get("platform"):
                existing["platform"] = a["platform"]
            fs, ls = a.get("first_seen"), a.get("last_seen")
            if fs and (not existing.get("first_seen") or fs < existing["first_seen"]):
                existing["first_seen"] = fs
            if ls and (not existing.get("last_seen") or ls > existing["last_seen"]):
                existing["last_seen"] = ls
            # Two readings of one id: removed only if both say so.
            if a.get("presence") != "removed":
                existing.pop("presence", None)
            existing["occurrences"] = max(
                existing.get("occurrences", 1), a.get("occurrences", 1)
            )
            _merge_captures(existing, a)
        else:
            item = {"type": a.get("platform", ""), "id": a.get("id_value", ""),
                    "pivot_url": a.get("pivot_url", "")}
            for kk in ("first_seen", "last_seen", "occurrences",
                       "source_url", "source_page_id", "pages", "platform", "presence"):
                if kk in a:
                    item[kk] = a[kk]
            by_id[nid] = item
            trackers.append(item)

    result["analytics_trackers"] = sorted(
        trackers, key=lambda x: x.get("occurrences", 1), reverse=True
    )
    result["analytics_ids"] = []


def _mine_subdomains_from_snapshot_urls(
    pages: list[dict], domain: str, accum: dict
) -> None:
    """Mine subdomain hostnames from the CDX snapshot URLs themselves.

    Pages whose scrape failed (``html`` is ``None``) never enter the
    per-page extractor, so any subdomain that only appears in the original
    archived URL would be lost. even though CDX itself proves that host
    existed historically. We sweep ``pages`` once at finalize time and
    record every hostname ending in ``.<domain>`` (apex and ``www.``
    excluded) with provenance ``cdx-url``.

    The capture shows the host whether or not it could be read: it counts,
    and it is one of the finding's ``pages`` when it was read.
    """
    log = captures.log_of(accum)
    apex = domain.lower()
    www = f"www.{apex}"
    suffix = "." + apex
    for page in pages:
        url = page.get("url") or ""
        ts = page.get("timestamp") or ""
        if not url or not ts:
            continue
        try:
            host = (urlparse(url).hostname or "").lower().rstrip(".")
        except ValueError:
            continue
        if not host or host == apex or host == www or not host.endswith(suffix):
            continue
        # ASCII-LDH guard. same shape used by _record_subdomain. Punycoded
        # hosts (xn--…) are plain ASCII so they remain valid.
        if not re.fullmatch(r"[a-z0-9.-]+", host):
            continue
        label = host.split(".", 1)[0]
        if not label or label.startswith("-") or label.endswith("-"):
            continue
        try:
            month = ts_to_month(ts)
        except Exception:
            continue
        update_entity(
            accum["subdomains"], host, month,
            {"value": host, "source": "cdx-url"},
        )
        captures.mark(accum["subdomains"][host],
                      log.add(ts, url, page.get("source_url"), read=False))


def new_accum() -> dict:
    """A fresh, empty accumulator (one dict per category)."""
    return {cat: {} for cat in ALL_CATEGORIES}


def mine_subdomains(pages: list[dict], domain: str, accum: dict, cat_set: set | None) -> None:
    """Mine subdomains from the CDX URLs up front. Runs even when pages have
    html=None (a failed scrape still proves the host existed)."""
    if cat_set is None or "subdomains" in cat_set:
        _mine_subdomains_from_snapshot_urls(pages, domain, accum)


def process_page(page: dict, domain: str, accum: dict, cat_set: set | None,
                 page_seq: dict | None = None) -> bool:
    """Extract ONE page into the shared accumulator (incremental). Same work the
    extract_all loop does per page: category extraction, JWTs, directory
    listings, and writing down which values this capture showed.
    Returns True if the page contributed (html present and parsed).

    ``page_seq`` is no longer read: the accumulator numbers its own captures
    (captures.py). Its place is kept for the callers that still pass one.

    When a per-page limit cut something (see guards.py), the page says so in
    ``page["extraction"]``; the key is absent otherwise."""
    if page["html"] is None:
        return False
    counts_before = {cat: len(accum[cat]) for cat in ALL_CATEGORIES}
    touched: dict[int, dict] = {}
    ctx = TOUCHED.set(touched)
    guard, guard_token = guards.begin_page(len(page["html"]))
    try:
        processed = extract_page_safe(
            page["html"], page["url"], page["timestamp"], domain, accum,
            categories=cat_set,
            response_headers=page.get("response_headers"),
        )

        # These two read the page as downloaded, within the same size limit
        # as the rest. Both are leaks and cheap: they run whatever time the
        # categories took.
        html = guards.regex_text(page["html"])

        # JWT extraction (searches both URL and HTML)
        if cat_set is None or "jwt_tokens" in cat_set:
            for jwt_info in extract_jwts(html, page["url"], page["timestamp"]):
                token = jwt_info["token"]
                month = ts_to_month(page["timestamp"])
                update_entity(
                    accum["jwt_tokens"], token, month,
                    {
                        "token": token[:50] + "..." if len(token) > 50 else token,
                        "alg": jwt_info["alg"],
                        "claims": jwt_info["claims"],
                        "sensitive_claims": list(jwt_info["sensitive_claims"].keys()),
                        "source": jwt_info["source"],
                    },
                )

        # Directory listing detection
        if cat_set is None or "directory_listings" in cat_set:
            dirlist = detect_directory_listing(html, page["url"], page["timestamp"])
            if dirlist:
                month = ts_to_month(page["timestamp"])
                info = {
                    "path": dirlist["path"],
                    "server_type": dirlist["server_type"],
                    "url": dirlist["url"],
                    # The names the listing showed, which are the finding.
                    "entries": dirlist["entries"],
                }
                if dirlist.get("sensitive_entries"):
                    info["sensitive_entries"] = dirlist["sensitive_entries"]
                update_entity(accum["directory_listings"], dirlist["path"], month, info)
    finally:
        guards.end_page(guard_token)
        TOUCHED.reset(ctx)
        # The pre-filter keeps the page's texts while it is being read.
        prefilter.forget_texts()
    # An anti-robot screen, a site down that day, the shell of a JavaScript
    # application: read, and not what the site published at this address.
    other = not_the_page(page["html"])
    if other:
        page["not_the_page"] = other
    else:
        page.pop("not_the_page", None)

    # Which address carried each value. (When this address was last read is
    # recorded at the end, once it is known whether the page was read whole.)
    if processed:
        addr = _page_address(page["url"])
        ts = page["timestamp"]
        for entry in touched.values():
            on = entry.setdefault("_seen_on", {})
            if ts > on.get(addr, ""):
                on[addr] = ts

    # One page may not fill a category on its own: keep the first values it
    # added and count the rest (guards.MAX_NEW_VALUES_PER_CATEGORY). A value
    # that is not kept leaves with its captures.
    limit = guards.MAX_NEW_VALUES_PER_CATEGORY
    for cat in ALL_CATEGORIES:
        cat_dict = accum[cat]
        extra = len(cat_dict) - counts_before.get(cat, 0) - limit
        if extra > 0:
            # The keys this page added are the last ones of the dict.
            for k in list(islice(reversed(cat_dict), extra)):
                del cat_dict[k]
            guard.dropped[cat] = extra
    # The capture, and every value it showed, those it did not bring included.
    bit = captures.log_of(accum).add(page["timestamp"], page["url"], page.get("source_url"))
    for entry in touched.values():
        captures.mark(entry, bit)
    cut = guard.report()
    if cut:
        page["extraction"] = cut
        logger.warning(
            "Extraction limits hit on {}: truncated={} skipped={} dropped={}",
            page["url"], cut["truncated"], cut["skipped_categories"], cut["dropped_values"],
        )
    else:
        page.pop("extraction", None)
    # When this address was last read. A page whose extraction failed proves
    # nothing about what it lacked, so it does not count as a capture; neither
    # does a page a limit cut short, one whose transfer broke off, or one that
    # is not the page: a value it did not get to is not a value that was
    # removed.
    if processed and not cut and not page.get("truncated") and not other:
        caps = accum.setdefault("_captures", {})
        if page["timestamp"] > caps.get(addr, ""):
            caps[addr] = page["timestamp"]
    return bool(processed)


def extract_all(pages: list[dict], domain: str, categories: list[str] | None = None) -> dict:
    accum = new_accum()
    cat_set = set(categories) if categories else None
    mine_subdomains(pages, domain, accum, cat_set)
    processed = 0
    for page in pages:
        if process_page(page, domain, accum, cat_set):
            processed += 1
    logger.info("Extracted data from {} pages for {}", processed, domain)
    return finalize_accum(accum, categories=categories)
