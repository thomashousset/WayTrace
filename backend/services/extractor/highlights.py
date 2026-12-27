"""OSINT-value-ranked highlights from extraction results.

Severity labels:
  LEAK      . actual sensitive exposure the owner didn't mean to publish.
  PIVOT     . lead for further investigation (pivots to linked entities).
  CONTEXT   . useful background for understanding the target.
  BACKGROUND. noise-tier, listed for completeness, never highlighted.
"""
from __future__ import annotations

import re
import unicodedata
from urllib.parse import urlparse

from services.extractor.comment_credentials import read_comment
from services.extractor.crypto_extract import NOBODYS_WALLETS
from services.extractor.item_values import item_value
from services.extractor.link_keys import link_key
from services.extractor.helpers import bucket_key
from services.extractor.internal_ips_extract import is_default_address
from services.extractor.registry import REGISTRY
from services.extractor.sensitive_names import ARCHIVE_RE, archive_level, document_level, is_label
from services.extractor.sensitive_paths_extract import classify


# Every highlight a rule of this module gives, by its key: the key stays the
# same from one version to the next (an interface translates the highlight
# by it), and the English template of its title names the params it carries.
# The categories of the registry add their own (registry.Rule.key). Both
# lists are written into docs/SCHEMA.md (python -m services.extractor
# --write), and tests/test_highlight_keys.py checks them against the rules.
HIGHLIGHT_KEYS: dict[str, str] = {
    "leak.api_keys.secret": "{count} secret API key(s) exposed ({types})",
    "pivot.api_keys.public": "{count} public-by-design API key(s) ({types})",
    "pivot.api_keys.test": "{count} test-mode secret key(s) ({types})",
    "leak.cloud_buckets.sensitive": "{count} sensitive cloud storage object(s) or signed URL(s)",
    "pivot.cloud_buckets.referenced": "{count} cloud bucket(s) referenced",
    "leak.connection_strings.credentials": "{count} connection string(s) with credentials ({types})",
    "pivot.connection_strings.local": "{count} connection string(s) to the server itself (localhost), with a password",
    "leak.directory_listings": "{count} directory listing(s) exposed in archive",
    "leak.jwt_tokens.sensitive_claims": "{count} JWT token(s) with sensitive claims",
    "leak.internal_ips": "{count} internal IP address(es) leaked",
    "pivot.subdomains": "{count} subdomain(s) discovered",
    "pivot.emails.named": "{count} named mailbox(es) @{domain}",
    "pivot.emails.personal": "{count} personal mailbox(es) (consumer webmail)",
    "leak.endpoints.sensitive_paths": "{count} sensitive file path(s) linked",
    "leak.assets.sensitive_paths": "{count} sensitive file path(s) linked",
    "pivot.endpoints.telling_names": "{count} path(s) with a telling name, to check",
    "pivot.assets.telling_names": "{count} archive(s) with a telling name, to check",
    "pivot.endpoints.routes": "{count} admin / API / auth endpoint(s) linked",
    "pivot.analytics_trackers": "{count} analytics tracker ID(s) ({types})",
    "pivot.persons": "{count} named person(s)",
    "pivot.technologies.changes": "{count} technology change(s) over time ({changes})",
    "pivot.jwt_tokens": "{count} JWT token(s) found (alg seen: {algs})",
    "pivot.favicons.changes": "{count} favicon change(s) detected",
    "pivot.crypto_addresses": "{count} cryptocurrency address(es) ({types})",
    "pivot.verification_tags": "{count} domain verification tag(s) ({services})",
    "pivot.adsense_ids.publishers": "{count} Adsense publisher ID(s)",
    "pivot.hidden_fields": "{count} hidden form field(s)",
    "pivot.js_urls.routes": "{count} sensitive URL(s) in JavaScript",
    "pivot.github_repos": "{count} GitHub repo(s) referenced",
    "leak.pgp_keys.private": "{count} PGP private key block(s) published",
    "pivot.pgp_keys": "{count} PGP material reference(s) ({kinds})",
    "pivot.support_chat": "{count} chat/support widget tenant id(s)",
    "pivot.email_marketing": "{count} marketing-account id(s)",
    "pivot.payment_processors": "{count} merchant id(s)",
    "pivot.cdn_accounts": "{count} media/content SaaS account id(s)",
    "pivot.mobile_apps": "{count} linked mobile app(s)",
    "pivot.sitemaps_and_robots.disclosures": "{count} disclosure file(s) ({kinds})",
    "pivot.sitemaps_and_robots.security": "security.txt: contact {contacts}",
    "pivot.sitemaps_and_robots.ads": "ads.txt: {count} authorised seller(s)",
    "pivot.phones": "{count} phone number(s)",
    "pivot.french_business_ids": "{count} validated company identifier(s) (SIREN, SIRET, VAT, RCS)",
    "pivot.external_resources.parking": "Domain for sale or parked, from {from} to {to}",
    "pivot.organizations": "{count} organisation(s) named by the site",
    "pivot.addresses": "{count} postal address(es)",
    "pivot.auth_providers": "{count} identity provider tenant(s)",
    "pivot.job_boards": "{count} job board account(s)",
    "pivot.bug_bounty_programs": "{count} bug bounty or disclosure program(s)",
    "pivot.captcha_providers.sitekeys": "{count} captcha site key(s)",
    "pivot.social_profiles": "{count} social profile(s)",
    "leak.html_comments.credentials": "{count} HTML comment(s) holding a credential",
    "pivot.html_comments.notes": "{count} developer comment(s) (TODO, debug, paths, queries)",
    "leak.linked_documents.sensitive": "{count} sensitive document(s) linked",
    "pivot.linked_documents.telling_names": "{count} document(s) with a telling name, to check",
    "context.emails.generic": "{count} generic mailbox(es) @{domain}",
    "context.linked_documents": "{count} document(s) linked",
    "context.status_pages": "{count} status page(s) referenced",
    "context.http_headers": "{count} response header value(s) archived",
    "context.iframe_sources": "{count} embedded frame(s)",
    "context.html_titles": "{count} page title(s)",
    "context.internal_ips.loopback": "{count} loopback address(es) in pages",
    "context.internal_ips.defaults": "{count} default address(es) or address(es) given as an example",
    "context.connection_strings.examples": "{count} connection string(s) of a documentation (example host or password)",
    "context.hosting": "Hosting signals: {providers}",
    "context.cookie_consent": "CMP detected: {platforms}",
    "context.rss_feeds": "{count} feed(s) discovered",
    "context.sitemaps_and_robots": "{count} sitemap/robots/humans file(s) ({kinds})",
}


# Lower integer = higher priority. BACKGROUND is never highlighted.
SEVERITY_ORDER = {"LEAK": 0, "PIVOT": 1, "CONTEXT": 2, "BACKGROUND": 3}
# Among the leaks, what opens something comes first, then the files, then
# what describes the servers: ten spreadsheets linked for years used to stand
# before the password of the database.
_LEAK_ORDER = {category: rank for rank, category in enumerate((
    "assigned_secrets", "api_keys", "connection_strings", "url_credentials", "jwt_tokens", "pgp_keys", "html_comments",
    "source_code_leaks",
    "sensitive_paths", "cloud_buckets", "directory_listings", "linked_documents", "endpoints", "assets",
))}

