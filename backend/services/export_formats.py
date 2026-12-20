"""Report formats meant for other programs: the JSON report and JSON Lines.

The JSON report is the document GET /api/s/{url_id}/export.json serves: a few
fields about the scan, its `meta`, and `results`, one list per category, each
finding in the shape its extractor gave it. That shape differs from one
category to the next (the value sits under `value`, `path`, `url`, `id`...),
which is what item_value() exists to paper over, and what made the JSON hard
to use from jq or from another tool.

JSON Lines puts one finding per line, every line self-contained and with the
same keys, preceded by one line about the scan. The keys and their meaning
are documented in docs/SCHEMA.md, and tests/test_schema.py fails when the
two part ways. Everything here works on a report already loaded in memory
and sends nothing anywhere, so the command line and an API route can both
serve it.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from typing import Callable, Iterator

from config import APP_VERSION
from services.extractor.finalize import ALL_CATEGORIES
from services.extractor.item_values import item_value

# Version of the documented layout: the JSONL records, and the fields of the
# JSON report listed as stable in docs/SCHEMA.md. Raised when a documented
# field is removed or renamed, or changes type or meaning; a new field, or a
# new value of an enumerated one, leaves it alone.
SCHEMA_VERSION = 1

LEVELS = ("LEAK", "PIVOT", "CONTEXT", "BACKGROUND")
# Scans saved before the four levels existed name them the old way; the report
# page translates them the same way (OSINT_VALUE_LEGACY in app.js).
_LEGACY_LEVELS = {"CRITICAL": "LEAK", "HIGH": "PIVOT", "MEDIUM": "CONTEXT", "LOW": "BACKGROUND"}

PRESENCE_STATES = ("in_last_capture", "removed", "not_seen_again", "unknown")

# What a scan can run into that leaves its report short of the whole picture,
# as named in the `limits` list of the header line.
LIMITS = (
    "scrape_budget", "incomplete", "extract_budget",
    "pages_blocked", "pages_abandoned", "pages_truncated",
    "extraction_truncated", "extraction_partial", "values_capped",
    "search_partial", "narrow_sample", "index_stale",
)

# Fields every finding of every category may carry, taken out of `attrs` and
# put on the line itself.
_ENVELOPE_FIELDS = ("first_seen", "last_seen", "occurrences", "presence",
                    "source_url", "source_page_id")

_CAPTURE_TS_RE = re.compile(r"/web/([0-9]{14})")
_MONTH_RE = re.compile(r"^[0-9]{4}-[0-9]{2}")


# Label, highest level, description, per category. The label and the
# description are those of the report page (CAT_LABELS, CAT_DESCRIPTIONS in
# frontend/app.js). The level is the highest one a highlight rule of
# services/extractor/highlights.py can give a finding of the category;
# BACKGROUND means no rule names it, so its findings are listed and never
# highlighted. tests/test_export_formats.py checks the keys against
# ALL_CATEGORIES and the levels against highlights.py.
CATEGORY_INFO: dict[str, dict[str, str]] = {
    "emails": {"label": "Emails", "level": "PIVOT", "description":
        "Email addresses found in pages. Named mailboxes (jane.doe@) beat generic info@/contact@; pivot on breaches and social."},
    "subdomains": {"label": "Subdomains", "level": "PIVOT", "description":
        "Subdomains seen in links, scripts and content. Expands attack surface and reveals internal/infra naming."},
    "api_keys": {"label": "API keys", "level": "LEAK", "description":
        "Exposed API keys and secret tokens (AWS, Stripe, Google, GitHub, Slack, OpenAI...). High-value leaks."},
    "cloud_buckets": {"label": "Cloud buckets", "level": "LEAK", "description":
        "Cloud storage buckets (S3, GCS, Azure, DO Spaces). May expose files and reveal infra ownership."},
    "analytics_trackers": {"label": "Analytics & trackers", "level": "PIVOT", "description":
        "Analytics, ads and measurement IDs (GA4, UA, GTM, Meta Pixel, Hotjar, Matomo, Segment...). The same ID across sites means the same operator."},
    "endpoints": {"label": "Endpoints", "level": "PIVOT", "description":
        "URL paths and endpoints (/api, /admin, /login...). Maps the app surface and sensitive routes."},
    "assets": {"label": "Asset files", "level": "BACKGROUND", "description":
        "Static asset files (JS, CSS, images) referenced by the site."},
    "social_profiles": {"label": "Social profiles", "level": "BACKGROUND", "description":
        "Linked social-media profiles."},
    "technologies": {"label": "Tech stack", "level": "PIVOT", "description":
        "Detected CMS, frameworks and libraries, and how the stack changed over time."},
    "persons": {"label": "Named persons", "level": "PIVOT", "description":
        "Named individuals from bylines, meta and JSON-LD. Pivot to LinkedIn, breaches and org charts."},
    "phones": {"label": "Phone numbers", "level": "BACKGROUND", "description":
        "Phone numbers found across the archived pages."},
    "organizations": {"label": "Organizations", "level": "BACKGROUND", "description":
        "Organizations declared in JSON-LD / structured data."},
    "addresses": {"label": "Postal addresses", "level": "BACKGROUND", "description":
        "Postal addresses declared in JSON-LD / structured data."},
    "linked_documents": {"label": "Linked documents (PDF, etc.)", "level": "BACKGROUND", "description":
        "Linked documents (PDF, DOCX, XLSX...), often carrying metadata and internal info."},
    "html_comments": {"label": "HTML comments", "level": "BACKGROUND", "description":
        "HTML comments in source. Often leak tooling, TODOs and internal notes."},
    "meta_info": {"label": "Meta tags", "level": "BACKGROUND", "description":
        "Meta tags: description, author, generator, robots and Open Graph."},
    "html_titles": {"label": "HTML titles", "level": "BACKGROUND", "description":
        "HTML <title> text over time: how the page title changed across snapshots (rebrands, owners, focus shifts)."},
    "jwt_tokens": {"label": "JWT tokens", "level": "LEAK", "description":
        "JSON Web Tokens in cookies, storage or markup. Decode for user, role and issuer hints."},
    "directory_listings": {"label": "Directory listings", "level": "LEAK", "description":
        "Open directory listings (auto-index pages) that enumerate files served on the host."},
    "hidden_fields": {"label": "Hidden form fields", "level": "PIVOT", "description":
        "Hidden form inputs (CSRF tokens, workflow state, internal IDs) left in markup."},
    "internal_ips": {"label": "Internal IPs", "level": "LEAK", "description":
        "Private/internal IPs (RFC1918, link-local, CGNAT) leaked in markup. Hints at internal topology."},
    "adsense_ids": {"label": "Ad IDs", "level": "PIVOT", "description":
        "AdSense publisher IDs. Cluster sites sharing one ad account (publicwww, spyonweb)."},
    "verification_tags": {"label": "Verification tags", "level": "PIVOT", "description":
        "Domain-verification tokens (Google, Microsoft, Facebook...). Tie the domain to registrant accounts."},
    "iframe_sources": {"label": "Iframe sources", "level": "BACKGROUND", "description":
        "Embedded iframe sources: third-party widgets and embedded apps."},
    "js_urls": {"label": "JavaScript URLs", "level": "PIVOT", "description":
        "URLs referenced inside JavaScript (API bases, internal/staging/debug paths)."},
    "connection_strings": {"label": "Connection strings", "level": "LEAK", "description":
        "Connection strings with embedded credentials (mysql://, postgres://, mongodb://, redis://...)."},
    "crypto_addresses": {"label": "Crypto wallets", "level": "PIVOT", "description":
        "Crypto wallet addresses (BTC, ETH, XMR, LTC...). Trace on-chain; address reuse links operators."},
    "favicons": {"label": "Favicons", "level": "PIVOT", "description":
        "Favicon URLs and hashes. Pivot identical favicons across hosts via Shodan/Censys."},
    "outgoing_links": {"label": "Outgoing links", "level": "BACKGROUND", "description":
        "External domains linked from the site. Useful for relationship mapping."},
    "hosting": {"label": "Hosting providers", "level": "CONTEXT", "description":
        "Hosting, CDN and infra providers inferred from headers and assets."},
    "http_headers": {"label": "HTTP headers", "level": "BACKGROUND", "description":
        "Original HTTP response headers preserved by Wayback (Server, X-Powered-By, CSP, Set-Cookie names...)."},
    "french_business_ids": {"label": "French business IDs", "level": "BACKGROUND", "description":
        "French business IDs (SIREN, SIRET, TVA, RCS, RNCP). Link the site to a legal entity."},
    "analytics_ids": {"label": "Analytics IDs", "level": "BACKGROUND", "description":
        "Measurement IDs (GA4, UA, Hotjar, Matomo, Segment...) for cross-site operator correlation."},
    "cookie_consent": {"label": "Cookie consent", "level": "CONTEXT", "description":
        "Consent platform (Cookiebot, OneTrust...) account IDs that cluster sites run by one operator."},
    "rss_feeds": {"label": "RSS feeds", "level": "CONTEXT", "description":
        "RSS/Atom feeds. Publication cadence and author cross-reference."},
    "github_repos": {"label": "GitHub repositories", "level": "PIVOT", "description":
        "Referenced GitHub repos and users. Pivot to commits, contributors and the owning org."},
    "sitemaps_and_robots": {"label": "Sitemaps & robots", "level": "PIVOT", "description":
        "sitemap.xml, robots.txt and .well-known files. Site structure and otherwise-hidden paths."},
    "pgp_keys": {"label": "PGP keys", "level": "PIVOT", "description":
        "PGP public keys, fingerprints, key IDs and keybase handles. Look them up on keyservers."},
    "bug_bounty_programs": {"label": "Bug bounty programs", "level": "BACKGROUND", "description":
        "Bug-bounty and disclosure references (HackerOne, Bugcrowd, security.txt). Security contacts."},
    "captcha_providers": {"label": "Captcha providers", "level": "BACKGROUND", "description":
        "CAPTCHA providers and site keys (reCAPTCHA, hCaptcha, Turnstile, Arkose/FunCaptcha, GeeTest, AWS WAF, Friendly Captcha)."},
    "status_pages": {"label": "Status pages", "level": "BACKGROUND", "description":
        "Hosted status pages (statuspage.io, instatus...). Reveal infra and incident history."},
    "job_boards": {"label": "Job boards", "level": "BACKGROUND", "description":
        "ATS and career boards (Greenhouse, Lever, Ashby...) carrying the company slug."},
    "auth_providers": {"label": "Auth providers", "level": "BACKGROUND", "description":
        "Identity providers (Auth0, Okta, Cognito, Keycloak...) and their tenant slugs."},
    "support_chat": {"label": "Chat & support widgets", "level": "PIVOT", "description":
        "Live-chat / helpdesk widgets and their tenant id (Intercom, Crisp, Tawk.to, Drift, Zendesk...). The id clusters sites run by one operator."},
    "email_marketing": {"label": "Marketing & CRM", "level": "PIVOT", "description":
        "Marketing-automation / CRM embeds and their account id (Mailchimp, HubSpot, Marketo, Klaviyo, Pardot...). Pivot on the shared account."},
    "payment_processors": {"label": "Payment & commerce", "level": "PIVOT", "description":
        "Checkout stacks and merchant ids (Shopify store, PayPal button, Paddle vendor, Gumroad, Snipcart...). Same id elsewhere means the same seller."},
    "mobile_apps": {"label": "Mobile apps", "level": "PIVOT", "description":
        "Linked iOS / Android apps from app-banner and App Links meta tags and store links. Pivot to the app listing (developer, reviews, versions)."},
    "cdn_accounts": {"label": "Media & content CDNs", "level": "PIVOT", "description":
        "Media/content/search SaaS account ids in asset URLs (Cloudinary cloud, Contentful space, Sanity project, Algolia app, imgix...). Account-scoped operator pivot."},
}


def categories() -> list[dict]:
    """The categories, in the order of ALL_CATEGORIES, as plain records."""
    return [{"category": cat, **CATEGORY_INFO[cat]} for cat in ALL_CATEGORIES]


# ---------------------------------------------------------------------------
# The JSON report
# ---------------------------------------------------------------------------

def make_report(*, domain: str | None, url_id: str | None, completed_at: str | None,
                meta: dict | None, results: dict | None,
                exported_at: str | None = None) -> dict:
    """The JSON report, with the fields of GET /api/s/{url_id}/export.json in
    the same order. `meta` must already be the public one (routers.public.
    _public_meta): the exception text of a failed scan is not part of it."""
    return {
        "tool": "WayTrace",
        "domain": domain,
        "url_id": url_id,
        "exported_at": exported_at or datetime.now(timezone.utc).isoformat(),
        "completed_at": completed_at,
        "meta": meta,
        "results": results,
    }


def iter_json(report: dict) -> Iterator[str]:
    """The report as JSON text, piece by piece. The same text as the API's
    export.json for the same report: json.dumps(report, ensure_ascii=False,
    indent=2)."""
    yield from json.JSONEncoder(ensure_ascii=False, indent=2).iterencode(report)


def read_report(text: str | bytes) -> dict:
    """A JSON report read back, from this module or from the API (export.json,
    or the answer of GET /api/s/{url_id}). ValueError when it is not one."""
    try:
        data = json.loads(text)
    except ValueError as exc:
        stripped = (text.decode("utf-8", "replace") if isinstance(text, bytes) else text).lstrip()
        if stripped.startswith("{") and "\n{" in stripped:
            raise ValueError("this looks like JSON Lines: JSONL is an output format and cannot be "
                             "read back; convert from the JSON report or from the stored scan") from None
        raise ValueError(f"not JSON: {exc}") from None
    if not isinstance(data, dict) or not isinstance(data.get("results"), (dict, type(None))):
        raise ValueError("not a WayTrace report: expected an object with a \"results\" object")
    if "results" not in data:
        raise ValueError("not a WayTrace report: no \"results\"")
    return data


# ---------------------------------------------------------------------------
# Levels and presence
# ---------------------------------------------------------------------------

def finding_levels(results: dict) -> Callable[[str, str], str]:
    """level(category, value) for the findings of one report.

    The level a finding is shown with on the report page, by the same rule
    (v2BuildLegacyFindings in frontend/app.js): a highlight that lists values
    gives its level to those values only; one that lists none gives it to its
    whole category, unless two such highlights disagree about the category,
    in which case none is asserted. A finding no highlight covers is
    BACKGROUND: listed, never highlighted."""
    by_value: dict[tuple[str, str], str | None] = {}
    blanket: dict[str, str | None] = {}
    for h in (results or {}).get("highlights") or []:
        if not isinstance(h, dict) or not h.get("category"):
            continue
        level = _LEGACY_LEVELS.get(h.get("severity"), h.get("severity")) or None
        cat = re.sub(r"_public$", "", str(h["category"]))
        values = h.get("values")
        if isinstance(values, list) and values:
            for v in values:
                by_value[(cat, str(v))] = level
            continue
        if h.get("value"):
            by_value[(cat, str(h["value"]))] = level
            continue
        if cat in blanket and blanket[cat] != level:
            blanket[cat] = None
        elif cat not in blanket:
            blanket[cat] = level

    def level(category: str, value: str) -> str:
        found = by_value.get((category, value)) or blanket.get(category)
        return found if found in LEVELS else "BACKGROUND"

    return level


def _month(value) -> str | None:
    return value[:7] if isinstance(value, str) and _MONTH_RE.match(value) else None


def latest_month(results: dict) -> str | None:
    """The latest month any finding of the report was seen in: the boundary
    the report page's "Still present" tab compares last_seen with."""
    latest = None
    for cat, items in (results or {}).items():
        if cat == "highlights" or not isinstance(items, list):
            continue
        for item in items:
            if not isinstance(item, dict):
                continue
            for key in ("first_seen", "last_seen"):
                m = _month(item.get(key))
                if m and (latest is None or m > latest):
                    latest = m
    return latest


