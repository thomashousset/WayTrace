"""Live-chat / helpdesk widget detector, with the per-site tenant id.

The ``technologies`` category already records that a vendor's *script* is
present; this category goes one step further and pulls the account / property
identifier embedded in the widget snippet. That id is the real OSINT pivot: the
same Intercom app_id, Crisp website id or Zendesk subdomain reused across two
sites ties them to one operator.

Detection is gated on a distinctive vendor host or global before any id is
read, so a bare ``app_id`` or ``license`` token in unrelated code never
registers.
"""
from __future__ import annotations

import re

from .helpers import is_cited, update_account
from .patterns import LABEL_EDGE_ALNUM


# vendor -> list of detection regexes (a distinctive host or global marker).
_VENDOR_PATTERNS: dict[str, list[re.Pattern]] = {
    "intercom": [
        re.compile(r"widget\.intercom\.io", re.IGNORECASE),
        re.compile(r"js\.intercomcdn\.com", re.IGNORECASE),
        re.compile(r"\bintercomSettings\b", re.IGNORECASE),
    ],
    "crisp": [
        re.compile(r"client\.crisp\.chat", re.IGNORECASE),
        re.compile(r"\bCRISP_WEBSITE_ID\b"),
    ],
    "tawk_to": [
        re.compile(r"embed\.tawk\.to/[0-9a-f]{24}", re.IGNORECASE),
    ],
    "drift": [
        re.compile(r"js\.driftt\.com", re.IGNORECASE),
        re.compile(r"widget\.drift\.com", re.IGNORECASE),
    ],
    "zendesk": [
        re.compile(r"static\.zdassets\.com", re.IGNORECASE),
        re.compile(r"ekr\.zdassets\.com", re.IGNORECASE),
        re.compile(r"v2\.zopim\.com/\?[A-Za-z0-9]{20}", re.IGNORECASE),
        re.compile(LABEL_EDGE_ALNUM + r"[a-z0-9][a-z0-9-]*\.zendesk\.com\b", re.IGNORECASE),
    ],
    "livechat": [
        re.compile(r"cdn\.livechatinc\.com", re.IGNORECASE),
    ],
    "tidio": [
        re.compile(r"code\.tidio\.co/[a-z0-9]+\.js", re.IGNORECASE),
    ],
    "olark": [
        re.compile(r"static\.olark\.com", re.IGNORECASE),
        re.compile(r"\bolark\.identify\b", re.IGNORECASE),
    ],
    "helpscout": [
        re.compile(r"beacon-v2\.helpscout\.net", re.IGNORECASE),
    ],
    "smartsupp": [
        re.compile(r"smartsuppchat\.com", re.IGNORECASE),
        re.compile(r"\b_smartsupp\b", re.IGNORECASE),
    ],
    "freshchat": [
        re.compile(r"wchat\.freshchat\.com", re.IGNORECASE),
    ],
}


# vendor -> id-capturing regex. Best-effort; may find nothing (id stays "").
_ID_PATTERNS: dict[str, re.Pattern] = {
    # Intercom app_id: 6-10 lowercase alnum, e.g. app_id: "a1b2c3d4", read
    # inside the Intercom settings or boot call only (a bare app_id was
    # anyone's: FB.init({app_id: ...}) gave Intercom a Facebook id), or from
    # the widget URL.
    "intercom": re.compile(
        r"(?:intercomSettings\s*=\s*\{|Intercom\(\s*['\"]boot['\"]\s*,\s*\{)[^{}]{0,300}?"
        r"\bapp_id['\"]?\s*[:=]\s*['\"]([a-z0-9]{6,10})['\"]"
        r"|widget\.intercom\.io/widget/([a-z0-9]{6,10})\b"
    ),
    # Crisp website id is a UUID.
    "crisp": re.compile(
        r"CRISP_WEBSITE_ID\s*=\s*['\"]([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-"
        r"[0-9a-f]{4}-[0-9a-f]{12})['\"]",
        re.IGNORECASE,
    ),
    # Tawk.to property id: 24 hex, first path segment of the embed URL.
    "tawk_to": re.compile(r"embed\.tawk\.to/([0-9a-f]{24})", re.IGNORECASE),
    # Drift org id inside drift.load('...') or the include URL.
    "drift": re.compile(
        r"drift\.load\(\s*['\"]([a-z0-9]{6,})['\"]"
        r"|driftt\.com/include/[^'\"]+/([a-z0-9]+)\.js",
        re.IGNORECASE,
    ),
    # Zendesk web-widget key (UUID), the key of the Zopim chat it bought, or
    # the tenant subdomain.
    "zendesk": re.compile(
        r"zdassets\.com/ekr/snippet\.js\?key=([0-9a-f-]{36})"
        r"|v2\.zopim\.com/\?([A-Za-z0-9]{20,40})(?![A-Za-z0-9])"
        r"|" + LABEL_EDGE_ALNUM + r"([a-z0-9][a-z0-9-]*)\.zendesk\.com\b",
        re.IGNORECASE,
    ),
    # LiveChat numeric license id, set on the __lc object (a bare "license"
    # key was any config's).
    "livechat": re.compile(
        r"__lc\.license\s*=\s*['\"]?(\d{5,})"
        r"|__lc\s*=\s*\{[^{}]{0,300}?\blicense\s*:\s*['\"]?(\d{5,})"
    ),
    "tidio": re.compile(r"code\.tidio\.co/([a-z0-9]+)\.js", re.IGNORECASE),
    "olark": re.compile(r"olark\.identify\(\s*['\"]([A-Za-z0-9-]+)['\"]"),
    "helpscout": re.compile(
        r"Beacon\(\s*['\"]init['\"]\s*,\s*['\"]([0-9a-f]{8}-[0-9a-f-]{27,})['\"]",
        re.IGNORECASE,
    ),
    "smartsupp": re.compile(r"_smartsupp\.key\s*=\s*['\"]([a-z0-9]+)['\"]", re.IGNORECASE),
    # Freshchat token is a UUID passed to fcWidget.init (a bare "token" key
    # is a CSRF token as often as not).
    "freshchat": re.compile(
        r"fcWidget\.init\(\s*\{[^{}]{0,300}?\btoken\s*:\s*['\"]([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-"
        r"[0-9a-f]{4}-[0-9a-f]{12})['\"]",
        re.IGNORECASE,
    ),
}