# Common public mailboxes that don't carry PIVOT weight.
_GENERIC_EMAIL_LOCAL_PARTS = (
    "info@", "contact@", "support@", "hello@", "team@", "office@",
    "marketing@", "press@", "sales@", "rgpd@", "dpo@", "careers@",
    "handicap@", "accessibilite@", "hr@", "recruiting@",
)
# A mailbox named for a function, not a person (compared with the local part
# minus accents, digits and a "+tag"). The test used to be "holds a dot or a
# hyphen": jdupont@ (initial and name, the most common scheme) was not a
# person, and service-client@ was one. frontend/cards.js has the same list
# (tests/test_cards.py holds the two together).
_ROLE_LOCAL_PARTS = frozenset({
    "info", "infos", "contact", "contacts", "support", "hello", "bonjour", "team", "equipe", "office",
    "marketing", "press", "presse", "sales", "vente", "ventes", "commercial", "rgpd", "dpo", "careers",
    "jobs", "emploi", "recrutement", "recruiting", "handicap", "accessibilite", "hr", "rh", "accueil",
    "direction", "compta", "comptabilite", "facturation", "billing", "sav", "service-client",
    "serviceclient", "webmaster", "admin", "administrateur", "administration", "secretariat",
    "communication", "newsletter", "abuse", "postmaster", "help", "aide", "boutique", "shop", "commande",
    "commandes", "reservation", "reservations", "devis", "partenariats", "juridique", "legal", "privacy",
    "security", "securite", "technique", "tech", "it", "formation", "evenements", "events", "mairie",
    "noreply", "no-reply", "ne-pas-repondre", "service", "clients", "client", "general", "mail", "email",
    "partners", "partner", "investors", "investisseurs", "qualite", "quality", "export", "achat", "achats",
    "purchasing", "logistique", "hosting", "hostmaster", "web", "dev", "root", "test", "demo", "feedback",
    "enquiries", "enquiry", "inquiries", "orders", "order", "customerservice", "customercare", "helpdesk",
    "media", "recruitment", "job", "hiring", "donotreply", "notifications", "notification", "alerts", "alert",
    "reporting", "backup", "deploy", "bot", "api", "ops", "vae", "scolarite", "inscription", "inscriptions",
    "admission", "admissions", "candidature", "candidatures", "redaction", "alternance", "bibliotheque",
    "campus", "hotline", "stage", "stages", "news",
})
# Consumer webmail: an address there is a person's own (EXT-98).
_PERSONAL_EMAIL_DOMAINS = frozenset({
    "gmail.com", "googlemail.com", "yahoo.com", "yahoo.fr", "hotmail.com", "hotmail.fr", "outlook.com",
    "outlook.fr", "live.com", "live.fr", "msn.com", "orange.fr", "wanadoo.fr", "free.fr", "laposte.net",
    "sfr.fr", "neuf.fr", "icloud.com", "me.com", "gmx.com", "gmx.fr", "gmx.de", "proton.me",
    "protonmail.com", "aol.com", "yandex.ru", "mail.ru", "club-internet.fr", "aliceadsl.fr", "bbox.fr",
    "numericable.fr", "web.de", "libero.it", "free.fr",
})


def _email_role(value: str) -> bool:
    """Whether a mailbox is a function's, as sharedMailbox in cards.js says:
    "sales-emea@", "contact.presse@" and "support2@" are a function and what
    narrows it; "it.rossi@" is somebody, a short word does not decide."""
    local = unicodedata.normalize("NFKD", value.split("@", 1)[0])
    local = "".join(c for c in local if not unicodedata.combining(c)).lower().split("+", 1)[0].rstrip("0123456789")
    if local in _ROLE_LOCAL_PARTS:
        return True
    words = [w for w in re.split(r"[._-]+", local) if w]
    return len(words) > 1 and ((len(words[0]) > 3 and words[0] in _ROLE_LOCAL_PARTS)
                               or all(w in _ROLE_LOCAL_PARTS for w in words))


# An HTML comment holds a credential (comment_credentials.py says which, when
# the page is read) or a developer's note worth reading (EXT-85). Others stay
# in the background.
def _holds_credential(comment: dict) -> bool:
    return bool(comment.get("has_credentials")) or bool(read_comment(comment.get("comment", ""))[1])


# "Login Modal", "admin menu start", "header login block" name the parts of a
# template, not a note; "hack" is in its CSS. Those words are left out.
_COMMENT_NOTE_RE = re.compile(
    r"\b(?:todo|fixme|xxx|debug|test\s+account|staging|preprod|recette|ne\s+pas\s+publier"
    r")\b|/var/www/|/home/[a-z]|[A-Z]:\\\\|\bselect\s.{1,80}?\sfrom\s",
    re.IGNORECASE,
)
# What a cache plugin writes on every page ("Performance optimized by WP
# Rocket [...] Debug: cached@..."): it stays in the report, as no note.
_CACHE_SIGNATURE_RE = re.compile(
    r"\bwp rocket\b|\bw3 total cache\b|\blitespeed cache\b|\bwp[- ]super[- ]cache\b", re.IGNORECASE)
# The fields every WordPress, WooCommerce or Contact Form 7 page carries.
_STANDARD_FIELD_RE = re.compile(
    r"^(?:comment_post_id|comment_parent|_wpnonce|_wp_http_referer|_wpcf7\w*|post_type|orderby|submit|charset)$",
    re.IGNORECASE)
_IDENTIFIER_NAME_RE = re.compile(
    r"(?:^|[_\-.\[])(?:id|uid|gid|pid|sid|ref|num|no|code|key)\]?$|[a-z](?:Id|ID|Ref|Key)$|^(?:client|customer|user|site"
    r"|compte|account|tenant|shop|store|org|agence|agency|partner)|(?i:debug|admin|impersonat|role|staff)")
# An admin, API or authentication route. The prefix must end where a path
# segment ends: "^/(api|admin|...)" alone took /apiculture/miel,
# /administration-des-ventes, /authors/jean and /login-help-article.
_INTERESTING_ENDPOINT_RE = re.compile(
    r"^/(?:api|admin|administrator|wp-admin|wp-login\.php|login|signin|auth|oauth|sso|dashboard"
    r"|backoffice|bo|manager|console|internal|intranet|extranet|private|staging|preprod|recette"
    r"|dev|test|debug|graphql|swagger|api-docs|actuator|cgi-bin)(?:[/.?#]|$)",
    re.IGNORECASE,
)
# A file nobody publishes on purpose is judged by the rules of the Sensitive
# files (sensitive_paths_extract.classify): the same link had one level
# there and another here, keynote-2019.key and config.json were leaks, and
# phpinfo.php or a log was a leak here and a lead there. What those rules do
# not know yet: the old copy of a page, which is its source code, and a
# configuration under its plain name.
_SENSITIVE_PATH_RE = re.compile(
    r"\.(?:php\d?|phtml|inc|aspx?|ashx|config|jsp|cfm|py|rb|pl|ini|ya?ml|conf|cfg|json|xml|properties)\.(?:old|orig)$"
    r"|(?:^|/)config\.(?:inc|ya?ml)$",
    re.IGNORECASE,
)
# A folder or file named for what it holds; not a word of a slug
# (/blog/backup-strategies, /produits/pma-3000).
_TELLING_PATH_RE = re.compile(
    r"(?:^|/)(?:dumps?|backups?|sauvegardes?|pma)(?:[./]|$)|\.(?:old|orig)$", re.IGNORECASE)


def _path_level(path: str) -> str:
    """The level the name of a path gives it: LEAK, PIVOT or "" ."""
    # Before those rules: one of them takes any ".orig" for what an editor
    # leaves, and index.php.orig is the source of the page.
    if _SENSITIVE_PATH_RE.search(path):
        return "LEAK"
    found = classify(path)
    if found is not None:
        # A manifest or a changelog is context there: nothing to rank here.
        return "" if found[1] == "CONTEXT" else found[1]
    if ARCHIVE_RE.search(path):
        return archive_level(path) or ""
    return "PIVOT" if _TELLING_PATH_RE.search(path) and not is_label(path) else ""


def _less_if_never_served(item: dict, level: str | None) -> str | None:
    """A file the capture index never saw answered 200 is a name to check
    (index_files.py), not a leak."""
    return "PIVOT" if level == "LEAK" and item.get("index_answer") == "never_ok" else level