def presence_of(item: dict, last_month: str | None) -> str:
    """removed: the server's claim (finalize.resolve_presence), every page
    that carried the value was captured again later without it.
    in_last_capture: last seen in the report's latest month. not_seen_again:
    last seen earlier, with no claim about why. unknown: no date."""
    if item.get("presence") == "removed":
        return "removed"
    seen = _month(item.get("last_seen"))
    if seen is None or last_month is None:
        return "unknown"
    return "in_last_capture" if seen >= last_month else "not_seen_again"


def capture_time(source_url) -> str | None:
    """ISO 8601 instant of the capture a Wayback address points at."""
    m = _CAPTURE_TS_RE.search(source_url or "") if isinstance(source_url, str) else None
    if not m:
        return None
    ts = m.group(1)
    try:
        when = datetime.strptime(ts, "%Y%m%d%H%M%S")
    except ValueError:
        return None
    return when.strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------------------------------------------------------------------------
# JSON Lines
# ---------------------------------------------------------------------------

def _limits(meta: dict) -> list[str]:
    reached: list[str] = []
    reason = meta.get("truncation_reason")
    if reason in ("scrape_budget", "incomplete", "extract_budget"):
        reached.append(reason)
    for key in ("pages_blocked", "pages_abandoned", "pages_truncated"):
        if meta.get(key):
            reached.append(key)
    extraction = meta.get("extraction") if isinstance(meta.get("extraction"), dict) else {}
    if extraction.get("pages_truncated"):
        reached.append("extraction_truncated")
    if extraction.get("pages_partial"):
        reached.append("extraction_partial")
    if extraction.get("pages_capped"):
        reached.append("values_capped")
    for key in ("search_partial", "narrow_sample", "index_stale"):
        if meta.get(key) is True and (key != "search_partial" or meta.get("pages_scraped")):
            reached.append(key)
    return reached


