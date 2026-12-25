"""Which values of a scan name somebody or something, and when two of them are
the same one.

An address, an account, a company number, the fingerprint of a password: found
on two sites, it ties them. value_index.py keeps those of each scan so that a
report can say which of its values the other scans have too. This module only
reads findings: it stores nothing and asks nothing of anyone.

**What is kept** (``READERS``). A category is kept when the same value on two
unrelated sites means the same person, the same company, the same account or
the same machine. It is the judgement pivots.js already makes when it offers
to look a value up elsewhere, or says why it does not.

**What is left out** (``LEFT_OUT``), each with its reason. In short: what half
of the web shares (libraries, fonts, hosts, plugins, headers), and what only
means something on its own site (paths, forms, titles). Every category of the
registry is in one of the two lists: tests/test_value_index.py fails on one
that is in neither, so a category added later has to be decided.

**What is dropped inside a kept category**: the identity of a provider rather
than of the site (the host named in a legal notice, the account of a theme's
author, the shared CDN of a site builder), documentation and test values, and
logins that name nobody ("admin", "www-data").

**Two values are the same** when their keys are: a kind, which keeps an account
name from matching a login, and a normal form (case, accents, http or https,
"www.", the way a phone number is written, the property number of a Google
Analytics account, the establishment number of a company).

A secret has no normal form here: its key is its fingerprint, the first eight
hex digits of its SHA-256, the one a report already shows. Neither the secret
nor a part of it leaves this module.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Callable, Iterable, NamedTuple
from urllib.parse import unquote

from services.extractor.helpers import canonicalize_phone_key
from services.extractor.item_values import item_value
from services.extractor.secret_values import sha8

# The longest key and the longest value shown that are kept.
KEY_MAX = 160
SHOWN_MAX = 200

Key = tuple[str, str]          # (kind, normal form)


class Entry(NamedTuple):
    """One key of one finding."""
    kind: str
    norm: str
    category: str
    at: int                    # place of the finding in results[category]
    shown: str                 # as the report writes it; a secret by its fingerprint
    item: dict


# ---------------------------------------------------------------------------
# Normal forms
# ---------------------------------------------------------------------------

def _text(value) -> str:
    return value if isinstance(value, str) else "" if value is None else str(value)


def fold(text: str) -> str:
    """Lower case, without accents, spaces as one."""
    plain = "".join(c for c in unicodedata.normalize("NFKD", _text(text)) if not unicodedata.combining(c))
    return " ".join(plain.lower().split())


_NOT_WORD_RE = re.compile(r"[^\w@.+\-]+|_+")


def _words(text: str) -> str:
    """The words of a name or an address, whatever stands between them."""
    return " ".join(w.strip(".-") for w in _NOT_WORD_RE.sub(" ", fold(text)).split() if w.strip(".-"))


def bounded(norm: str) -> str:
    """A key too long to be kept whole ends with its fingerprint, so that two
    long values with the same beginning stay two values."""
    return norm if len(norm) <= KEY_MAX else f"{norm[:KEY_MAX - 9]}~{sha8(norm)}"


def address(url: str) -> str:
    """An address without its scheme, "www.", a final slash or its case."""
    text = _text(url).strip()
    text = re.sub(r"^[a-z][a-z0-9+.\-]{0,20}://", "", text, flags=re.IGNORECASE).lstrip("/")
    return re.sub(r"^www\.", "", text.lower()).rstrip("/")


def phone(raw: str) -> str:
    """The digits of a phone number with its country code, no sign."""
    # "+33 (0)1": the zero is dialled inside the country, not after its code.
    text = re.sub(r"^(\s*(?:\+|00)[\d\s]{1,6})\(0\)", r"\1", _text(raw))
    digits = re.sub(r"\D", "", text)
    return canonicalize_phone_key(digits.removeprefix("00") if len(digits) > 10 else digits)


def siren(item: dict) -> str:
    """The nine digits of the company in any French business number."""
    if _text(item.get("siren")).isdigit():
        return _text(item["siren"])
    digits = re.sub(r"\D", "", _text(item.get("value")))
    # A SIRET starts with the SIREN; a VAT number and an RCS entry end with it.
    return digits[:9] if len(digits) == 14 else digits[-9:] if len(digits) >= 9 else ""


# ---------------------------------------------------------------------------
# What names nobody
# ---------------------------------------------------------------------------

# Words a template, a test or a manual puts where an identifier goes.
_GENERIC = frozenset("""
    account accounts admin administrator api apiuser app application backup blog client cloud common company config console
    consumers contact customer customers dashboard data database default demo deploy dev developer developers docs editor
    email example examples exemple ftpuser guest help home host hosting httpd id info localhost login mail manager master
    member members mysql name nginx nobody none null office organizations owner php portal postgres prod production project
    public public_html publisher redis root sample sandbox server service shop site sites staging status store support
    system tenant test tester testing tests undefined upload user username users utilisateur vagrant web webadmin
    webmaster website wordpress wwwdata www www-data www-root your yourname youraccount yourcompany yourdomain