# Third-party hosts whose public API paths (/maps/api/js, /api/player.js)
# are not the target's routes.
_PUBLIC_API_HOSTS = (
    "googleapis.com", "gstatic.com", "google.com", "youtube.com", "ytimg.com", "vimeo.com",
    "twitter.com", "x.com", "twimg.com", "facebook.com", "facebook.net", "instagram.com",
    "linkedin.com", "stripe.com", "paypal.com", "cloudflare.com", "jsdelivr.net", "unpkg.com",
    "jquery.com", "bootstrapcdn.com", "recaptcha.net", "hcaptcha.com", "gravatar.com", "wp.com",
    "wordpress.org", "wordpress.com", "shopify.com", "hubspot.com", "hsforms.net", "intercom.io",
    "zendesk.com", "zdassets.com", "mapbox.com", "openstreetmap.org", "apple.com", "microsoft.com",
    "bing.com", "yandex.ru", "addthis.com", "sharethis.com", "disqus.com", "typekit.net",
    "fontawesome.com", "cookiebot.com", "onetrust.com", "cookielaw.org", "hotjar.com",
    "segment.com", "segment.io", "mixpanel.com", "sentry.io", "newrelic.com", "nr-data.net",
    "algolia.net", "algolianet.com", "pinterest.com", "tiktok.com", "spotify.com", "soundcloud.com",
    "dailymotion.com", "amazonaws.com", "akamaihd.net", "cloudfront.net",
)


# A route segment anywhere in the path of a script URL: /api/, /v2/internal/.
_JS_ROUTE_SEGMENT_RE = re.compile(
    r"(?:^|/)(?:api|admin|internal|staging|debug|graphql)(?:[/.?#]|$)", re.IGNORECASE)


def _path_of(url: str) -> str:
    try:
        return urlparse(url).path or "/"
    except ValueError:
        return ""


def _is_public_api_host(url: str, domain: str) -> bool:
    try:
        host = (urlparse(url).hostname or "").lower()
    except ValueError:
        return False
    if not host or host == domain or host.endswith("." + domain):
        return False
    return any(host == h or host.endswith("." + h) for h in _PUBLIC_API_HOSTS)


# An object no site means to serve: dumps, exports, keys. An archive is
# judged on its name, like those of the site itself: a press kit is not one.
_SENSITIVE_OBJECT_RE = re.compile(
    r"\.(?:sql|bak|dump|old|csv|xlsx?|env|pem|key|pfx|p12|kdbx|log|db|sqlite3?)$",
    re.IGNORECASE,
)
# Words of a bucket or object name, split on . - _ /, that say what it holds.
_SENSITIVE_NAME_WORDS = frozenset({
    "backup", "backups", "dump", "dumps", "private", "internal", "secret", "secrets",
    "confidential", "logs", "database", "db", "sauvegarde", "sauvegardes", "export", "exports",
})
_NAME_SPLIT_RE = re.compile(r"[./_\-]+")
# What a page shows or runs: an icon, a photo, a script, a font. Its name
# says nothing of what the bucket holds (icons/database.svg,
# private-dining-room.jpg, secret-santa.png); the folder it is in may.
_SHOWN_RE = re.compile(
    r"\.(?:png|jpe?g|gif|svg|webp|avif|ico|bmp|css|js|mjs|map|woff2?|ttf|otf|eot|mp4|webm|mov|mp3|ogg|wav)$",
    re.IGNORECASE)
# Query parameters of a signed URL: AWS v4 and v2, Azure SAS, Google.
_SIGNED_URL_RE = re.compile(
    r"[?&](?:amp;)?(?:x-amz-signature|signature|sig|x-goog-signature)=", re.IGNORECASE)


def _bucket_is_sensitive(item: dict) -> bool:
    value = str(item.get("value", ""))
    if _SIGNED_URL_RE.search(value):
        return True
    path = value.split("?", 1)[0].split("#", 1)[0]
    if _SENSITIVE_OBJECT_RE.search(path) or (ARCHIVE_RE.search(path) and archive_level(path) == "LEAK"):
        return True
    name = (item.get("bucket") or bucket_key(value)).split(":", 1)[-1]
    words = set(_NAME_SPLIT_RE.split(name.lower()))
    tail = path.split("/", 1)[1] if "/" in path else ""
    if _SHOWN_RE.search(tail):
        words |= set(tail.lower().split("/")[:-1])
    else:
        words |= set(_NAME_SPLIT_RE.split(tail.lower()))
    return bool(words & _SENSITIVE_NAME_WORDS)


# The hosts that serve the page of a domain for sale, not the marketplaces a
# real site may load a button from (value_keys.py reads them too).
PARKING_HOSTS = frozenset({"sedoparking.com", "parkingcrew.net", "bodis.com", "bodiscdn.com", "static.hugedomains.com"})


def _is_parking_host(host: str) -> bool:
    host = host.lower().rstrip(".")
    return any(host == h or host.endswith("." + h) for h in PARKING_HOSTS)


def _icon_changes(favicons: list[dict]) -> int:
    """How many times the icon of the site was replaced, judged on the dates.

    One icon is one file (its sha256), the content of a data: address, or
    else its address. An icon replaces the others when it is first seen once
    all those before it were last seen, and is seen after them: the months
    are those of the captures, so a replacement can fall within one. Five
    sizes of one logo, put up together, used to read "5 favicon changes";
    an .ico kept beside a new .svg, two.
    """
    spans: dict[str, list[str]] = {}
    for f in favicons:
        first, last = str(f.get("first_seen") or ""), str(f.get("last_seen") or "")
        if not first or not last:
            continue
        url = str(f.get("url") or "")
        icon = str(f.get("sha256") or "").lower() or link_key(url)
        span = spans.setdefault(icon, [first, last])
        span[0], span[1] = min(span[0], first), max(span[1], last)
    changes, until = 0, None
    for first, last in sorted(spans.values()):
        if until is not None and first >= until and last > until:
            changes += 1
        until = last if until is None else max(until, last)
    return changes


def _own(items: list) -> list:
    """The accounts of a third party the site uses, without those its pages
    only cite (``cited``, set by the extractor): a link to a job offer, the
    programme of a bug bounty platform named in a post, the widget code of a
    tutorial."""
    return [i for i in items if not (isinstance(i, dict) and i.get("cited"))]


def _without_repeats(highlights: list[dict]) -> list[dict]:
    """``highlights`` (the most serious first), each value named once per
    category. The level of a row is read from the value it shows, and two
    findings can show the same one: two tokens cut at the same length,
    "bilan.pdf" in two folders, a login masked in two places. Named again
    further down, the lead or the example used to hide the leak."""
    named: dict[str, set[str]] = {}
    kept = []
    for h in highlights:
        values = h.get("values")
        if values:
            taken = named.setdefault(h["category"].removesuffix("_public"), set())
            fresh = [v for v in values if str(v) not in taken]
            taken.update(str(v) for v in values)
            if not fresh:
                continue
            if len(fresh) < len(values):
                h["values"] = fresh
        kept.append(h)
    return kept


def _disclosures_read(results: dict) -> dict:
    """The security.txt the scan read that gave a contact of the site's, the
    ads.txt it read that allow a seller, and the contacts of the first, the
    last seen first. One that gave only those of a host (``cited``) is the
    host's: nothing is said of it (``hosted``)."""
    read = {kind: [s for s in results.get("sitemaps_and_robots", [])
                   if s.get("kind") == kind and kind in (s.get("read_in") or ())] for kind in ("security", "ads")}
    contacts = sorted(((category, i) for category in ("emails", "bug_bounty_programs") for i in results.get(category, [])
                       if "security" in (i.get("read_in") or ())), key=lambda c: str(c[1].get("last_seen") or ""),
                      reverse=True)
    read["contacts"] = [str(item_value(category, i)) for category, i in contacts if not i.get("cited")][:5]
    read["hosted"] = read["security"] if contacts and not read["contacts"] else []
    if not read["contacts"]:
        read["security"] = []
    read["ads"] = [s for s in read["ads"] if s.get("sellers")]
    return read


