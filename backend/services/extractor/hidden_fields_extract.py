# backend/services/extractor/hidden_fields_extract.py
"""Hidden form field extraction from HTML content."""
from __future__ import annotations

from selectolax.parser import HTMLParser

from .assigned_secrets_extract import secret_in
from .kept import cut
from .secret_values import sha8

_MAX_VALUE = 500

# Compared in capitals: ASP.NET writes __RequestVerificationToken. The
# tokens a framework draws for each answer are among them (Rails, WordPress,
# Laravel, Django, Drupal): one line a capture, none to recoup.
NOISE_NAMES: frozenset[str] = frozenset({
    "__VIEWSTATE",
    "__EVENTVALIDATION",
    "__REQUESTVERIFICATIONTOKEN",
    "__VIEWSTATEGENERATOR",
    "__PREVIOUSPAGE",
    "__EVENTARGUMENT",
    "__EVENTTARGET",
    "UTF8",
    "__REQUESTDIGEST",
    "AUTHENTICITY_TOKEN",
    "_WPNONCE",
    "_TOKEN",
    "CSRFMIDDLEWARETOKEN",
    "FORM_BUILD_ID",
})


def extract_hidden_fields(html: str, tree: HTMLParser | None = None) -> list[dict]:
    """Parse HTML and return hidden input field name/value pairs.

    *tree* can be supplied by the orchestrator to avoid re-parsing the
    same HTML that was already parsed for the other per-category
    extractors. a big win on a 500-page scan.

    Filters:
    - Skips inputs with no name attribute
    - Skips empty values (``client_id=42`` is not one)
    - Skips known ASP.NET / Rails / SharePoint noise field names
    - Shortens values to 500 characters, and says so (kept.cut)

    Returns a list of dicts with keys: name, value, form_action. The value of
    a field named for a password or a secret is masked, its fingerprint in
    ``secret_sha8``, as assigned_secrets shows one.
    """
    if tree is None:
        if not html:
            return []
        tree = HTMLParser(html)
    results: list[dict] = []

    for node in tree.css("input"):
        attrs = node.attributes
        input_type = (attrs.get("type") or "").strip().upper()
        if input_type != "HIDDEN":
            continue

        name = attrs.get("name")
        if not name:
            continue

        if name.upper() in NOISE_NAMES:
            continue

        value = (attrs.get("value") or "").strip()
        if not value:
            continue
        shown = cut("value", value, _MAX_VALUE)
        if secret_in(name, value):
            shown = {"value": "****", "secret_sha8": sha8(value)}

        # Walk up to find the nearest parent <form> and grab its action.
        form_action: str | None = None
        parent = node.parent
        while parent is not None:
            if parent.tag == "form":
                form_action = (parent.attributes or {}).get("action") or None
                break
            parent = parent.parent

        results.append({
            "name": name,
            **shown,
            "form_action": form_action,
        })

    return results
