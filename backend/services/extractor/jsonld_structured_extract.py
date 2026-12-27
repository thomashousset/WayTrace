"""JSON-LD structured-data extractor. writes to organisations, addresses, phones.

Unlike the per-category extractors, this walker fans its output across
multiple accumulator buckets because a single JSON-LD graph can describe
an organisation, its postal address, and its phone number together.
"""
from __future__ import annotations

import json
import re

from loguru import logger
from selectolax.parser import HTMLParser

from .helpers import (
    jsonld_text,
    jsonld_texts,
    national_phone_key,
    normalize_phone,
    phone_display,
    update_entity,
)


# A "name" coming out of a JSON-LD Organization block must not be a URL.
# Some sites mis-populate the `name` slot with `@id` or the canonical URL
# (e.g. ``"name": "https://example.com/"``), and we want the human-
# readable label, not the URL.
_URL_SHAPED_NAME_RE = re.compile(r"^(?:https?:)?//|^www\.|/", re.IGNORECASE)


def _looks_like_url(name: str) -> bool:
    return bool(_URL_SHAPED_NAME_RE.search(name)) or " " not in name and "." in name and len(name) > 12 and name.lower().endswith((".com", ".org", ".net", ".io", ".fr", ".de", ".uk"))


def extract_jsonld_structured(
    tree: HTMLParser, raw_text: str, month: str, accum: dict, domain: str,
) -> None:
    """Iterate every ``<script type="application/ld+json">`` block."""
    root = tree.css_first("html")
    lang = (root.attributes.get("lang") if root else "") or ""
    for node in tree.css('script[type="application/ld+json"]'):
        try:
            data = json.loads(node.text())
        except (json.JSONDecodeError, TypeError):
            continue
        # One block that cannot be read must not cost the blocks after it.
        try:
            walk_jsonld_structured(data, month, accum, domain, lang)
        except Exception as exc:  # noqa: BLE001 - a third party wrote the block
            logger.warning("JSON-LD block skipped: {}: {}", type(exc).__name__, exc)


# Schema.org @type values that carry organisation semantics. Kept as a
# curated frozenset rather than a tree-walk of subtypeOf because the
# JSON-LD payload itself never exposes that hierarchy. add new types here
# when a real-world site is observed using one (the test suite has a
# coverage check that surfaces unknown types via skip rather than fail).
_ORG_TYPES = frozenset({
    # generic
    "Organization", "LocalBusiness", "Corporation",
    # education
    "EducationalOrganization", "CollegeOrUniversity", "School",
    "ElementarySchool", "HighSchool", "MiddleSchool", "Preschool",
    # public sector / civic
    "GovernmentOrganization", "NGO", "PoliticalParty",
    # research / media
    "ResearchOrganization", "NewsMediaOrganization", "Library",
    # health
    "MedicalOrganization", "Hospital", "Pharmacy",
    # sport / arts
    "SportsOrganization", "SportsTeam", "MusicGroup", "PerformingGroup",
    "TheaterGroup", "DanceGroup",
    # business sub-types worth catching as orgs (LocalBusiness covers
    # most but Schema.org allows naming the leaf directly)
    "Restaurant", "Hotel", "Store", "ShoppingCenter",
})


def walk_jsonld_structured(data, month: str, accum: dict, domain: str, lang: str = "") -> None:
    """Recursive walker. dispatches organisations, addresses, and phones."""
    if isinstance(data, dict):
        # @type is sometimes a list (e.g. ["Organization", "LocalBusiness"]).
        # Accept both the string form and any list element matching _ORG_TYPES.
        raw_type = data.get("@type", "")
        if isinstance(raw_type, list):
            schema_type = next((t for t in raw_type if isinstance(t, str) and t in _ORG_TYPES), "")
        else:
            schema_type = raw_type if isinstance(raw_type, str) and raw_type in _ORG_TYPES else ""

        if schema_type:
            name = jsonld_text(data.get("name"))
            # Reject URL-shaped values: some sites put their canonical URL
            # in `name` by mistake.
            if name and len(name) > 1 and not _looks_like_url(name):
                info = {"name": name, "type": schema_type}
                url = jsonld_text(data.get("url"))
                if url:
                    info["url"] = url
                if data.get("logo"):
                    logo = data["logo"]
                    if isinstance(logo, dict):
                        logo = logo.get("url", "")
                    logo = jsonld_text(logo)
                    if logo:
                        info["logo"] = logo
                update_entity(accum.setdefault("organizations", {}), name.lower(), month, info)

        address = data.get("address")
        if isinstance(address, dict) and address.get("@type") == "PostalAddress":
            # "streetAddress": ["1 rue A", "Bât B"] is one street on two lines.
            street = ", ".join(jsonld_texts(address.get("streetAddress")))
            city = jsonld_text(address.get("addressLocality"))
            postal = jsonld_text(address.get("postalCode"))
            country = jsonld_text(address.get("addressCountry"))
            if street or city:
                addr_str = ", ".join(filter(None, [street, postal, city, country]))
                # The address as the site writes it; the key alone is in lower case.
                update_entity(
                    accum.setdefault("addresses", {}), addr_str.lower(), month,
                    {"value": addr_str, "street": street, "city": city, "postal_code": postal, "country": country},
                )

        # A number may be written as a JSON number (33142685300), and a node
        # may list several.
        for phone in jsonld_texts(data.get("telephone")):
            if len(phone) < 7:
                continue
            normalized = normalize_phone(phone)
            digits = re.sub(r"[^\d]", "", normalized)
            if 7 <= len(digits) <= 15:
                key = national_phone_key(digits, phone, domain, lang)
                update_entity(
                    accum.setdefault("phones", {}), key, month,
                    {
                        "raw": phone, "normalized": normalized,
                        "value": phone_display(key, normalized),
                    },
                )

        for v in data.values():
            walk_jsonld_structured(v, month, accum, domain, lang)
    elif isinstance(data, list):
        for item in data:
            walk_jsonld_structured(item, month, accum, domain, lang)