def compute_highlights(results: dict, domain: str) -> list[dict]:
    # Every block names the values it covers (items=). A block without them
    # covers its whole category for the reader: the support-chat and
    # marketing blocks counted only the entries with an account id, and the
    # entries without one inherited the lead level all the same (EXT-99).
    """Analyze extraction results and generate prioritized OSINT highlights."""
    highlights: list[dict] = []

    def _add(
        severity: str,
        category: str,
        title: str,
        detail: str,
        pivot_tip: str,
        items: list | None = None,
        value_category: str | None = None,
        *,
        key: str,
        params: dict,
    ) -> None:
        """*items* are the findings this highlight covers, and must be given
        whenever the highlight describes only some of its category. A reader
        that cannot tell which values are meant has to apply the severity to
        the whole category, which is how a public-by-design key ended up
        labelled a leak alongside the secret one next to it. Left out, the
        highlight is understood to cover everything in its category.

        Raw items, not strings: the caller has the findings and item_value
        knows where each category keeps its value. Callers used to read
        `item["value"]` themselves, which is absent on ten of the categories
        that reach here, and the falsy filter below turned every one of those
        into an empty list. The highlight still announced its count and named
        nothing, silently.

        *value_category* is for a highlight whose *category* is a display
        grouping rather than an extractor category: "api_keys_public" holds
        keys of api_keys, which is the key item_value knows.

        *key* names the rule, the same in every report (HIGHLIGHT_KEYS lists
        them, with an English template of the title), and *params* the
        numbers and names its title is made of: what an interface needs to
        write the highlight in another language than the English title."""
        entry = {
            "severity": severity,
            "category": category,
            "title": title,
            "detail": detail,
            "pivot_tip": pivot_tip,
            "key": key,
            "params": params,
        }
        if items is not None:
            src = value_category or category
            entry["values"] = [
                v for v in (item_value(src, i) for i in items) if v
            ]
        highlights.append(entry)

    # ----- LEAK: things the target didn't mean to publish ----------------
    api_keys = results.get("api_keys", [])
    secret_keys = [k for k in api_keys if k.get("tier", "secret") == "secret"]
    public_keys = [k for k in api_keys if k.get("tier") == "public"]
    test_keys = [k for k in api_keys if k.get("tier") == "test"]
    if secret_keys:
        types = set(k.get("type", "Unknown") for k in secret_keys)
        _add(
            "LEAK", "api_keys",
            f"{len(secret_keys)} secret API key(s) exposed ({', '.join(sorted(types))})",
            ", ".join(k.get("value", "")[:20] + "..." for k in secret_keys[:5]),
            "Note when it was exposed and the service it opens; trying it is for its owner or an authorised audit only. "
            "Rotate it if it is yours",
            items=secret_keys,
            key="leak.api_keys.secret",
            params={"count": len(secret_keys), "types": sorted(types)},
        )
    if public_keys:
        types = set(k.get("type", "Unknown") for k in public_keys)
        _add(
            "PIVOT", "api_keys_public",
            f"{len(public_keys)} public-by-design API key(s) ({', '.join(sorted(types))})",
            ", ".join(k.get("value", "")[:20] + "..." for k in public_keys[:5]),
            "Frontend SDK / OAuth client IDs cluster sites on the same operator account",
            items=public_keys,
            key="pivot.api_keys.public",
            params={"count": len(public_keys), "types": sorted(types)},
            value_category="api_keys",
        )
    if test_keys:
        # A test-mode secret: no money behind it, but it names the account.
        types = set(k.get("type", "Unknown") for k in test_keys)
        _add(
            "PIVOT", "api_keys",
            f"{len(test_keys)} test-mode secret key(s) ({', '.join(sorted(types))})",
            ", ".join(k.get("value", "")[:20] + "..." for k in test_keys[:5]),
            "A test key reads the account's test data only; the account it belongs to is the lead",
            items=test_keys,
            key="pivot.api_keys.test",
            params={"count": len(test_keys), "types": sorted(types)},
        )

    # A page that loads its logo from S3 exposes nothing: every bucket used
    # to rank as "cloud bucket(s) exposed", a leak. What is a leak is an
    # object that should not be public (a dump, a backup, a key file), a
    # bucket named for such things, or a signed URL, which grants access to
    # whoever holds it. The rest is a lead: the bucket is the owner's, and
    # its permissions are worth a look.
    cloud_buckets = results.get("cloud_buckets", [])
    exposed = [b for b in cloud_buckets if _bucket_is_sensitive(b)]
    referenced = [b for b in cloud_buckets if not _bucket_is_sensitive(b)]

    def _bucket_names(items):
        # Counted per bucket, not per URL: every object of one bucket is its
        # own entity (the path matters), and four images used to read "4
        # cloud buckets". Scans saved before the bucket field parse it here.
        return list(dict.fromkeys(
            (b.get("bucket") or bucket_key(b.get("value", ""))).split(":", 1)[-1]
            for b in items))

    if exposed:
        _add(
            "LEAK", "cloud_buckets",
            f"{len(exposed)} sensitive cloud storage object(s) or signed URL(s)",
            ", ".join(b.get("value", "")[:80] for b in exposed[:3]),
            "Read the archived copy if the archive holds one; a signed URL granted access to whoever had it, until it "
            "expired",
            items=exposed,
            key="leak.cloud_buckets.sensitive",
            params={"count": len(exposed)},
        )
    if referenced:
        names = _bucket_names(referenced)
        _add(
            "PIVOT", "cloud_buckets",
            f"{len(names)} cloud bucket(s) referenced",
            ", ".join(names[:5]),
            "Its name and the objects the pages link to say what it holds; its permissions are for an authorised audit "
            "to check",
            items=referenced,
            key="pivot.cloud_buckets.referenced",
            params={"count": len(names)},
        )

    # The strings of a documentation (``sample``, set by the extractor) are
    # not the site's: below, with the context. One that only opens on the
    # machine itself is a lead: the password may serve elsewhere.
    with_credentials = [c for c in results.get("connection_strings", []) if c.get("has_credentials")]
    cred_conns = [c for c in with_credentials if not c.get("sample")]
    local_conns = [c for c in with_credentials if c.get("sample") == "local"]
    example_conns = [c for c in with_credentials if c.get("sample") == "example"]
    if local_conns:
        _add(
            "PIVOT", "connection_strings",
            f"{len(local_conns)} connection string(s) to the server itself (localhost), with a password",
            ", ".join(c.get("value", "")[:60] for c in local_conns[:3]),
            "It opens nothing from outside; the same user or password may serve elsewhere on the site",
            items=local_conns,
            key="pivot.connection_strings.local",
            params={"count": len(local_conns)},
        )
    if cred_conns:
        types = set(c.get("type", "") for c in cred_conns)
        _add(
            "LEAK", "connection_strings",
            f"{len(cred_conns)} connection string(s) with credentials ({', '.join(sorted(types))})",
            ", ".join(c.get("value", "")[:60] for c in cred_conns[:3]),
            "The credentials were in the archived HTML: consider them compromised, change them",
            items=cred_conns,
            key="leak.connection_strings.credentials",
            params={"count": len(cred_conns), "types": sorted(types)},
        )

    dirlistings = results.get("directory_listings", [])
    if dirlistings:
        _add(
            "LEAK", "directory_listings",
            f"{len(dirlistings)} directory listing(s) exposed in archive",
            ", ".join(d.get("path", "") for d in dirlistings[:5]),
            "The listing names the files of the folder at that date: look for their archived copies",
            items=dirlistings,
            key="leak.directory_listings",
            params={"count": len(dirlistings)},
        )

    sensitive_jwts = [j for j in results.get("jwt_tokens", []) if j.get("sensitive_claims")]
    if sensitive_jwts:
        _add(
            "LEAK", "jwt_tokens",
            f"{len(sensitive_jwts)} JWT token(s) with sensitive claims",
            ", ".join(", ".join(j.get("sensitive_claims", []))[:60] for j in sensitive_jwts[:3]),
            "Decode the claims: user, role, issuer, expiry. Using the token is for its owner or an authorised audit only",
            items=sensitive_jwts,
            key="leak.jwt_tokens.sensitive_claims",
            params={"count": len(sensitive_jwts)},
        )

    # A loopback address (127.x) names the machine that reads the page: on a
    # public page it is a tutorial ("open http://127.0.0.1:8000") or a dev
    # leftover, not a map of the owner's network. Nor is the address every
    # router, virtual machine or Docker has out of the box. Other private,
    # link-local and carrier ranges stay leaks.
    all_ips = results.get("internal_ips", [])
    loopback, default_ips, ips = [], [], []
    for i in all_ips:
        ip = str(i.get("ip", ""))
        (loopback if ip.startswith("127.") else
         default_ips if i.get("example") or is_default_address(ip) else ips).append(i)
    if ips:
        _add(
            "LEAK", "internal_ips",
            f"{len(ips)} internal IP address(es) leaked",
            ", ".join(i.get("ip", "") for i in ips[:5]),
            "Private addresses written in the pages: they sketch the internal network at that date",
            items=ips,
            key="leak.internal_ips",
            params={"count": len(ips)},
        )

    # ----- PIVOT: the next breadcrumb ------------------------------------
    subdomains = results.get("subdomains", [])
    if subdomains:
        _add(
            "PIVOT", "subdomains",
            f"{len(subdomains)} subdomain(s) discovered",
            ", ".join(s.get("value", "") for s in subdomains[:5]),
            "Look them up in the certificate logs (crt.sh) and on Shodan; what the archive lists is not what answers "
            "today",
            items=subdomains,
            key="pivot.subdomains",
            params={"count": len(subdomains)},
        )

    # Named-mailbox emails (jane.doe@, j-smith@) are PIVOT; generic
    # info@/contact@/support@ are CONTEXT and shown in that bucket below.
    emails = results.get("emails", [])

    def _on_target(value: str) -> bool:
        host = value.rsplit("@", 1)[-1].lower()
        return host == domain or host.endswith("." + domain)

    domain_emails = [e for e in emails if _on_target(e.get("value", ""))]
    named_emails = [
        e for e in domain_emails
        if not any(e["value"].startswith(g) for g in _GENERIC_EMAIL_LOCAL_PARTS)
        and not _email_role(e["value"])
    ]
    role_emails = [e for e in domain_emails if e not in named_emails]
    personal_emails = [
        e for e in emails
        if e.get("value", "").rsplit("@", 1)[-1].lower() in _PERSONAL_EMAIL_DOMAINS and not _email_role(e["value"])
    ]
    if named_emails:
        _add(
            "PIVOT", "emails",
            f"{len(named_emails)} named mailbox(es) @{domain}",
            ", ".join(e.get("value", "") for e in named_emails[:5]),
            "Cross-check on HIBP, LinkedIn, GitHub commits. Staff naming scheme = guessable peers",
            items=named_emails,
            key="pivot.emails.named",
            params={"count": len(named_emails), "domain": domain},
        )
    if personal_emails:
        _add(
            "PIVOT", "emails",
            f"{len(personal_emails)} personal mailbox(es) (consumer webmail)",
            ", ".join(e.get("value", "") for e in personal_emails[:5]),
            "A personal address published by the site: its author's, or a visitor's (guestbook, forum, comment). "
            "Check the capture",
            items=personal_emails,
            key="pivot.emails.personal",
            params={"count": len(personal_emails)},
        )

    # What proves the archive holds the file is in the index, not here: these
    # are paths the pages link to.
    endpoints = results.get("endpoints", [])
    path_levels = {c: [(e, _less_if_never_served(e, _path_level(e.get("path", "")))) for e in results.get(c, [])]
                   for c in ("endpoints", "assets")}
    for category, what in (("endpoints", "path(s)"), ("assets", "archive(s)")):
        sensitive_paths = [e for e, level in path_levels[category] if level == "LEAK"]
        telling_paths = [e for e, level in path_levels[category] if level == "PIVOT"]
        if sensitive_paths:
            _add(
                "LEAK", category,
                f"{len(sensitive_paths)} sensitive file path(s) linked",
                ", ".join(e.get("path", "") for e in sensitive_paths[:5]),
                "Configuration, dumps and backups: check whether the archive holds a copy of each",
                items=sensitive_paths,
                key=f"leak.{category}.sensitive_paths",
                params={"count": len(sensitive_paths)},
            )
        if telling_paths:
            _add(
                "PIVOT", category,
                f"{len(telling_paths)} {what} with a telling name, to check",
                ", ".join(e.get("path", "") for e in telling_paths[:5]),
                "Only the name tells: open the archived copy to see what it is",
                items=telling_paths,
                key=f"pivot.{category}.telling_names",
                params={"count": len(telling_paths)},
            )
    interesting_endpoints = [
        e for e, level in path_levels["endpoints"]
        if not level and _INTERESTING_ENDPOINT_RE.match(e.get("path", ""))
    ]
    if interesting_endpoints:
        _add(
            "PIVOT", "endpoints",
            f"{len(interesting_endpoints)} admin / API / auth endpoint(s) linked",
            ", ".join(e.get("path", "") for e in interesting_endpoints[:5]),
            "Look them up in the URLs tab: it gives the archived answers of those the index lists",
            items=interesting_endpoints,
            key="pivot.endpoints.routes",
            params={"count": len(interesting_endpoints)},
        )

    # A Matomo site number counts from 1 on each server: "3" is the third site
    # of anyone (value_keys.py leaves it out too). It stays in the category.
    trackers = [t for t in results.get("analytics_trackers", []) if str(t.get("type", "")).lower() != "matomo"]
    if trackers:
        types = set(t.get("type", "") for t in trackers)
        _add(
            "PIVOT", "analytics_trackers",
            f"{len(trackers)} analytics tracker ID(s) ({', '.join(sorted(types))})",
            ", ".join(f"{t.get('type', '')}:{t.get('id', '')}" for t in trackers[:5]),
            "The same ID on two sites is one account, unless the host or the site builder puts it on all its sites; "
            "PublicWWW and BuiltWith find the others",
            items=trackers,
            key="pivot.analytics_trackers",
            params={"count": len(trackers), "types": sorted(types)},
        )

    persons = results.get("persons", [])
    if persons:
        _add(
            "PIVOT", "persons",
            f"{len(persons)} named person(s)",
            ", ".join(p.get("name", "") for p in persons[:5]),
            "Feed into LinkedIn/Intelligence X; confirm role via archive snapshots",
            items=persons,
            key="pivot.persons",
            params={"count": len(persons)},
        )

    # A change is a technology shown to have come or gone (presence.py): its
    # page was read without it, then with it, or the reverse. One first seen
    # after the scan's first month used to count: most often a page read for
    # the first time, whose technology had been there all along.
    def _gone_by(item) -> str:
        return (item.get("presence_at") or "")[:7]

    def _change(item) -> str:
        if item.get("presence") == "removed":
            if _gone_by(item):
                return f"removed between {item.get('last_seen', '')} and {_gone_by(item)}"
            return f"removed after {item.get('last_seen', '')}"
        if item.get("appeared") == "proved":
            return f"appeared {item.get('first_seen', '')}"
        return ""

    changed_techs = [t for t in results.get("technologies", []) if _change(t)]
    if changed_techs:
        details = ", ".join(f"{t.get('technology', '')} ({_change(t)})" for t in changed_techs[:3])
        _add(
            "PIVOT", "technologies",
            f"{len(changed_techs)} technology change(s) over time",
            details,
            "Date the migration with the captures; look the old version up in the published security advisories",
            items=changed_techs,
            key="pivot.technologies.changes",
            params={"count": len(changed_techs), "changes": [
                # Removed at some point from `month`, last seen, to `by`, read without it.
                {"technology": t.get("technology", ""), "change": "removed", "month": t.get("last_seen", ""),
                 "by": _gone_by(t)}
                if t.get("presence") == "removed" else
                {"technology": t.get("technology", ""), "change": "appeared", "month": t.get("first_seen", "")}
                for t in changed_techs[:3]]},
        )

    jwts = results.get("jwt_tokens", [])
    plain_jwts = [j for j in jwts if not j.get("sensitive_claims")]
    if plain_jwts:
        _add(
            "PIVOT", "jwt_tokens",
            f"{len(plain_jwts)} JWT token(s) found",
            f"alg seen: {', '.join(sorted({j.get('alg', '?') for j in plain_jwts}))}",
            "Decode claims for user/role hints; archive.org often caches debug tokens",
            items=plain_jwts,
            key="pivot.jwt_tokens",
            params={"count": len(plain_jwts), "algs": sorted({j.get("alg", "?") for j in plain_jwts})},
        )

    favicons = [f for f in results.get("favicons", []) if not str(f.get("type") or "").startswith("logo:")]
    icon_changes = _icon_changes(favicons)
    if icon_changes:
        _add(
            "PIVOT", "favicons",
            f"{icon_changes} favicon change(s) detected",
            ", ".join(f.get("url", "")[:60] for f in favicons[:3]),
            "Its Shodan hash, when it was computed, is in the details of the icon: look it up on Shodan "
            "(http.favicon.hash) and Censys",
            items=favicons,
            key="pivot.favicons.changes",
            params={"count": icon_changes},
        )

    crypto = [c for c in results.get("crypto_addresses", []) if str(c.get("address", "")).lower() not in NOBODYS_WALLETS]
    if crypto:
        types = set(c.get("type", "") for c in crypto)
        _add(
            "PIVOT", "crypto_addresses",
            f"{len(crypto)} cryptocurrency address(es) ({', '.join(sorted(types))})",
            ", ".join(c.get("address", "")[:20] + "..." for c in crypto[:3]),
            "Trace on blockchain explorer; same address across domains ⇒ same operator",
            items=crypto,
            key="pivot.crypto_addresses",
            params={"count": len(crypto), "types": sorted(types)},
        )

    verif = results.get("verification_tags", [])
    if verif:
        services = set(v.get("service", "") for v in verif)
        _add(
            "PIVOT", "verification_tags",
            f"{len(verif)} domain verification tag(s) ({', '.join(sorted(services))})",
            ", ".join(f"{v.get('service', '')}:{v.get('verification_id', '')[:20]}" for v in verif[:3]),
            "Some services (google-site-verification) chain to the registrant account",
            items=verif,
            key="pivot.verification_tags",
            params={"count": len(verif), "services": sorted(services)},
        )

    adsense = results.get("adsense_ids", [])
    if adsense:
        # One only an ads.txt names may be the account of its network.
        pubs = [a for a in adsense if a.get("type") == "adsense_publisher" and a.get("read_in") != ["ads"]]
        if pubs:
            _add(
                "PIVOT", "adsense_ids",
                f"{len(pubs)} Adsense publisher ID(s)",
                # The extractor keeps the prefix: "ca-pub-ca-pub-..." it was.
                ", ".join(str(a.get("id", "")) for a in pubs[:3]),
                "A publisher ID groups the sites of one account (spyonweb, publicwww), unless the host or the site "
                "builder puts it on all its sites",
                items=pubs,
                key="pivot.adsense_ids.publishers",
                params={"count": len(pubs)},
            )

    # "page=1", "lang=fr", the comment_post_ID of WordPress: kept in the
    # report, no lead. "client_id=42" is one.
    hidden = [h for h in results.get("hidden_fields", [])
              if not _STANDARD_FIELD_RE.match(str(h.get("name", "")))
              and (len(str(h.get("value", ""))) > 2 or _IDENTIFIER_NAME_RE.search(str(h.get("name", ""))))]
    if hidden:
        _add(
            "PIVOT", "hidden_fields",
            f"{len(hidden)} hidden form field(s)",
            ", ".join(f"{h.get('name', '')}={h.get('value', '')[:30]}" for h in hidden[:3]),
            "Check for CSRF tokens, workflow states, internal IDs",
            items=hidden,
            key="pivot.hidden_fields",
            params={"count": len(hidden)},
        )

    # Judged on the path only, as a segment of its own ("/api/", not "/apiary"),
    # and not on a public library's host: maps.googleapis.com/maps/api/js
    # and player.vimeo.com/api/player.js used to count.
    sensitive_js = [
        u for u in results.get("js_urls", [])
        if _JS_ROUTE_SEGMENT_RE.search(_path_of(u.get("url", "")))
        and not _is_public_api_host(u.get("url", ""), domain)
    ]
    if sensitive_js:
        _add(
            "PIVOT", "js_urls",
            f"{len(sensitive_js)} sensitive URL(s) in JavaScript",
            ", ".join(u.get("url", "")[:80] for u in sensitive_js[:3]),
            "Archived scripts are often unminified: read them for routes and the shape of the API",
            items=sensitive_js,
            key="pivot.js_urls.routes",
            params={"count": len(sensitive_js)},
        )

    github_repos = _own(results.get("github_repos", []))
    if github_repos:
        _add(
            "PIVOT", "github_repos",
            f"{len(github_repos)} GitHub repo(s) referenced",
            ", ".join(g.get("pivot_url", "") for g in github_repos[:5]),
            "Browse the commits and the contributors. The same owner on two sites is a lead: look at whom the pages give "
            "the repository to",
            items=github_repos,
            key="pivot.github_repos",
            params={"count": len(github_repos)},
        )

    # A published PRIVATE key block is a secret, not a lead: it used to be
    # counted with the fingerprints as "PGP material reference(s)".
    all_pgp = results.get("pgp_keys", [])
    private_pgp = [k for k in all_pgp if k.get("armor") == "private"]
    pgp_keys = [k for k in all_pgp if k.get("armor") != "private" and not k.get("cited")]
    if private_pgp:
        _add(
            "LEAK", "pgp_keys",
            f"{len(private_pgp)} PGP private key block(s) published",
            ", ".join(k.get("identifier", "") for k in private_pgp[:3]),
            "The key must be considered compromised: revoke it. Mail and files encrypted to it can be read",
            items=private_pgp,
            key="leak.pgp_keys.private",
            params={"count": len(private_pgp)},
        )
    if pgp_keys:
        kinds = sorted({k.get("kind", "") for k in pgp_keys})
        _add(
            "PIVOT", "pgp_keys",
            f"{len(pgp_keys)} PGP material reference(s) ({', '.join(kinds)})",
            ", ".join(k.get("identifier", "") for k in pgp_keys[:3]),
            "Look the fingerprint up on keys.openpgp.org or Keybase: it may name its owner",
            items=pgp_keys,
            key="pivot.pgp_keys",
            params={"count": len(pgp_keys), "kinds": kinds},
        )

    # Third-party SaaS tenant ids: the account identifier is the operator
    # pivot (same id on another domain ⇒ same owner). An account the page
    # only cites (a link in a post, an example of code) is not the site's.
    support_chat = [c for c in _own(results.get("support_chat", [])) if c.get("tenant_id")]
    if support_chat:
        _add(
            "PIVOT", "support_chat",
            f"{len(support_chat)} chat/support widget tenant id(s)",
            ", ".join(f"{c.get('vendor', '')}:{c.get('tenant_id', '')}" for c in support_chat[:5]),
            "Same Intercom app_id / Crisp id / Zendesk subdomain across sites ⇒ same operator",
            items=support_chat,
            key="pivot.support_chat",
            params={"count": len(support_chat)},
        )

    email_marketing = [c for c in _own(results.get("email_marketing", [])) if c.get("account_id")]
    if email_marketing:
        _add(
            "PIVOT", "email_marketing",
            f"{len(email_marketing)} marketing-account id(s)",
            ", ".join(f"{c.get('platform', '')}:{c.get('account_id', '')}" for c in email_marketing[:5]),
            "HubSpot portal / Mailchimp audience / Marketo munchkin id clusters sites on one account",
            items=email_marketing,
            key="pivot.email_marketing",
            params={"count": len(email_marketing)},
        )

    payments = [c for c in _own(results.get("payment_processors", [])) if c.get("merchant_id")]
    if payments:
        _add(
            "PIVOT", "payment_processors",
            f"{len(payments)} merchant id(s)",
            ", ".join(f"{c.get('processor', '')}:{c.get('merchant_id', '')}" for c in payments[:5]),
            "A Shopify store number / PayPal button / Paddle vendor reused elsewhere ⇒ same seller",
            items=payments,
            key="pivot.payment_processors",
            params={"count": len(payments)},
        )

    cdn_accounts = _own(results.get("cdn_accounts", []))
    if cdn_accounts:
        _add(
            "PIVOT", "cdn_accounts",
            f"{len(cdn_accounts)} media/content SaaS account id(s)",
            ", ".join(f"{c.get('vendor', '')}:{c.get('account_id', '')}" for c in cdn_accounts[:5]),
            "Cloudinary cloud / Contentful space / Algolia app id is account-scoped ⇒ same operator",
            items=cdn_accounts,
            key="pivot.cdn_accounts",
            params={"count": len(cdn_accounts)},
        )

    mobile_apps = _own(results.get("mobile_apps", []))
    if mobile_apps:
        _add(
            "PIVOT", "mobile_apps",
            f"{len(mobile_apps)} linked mobile app(s)",
            ", ".join(a.get("pivot_url", "") for a in mobile_apps[:5]),
            "App Store / Play listing carries the developer name, reviews and version history",
            items=mobile_apps,
            key="pivot.mobile_apps",
            params={"count": len(mobile_apps)},
        )

    # security.txt and ads.txt are PIVOT-grade discoveries: security.txt
    # exposes a contact channel + scope; ads.txt links to ad networks. One the
    # scan read (file_reader.py) says what it holds, below.
    read = _disclosures_read(results)
    pivot_disclosures = [
        s for s in results.get("sitemaps_and_robots", [])
        if s.get("kind") in ("security", "ads")
        and not any(s is f for f in read["security"] + read["ads"] + read["hosted"])
    ]
    if pivot_disclosures:
        kinds = sorted({s.get("kind", "") for s in pivot_disclosures})
        _add(
            "PIVOT", "sitemaps_and_robots",
            f"{len(pivot_disclosures)} disclosure file(s) ({', '.join(kinds)})",
            ", ".join(s.get("url", "")[:80] for s in pivot_disclosures[:3]),
            "security.txt gives the contact for security reports; ads.txt the advertising networks allowed to sell the "
            "site's space",
            items=pivot_disclosures,
            key="pivot.sitemaps_and_robots.disclosures",
            params={"count": len(pivot_disclosures), "kinds": kinds},
        )
    if read["security"]:
        contacts = ", ".join(read["contacts"])
        _add(
            "PIVOT", "sitemaps_and_robots",
            f"security.txt: contact {contacts}",
            ", ".join(s.get("url", "")[:80] for s in read["security"][:3]),
            "What the site gave for security reports at these dates; the key and the other addresses of the file are "
            "in their categories",
            items=read["security"],
            key="pivot.sitemaps_and_robots.security",
            params={"contacts": contacts},
        )
    if read["ads"]:
        sellers = max(int(s.get("sellers") or 0) for s in read["ads"])
        _add(
            "PIVOT", "sitemaps_and_robots",
            f"ads.txt: {sellers} authorised seller(s)",
            ", ".join(s.get("url", "")[:80] for s in read["ads"][:3]),
            "An AdSense account is the site's only when its pages show it too; the others may be those of its network",
            items=read["ads"],
            key="pivot.sitemaps_and_robots.ads",
            params={"count": sellers},
        )

    # A page that loads the script of a parking service is the page of a
    # domain for sale: what it holds is the seller's, not the site's. One
    # line a period: two services years apart are two sales, and the site's
    # own life in between is not the seller's.
    parking = sorted((r for r in results.get("external_resources", [])
                      if r.get("kind") == "script" and _is_parking_host(str(r.get("host") or ""))),
                     key=lambda r: str(r.get("first_seen") or ""))
    periods: list[list] = []
    for r in parking:
        first, last = str(r.get("first_seen") or ""), str(r.get("last_seen") or "")
        if periods and first <= periods[-1][1]:
            periods[-1][1] = max(periods[-1][1], last)
            periods[-1][2].append(r)
        else:
            periods.append([first, last, [r]])
    for since, until, found in periods:
        _add(
            "PIVOT", "external_resources",
            f"Domain for sale or parked, from {since} to {until}",
            ", ".join(str(r.get("host", "")) for r in found[:3]),
            "The pages that load the script of a parking service are the seller's: their identifiers, scripts and "
            "links are not the site's",
            items=found,
            key="pivot.external_resources.parking",
            params={"from": since, "to": until},
        )

    # Categories that had no rule, so a SIRET ranked with a viewport tag
    # (EXT-94): identities of the owner are leads.
    phones = results.get("phones", [])
    if phones:
        _add(
            "PIVOT", "phones",
            f"{len(phones)} phone number(s)",
            ", ".join(str(p.get("value") or p.get("normalized", "")) for p in phones[:5]),
            "Reverse-lookup the number; the same number on two sites is a lead: look at whom the pages give it to",
            items=phones,
            key="pivot.phones",
            params={"count": len(phones)},
        )
    # A Qualiopi or RNCP number names a certification, held by many schools,
    # and a link to its register validates it all the same.
    business_ids = [b for b in results.get("french_business_ids", [])
                    if b.get("validated") and b.get("type") in ("siren", "siret", "tva_fr", "rcs")]
    if business_ids:
        _add(
            "PIVOT", "french_business_ids",
            f"{len(business_ids)} validated company identifier(s) (SIREN, SIRET, VAT, RCS)",
            ", ".join(f"{b.get('type', '')}:{b.get('value', '')}" for b in business_ids[:5]),
            "Look the company up in the national register (annuaire-entreprises.data.gouv.fr): officers, address, history",
            items=business_ids,
            key="pivot.french_business_ids",
            params={"count": len(business_ids)},
        )
    # Read from the text of the pages too (postal_text.py), not only from
    # their structured data: an <ADDRESS> of 1999 was "declared in structured data".
    for category, label in (("organizations", "organisation(s) named by the site"),
                            ("addresses", "postal address(es)")):
        found = results.get(category, [])
        if found:
            _add(
                "PIVOT", category,
                f"{len(found)} {label}",
                ", ".join(str(item_value(category, o) or "") for o in found[:3]),
                "The site's own statement of who runs it and where",
                items=found,
                key=f"pivot.{category}",
                params={"count": len(found)},
            )
    for category, label, tip in (
        ("auth_providers", "identity provider tenant(s)", "The tenant names the organisation's identity platform; its login page is a lead"),
        ("job_boards", "job board account(s)", "Job postings name teams, tools and sometimes people"),
        ("bug_bounty_programs", "bug bounty or disclosure program(s)", "The program's scope lists the assets the owner claims"),
    ):
        found = _own(results.get(category, []))
        if found:
            _add("PIVOT", category, f"{len(found)} {label}",
                 ", ".join(str(item_value(category, o) or "") for o in found[:3]), tip, items=found,
                 key=f"pivot.{category}", params={"count": len(found)})
    captcha_keys = [c for c in _own(results.get("captcha_providers", [])) if c.get("sitekey")]
    if captcha_keys:
        _add(
            "PIVOT", "captcha_providers",
            f"{len(captcha_keys)} captcha site key(s)",
            ", ".join(f"{c.get('provider', '')}:{c.get('sitekey', '')}" for c in captcha_keys[:3]),
            "A site key is account-scoped: the same key on another site, the same owner",
            items=captcha_keys,
            key="pivot.captcha_providers.sitekeys",
            params={"count": len(captcha_keys)},
        )
    socials = _own(results.get("social_profiles", []))
    if socials:
        _add(
            "PIVOT", "social_profiles",
            f"{len(socials)} social profile(s)",
            ", ".join(f"{s.get('platform', '')}:{s.get('handle', '')}" for s in socials[:5]),
            "The accounts the site links to; the same one on two sites is a lead: look at whom the pages give it to",
            items=socials,
            key="pivot.social_profiles",
            params={"count": len(socials)},
        )

    comments = results.get("html_comments", [])
    credential_comments = [c for c in comments if _holds_credential(c)]
    note_comments = [c for c in comments if c not in credential_comments and _COMMENT_NOTE_RE.search(c.get("comment", ""))
                     and not _CACHE_SIGNATURE_RE.search(c.get("comment", ""))]
    if credential_comments:
        _add(
            "LEAK", "html_comments",
            f"{len(credential_comments)} HTML comment(s) holding a credential",
            ", ".join(c.get("comment", "")[:60] for c in credential_comments[:3]),
            "Left in the page source: consider the credential seen, and change it if it is yours",
            items=credential_comments,
            key="leak.html_comments.credentials",
            params={"count": len(credential_comments)},
        )
    if note_comments:
        _add(
            "PIVOT", "html_comments",
            f"{len(note_comments)} developer comment(s) (TODO, debug, paths, queries)",
            ", ".join(c.get("comment", "")[:60] for c in note_comments[:3]),
            "Developer notes name environments, paths and accounts the page never shows",
            items=note_comments,
            key="pivot.html_comments.notes",
            params={"count": len(note_comments)},
        )

    documents = results.get("linked_documents", [])
    doc_levels = [(d, _less_if_never_served(d, document_level(
        _path_of(d.get("address") or d.get("url", "")) or d.get("url", "")))) for d in documents]
    sensitive_docs = [d for d, level in doc_levels if level == "LEAK"]
    telling_docs = [d for d, level in doc_levels if level == "PIVOT"]
    if sensitive_docs:
        _add(
            "LEAK", "linked_documents",
            f"{len(sensitive_docs)} sensitive document(s) linked",
            ", ".join(d.get("url", "")[:80] for d in sensitive_docs[:3]),
            "Password lists, customer exports, confidential files: read the archived copy",
            items=sensitive_docs,
            key="leak.linked_documents.sensitive",
            params={"count": len(sensitive_docs)},
        )
    if telling_docs:
        _add(
            "PIVOT", "linked_documents",
            f"{len(telling_docs)} document(s) with a telling name, to check",
            ", ".join(d.get("url", "")[:80] for d in telling_docs[:3]),
            "Only the name tells: open the archived copy to see what it is",
            items=telling_docs,
            key="pivot.linked_documents.telling_names",
            params={"count": len(telling_docs)},
        )

    # ----- CONTEXT: understanding the target -----------------------------
    if role_emails:
        _add(
            "CONTEXT", "emails",
            f"{len(role_emails)} generic mailbox(es) @{domain}",
            ", ".join(e.get("value", "") for e in role_emails[:5]),
            "Functional mailboxes: the departments the site exposes",
            items=role_emails,
            key="context.emails.generic",
            params={"count": len(role_emails), "domain": domain},
        )
    ordinary_docs = [d for d, level in doc_levels if not level]
    for category, items, label, tip in (
        ("linked_documents", ordinary_docs, "document(s) linked", "Document metadata (author, software, dates) often names people"),
        ("status_pages", results.get("status_pages", []), "status page(s) referenced", "Incident history dates outages and migrations"),
        ("http_headers", results.get("http_headers", []), "response header value(s) archived", "Server and framework versions at the time of the capture"),
        ("iframe_sources", results.get("iframe_sources", []), "embedded frame(s)", "Embedded services the site relied on"),
        ("html_titles", results.get("html_titles", []), "page title(s)", "Titles date the site's changes of name and purpose"),
    ):
        if items:
            _add("CONTEXT", category, f"{len(items)} {label}",
                 ", ".join(str(item_value(category, i) or "")[:60] for i in items[:3]), tip, items=items,
                 key=f"context.{category}", params={"count": len(items)})

    if loopback:
        _add(
            "CONTEXT", "internal_ips",
            f"{len(loopback)} loopback address(es) in pages",
            ", ".join(i.get("ip", "") for i in loopback[:5]),
            "Usually a tutorial or a development URL left in the page; the port and path tell which",
            items=loopback,
            key="context.internal_ips.loopback",
            params={"count": len(loopback)},
        )

    if default_ips:
        _add(
            "CONTEXT", "internal_ips",
            f"{len(default_ips)} default address(es) or address(es) given as an example",
            ", ".join(i.get("ip", "") for i in default_ips[:5]),
            "Factory settings and examples: the page explains a network, it does not map the owner's",
            items=default_ips,
            key="context.internal_ips.defaults",
            params={"count": len(default_ips)},
        )
    if example_conns:
        _add(
            "CONTEXT", "connection_strings",
            f"{len(example_conns)} connection string(s) of a documentation (example host or password)",
            ", ".join(c.get("value", "")[:60] for c in example_conns[:3]),
            "Written to be read: the software it documents is the lead, not the login",
            items=example_conns,
            key="context.connection_strings.examples",
            params={"count": len(example_conns)},
        )

    hosts = results.get("hosting", [])
    if hosts:
        providers = [h.get("provider", "") for h in hosts]
        _add(
            "CONTEXT", "hosting",
            f"Hosting signals: {', '.join(providers)}",
            ", ".join(providers),
            "Identifies infrastructure provider; informs follow-up scope",
            items=hosts,
            key="context.hosting",
            params={"count": len(hosts), "providers": providers},
        )

    cookie_consent = results.get("cookie_consent", [])
    if cookie_consent:
        platforms = sorted({c.get("platform", "") for c in cookie_consent})
        _add(
            "CONTEXT", "cookie_consent",
            f"CMP detected: {', '.join(platforms)}",
            ", ".join(
                f"{c.get('platform', '')}:{c.get('account_id', '') or '?'}"
                for c in cookie_consent[:3]
            ),
            "Account-id (when present) clusters sites on the same operator's CMP",
            items=cookie_consent,
            key="context.cookie_consent",
            params={"count": len(cookie_consent), "platforms": platforms},
        )

    rss_feeds = results.get("rss_feeds", [])
    if rss_feeds:
        _add(
            "CONTEXT", "rss_feeds",
            f"{len(rss_feeds)} feed(s) discovered",
            ", ".join(f.get("url", "")[:80] for f in rss_feeds[:3]),
            "Feeds list publication cadence and authors; cross-reference with persons",
            items=rss_feeds,
            key="context.rss_feeds",
            params={"count": len(rss_feeds)},
        )

    # Sitemaps + robots that are NOT security/ads (those went into PIVOT above).
    informational_sitemaps = [
        s for s in results.get("sitemaps_and_robots", [])
        if s.get("kind") not in ("security", "ads")
    ]
    if informational_sitemaps:
        kinds = sorted({s.get("kind", "") for s in informational_sitemaps})
        _add(
            "CONTEXT", "sitemaps_and_robots",
            f"{len(informational_sitemaps)} sitemap/robots/humans file(s) ({', '.join(kinds)})",
            ", ".join(s.get("url", "")[:80] for s in informational_sitemaps[:3]),
            "Sitemaps enumerate site structure; humans.txt sometimes exposes the team",
            items=informational_sitemaps,
            key="context.sitemaps_and_robots",
            params={"count": len(informational_sitemaps), "kinds": kinds},
        )

    # The social profiles and outgoing links had a line of their own here,
    # "Public-web presence", at the level that is never put forward, and
    # the profiles had theirs already. Scans that have it keep it.

    # ----- the categories that declare their rules in the registry ------
    # Each rule covers the findings it selects, named by item_value.
    for spec in REGISTRY.values():
        if spec.legacy_rules:
            continue
        found = results.get(spec.name) or []
        for rule in spec.rules:
            chosen = [i for i in found if isinstance(i, dict) and (rule.where is None or rule.where(i))
                      and not (rule.level == "PIVOT" and i.get("cited"))]
            if not chosen:
                continue
            detail = (rule.detail(chosen) if rule.detail is not None else
                      ", ".join(str(item_value(spec.name, i) or "")[:80] for i in chosen[:5]))
            _add(rule.level, spec.name, rule.title.format(count=len(chosen)), detail, rule.tip, items=chosen,
                 key=rule.key, params={"count": len(chosen)})

    highlights.sort(key=lambda h: (
        SEVERITY_ORDER.get(h["severity"], 99),
        _LEAK_ORDER.get(h["category"], len(_LEAK_ORDER)) if h["severity"] == "LEAK" else 0,
        h["category"],
    ))
    return _without_repeats(highlights)
