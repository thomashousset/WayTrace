"""Detect CAPTCHA providers and their site keys.

Looks for reCAPTCHA, Cloudflare Turnstile and hCaptcha. Site keys are
public anyway, but storing them lets us cross-correlate sites that share
an account.
"""
from __future__ import annotations

import re

from .helpers import is_cited, update_account, update_entity
from .patterns import (
    ARKOSE_PUBKEY_RE,
    FRIENDLY_CAPTCHA_SITEKEY_RE,
    GEETEST_ID_RE,
    HCAPTCHA_UUID_RE,
    RECAPTCHA_SITEKEY_RE,
    TURNSTILE_SITEKEY_RE,
)


# Accept "hcaptcha" or "h-captcha" (the CSS class form).
_HCAPTCHA_KEYWORD_RE = re.compile(r"h[-_]?captcha", re.IGNORECASE)
_HCAPTCHA_WINDOW = 80

# Context keywords for the bare-token providers (GeeTest 32-hex id, Friendly
# Captcha sitekey). Same precaution as hCaptcha: a bare token is only accepted
# when its provider name appears within the preceding window.
# "gt" only as a key, gt: or gt= (\"gt\": in escaped JSON): &gt; is a sign.
_GEETEST_KEYWORD_RE = re.compile(r"geetest|\bgt(?:\\?[\"'])?\s*[:=]", re.IGNORECASE)
_FRIENDLY_KEYWORD_RE = re.compile(r"friendly\s*captcha|friendlycaptcha|frc-captcha", re.IGNORECASE)
_CTX_WINDOW = 80
# The keys the providers publish for tests: on any number of sites.
_TEST_KEY_RE = re.compile(r"6LeIxAcTAAAAA|[123]0000000-ffff-ffff-ffff-", re.IGNORECASE)


def _emit(accum: dict, provider: str, sitekey: str, month: str, cited: bool = False) -> None:
    if _TEST_KEY_RE.match(sitekey):
        return
    key = f"{provider}:{sitekey}"
    update_account(
        accum["captcha_providers"],
        key,
        month,
        {
            "provider": provider,
            "sitekey": sitekey,
            "pivot_url": "",
        },
        cited,
    )


# Script URLs that confirm a provider is loaded even when the site key
# is set later from JavaScript.
_PROVIDER_SCRIPT_PATTERNS = (
    (re.compile(r"https?://(?:www\.)?google\.com/recaptcha/(?:api|enterprise)\.js", re.IGNORECASE), "recaptcha"),
    (re.compile(r"https?://(?:js|api)\.hcaptcha\.com/1/api\.js", re.IGNORECASE), "hcaptcha"),
    (re.compile(r"https?://challenges\.cloudflare\.com/turnstile/v0/api\.js", re.IGNORECASE), "turnstile"),
    (re.compile(r"https?://(?:www\.)?google\.com/recaptcha/enterprise/", re.IGNORECASE), "recaptcha-enterprise"),
    # Was \b(?:[a-z0-9.\-]+\.)?arkoselabs\.com/: the optional subdomain
    # changed nothing to whether it matched (a dot before the name is already
    # a word boundary) and made the pattern quadratic on a minified SVG path.
    (re.compile(r"\barkoselabs\.com/|\bfuncaptcha\.com/", re.IGNORECASE), "arkose"),
    (re.compile(r"\b(?:static|api|gcaptcha4)\.geetest\.com/", re.IGNORECASE), "geetest"),
    # Same left edge as patterns.LABEL_EDGE, for a host that holds dots.
    (re.compile(r"(?<![a-z0-9.\-])(?:[.\-]++|[a-z0-9]++)??\b[a-z0-9.\-]+\.(?:token|captcha)\.awswaf\.com/", re.IGNORECASE), "aws_waf"),
    (re.compile(r"\bfriendlycaptcha\.com/|\bfriendly-challenge\b", re.IGNORECASE), "friendly_captcha"),
)


def extract_captcha_providers(
    raw_text: str, month: str, accum: dict, domain: str | None = ""
) -> None:
    """Populate ``accum['captcha_providers']`` with detected providers."""
    def cited(m) -> bool:
        return is_cited(raw_text, m.start(), "", domain)

    for m in RECAPTCHA_SITEKEY_RE.finditer(raw_text):
        _emit(accum, "recaptcha", m.group(0), month, cited(m))

    for m in TURNSTILE_SITEKEY_RE.finditer(raw_text):
        _emit(accum, "turnstile", m.group(0), month, cited(m))

    # hCaptcha keys are bare UUIDs, so require an "hcaptcha" hint within
    # the preceding 80 characters to avoid matching unrelated UUIDs.
    # (Looked for on the page first: without the hint anywhere, no UUID can
    # qualify, and scanning a large page for UUIDs is slow.)
    for m in HCAPTCHA_UUID_RE.finditer(raw_text) if _HCAPTCHA_KEYWORD_RE.search(raw_text) else ():
        start = max(0, m.start() - _HCAPTCHA_WINDOW)
        if _HCAPTCHA_KEYWORD_RE.search(raw_text[start:m.start()]):
            _emit(accum, "hcaptcha", m.group(0), month, cited(m))

    # Arkose Labs / FunCaptcha: public key sits inside the script URL, so
    # it's unambiguous and needs no context window.
    for m in ARKOSE_PUBKEY_RE.finditer(raw_text):
        _emit(accum, "arkose", m.group(1), month, cited(m))

    # GeeTest id (32 hex) and Friendly Captcha sitekey (FC...) are bare
    # tokens; accept only with the provider keyword in the preceding window.
    for m in GEETEST_ID_RE.finditer(raw_text):
        start = max(0, m.start() - _CTX_WINDOW)
        if _GEETEST_KEYWORD_RE.search(raw_text[start:m.start()]):
            _emit(accum, "geetest", m.group(0), month, cited(m))

    for m in FRIENDLY_CAPTCHA_SITEKEY_RE.finditer(raw_text) if _FRIENDLY_KEYWORD_RE.search(raw_text) else ():
        start = max(0, m.start() - _CTX_WINDOW)
        if _FRIENDLY_KEYWORD_RE.search(raw_text[start:m.start()]):
            _emit(accum, "friendly_captcha", m.group(0), month, cited(m))

    # If we already have a keyed entry for a provider, skip the script
    # fallback. Otherwise record a sitekey-less entry so the provider
    # itself is still surfaced; once there, on every page that shows it, or
    # the next one would be proof of its removal.
    keyed = {f.get("provider") for f in accum["captcha_providers"].values() if f.get("sitekey")}
    done = set()
    for pattern, provider in _PROVIDER_SCRIPT_PATTERNS:
        if provider not in done and pattern.search(raw_text):
            key = f"{provider}:_script_only"
            if provider in keyed and key not in accum["captcha_providers"]:
                continue
            update_entity(
                accum["captcha_providers"],
                key,
                month,
                {
                    "provider": provider,
                    "sitekey": "",
                    "pivot_url": "",
                },
            )
            done.add(provider)