def iter_findings(report: dict) -> Iterator[dict]:
    """One record per finding, in the order of the report: categories as
    stored, findings as stored within each (most frequent first). A finding
    with no value is skipped, as in the CSV export."""
    results = report.get("results") or {}
    if not isinstance(results, dict):
        return
    domain = report.get("domain") or (report.get("meta") or {}).get("domain")
    level = finding_levels(results)
    last_month = latest_month(results)
    for cat, items in results.items():
        if cat == "highlights" or not isinstance(items, list):
            continue
        for item in items:
            if isinstance(item, str):
                item = {"value": item}
            if not isinstance(item, dict):
                continue
            value = item_value(cat, item)
            if value is None or value == "":
                continue
            value = str(value)
            attrs = {k: v for k, v in item.items()
                     if k not in _ENVELOPE_FIELDS and v != value}
            source_url = item.get("source_url") or None
            occurrences = item.get("occurrences")
            yield {
                "record": "finding",
                "domain": domain,
                "category": cat,
                "level": level(cat, value),
                "value": value,
                "first_seen": _month(item.get("first_seen")),
                "last_seen": _month(item.get("last_seen")),
                "occurrences": occurrences if isinstance(occurrences, int) else 1,
                "presence": presence_of(item, last_month),
                "source_url": source_url,
                "source_captured_at": capture_time(source_url),
                "source_page_id": item.get("source_page_id"),
                "attrs": attrs,
            }


