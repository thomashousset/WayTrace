"""Marketing-automation / CRM embed detector, with the tenant account id.

Same idea as support_chat: ``technologies`` flags that e.g. HubSpot's script is
present, this category pulls the portal / account id out of the snippet. The id
is the pivot: one HubSpot portal id, Mailchimp audience id or Marketo munchkin
id reused across sites ties them to a single marketing account.
"""
from __future__ import annotations

import re

from .helpers import is_cited, update_account
from .patterns import LABEL_EDGE_ALNUM


_VENDOR_PATTERNS: dict[str, list[re.Pattern]] = {
    "mailchimp": [
        re.compile(r"\.list-manage[12]?\.com", re.IGNORECASE),
        re.compile(r"chimpstatic\.com", re.IGNORECASE),
        re.compile(r"mc\.us\d+\.list-manage\.com", re.IGNORECASE),
    ],
    # js-eu1.hs-scripts.com: the hosts of a portal in Europe.
    "hubspot": [
        re.compile(r"js(?:-[a-z]{2}\d)?\.hs-scripts\.com/\d+\.js", re.IGNORECASE),
        re.compile(r"js(?:-[a-z]{2}\d)?\.hsforms\.net", re.IGNORECASE),
        re.compile(r"js(?:-[a-z]{2}\d)?\.hubspot\.com", re.IGNORECASE),
        re.compile(r"\bhbspt\.forms\.create\("),
    ],
    "marketo": [
        re.compile(r"munchkin\.(?:js|init)", re.IGNORECASE),
        re.compile(r"munchkin\.marketo\.net", re.IGNORECASE),
        re.compile(r"(?<!\d)\d+\.mktoresp\.com", re.IGNORECASE),
    ],
    "klaviyo": [
        re.compile(r"static\.klaviyo\.com", re.IGNORECASE),
        re.compile(r"klaviyo\.com/onsite", re.IGNORECASE),
        re.compile(r"\b_learnq\.push\("),
    ],
    "pardot": [
        re.compile(r"pi\.pardot\.com", re.IGNORECASE),
        re.compile(r"\bpiAId\s*="),
    ],
    "convertkit": [
        re.compile(r"\.ck\.page", re.IGNORECASE),
        re.compile(r"f\.convertkit\.com", re.IGNORECASE),
        re.compile(r"app\.convertkit\.com/(?:forms|landing_pages)/", re.IGNORECASE),
    ],
    "activecampaign": [
        re.compile(r"\.activehosted\.com", re.IGNORECASE),
    ],
    "brevo": [
        re.compile(r"sibforms\.com", re.IGNORECASE),
        re.compile(r"sibautomation\.com", re.IGNORECASE),
    ],
}


_ID_PATTERNS: dict[str, re.Pattern] = {
    # Mailchimp audience: the u=<hex> of the list-manage subscribe URL.
    # Path and query are capped (200 and 500 characters, far above a real
    # subscribe URL): unbounded, "list-manage.com/" repeated with no "u="
    # was read to the next quote from each occurrence.
    # Also the user of the connected-site script and of the pop-up form.
    "mailchimp": re.compile(r"list-manage[12]?\.com/[^\"'?]{0,200}\?[^\"']{0,500}\bu=([0-9a-f]{20,})"
                            r"|chimpstatic\.com/mcjs-connected/js/users/([0-9a-f]{20,})/"
                            r"|list-manage[12]?\.com[\"']\s{0,3},\s{0,3}[\"']uuid[\"']\s{0,3}:\s{0,3}[\"']([0-9a-f]{20,})",
                            re.IGNORECASE),
    # HubSpot portal id (numeric) from the tracking-script filename, or the
    # portalId of an embedded form.
    "hubspot": re.compile(r"js(?:-[a-z]{2}\d)?\.hs-scripts\.com/(\d{4,})\.js"
                          r"|hbspt\.forms\.create\(\s{0,20}\{[^{}]{0,300}?\bportalId[\"']?\s{0,5}:\s{0,5}[\"']?(\d{4,})",
                          re.IGNORECASE),
    # Marketo munchkin id, e.g. 123-ABC-456.
    "marketo": re.compile(r"munchkin\.init\(\s*['\"]([0-9]{3}-[A-Za-z]{3}-[0-9]{3})['\"]", re.IGNORECASE),
    # Klaviyo company id (6 alnum) in the onsite URL, the old _learnq call,
    # or the company_id of a Klaviyo address (anyone's elsewhere).
    "klaviyo": re.compile(
        r"klaviyo\.com/onsite/js/([A-Za-z0-9]{6})/"
        r"|_learnq\.push\(\s{0,5}\[\s{0,5}[\"']account[\"']\s{0,5},\s{0,5}[\"']([A-Za-z0-9]{6})[\"']"
        r"|klaviyo\.com/[^\"'\s<>]{0,200}[?&]company_id=([A-Za-z0-9]{6})(?![A-Za-z0-9])",
        re.IGNORECASE,
    ),
    # Pardot account id.
    "pardot": re.compile(r"piAId\s*=\s*['\"]?(\d{3,})"),
    # ConvertKit form number, the uid of an old form script, or the account
    # subdomain. f.convertkit.com/ckjs/ck.5.js is the script of every form.
    "convertkit": re.compile(
        r"\bapp\.convertkit\.com/(?:forms|landing_pages)/(\d+)"
        r"|f\.convertkit\.com/([0-9a-f]{10,12})/"
        r"|" + LABEL_EDGE_ALNUM + r"([a-z0-9][a-z0-9-]*)\.ck\.page",
        re.IGNORECASE,
    ),
    # ActiveCampaign account subdomain.
    "activecampaign": re.compile(LABEL_EDGE_ALNUM + r"([a-z0-9][a-z0-9-]*)\.activehosted\.com", re.IGNORECASE),
    # Brevo (Sendinblue) form serve id.
    "brevo": re.compile(r"sibautomation\.com/sa\.js\?key=([a-z0-9]{10,60})|sibforms\.com/serve/([A-Za-z0-9_-]{6,})", re.IGNORECASE),
}