""".split())
_FILLER_RE = re.compile(r"^(?:[x*#.\-_0]+|your[-_ ].*|.*[<>{}$%].*|(.)\1{4,})$", re.IGNORECASE)


def named(ident: str, least: int = 3) -> bool:
    """Whether an identifier can name one owner: long enough for its kind, and
    neither a common word nor something left to fill in."""
    text = _text(ident).strip()
    return len(text) >= least and text.lower() not in _GENERIC and not _FILLER_RE.match(text)


# Hosts and site builders. Their address, their account or their company number
# is on the pages of all their customers.
_PROVIDERS = frozenset("""
    1and1.com 1and1.fr amen.fr aws.amazon.com blogger.com cloudflare.com dreamhost.com elegantthemes.com elementor.com
    envato.com gandi.net github.com godaddy.com google.com hostgator.com hostinger.com infomaniak.com ionos.com ionos.fr
    jimdo.com joomla.org lws.fr mailchimp.com microsoft.com namecheap.com networksolutions.com o2switch.fr online.net ovh.com
    ovh.net ovhcloud.com planethoster.net prestashop.com scaleway.com sentry.io shopify.com siteground.com squarespace.com
    themeforest.net typekit.com webflow.com weebly.com wix.com wixpress.com woocommerce.com woothemes.com wordpress.com
    wordpress.org yoast.com
""".split())
# The company numbers a French legal notice gives for its host: OVH, Gandi,
# Scaleway (Online), IONOS (1&1), o2switch and LWS.
HOST_SIRENS = frozenset({"424761419", "423093459", "433115904", "431303775", "510909807", "450453881"})
# Accounts of platforms, of theme and library authors, linked by default from
# the templates they publish.
_PUBLISHERS = frozenset("""
    angular apache automattic aws bootstrap bootstrapcdn chartjs cloudflare codrops cure53 d3 desandro dimsemenov drupal
    elementor envato facebook flutter fortawesome getbootstrap github google googlechrome gohugoio greensock h5bp jashkenas
    jekyll jgthms joomla jquery js-cookie kenwheeler lodash mailchimp microsoft moment mozilla mrdoob mui necolas nodejs
    npm nuxt owlcarousel2 paulirish php popperjs prestashop python reactjs sentry shopify squarespace stefanpenner stripe
    substack swiper tailwindcss tailwindlabs themeforest twbs twitter typo3 vercel videojs vuejs w3c webflow webpack
    wix wixcom woocommerce woothemes wordpress wordpressdotcom wp-plugins yoast zloirock
