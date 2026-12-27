"""csp_sources: what the site's content security policy allowed, source by
source.

The policy is a list, written by the operator, of every third party the site
trusts, including those no sampled page shows: ``connect-src`` gives the
APIs, ``frame-ancestors`` the sites allowed to embed it (often its own other
domains), ``form-action`` its payment and login providers, and the report
endpoint an account (``acme.report-uri.com``, a Sentry project). http_headers
keeps the policy as one string; here each (directive, source) pair is a
finding with its own period, so a provider can be seen arriving and leaving.
Nonces and hashes change on every response and are left out. Read from the
archived headers and from ``<meta http-equiv="Content-Security-Policy">``.
"""
from __future__ import annotations

import re

from .helpers import update_entity
from .registry import KEY, CategorySpec, Rule

_HEADERS = {
    "content-security-policy": "enforce",
    "content-security-policy-report-only": "report-only",
    "x-content-security-policy": "enforce",
    "x-webkit-csp": "enforce",
}
_SKIP_RE = re.compile(r"^'(?:nonce-|sha(?:256|384|512)-)", re.IGNORECASE)
_REPORT_ACCOUNTS = (
    (re.compile(r"https?://([a-z0-9\-]{2,60})\.report-uri\.(?:com|io)/"), "report-uri.com"),
    (re.compile(r"https?://(o\d{1,12})\.ingest(?:\.[a-z]{2})?\.sentry\.io/api/(\d{1,12})/security/"), "sentry"),
    (re.compile(r"https?://([a-z0-9\-]{2,60})\.uriports\.com/"), "uriports"),
    (re.compile(r"https?://csp\.withgoogle\.com/csp/([A-Za-z0-9_\-]{2,80})"), "google"),
)
# Directives whose values are no sources: flags, policy names, MIME types.
_NOT_SOURCES = frozenset(("sandbox", "trusted-types", "require-trusted-types-for", "plugin-types"))
_MAX_POLICY = 20_000
_MAX_SOURCES = 400


def _kind(directive: str, source: str) -> str:
    if directive in ("report-uri", "report-to"):
        return "report_endpoint"
    if source.startswith("'"):
        return "keyword"
    if source.endswith(":") and "/" not in source:
        return "scheme"
    return "host"


def _read(ctx, policy: str, mode: str, origin: str) -> None:
    store = ctx.accum["csp_sources"]
    seen = 0
    for directive_text in policy[:_MAX_POLICY].split(";"):
        parts = directive_text.split()
        if not parts:
            continue
        directive = parts[0].lower()
        if directive in _NOT_SOURCES:
            continue
        for source in parts[1:]:
            if _SKIP_RE.match(source):
                continue
            seen += 1
            if seen > _MAX_SOURCES:
                return
            norm = source.lower() if source.startswith("'") or "://" not in source else source
            info = {"value": f"{directive} {norm}", "directive": directive, "source": norm,
                    "kind": _kind(directive, norm), "mode": mode, "origin": origin}
            for pattern, vendor in _REPORT_ACCOUNTS:
                m = pattern.match(source)
                if m:
                    info["report_vendor"] = vendor
                    info["report_account"] = "/".join(g for g in m.groups() if g)
                    break
            update_entity(store, f"{directive}|{norm}", ctx.month, info)


def extract_csp_sources(ctx) -> None:
    for name, value in (ctx.response_headers or {}).items():
        mode = _HEADERS.get(str(name).lower())
        if mode and isinstance(value, str):
            _read(ctx, value, mode, "header")
    for node in ctx.tree.css("meta[http-equiv]"):
        mode = _HEADERS.get((node.attributes.get("http-equiv") or "").strip().lower())
        content = node.attributes.get("content") or ""
        if mode and content:
            _read(ctx, content, mode, "meta")


CATEGORY = CategorySpec(
    name="csp_sources", level="PIVOT", group="tech",
    label={"en": "Content security policy", "fr": "Politique de sécurité du contenu"},
    description={
        "en": "Each source the content security policy allowed, by directive (script-src, connect-src, "
              "frame-ancestors, form-action…), and its report endpoint: the third parties the operator trusted, "
              "dated.",
        "fr": "Chaque source autorisée par la politique de sécurité du contenu, par directive (script-src, "
              "connect-src, frame-ancestors, form-action…), et son point de rapport : les tiers auxquels "
              "l'opérateur faisait confiance, datés.",
    },
    fields=(("value", KEY), ("directive", ""), ("source", ""), ("kind", ""), ("mode", ""), ("origin", "")),
    value=("value",),
    extract=extract_csp_sources,
    rules=(
        Rule("PIVOT", "{count} host(s) or report endpoint(s) allowed by the security policy",
             "The policy names APIs, embedding sites, payment and login providers no page may show; a report "
             "endpoint names an account", where=lambda item: item.get("kind") in ("host", "report_endpoint"),
             key="pivot.csp_sources"),
        Rule("CONTEXT", "{count} keyword(s) and scheme(s) of the security policy",
             "'unsafe-inline' and wildcards say how strict the policy was",
             where=lambda item: item.get("kind") in ("keyword", "scheme"), key="context.csp_sources"),
    ),
    other_fields="`report_vendor`, `report_account`",
)