# Subdomains that are the vendor's own infra, not a customer account.
_NON_TENANT = {"www", "static", "cdn", "assets", "js", "api", "app", "mc"}

_LABELS = {
    "mailchimp": "Mailchimp",
    "hubspot": "HubSpot",
    "marketo": "Marketo",
    "klaviyo": "Klaviyo",
    "pardot": "Pardot",
    "convertkit": "ConvertKit",
    "activecampaign": "ActiveCampaign",
    "brevo": "Brevo",
}

_PORTALS = {
    "mailchimp": "https://mailchimp.com/",
    "hubspot": "https://www.hubspot.com/",
    "marketo": "https://www.marketo.com/",
    "klaviyo": "https://www.klaviyo.com/",
    "pardot": "https://www.salesforce.com/products/marketing-cloud/",
    "convertkit": "https://kit.com/",
    "activecampaign": "https://www.activecampaign.com/",
    "brevo": "https://www.brevo.com/",
}


def _pivot_for(platform: str, account_id: str) -> str:
    if platform == "hubspot" and account_id:
        return f"https://app.hubspot.com/contacts/{account_id}/"
    if platform == "activecampaign" and account_id:
        return f"https://{account_id}.activehosted.com/"
    return _PORTALS.get(platform, "")


def _capture_ids(platform: str, raw_text: str, domain: str | None = "") -> dict[str, bool]:
    """Every account id of *platform* in the page, and whether the page only
    cites it. Only the first was read: a subscribe link of somebody else
    before the site's own form took its place."""
    out: dict[str, bool] = {}
    rx = _ID_PATTERNS.get(platform)
    for m in rx.finditer(raw_text) if rx else ():
        acct = next((g for g in m.groups() if g), "")
        if not acct or out.get(acct) is False:
            continue
        if platform in ("activecampaign", "convertkit") and acct.lower() in _NON_TENANT:
            continue
        # The name before ".list-manage.com" is the account's, not its number.
        name = raw_text[max(0, m.start() - 60):m.start()].rpartition("/")[2] if platform == "mailchimp" else acct
        out[acct] = is_cited(raw_text, m.start(), name, domain)
    return out


def extract_email_marketing(raw_text: str, month: str, accum: dict, domain: str | None = "") -> None:
    """Populate ``accum['email_marketing']`` with detected martech accounts."""
    for platform, patterns in _VENDOR_PATTERNS.items():
        if not any(rx.search(raw_text) for rx in patterns):
            continue
        for account_id, cited in (_capture_ids(platform, raw_text, domain) or {"": False}).items():
            update_account(
                accum["email_marketing"],
                f"{platform}:{account_id}" if account_id else platform,
                month,
                {
                    "platform": platform,
                    "label": _LABELS.get(platform, platform),
                    "account_id": account_id,
                    "pivot_url": _pivot_for(platform, account_id),
                },
                cited,
            )