""".split())
# The applications of the networks themselves, behind "get the app".
_COMMON_APPS = frozenset({
    "284882215", "310633997", "333903271", "389801252", "454638411", "544007664", "585027354",
    "com.facebook.katana", "com.facebook.orca", "com.google.android.apps.maps", "com.google.android.youtube",
    "com.instagram.android", "com.twitter.android", "com.whatsapp",
})
# Distributions that serve a widget to all its users: the jQuery of Webflow,
# CrazyEgg, Alexa, Bugsnag, Amplitude.
_COMMON_CLOUD = frozenset({"d3e54v103j8qbb", "dnn506yrbagrg", "d31qbv1cthcecs", "d5nxst8fruw4z", "d2wy8f7a9ursnm",
                           "d24n15hnbwhuhn"})
# Addresses nobody holds the key of, and the one of the first block.
_NOBODYS_WALLETS = frozenset({
    "0x" + "0" * 40, "0x" + "0" * 36 + "dead", "0x" + "e" * 40,
    "1bitcoineateraddressdontsendf59kue", "1a1zp1ep5qgefi2dmptftl5slmv7divfna",
})
# The site keys the captcha providers give for tests.
_TEST_SITEKEY_RE = re.compile(r"^(?:6leixactaaaaa|[123]x0{8,}|[123]0{7}-ffff)", re.IGNORECASE)
# Icons a site builder serves to a site that never chose one.
_BUILDER_ICON_RE = re.compile(
    r"//(?:[a-z0-9\-]{1,40}\.){0,3}(?:s\.w\.org|parastorage\.com|blogger\.com|blogblog\.com|wp\.com/i|gstatic\.com|weebly\.com"
    r"|squarespace\.com)/", re.IGNORECASE)
# Passwords of documentations and of factory settings: they tie no one.
_WORN_SECRETS = frozenset(sha8(p) for p in """
    0000 000000 1111 111111 1234 12345 123456 1234567 12345678 123456789 1234567890 123123 abc123 admin admin123 azerty
    changeit changeme default demo guest letmein motdepasse mypassword mysql pass pass123 passw0rd password Password password1
    Password1 password123 Password123 postgres qwerty qwerty123 root secret secret123 test test123 toor welcome Welcome1
