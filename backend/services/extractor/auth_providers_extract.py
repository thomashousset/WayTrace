"""Detect identity-provider tenants.

Auth0, Okta, AWS Cognito, Keycloak, WorkOS and Clerk. The tenant slug
is the interesting piece: it identifies the org's IdP and tends to be
shared across their other properties.

Only what the page writes is kept: the tenant, and the host of the tenant
when the page names it (acme.eu.auth0.com). The address of an administration
console was made up from the slug, with a wrong region or a host that does not
exist, and given as found.
"""
from __future__ import annotations

from .helpers import update_entity
from .patterns import AUTH_PROVIDER_PATTERNS

# Common false-positive slugs: the provider's own subdomains / hosts
# (cdn.auth0.com, assets...) and built-in realms that exist on every
# install (Keycloak's 'master' admin realm, the 'account' realm), none of
# which identify a customer org.
_RESERVED_SLUGS = {
    "www", "app", "api", "auth", "admin", "blog", "help", "docs",
    "support", "login", "signup", "dashboard", "manage", "console",
    "cdn", "assets", "master", "account",
}


def extract_auth_providers(raw_text: str, month: str, accum: dict) -> None:
    """Populate ``accum['auth_providers']`` with tenant references."""
    for platform, pattern in AUTH_PROVIDER_PATTERNS.items():
        for match in pattern.finditer(raw_text):
            slug = next((g for g in match.groups() if g), None)
            if not slug:
                # Pattern matched without a tenant capture (e.g. workos);
                # record it as a presence signal under a sentinel key.
                slug = "_"
            # A Cognito pool id is written in both cases and means it: kept
            # so; the key is in lower case.
            written = slug.strip("/")
            slug = written.lower()
            if slug != "_" and (len(slug) < 2 or slug in _RESERVED_SLUGS):
                continue
            info = {"platform": platform, "tenant": "" if slug == "_" else written if platform == "cognito" else slug}
            # The host of the tenant, when the match is an address that
            # starts with it (not api.workos.com, nor cognito-idp.<region>).
            host = match.group(0).partition("://")[2].lower()
            if host.startswith(slug + "."):
                info["host"] = host
            update_entity(accum["auth_providers"], f"{platform}:{slug}", month, info)