# Zendesk subdomains that are the vendor's own infra, not a tenant.
_ZENDESK_NON_TENANT = {
    "static", "ekr", "cdn", "assets", "www", "d3", "d3v", "widget",
    # Zendesk's own help, developer and status sites.
    "support", "help", "developer", "developers", "status",
}

_LABELS = {
    "intercom": "Intercom",
    "crisp": "Crisp",
    "tawk_to": "Tawk.to",
    "drift": "Drift",
    "zendesk": "Zendesk",
    "livechat": "LiveChat",
    "tidio": "Tidio",
    "olark": "Olark",
    "helpscout": "Help Scout",
    "smartsupp": "Smartsupp",
    "freshchat": "Freshchat",
}


def _pivot_for(vendor: str, tenant_id: str) -> str:
    if not tenant_id:
        portals = {
            "intercom": "https://www.intercom.com/",
            "crisp": "https://crisp.chat/",
            "tawk_to": "https://www.tawk.to/",
            "drift": "https://www.drift.com/",
            "zendesk": "https://www.zendesk.com/",
            "livechat": "https://www.livechat.com/",
            "tidio": "https://www.tidio.com/",
            "olark": "https://www.olark.com/",
            "helpscout": "https://www.helpscout.com/",
            "smartsupp": "https://www.smartsupp.com/",
            "freshchat": "https://www.freshworks.com/live-chat-software/",
        }
        return portals.get(vendor, "")
    if vendor == "zendesk":
        return f"https://{tenant_id}.zendesk.com/"
    if vendor == "intercom":
        return f"https://app.intercom.com/a/apps/{tenant_id}/"
    return ""


def _in_link(raw_text: str, pos: int) -> bool:
    """True when *pos* sits inside the opening tag of an ``<a>``: a link to a
    vendor's site (another company's Zendesk help centre) says nothing about
    the widget the page runs."""
    lt = raw_text.rfind("<", max(0, pos - 2000), pos)
    if lt == -1 or raw_text.find(">", lt, pos) != -1:
        return False
    return raw_text[lt + 1:lt + 3].lower() in ("a ", "a\t", "a\n")


def _owner_label(domain: str) -> str:
    """The name part of the target domain: "acme" for www.acme.co.uk."""
    labels = [label for label in (domain or "").lower().split(".") if label and label != "www"]
    if len(labels) >= 3 and len(labels[-2]) <= 3:
        return labels[-3]
    return labels[-2] if len(labels) >= 2 else (labels[0] if labels else "")


def _capture_ids(vendor: str, raw_text: str, domain: str | None = "") -> dict[str, bool]:
    """Every tenant id of *vendor* in the page, in order, and whether the page
    only cites it. One was read before, the first: a second Intercom app on
    the page was lost."""
    rx = _ID_PATTERNS.get(vendor)
    if rx is None:
        return {}
    out: dict[str, bool] = {}
    for m in rx.finditer(raw_text):
        # Take the first non-empty capture group (some patterns alternate).
        tenant = next((g for g in m.groups() if g), "")
        if not tenant or out.get(tenant) is False:
            continue
        if vendor == "zendesk":
            if tenant.lower() in _ZENDESK_NON_TENANT:
                continue
            # A link to a help centre is the target's own only when it
            # carries the target's name (acme.zendesk.com from acme.fr);
            # a link to slack.zendesk.com is Slack's help.
            owner = _owner_label(domain)
            if _in_link(raw_text, m.start()) and not (owner and len(owner) >= 3 and owner in tenant.lower()):
                continue
        out[tenant] = is_cited(raw_text, m.start(), tenant, domain)
    return out


def _detected(vendor: str, patterns: list[re.Pattern], raw_text: str, domain: str = "") -> bool:
    owner = _owner_label(domain)
    for rx in patterns:
        for m in rx.finditer(raw_text):
            # A Zendesk host counts in a script, a frame or a form, or in a
            # link to the target's own help centre; not in a link to someone
            # else's.
            text = m.group(0).lower()
            if (vendor == "zendesk" and ".zendesk.com" in text and _in_link(raw_text, m.start())
                    and not (owner and len(owner) >= 3 and owner in text.split(".zendesk.com")[0])):
                continue
            return True
    return False


def extract_support_chat(raw_text: str, month: str, accum: dict, domain: str | None = "") -> None:
    """Populate ``accum['support_chat']`` with detected chat/support widgets.
    ``domain`` is None for a script file."""
    for vendor, patterns in _VENDOR_PATTERNS.items():
        if not _detected(vendor, patterns, raw_text, domain or ""):
            continue
        for tenant_id, cited in (_capture_ids(vendor, raw_text, domain) or {"": False}).items():
            key = f"{vendor}:{tenant_id}" if tenant_id else vendor
            update_account(
                accum["support_chat"],
                key,
                month,
                {
                    "vendor": vendor,
                    "label": _LABELS.get(vendor, vendor),
                    "tenant_id": tenant_id,
                    "pivot_url": _pivot_for(vendor, tenant_id),
                },
                cited,
            )