""".split())


# ---------------------------------------------------------------------------
# The keys of a finding, category by category
# ---------------------------------------------------------------------------

def _email(item: dict) -> Iterable[Key]:
    norm = fold(item.get("value")).removeprefix("mailto:").rstrip(".")
    host = norm.rpartition("@")[2].removeprefix("www.")
    if host and not any(host == p or host.endswith("." + p) for p in _PROVIDERS):
        yield "email", norm


def _phone(item: dict) -> Iterable[Key]:
    shown = _text(item.get("value"))
    norm = phone(shown if shown.startswith("+") else item.get("normalized") or item.get("raw") or shown)
    # Below eight digits it is an extension or a short code.
    if len(norm) >= 8:
        yield "phone", norm


def _person(item: dict) -> Iterable[Key]:
    words = _words(item.get("name")).split()
    # "Jeanne Martin" and "MARTIN Jeanne". One word alone names nobody.
    if len([w for w in words if len(w) > 1]) >= 2:
        yield "person", " ".join(sorted(words))


_LEGAL_FORM_RE = re.compile(
    r"(?:^|\s)(?:s\.?a\.?s\.?u?|s\.?a\.?r\.?l|s\.?a|e\.?u\.?r\.?l|s\.?c\.?i|s\.?n\.?c|ltd|limited|llc|inc|corp|gmbh|ag|bv|b\.v|nv|spa|srl"
    r"|plc|co)\.?(?=\s|$)")


def _organization(item: dict) -> Iterable[Key]:
    norm = " ".join(_LEGAL_FORM_RE.sub(" ", _words(item.get("name"))).split())
    if named(norm, 4) and norm.replace(" ", "") not in _PUBLISHERS:
        yield "organization", norm


def _postal(item: dict) -> Iterable[Key]:
    street, code = _words(item.get("street")), _words(item.get("postal_code"))
    # A town alone is the address of everybody there.
    if code and any(c.isdigit() for c in street):
        yield "address", f"{street} {code}"


def _company(item: dict) -> Iterable[Key]:
    # Qualiopi and RNCP number a certification, held by many schools.
    if item.get("type") in ("siren", "siret", "tva_fr", "rcs"):
        norm = siren(item)
        if len(norm) == 9 and norm not in HOST_SIRENS:
            yield "company", norm


def _registration(item: dict) -> Iterable[Key]:
    # A register number means nothing without its court, which is in the value.
    norm = re.sub(r"[^a-z0-9]", "", fold(item.get("value")))
    if item.get("country") and named(norm, 6):
        yield "company", f"{fold(item['country'])}:{norm}"


def _machine(item: dict) -> Iterable[Key]:
    # "srv-files01" is in many offices; under the name of their domain
    # (srv-files01.corp.acme.local) it is in one.
    labels = fold(item.get("value")).split(".")
    if item.get("kind") == "suffix" and len(labels) > 2 and labels[-2] not in ("cluster", "svc", "corp", "int", "prod", "internal"):
        yield "host", ".".join(labels)


def _account(platform: str, ident: str, least: int = 3) -> Iterable[Key]:
    ident = fold(unquote(_text(ident))).strip("/@ ")
    if platform and named(ident, least) and ident.split("/")[-1] not in _PUBLISHERS:
        yield "account", f"{fold(platform)}:{ident}"


def _social(item: dict) -> Iterable[Key]:
    platform = {"x": "twitter"}.get(item.get("platform"), item.get("platform"))
    # LinkedIn has a person, a company and a school under one name: the path
    # tells them apart.
    path = address(item.get("url")).partition("/")[2] if platform == "linkedin" else ""
    if fold(item.get("handle")) not in _PUBLISHERS:
        yield from _account(platform, path or item.get("handle"))


def _repository(item: dict) -> Iterable[Key]:
    # The owner is the lead: two sites of one team publish two repositories.
    yield from _account("github", item.get("owner"))


def _tracker(item: dict) -> Iterable[Key]:
    ident, kind = fold(item.get("id")), fold(item.get("type"))
    # Numbered from 1 by each server: "3" is the third site of anyone.
    if kind == "matomo":
        return
    ua = re.match(r"^ua-\d+(?=-\d+$)", ident)
    if ua:
        yield "account", ua.group(0)
    elif re.match(r"^(?:g|gtm|aw|dc|vk)-", ident):
        if named(ident.partition("-")[2], 4):
            yield "account", ident
    elif named(ident, 5):
        yield "account", f"{kind}:{ident}"


def _advertiser(item: dict) -> Iterable[Key]:
    # A slot is one place on one page; the publisher is the account.
    ident = fold(item.get("id")).removeprefix("ca-")
    if ident.startswith("pub-") and named(ident[4:], 8):
        yield "account", ident


def _of(platform: str, field: str, least: int = 3) -> Callable[[dict], Iterable[Key]]:
    return lambda item: _account(_text(item.get(platform)), item.get(field), least)


def _verification(item: dict) -> Iterable[Key]:
    yield from _account(_text(item.get("service")), item.get("verification_id"), 8)


def _sitekey(item: dict) -> Iterable[Key]:
    key = _text(item.get("sitekey"))
    if named(key, 8) and not _TEST_SITEKEY_RE.match(key):
        yield "account", f"captcha:{key.lower()}"


def _microsoft(item: dict) -> Iterable[Key]:
    for field in ("tenant_id", "tenant_name", "tenant"):
        yield from _account("microsoft365", item.get(field))


def _tenant(item: dict) -> Iterable[Key]:
    yield from _account(_text(item.get("platform")), item.get("tenant"))


def _app(item: dict) -> Iterable[Key]:
    ident = fold(item.get("app_id"))
    if named(ident, 6) and ident not in _COMMON_APPS:
        yield "app", f"{fold(item.get('kind') or item.get('store'))}:{ident}"


def _cloud(item: dict) -> Iterable[Key]:
    ident = fold(item.get("resource_id"))
    if named(ident.split(".")[0]) and ident not in _COMMON_CLOUD:
        yield "cloud", f"{fold(item.get('service'))}:{ident}"


def _bucket(item: dict) -> Iterable[Key]:
    provider, _, name = fold(item.get("bucket") or item.get("value")).rpartition(":")
    if named(name):
        yield "bucket", f"{provider}:{name}"


def _login(name: str) -> Iterable[Key]:
    # "paul" is on every server; five letters start to name somebody.
    norm = fold(name)
    if named(norm, 5):
        yield "login", norm


def _wallet(item: dict) -> Iterable[Key]:
    norm = fold(item.get("address"))
    if named(norm, 20) and norm not in _NOBODYS_WALLETS:
        yield "wallet", norm


def _pgp(item: dict) -> Iterable[Key]:
    if item.get("kind") == "keybase":
        yield from _account("keybase", item.get("identifier"))
        return
    ident = _text(item.get("identifier"))
    hexa = re.search(r"([0-9a-f]{16,40})/?$", ident, re.IGNORECASE)
    # A key is named by its fingerprint, or by the end of it. A block that
    # could not be read is known by the hash of its text.
    if ident.startswith("sha256:"):
        yield "pgp", ident.lower()
    elif hexa:
        yield "pgp", hexa.group(1).lower()[-16:]


def _avatar(item: dict) -> Iterable[Key]:
    yield "avatar", fold(item.get("value"))
    # The hash was that of an address the scan had: the same person elsewhere
    # may be written in full.
    if item.get("matched_email"):
        yield from _email({"value": item["matched_email"]})


def _icon(item: dict) -> Iterable[Key]:
    digest = fold(item.get("sha256"))
    if len(digest) == 64 and not _BUILDER_ICON_RE.search(_text(item.get("url")).split("/web/")[-1]):
        yield "icon", digest


def _bank(item: dict) -> Iterable[Key]:
    # A BIC names a bank, not whoever has an account there.
    if item.get("kind") == "iban":
        yield "bank", re.sub(r"\W", "", fold(item.get("value")))


def _messaging(item: dict) -> Iterable[Key]:
    kind, handle = item.get("kind"), _text(item.get("handle"))
    if kind == "phone":
        yield from _phone({"value": "+" + handle})
    elif kind == "email":
        yield from _email({"value": handle})
    yield from _account(_text(item.get("platform")), handle)


def _invitation(item: dict) -> Iterable[Key]:
    yield from _account(_text(item.get("platform")), item.get("workspace"))
    yield from _microsoft({"tenant_id": item.get("tenant_id")})
    code = _text(item.get("code"))
    if named(code, 5):
        yield "document", f"{fold(item.get('platform'))}:{code.lower()}"


def _document(item: dict) -> Iterable[Key]:
    yield from _microsoft({"tenant": item.get("tenant")})
    ident = _text(item.get("doc_id") or item.get("id"))
    if named(ident, 5):
        yield "document", f"{fold(item.get('service'))}:{ident.lower()}"


def _darknet(item: dict) -> Iterable[Key]:
    yield "darknet", fold(item.get("value"))


def _domain(item: dict) -> Iterable[Key]:
    # A redirect found in a script may be a share button: only what the site
    # states of itself.
    norm = address(item.get("domain"))
    if item.get("strength") == "declared" and norm and norm not in _PROVIDERS:
        yield "domain", norm


def _database(item: dict) -> Iterable[Key]:
    # "mysql://acme_app:****@10.12.4.17:3306/acme_prod": the login, the server
    # and the base, the password already masked by the extractor.
    m = re.match(r"^[a-z0-9+]{2,20}://([^:/@\s]{1,80})(?::[^/\s]{0,200})?@([^/?\s]{1,253})(/[^?\s]{0,80})?",
                 _text(item.get("value")), re.IGNORECASE)
    if not m or item.get("sample") or not named(m.group(1), 5):
        return
    if re.match(r"(?:localhost|127\.|\[?::1)", m.group(2), re.IGNORECASE):
        return
    yield "database", f"{m.group(1)}@{m.group(2)}{m.group(3) or ''}".lower()


def _secret(fingerprint) -> Iterable[Key]:
    if re.fullmatch(r"[0-9a-f]{8}", _text(fingerprint)) and fingerprint not in _WORN_SECRETS:
        yield "secret", fingerprint


def _marked(item: dict) -> Iterable[Key]:
    yield from _secret(item.get("secret_sha8"))


def _api_key(item: dict) -> Iterable[Key]:
    if item.get("value"):
        yield from _secret(sha8(_text(item["value"])))


READERS: dict[str, Callable[[dict], Iterable[Key]]] = {
    # People and companies.
    "emails": _email, "phones": _phone, "persons": _person, "organizations": _organization, "addresses": _postal,
    "french_business_ids": _company, "company_registrations": _registration, "bank_details": _bank, "gravatar_hashes": _avatar,
    "usernames": lambda item: _login(item.get("value")), "server_paths": lambda item: _login(item.get("os_user")),
    # Accounts: the same one on another site is the same operator.
    "social_profiles": _social, "messaging_handles": _messaging, "github_repos": _repository,
    "analytics_trackers": _tracker, "adsense_ids": _advertiser, "affiliate_ids": _of("network", "affiliate_id"),
    "verification_tags": _verification, "captcha_providers": _sitekey, "cookie_consent": _of("platform", "account_id", 5),
    "support_chat": _of("vendor", "tenant_id"), "email_marketing": _of("platform", "account_id"),
    "payment_processors": _of("processor", "merchant_id"), "cdn_accounts": _of("vendor", "account_id"),
    "auth_providers": _tenant, "microsoft365_tenants": _microsoft, "status_pages": _of("provider", "slug"),
    "job_boards": _of("platform", "slug"), "bug_bounty_programs": _of("platform", "handle"), "mobile_apps": _app,
    # Machines, projects and storage.
    "cloud_buckets": _bucket, "cloud_resource_ids": _cloud, "baas_configs": _cloud, "connection_strings": _database,
    "internal_hosts": _machine,
    # Keys and secrets, by their fingerprint.
    "api_keys": _api_key, "assigned_secrets": _marked, "url_credentials": _marked, "jwt_tokens": _marked,
    "html_comments": _marked, "hidden_fields": _marked, "pgp_keys": _pgp,
    # What outlives a page, and what a site says is its own.
    "crypto_addresses": _wallet, "favicons": _icon, "invite_links": _invitation, "shared_documents": _document,
    "paste_and_file_hosting": _document, "darknet_addresses": _darknet, "related_domains": _domain,
}

_OWN_SITE = "a path or a page of the site: it means nothing on another one"
_SHARED = "shared by a good part of the web: two sites that have it have nothing in common"
_WORDING = "the wording of a page: templates and translations repeat it"
LEFT_OUT: dict[str, str] = {
    "endpoints": _OWN_SITE, "assets": _OWN_SITE, "sensitive_paths": _OWN_SITE, "directory_listings": _OWN_SITE,
    "sitemaps_and_robots": _OWN_SITE, "rss_feeds": _OWN_SITE, "linked_documents": _OWN_SITE,
    "subdomains": "belongs to the domain scanned, which no other scan has",
    "technologies": _SHARED, "js_libraries": _SHARED, "cms_components": _SHARED, "hosting": _SHARED,
    "http_headers": _SHARED, "external_resources": _SHARED, "csp_sources": _SHARED, "iframe_sources": _SHARED,
    "js_urls": _SHARED, "outgoing_links": _SHARED,
    "internal_ips": "private addresses: 192.168.1.1 is in every office",
    "html_titles": _WORDING, "meta_info": _WORDING, "source_code_leaks": _WORDING, "error_messages": _WORDING,
    "analytics_ids": "emptied into analytics_trackers when the scan ends",
}

# The categories whose value is a secret, or may hold one: the index writes the
# fingerprint in its place.
_SECRETS = frozenset({"api_keys", "assigned_secrets", "url_credentials", "jwt_tokens", "html_comments", "hidden_fields"})


def _shown(category: str, item: dict, norm: str) -> str:
    """What a list of results writes for a value."""
    if category == "url_credentials":
        return f"{_text(item.get('user') or item.get('param'))} {_text(item.get('host'))} #{norm}".strip()
    if category in _SECRETS:
        what = "JWT" if category == "jwt_tokens" else _text(item.get("type") or item.get("name")).replace("_", " ")[:60]
        return f"{what} #{norm}".strip()
    # A scan made before the extractor masked it may hold the password: the
    # key, which never had it, is written instead.
    if category == "connection_strings":
        return f"{_text(item.get('type'))}://{norm}"
    if category == "favicons":
        return re.split(r"[?#]", _text(item.get("url")))[0][:SHOWN_MAX]
    if category == "phones":
        return _text(item.get("value") or item.get("normalized") or item.get("raw"))
    if category == "server_paths":
        return _text(item.get("os_user"))
    return " ".join(_text(item_value(category, item)).split())[:SHOWN_MAX]


def entries(results: dict | None) -> list[Entry]:
    """Every key of every finding of a report, in the order of the report. A
    finding that cannot be read is skipped: one odd value from a page never
    costs the others."""
    out: list[Entry] = []
    for category, reader in READERS.items():
        items = (results or {}).get(category)
        if not isinstance(items, list):
            continue
        for at, item in enumerate(items):
            if not isinstance(item, dict):
                continue
            try:
                found = {(kind, bounded(norm)) for kind, norm in reader(item) if norm}
                out.extend(Entry(kind, norm, category, at, _shown(category, item, norm), item)
                           for kind, norm in sorted(found))
            except (TypeError, ValueError, AttributeError):
                continue
    return out


# ---------------------------------------------------------------------------
# What somebody types
# ---------------------------------------------------------------------------

class Wanted(NamedTuple):
    """What to look for: whole keys, and pieces a key must all hold."""
    exact: list[Key]
    pieces: list[list[str]]


# The kinds whose key is a hash: a few letters typed would match them by chance.
HASHES = frozenset({"secret", "icon", "avatar"})
HASH_PIECE_MIN = 8
QUERY_MIN = 3


def wanted(text: str) -> Wanted:
    """The ways a value typed or pasted may be written in the index: as it is,
    as a phone number, a company number, a Google Analytics account, an address
    without its scheme; and, a secret pasted whole, its fingerprint."""
    raw = _text(text).strip()[:500]
    norm = fold(raw)
    exact: list[Key] = [("secret", sha8(raw))] if len(raw) >= 6 else []
    pieces: list[list[str]] = []
    digits = re.sub(r"\D", "", raw)
    numeric = len(digits) >= 6 and not re.search(r"[^\d\s().+\-/]", raw)
    if numeric:
        # 01 99 00 12 34, +33 1 99 00 12 34: without the zero, both are in the key.
        number = phone(raw)
        exact.append(("phone", number))
        pieces.append([number.lstrip("0") if len(number) >= 6 else digits])
        if len(digits) in (9, 14):
            exact.append(("company", digits[:9]))
        pieces.append([digits])
    vat = re.fullmatch(r"fr\s?\w{2}\s?((?:\d\s?){9})", norm)
    if vat:
        exact.append(("company", re.sub(r"\D", "", vat.group(1))))
    ua = re.fullmatch(r"(ua-\d+)-\d+", norm)
    if ua:
        exact.append(("account", ua.group(1)))
    hexa = norm.replace(" ", "").removeprefix("0x")
    if re.fullmatch(r"[0-9a-f]{16,40}", hexa):
        exact.append(("pgp", hexa[-16:]))
    if "://" in raw or re.match(r"[a-z0-9.\-]{1,253}\.[a-z]{2,24}/", norm):
        # The address of a profile is kept as its account: the last part of it.
        path = [p for p in re.split(r"[/?#]", address(raw)) if p]
        if len(path) > 1:
            site = {"x": "twitter"}.get(path[0].split(".")[0], path[0].split(".")[0])
            exact += [("account", f"{site}:{ident}") for ident in ("/".join(path[1:]), path[-1].lstrip("@"))]
            pieces.append([path[-1].lstrip("@")])
        pieces.append(["/".join(path)])
    elif norm and not numeric:
        pieces.append([w for w in norm.split() if len(w) > 1] or [norm])
        # "12, rue des Forges" and "Martin, Jeanne": the words without the signs.
        bare = re.sub(r"[^\w@.+\-]+", " ", norm).strip()
        if " " in norm and bare != norm:
            pieces.append([w for w in bare.split() if len(w) > 1])
    seen, kept = set(), []
    for piece in pieces:
        words = tuple(w for w in piece if w)
        if words and words not in seen and max(map(len, words)) >= QUERY_MIN:
            seen.add(words)
            kept.append(list(words))
    return Wanted(exact, kept)