def _ratio(done, wanted) -> float | None:
    if not isinstance(done, int) or not isinstance(wanted, int) or wanted <= 0:
        return None
    return round(min(done, wanted) / wanted, 3)


def scan_record(report: dict, findings: int) -> dict:
    """The first line: what the scan was, how much of the archive it read and
    what stopped it short."""
    meta = report.get("meta") if isinstance(report.get("meta"), dict) else {}
    status = report.get("status") or ("failed" if meta.get("error") else "completed")
    return {
        "record": "scan",
        "schema_version": SCHEMA_VERSION,
        "tool": "WayTrace",
        "tool_version": APP_VERSION,
        "exported_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "domain": report.get("domain") or meta.get("domain"),
        "url_id": report.get("url_id"),
        "status": status,
        "error": meta.get("error"),
        "completed_at": report.get("completed_at"),
        "period_first": _month(meta.get("date_first_seen")),
        "period_last": _month(meta.get("date_last_seen")),
        "snapshots_found": meta.get("total_snapshots_found"),
        "snapshots_selected": meta.get("snapshots_analyzed"),
        "pages_attempted": meta.get("pages_attempted"),
        "pages_scraped": meta.get("pages_scraped"),
        "pages_failed": meta.get("pages_failed"),
        "coverage": _ratio(meta.get("pages_attempted"), meta.get("snapshots_analyzed")),
        "truncated": bool(meta.get("truncated")),
        "truncation_reason": meta.get("truncation_reason"),
        "limits": _limits(meta),
        "duration_seconds": meta.get("scan_duration_seconds"),
        "findings": findings,
    }


def iter_jsonl(report: dict) -> Iterator[str]:
    """The report as JSON Lines: the scan record, then one line per finding.
    Each line ends with a newline and holds no other."""
    count = sum(1 for _ in iter_findings(report))
    yield _line(scan_record(report, count))
    for record in iter_findings(report):
        yield _line(record)


def _line(record: dict) -> str:
    # ensure_ascii=False keeps the archived text readable in grep; json.dumps
    # escapes the line breaks inside values, so a record is always one line.
    return json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n"

