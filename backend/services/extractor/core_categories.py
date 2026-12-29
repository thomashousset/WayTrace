"""The 48 categories older than the registry, as registry declarations.

They are declared as they were before the registry existed, and the record
of tests/test_extractor_golden.py holds them to it: the same findings, in the
same order, with the same values and highlights. Their extractors stay where
they were (extract.py and the ``*_extract.py`` modules), and so do their
highlight rules (``rules=LEGACY``: highlights.compute_highlights).

A new category does not go here: it is one module of its own (see
registry.py).
"""
from __future__ import annotations

from .declared_links import settle_names
from .registry import KEY, LEGACY, CategorySpec

# An account a page only links to or names in its text (helpers.is_cited).
_CITED = "`cited` (the pages only link to it or name it in their text)"

# The order the older categories run on a page, before the leaks are moved
# first. Their results depend on it: endpoints, which runs early, files
# asset paths into the assets bucket before the assets extractor adds its own,
# and the order of the entries of a bucket is the order of its findings.
DISPATCH_ORDER = (
    "http_headers", "endpoints", "emails", "phones", "subdomains", "analytics_trackers",
    "social_profiles", "persons", "technologies", "cloud_buckets", "api_keys", "linked_documents",
    "html_comments", "meta_info", "html_titles", "hidden_fields", "internal_ips", "adsense_ids",
    "verification_tags", "iframe_sources", "js_urls", "connection_strings", "crypto_addresses",
    "favicons", "outgoing_links", "hosting", "french_business_ids", "assets", "analytics_ids",
    "cookie_consent", "rss_feeds", "github_repos", "sitemaps_and_robots", "pgp_keys",
    "bug_bounty_programs", "captcha_providers", "status_pages", "job_boards", "auth_providers",
    "support_chat", "email_marketing", "payment_processors", "mobile_apps", "cdn_accounts",
)

# Run before every other category, so a page that spends its time budget
# (guards.PAGE_TIME_BUDGET_SECONDS) has at least been read for them. JWTs and
# directory listings, the other two leaks, are read by process_page whatever
# the time.
LEAKS_FIRST = ("api_keys", "connection_strings", "cloud_buckets", "internal_ips")

# The order of the categories in a finalized report, as stored reports have
# it (and JSON Lines exports follow it).
RESULT_ORDER = (
    "emails", "subdomains", "api_keys", "cloud_buckets", "analytics_trackers", "endpoints",
    "social_profiles", "technologies", "persons", "phones", "jwt_tokens", "directory_listings",
    "organizations", "addresses", "linked_documents", "html_comments", "meta_info", "html_titles",
    "hidden_fields", "internal_ips", "adsense_ids", "verification_tags", "iframe_sources",
    "js_urls", "connection_strings", "crypto_addresses", "favicons", "outgoing_links", "hosting",
    "http_headers", "french_business_ids", "assets", "analytics_ids", "cookie_consent", "rss_feeds",
    "github_repos", "sitemaps_and_robots", "pgp_keys", "bug_bounty_programs", "captcha_providers",
    "status_pages", "job_boards", "auth_providers", "support_chat", "email_marketing",
    "payment_processors", "mobile_apps", "cdn_accounts",
)

# Keys of scans saved before a category was renamed, and their labels.
LABEL_ALIASES = {
    "jwt": {"en": "JWT tokens", "fr": "Jetons JWT"},
    "bug_bounty": {"en": "Bug bounty programs", "fr": "Programmes bug bounty"},
    "jsonld_structured": {"en": "JSON-LD structured data", "fr": "Données structurées JSON-LD"},
    "crypto": {"en": "Crypto wallets", "fr": "Portefeuilles crypto"},
    "dirlist": {"en": "Directory listings", "fr": "Listings de répertoires"},
}


def _value_http_headers(item: dict):
    t = item.get("type", "")
    v = item.get("value", "")
    return f"{t}: {v}" if t else v


def _value_technologies(item: dict):
    # One finding per version: "WordPress 4.4" is not "WordPress".
    tech, version = item.get("technology"), item.get("version")
    return f"{tech} {version}" if tech and version else tech or item.get("value")


def _value_analytics_ids(item: dict):
    plat = item.get("platform", "")
    idv = item.get("id_value") or ""
    if plat and idv:
        return f"{plat}:{idv}"
    return idv or item.get("value")


def _value_cookie_consent(item: dict):
    plat = item.get("platform", "")
    acct = item.get("account_id") or ""
    if plat and acct:
        return f"{plat}:{acct}"
    return plat or item.get("value")


def _value_github_repos(item: dict):
    pivot = item.get("pivot_url")
    if pivot:
        return pivot
    owner, repo = item.get("owner", ""), item.get("repo", "")
    if owner and repo:
        return f"{owner}/{repo}"
    return item.get("value")


def _value_captcha_providers(item: dict):
    sk = item.get("sitekey") or ""
    return f"{item.get('provider','?')}:{sk}" if sk else item.get("provider", "")


def _value_support_chat(item: dict):
    tid = item.get("tenant_id") or ""
    return f"{item.get('vendor','')}:{tid}" if tid else item.get("vendor")


def _value_email_marketing(item: dict):
    acct = item.get("account_id") or ""
    return f"{item.get('platform','')}:{acct}" if acct else item.get("platform")


def _value_payment_processors(item: dict):
    mid = item.get("merchant_id") or ""
    return f"{item.get('processor','')}:{mid}" if mid else item.get("processor")


def _value_cdn_accounts(item: dict):
    acct = item.get("account_id") or ""
    return f"{item.get('vendor','')}:{acct}" if acct else item.get("vendor")


CORE: tuple[CategorySpec, ...] = (
    CategorySpec(
        name="emails", level="PIVOT", group="identity",
        label={"en": "Emails", "fr": "E-mails"},
        description={
            "en": "E-mail addresses found in the pages. A personal mailbox (jane.doe@) tells more than a generic one (info@, contact@).",
            "fr": "Adresses e-mail trouvées dans les pages. Une boîte nominative (jean.dupont@) en dit plus qu'une boîte générique (info@, contact@).",
        },
        fields=(("value", KEY),),
        value=lambda item: item.get("value"),
        extract="extract:_cat_emails",
        rules=LEGACY, value_doc="`value`",
        other_fields="`named` (the names on the links that give the address), `cited` (only a file another host serves to every site gives it)",
        post=settle_names,
    ),
    CategorySpec(
        name="subdomains", level="PIVOT", group="identity",
        label={"en": "Subdomains", "fr": "Sous-domaines"},
        description={
            "en": "Subdomains seen in links, scripts and content: the extent of the site, and how its machines are named.",
            "fr": "Sous-domaines vus dans les liens, les scripts et le contenu : l'étendue du site, et la façon dont ses machines sont nommées.",
        },
        fields=(("value", KEY),),
        value=lambda item: item.get("value"),
        extract="extract:_cat_subdomains",
        rules=LEGACY, value_doc="`value`",
        other_fields="`source` (`html`, `cdx-url`...), `index_only` (seen in the capture index only: no page read names it)",
    ),
    CategorySpec(
        name="api_keys", level="LEAK", group="sensitive",
        label={"en": "API keys", "fr": "Clés API"},
        description={
            "en": "API keys and secret tokens written in the pages (AWS, Stripe, Google, GitHub, Slack, OpenAI…).",
            "fr": "Clés d'API et jetons secrets écrits dans les pages (AWS, Stripe, Google, GitHub, Slack, OpenAI…).",
        },
        fields=(("type", ""), ("value", KEY)),
        value=lambda item: item.get("value"),
        extract="extract:_cat_api_keys",
        rules=LEGACY, value_doc="`value`",
        other_fields="`tier` (`secret`, `public`, `test`), `kind` (of a private key: `rsa`, `ec`, `dsa`, `openssh`, `pkcs8`, `pkcs8_encrypted`, `putty`), `fingerprint` (of a private key: the first 16 hex digits of the SHA-256 of its body), `encrypted` (a private key under a passphrase), `service_account` (the Google service account named next to the key)",
    ),
    CategorySpec(
        name="cloud_buckets", level="LEAK", group="sensitive",
        label={"en": "Cloud buckets", "fr": "Stockage cloud"},
        description={
            "en": "Cloud storage buckets (S3, GCS, Azure, DigitalOcean Spaces): they may expose files, and name the owner of the infrastructure.",
            "fr": "Espaces de stockage cloud (S3, GCS, Azure, DigitalOcean Spaces) : ils peuvent exposer des fichiers, et nommer le propriétaire de l'infrastructure.",
        },
        fields=(("value", KEY),),
        value=lambda item: item.get("value"),
        extract="extract:_cat_cloud_buckets",
        rules=LEGACY, value_doc="`value`",
        other_fields="`bucket`",
    ),
    CategorySpec(
        name="analytics_trackers", level="PIVOT", group="analytics",
        label={"en": "Analytics & trackers", "fr": "Mesure d'audience et traceurs"},
        description={
            "en": "Analytics, advertising and measurement IDs (GA4, UA, GTM, Meta Pixel, Hotjar, Matomo, Segment…) and advertising pixels (TikTok, LinkedIn, Pinterest, Bing, Snap, Criteo, Clarity…). The same ID on several domains points to the same operator.",
            "fr": "ID d'analyse d'audience, de publicité et de mesure (GA4, UA, GTM, Meta Pixel, Hotjar, Matomo, Segment…) et pixels publicitaires (TikTok, LinkedIn, Pinterest, Bing, Snap, Criteo, Clarity…). Un même ID sur plusieurs domaines désigne le même opérateur.",
        },
        fields=(("type", ""), ("id", KEY)),
        value=lambda item: item.get("id") or item.get("value"),
        extract="extract:_cat_analytics_trackers",
        rules=LEGACY, value_doc="`id`",
        other_fields="`pivot_url`, `platform`",
    ),
    CategorySpec(
        name="endpoints", level="LEAK", group="identity",
        label={"en": "Endpoints", "fr": "Routes et API"},
        description={
            "en": "Paths of the site (/api, /admin, /login…): the extent of the application, and its sensitive routes.",
            "fr": "Chemins du site (/api, /admin, /login…) : l'étendue de l'application, et ses routes sensibles.",
        },
        fields=(("path", KEY),),
        value=lambda item: item.get("path") or item.get("value"),
        extract="extract:_cat_endpoints",
        rules=LEGACY, value_doc="`path`",
        other_fields="`host` (of a route on a subdomain other than www.)",
    ),
    CategorySpec(
        name="assets", level="LEAK", group="tech",
        label={"en": "Asset files", "fr": "Fichiers statiques"},
        description={
            "en": "Static files (JS, CSS, images) the site refers to.",
            "fr": "Fichiers statiques (JS, CSS, images) cités par le site.",
        },
        fields=(("path", KEY), ("type", "")),
        value=lambda item: item.get("path") or item.get("value"),
        extract="extract:_cat_assets",
        rules=LEGACY, value_doc="`path`",
        other_fields="`host` (of a file on a subdomain other than www.)",
    ),
    CategorySpec(
        name="social_profiles", level="PIVOT", group="identity",
        label={"en": "Social profiles", "fr": "Profils sociaux"},
        description={
            "en": "Linked social-media profiles.",
            "fr": "Profils de réseaux sociaux liés.",
        },
        fields=(("platform", ""), ("handle", ""), ("url", "")),
        value=lambda item: item.get("url") or item.get("handle"),
        extract="extract:_cat_social_profiles",
        rules=LEGACY, value_doc="`url`, else `handle`",
    ),
    CategorySpec(
        name="technologies", level="PIVOT", group="tech",
        label={"en": "Tech stack", "fr": "Technologies"},
        description={
            "en": "CMS, frameworks and libraries detected, and how they changed over time.",
            "fr": "CMS, frameworks et bibliothèques détectés, et leur évolution dans le temps.",
        },
        fields=(("technology", KEY), ("version", None)),
        value=_value_technologies,
        extract="extract:_cat_technologies",
        rules=LEGACY, value_doc="`technology`, then its `version` when there is one",
        other_fields="`source` (the header a version was read in: `header:server`, `header:x-powered-by`...)",
    ),
    CategorySpec(
        name="persons", level="PIVOT", group="identity",
        label={"en": "Named persons", "fr": "Personnes nommées"},
        description={
            "en": "People named in the pages: bylines, JSON-LD, legal notices, team pages, tables, signatures.",
            "fr": "Personnes nommées dans les pages : signatures, JSON-LD, mentions légales, pages d'équipe, tableaux.",
        },
        fields=(("name", KEY), ("context", "")),
        value=lambda item: item.get("name") or item.get("value"),
        extract="extract:_cat_persons",
        rules=LEGACY, value_doc="`name`",
        other_fields="`declared` (what the JSON-LD of the person gives: `email`, `phone`, `url`, `job`, `org`)",
    ),
    CategorySpec(
        name="phones", level="PIVOT", group="identity",
        label={"en": "Phone numbers", "fr": "Numéros de téléphone"},
        description={
            "en": "Phone numbers found across the archived pages.",
            "fr": "Numéros de téléphone trouvés dans les pages archivées.",
        },
        fields=(("raw", ""), ("normalized", KEY)),
        value=lambda item: item.get("normalized") or item.get("raw") or item.get("value"),
        extract="extract:_cat_phones",
        rules=LEGACY, value_doc="`normalized`",
        other_fields="`value` (display form, `+33...`)",
    ),
    CategorySpec(
        name="organizations", level="PIVOT", group="identity",
        label={"en": "Organizations", "fr": "Organisations"},
        description={
            "en": "Organisations declared in JSON-LD, and companies named with their legal form in a legal notice.",
            "fr": "Organisations déclarées en JSON-LD, et sociétés nommées avec leur forme juridique dans des mentions légales.",
        },
        fields=(("name", KEY), ("type", ""), ("url", "")),
        value=lambda item: item.get("name") or item.get("value"),
        extract=None, filled_by="the JSON-LD pass (jsonld_structured_extract), after the categories",
        rules=LEGACY, value_doc="`name`",
        other_fields="`logo`",
    ),
    CategorySpec(
        name="addresses", level="PIVOT", group="identity",
        label={"en": "Postal addresses", "fr": "Adresses postales"},
        description={
            "en": "Postal addresses declared in JSON-LD or written in the page: a street, a postcode, a town.",
            "fr": "Adresses postales déclarées en JSON-LD ou écrites dans la page : une rue, un code postal, une ville.",
        },
        fields=(("value", KEY), ("street", ""), ("city", ""), ("postal_code", ""), ("country", "")),
        value=lambda item: item.get("value") or ", ".join(filter(None, [item.get("street"), item.get("city")])),
        extract=None, filled_by="the JSON-LD pass (jsonld_structured_extract), after the categories",
        rules=LEGACY, value_doc="`value`",
    ),
    CategorySpec(
        name="linked_documents", level="LEAK", group="content",
        label={"en": "Linked documents (PDF, etc.)", "fr": "Documents liés"},
        description={
            "en": "Linked documents (PDF, DOCX, XLSX…), often carrying metadata and internal information.",
            "fr": "Documents liés (PDF, DOCX, XLSX…), portant souvent des métadonnées et des informations internes.",
        },
        fields=(("url", KEY), ("extension", "")),
        # The address when the link alone does not tell which file it is: the
        # robots.txt of ten hosts are ten documents, each with its decisions.
        value=lambda item: item.get("address") or item.get("url") or item.get("value"),
        extract="extract:_cat_linked_documents",
        rules=LEGACY, value_doc="`url`, or `address` when it is there",
        other_fields="`address` (the resolved URL, when `url` alone does not tell which file it is)",
    ),
    CategorySpec(
        name="html_comments", level="LEAK", group="content",
        label={"en": "HTML comments", "fr": "Commentaires HTML"},
        description={
            "en": "HTML comments in source. Often leak tooling, TODOs and internal notes.",
            "fr": "Commentaires HTML dans le source. Révèlent souvent l'outillage, des TODO et des notes internes.",
        },
        fields=(("comment", KEY),),
        value=lambda item: item.get("comment", "")[:200],
        extract="extract:_cat_html_comments",
        rules=LEGACY, value_doc="`comment`, first 200 characters",
        other_fields="`has_credentials`, `secret_sha8`, `full_length`, `variants_left_out` (the same comment under other dates)",
    ),
    CategorySpec(
        name="meta_info", level="BACKGROUND", group="content",
        label={"en": "Meta tags", "fr": "Balises meta"},
        description={
            "en": "Meta tags: description, author, generator, robots and Open Graph.",
            "fr": "Méta-tags : description, auteur, generator, robots et Open Graph.",
        },
        fields=(("property", ""), ("content", KEY)),
        value=lambda item: item.get("content", "")[:200],
        extract="extract:_cat_meta_info",
        rules=LEGACY, value_doc="`content`, first 200 characters",
        other_fields="`cdn_host`, `hreflang`, `full_length`",
    ),
    CategorySpec(
        name="html_titles", level="CONTEXT", group="content",
        label={"en": "HTML titles", "fr": "Titres HTML"},
        description={
            "en": "Text of the HTML <title> over time: how the title of the pages changed from one capture to the next (a new name, owner or activity).",
            "fr": "Texte de la balise HTML <title> dans le temps : l'évolution du titre des pages d'une capture à l'autre (un nouveau nom, propriétaire ou domaine d'activité).",
        },
        fields=(("property", 'title'), ("content", KEY)),
        value=lambda item: item.get("content", "")[:200],
        extract="extract:_cat_html_titles",
        rules=LEGACY, value_doc="`content`, first 200 characters",
        other_fields="`full_length`",
    ),
    CategorySpec(
        name="jwt_tokens", level="LEAK", group="sensitive",
        label={"en": "JWT tokens", "fr": "Jetons JWT"},
        description={
            "en": "JSON Web Tokens in cookies, storage or markup. Their claims often name the user, the role and the issuer.",
            "fr": "Jetons JWT dans les cookies, le stockage ou le code. Leurs revendications nomment souvent l'utilisateur, le rôle et l'émetteur.",
        },
        fields=(("token", KEY), ("claims", dict), ("sensitive_claims", list), ("source", "")),
        value=lambda item: item.get("token") or item.get("value"),
        extract=None, filled_by="finalize.process_page, on the page as downloaded",
        rules=LEGACY, value_doc="`token` (its first 50 characters, then its fingerprint)",
        other_fields="`alg`, `secret_sha8`",
    ),
    CategorySpec(
        name="directory_listings", level="LEAK", group="sensitive",
        label={"en": "Directory listings", "fr": "Dossiers listés"},
        description={
            "en": "Open directory listings (auto-index pages) that enumerate files served on the host.",
            "fr": "Listings de répertoires ouverts (pages d'auto-index) qui énumèrent les fichiers servis par l'hôte.",
        },
        fields=(("path", KEY), ("server_type", ""), ("url", "")),
        value=lambda item: item.get("path") or item.get("url") or item.get("value"),
        extract=None, filled_by="finalize.process_page, on the page as downloaded",
        rules=LEGACY, value_doc="`path`",
        other_fields="`entries` (the names listed, 500 at most), `sensitive_entries`, `variants_left_out`",
    ),
    CategorySpec(
        name="hidden_fields", level="PIVOT", group="sensitive",
        label={"en": "Hidden form fields", "fr": "Champs de formulaire cachés"},
        description={
            "en": "Hidden form inputs (CSRF tokens, workflow state, internal IDs) left in markup.",
            "fr": "Champs de formulaire cachés (jetons CSRF, état de workflow, ID internes) laissés dans le code.",
        },
        fields=(("name", ""), ("value", KEY), ("form_action", "")),
        value=lambda item: f"{item.get('name', '')}:{item.get('value', '')[:40]}",
        extract="extract:_cat_hidden_fields",
        rules=LEGACY, value_doc="`name:value`, the value cut at 40 characters",
        other_fields="`form_actions` (every form it was in, when several), `secret_sha8` (a password: the value is masked), "
                     "`full_length`, `variants_left_out`",
    ),
    CategorySpec(
        name="internal_ips", level="LEAK", group="sensitive",
        label={"en": "Internal IPs", "fr": "IP internes"},
        description={
            "en": "Private IP addresses (RFC 1918, link-local, CGNAT) left in the code: hints of the internal network.",
            "fr": "Adresses IP privées (RFC 1918, link-local, CGNAT) laissées dans le code : des indices sur le réseau interne.",
        },
        fields=(("ip", KEY), ("context", "")),
        value=lambda item: item.get("ip") or item.get("value"),
        extract="extract:_cat_internal_ips",
        rules=LEGACY, value_doc="`ip`",
        other_fields="`contexts` (every context it was read in, when several, 10 at most), `variants_left_out`, "
                     "`example` (the page only explains with it)",
    ),
    CategorySpec(
        name="adsense_ids", level="PIVOT", group="analytics",
        label={"en": "Ad IDs", "fr": "ID publicitaires"},
        description={
            "en": "AdSense publisher IDs. The same ID on several domains points to the same operator.",
            "fr": "ID d'éditeur AdSense. Un même ID sur plusieurs domaines désigne le même opérateur.",
        },
        fields=(("type", ""), ("id", KEY)),
        value=lambda item: item.get("id") or item.get("value"),
        extract="extract:_cat_adsense_ids",
        rules=LEGACY, value_doc="`id`",
        other_fields="`relationship` (`DIRECT` or `RESELLER`, as the ads.txt of the site writes it)",
    ),
    CategorySpec(
        name="verification_tags", level="PIVOT", group="analytics",
        label={"en": "Verification tags", "fr": "Balises de vérification"},
        description={
            "en": "Domain verification tokens (Google, Microsoft, Facebook…). They tie the domain to the accounts that verified it.",
            "fr": "Jetons de vérification de domaine (Google, Microsoft, Facebook…). Ils relient le domaine aux comptes qui l'ont vérifié.",
        },
        fields=(("service", ""), ("verification_id", KEY)),
        value=lambda item: item.get("verification_id") or item.get("value"),
        extract="extract:_cat_verification_tags",
        rules=LEGACY, value_doc="`verification_id`",
    ),
    CategorySpec(
        name="iframe_sources", level="CONTEXT", group="tech",
        label={"en": "Iframe sources", "fr": "Contenus intégrés (iframe)"},
        description={
            "en": "Embedded iframe sources: third-party widgets and embedded apps.",
            "fr": "Sources d'iframe intégrées : widgets tiers et applications embarquées.",
        },
        fields=(("url", KEY), ("service", ""), ("domain", "")),
        value=lambda item: item.get("url") or item.get("value"),
        extract="extract:_cat_iframe_sources",
        rules=LEGACY, value_doc="`url`",
    ),
    CategorySpec(
        name="js_urls", level="PIVOT", group="tech",
        label={"en": "JavaScript URLs", "fr": "URL JavaScript"},
        description={
            "en": "URLs written in JavaScript (API bases, internal, staging and debug paths).",
            "fr": "URL écrites dans le JavaScript (bases d'API, chemins internes, de préproduction et de débogage).",
        },
        fields=(("url", KEY), ("context", "")),
        value=lambda item: item.get("url") or item.get("value"),
        extract="extract:_cat_js_urls",
        rules=LEGACY, value_doc="`url`",
    ),
    CategorySpec(
        name="connection_strings", level="LEAK", group="sensitive",
        label={"en": "Connection strings", "fr": "Chaînes de connexion"},
        description={
            "en": "Connection strings with credentials in them (mysql://, postgres://, mongodb://, redis://, ADO.NET…).",
            "fr": "Chaînes de connexion contenant des identifiants (mysql://, postgres://, mongodb://, redis://, ADO.NET…).",
        },
        fields=(("type", ""), ("value", KEY), ("has_credentials", False)),
        value=lambda item: item.get("value"),
        extract="extract:_cat_connection_strings",
        rules=LEGACY, value_doc="`value`",
        other_fields="`sample` (`example`, `local`)",
    ),
    CategorySpec(
        name="crypto_addresses", level="PIVOT", group="sensitive",
        label={"en": "Crypto wallets", "fr": "Portefeuilles crypto"},
        description={
            "en": "Crypto wallet addresses (BTC, ETH, XMR, LTC…). On most chains (not Monero) their transactions are public, and the same address on several domains points to the same operator.",
            "fr": "Adresses de portefeuilles crypto (BTC, ETH, XMR, LTC…). Sur la plupart des chaînes (pas Monero), leurs transactions sont publiques, et une même adresse sur plusieurs domaines désigne le même opérateur.",
        },
        fields=(("type", ""), ("address", KEY), ("validated", False), ("validation_method", "")),
        value=lambda item: item.get("address") or item.get("value"),
        extract="extract:_cat_crypto_addresses",
        rules=LEGACY, value_doc="`address`",
    ),
    CategorySpec(
        name="favicons", level="PIVOT", group="tech",
        label={"en": "Favicons", "fr": "Icônes du site"},
        description={
            "en": "Addresses and hashes of the icons: the same icon on other hosts can be searched with Shodan or Censys.",
            "fr": "Adresses et empreintes des icônes : la même icône sur d'autres hôtes se cherche avec Shodan ou Censys.",
        },
        fields=(("url", KEY), ("type", ""), ("sizes", None)),
        value=lambda item: item.get("url") or item.get("value"),
        extract="extract:_cat_favicons",
        rules=LEGACY, value_doc="`url`",
        other_fields="`md5`, `sha256`, `shodan` (the 16 newest)",
    ),
    CategorySpec(
        name="outgoing_links", level="BACKGROUND", group="content",
        label={"en": "Outgoing links", "fr": "Liens sortants"},
        description={
            "en": "External domains the site links to: its relations.",
            "fr": "Domaines externes vers lesquels le site renvoie : ses relations.",
        },
        fields=(("url", KEY), ("domain", ""), ("category", ""), ("service", "")),
        value=lambda item: item.get("url") or item.get("value"),
        extract="extract:_cat_outgoing_links",
        rules=LEGACY, value_doc="`url`",
    ),
    CategorySpec(
        name="hosting", level="CONTEXT", group="tech",
        label={"en": "Hosting providers", "fr": "Hébergeurs"},
        description={
            "en": "Hosting, CDN and infrastructure providers, inferred from the headers and the static files.",
            "fr": "Hébergeur, CDN et fournisseurs d'infrastructure, déduits des en-têtes et des fichiers statiques.",
        },
        fields=(("provider", KEY), ("signal", "")),
        value=lambda item: item.get("provider") or item.get("value"),
        extract="extract:_cat_hosting",
        rules=LEGACY, value_doc="`provider`",
    ),
    CategorySpec(
        name="http_headers", level="CONTEXT", group="tech",
        label={"en": "HTTP headers", "fr": "En-têtes HTTP"},
        description={
            "en": "Original HTTP response headers kept by the Wayback Machine (Server, X-Powered-By, CSP, names of Set-Cookie…).",
            "fr": "En-têtes de réponse HTTP d'origine conservés par la Wayback Machine (Server, X-Powered-By, CSP, noms des Set-Cookie…).",
        },
        fields=(("type", ""), ("header", ""), ("value", KEY)),
        value=_value_http_headers,
        extract="extract:_cat_http_headers",
        rules=LEGACY, value_doc="`type: value`",
    ),
    CategorySpec(
        name="french_business_ids", level="PIVOT", group="identity",
        label={"en": "Company numbers (France)", "fr": "Numéros d'entreprise (FR)"},
        description={
            "en": "French company numbers (SIREN, SIRET, VAT, RCS, RNCP). They tie the site to a legal entity.",
            "fr": "Numéros d'entreprise français (SIREN, SIRET, TVA, RCS, RNCP). Ils relient le site à une entité juridique.",
        },
        fields=(("type", ""), ("value", KEY), ("raw", ""), ("validated", False)),
        value=lambda item: item.get("value"),
        extract="extract:_cat_french_business_ids",
        rules=LEGACY, value_doc="`value`",
        other_fields="`siren`, `city`, `pivot_url` (the public record of an RNCP number)",
    ),
    CategorySpec(
        name="analytics_ids", level="BACKGROUND", group="analytics",
        label={"en": "Analytics IDs", "fr": "Identifiants d'audience"},
        description={
            "en": "Measurement IDs (GA4, UA, Hotjar, Matomo, Segment…). The same ID on several domains points to the same operator.",
            "fr": "ID de mesure (GA4, UA, Hotjar, Matomo, Segment…). Un même ID sur plusieurs domaines désigne le même opérateur.",
        },
        fields=(("platform", ""), ("id_value", KEY), ("pivot_url", "")),
        value=_value_analytics_ids,
        extract="extract:_cat_analytics_ids",
        rules=LEGACY, value_doc="`platform:id_value`",
    ),
    CategorySpec(
        name="cookie_consent", level="CONTEXT", group="analytics",
        label={"en": "Cookie consent", "fr": "Bandeau cookies"},
        description={
            "en": "Account IDs of consent platforms (Cookiebot, OneTrust…). The same ID on several domains points to the same operator.",
            "fr": "ID de compte des plateformes de consentement (Cookiebot, OneTrust…). Un même ID sur plusieurs domaines désigne le même opérateur.",
        },
        fields=(("platform", KEY), ("account_id", ""), ("pivot_url", "")),
        value=_value_cookie_consent,
        extract="extract:_cat_cookie_consent",
        rules=LEGACY, value_doc="`platform:account_id`, else `platform`",
    ),
    CategorySpec(
        name="rss_feeds", level="CONTEXT", group="content",
        label={"en": "RSS feeds", "fr": "Flux RSS"},
        description={
            "en": "RSS and Atom feeds: the pace of publication, and the authors.",
            "fr": "Flux RSS et Atom : le rythme de publication, et les auteurs.",
        },
        fields=(("url", KEY), ("feed_type", ""), ("title", "")),
        value=lambda item: item.get("url") or item.get("value"),
        extract="extract:_cat_rss_feeds",
        rules=LEGACY, value_doc="`url`",
    ),
    CategorySpec(
        name="github_repos", level="PIVOT", group="identity",
        label={"en": "GitHub repositories", "fr": "Dépôts GitHub"},
        description={
            "en": "GitHub repositories and users referenced in the pages.",
            "fr": "Dépôts et utilisateurs GitHub cités dans les pages.",
        },
        fields=(("owner", ""), ("repo", ""), ("raw_url", ""), ("pivot_url", KEY)),
        value=_value_github_repos,
        extract="extract:_cat_github_repos",
        rules=LEGACY, value_doc="`pivot_url`, else `owner/repo`",
    ),
    CategorySpec(
        name="sitemaps_and_robots", level="PIVOT", group="content",
        label={"en": "Sitemaps & robots", "fr": "Sitemap et robots.txt"},
        description={
            "en": "sitemap.xml, robots.txt and .well-known files: the structure of the site, and paths no link shows.",
            "fr": "Fichiers sitemap.xml, robots.txt et .well-known : la structure du site, et des chemins qu'aucun lien ne montre.",
        },
        fields=(("url", KEY), ("kind", "")),
        value=lambda item: item.get("url") or item.get("value"),
        extract="extract:_cat_sitemaps_and_robots",
        rules=LEGACY, value_doc="`url`",
        other_fields="`expires` (the last day a security.txt read said it held to), "
                     "`sellers` (the records of an ads.txt read, in its longest version)",
    ),
    CategorySpec(
        name="pgp_keys", level="LEAK", group="sensitive",
        label={"en": "PGP keys", "fr": "Clés PGP"},
        description={
            "en": "PGP public keys, fingerprints, key IDs and Keybase names.",
            "fr": "Clés publiques PGP, empreintes, ID de clé et noms Keybase.",
        },
        fields=(("kind", ""), ("identifier", KEY), ("pivot_url", "")),
        value=lambda item: item.get("identifier") or item.get("pivot_url") or item.get("value"),
        extract="extract:_cat_pgp_keys",
        rules=LEGACY, value_doc="`identifier`, else `pivot_url`",
        other_fields="`armor`, `key_id`, `cited` (only a file another host serves to every site gives it)",
    ),
    CategorySpec(
        name="bug_bounty_programs", level="PIVOT", group="content",
        label={"en": "Bug bounty programs", "fr": "Signalement de failles"},
        description={
            "en": "Bug bounty and disclosure programs (HackerOne, Bugcrowd, security.txt): the security contacts of the site.",
            "fr": "Programmes de bug bounty et de divulgation (HackerOne, Bugcrowd, security.txt) : les contacts sécurité du site.",
        },
        fields=(("platform", ""), ("handle", ""), ("pivot_url", "")),
        value=lambda item: item.get("pivot_url") or f"{item.get('platform','')}/{item.get('handle','')}",
        extract="extract:_cat_bug_bounty_programs",
        rules=LEGACY, value_doc="`pivot_url`, else `platform/handle`",
        other_fields=_CITED,
    ),
    CategorySpec(
        name="captcha_providers", level="PIVOT", group="tech",
        label={"en": "Captcha providers", "fr": "Fournisseurs de captcha"},
        description={
            "en": "CAPTCHA providers and site keys (reCAPTCHA, hCaptcha, Turnstile, Arkose/FunCaptcha, GeeTest, AWS WAF, Friendly Captcha).",
            "fr": "Fournisseurs de CAPTCHA et clés de site (reCAPTCHA, hCaptcha, Turnstile, Arkose/FunCaptcha, GeeTest, AWS WAF, Friendly Captcha).",
        },
        fields=(("provider", ""), ("sitekey", ""), ("pivot_url", "")),
        value=_value_captcha_providers,
        extract="extract:_cat_captcha_providers",
        rules=LEGACY, value_doc="`provider:sitekey`, else `provider`",
        other_fields=_CITED,
    ),
    CategorySpec(
        name="status_pages", level="CONTEXT", group="tech",
        label={"en": "Status pages", "fr": "Pages de statut"},
        description={
            "en": "Hosted status pages (statuspage.io, instatus…): the infrastructure, and the history of incidents.",
            "fr": "Pages de statut hébergées (statuspage.io, instatus…) : l'infrastructure, et l'historique des incidents.",
        },
        fields=(("provider", ""), ("slug", ""), ("pivot_url", "")),
        value=lambda item: item.get("pivot_url") or item.get("slug") or item.get("value"),
        extract="extract:_cat_status_pages",
        rules=LEGACY, value_doc="`pivot_url`, else `slug`",
        other_fields=_CITED,
    ),
    CategorySpec(
        name="job_boards", level="PIVOT", group="content",
        label={"en": "Job boards", "fr": "Sites d'emploi"},
        description={
            "en": "Recruitment platforms (Greenhouse, Lever, Ashby…), with the name the company has in their addresses.",
            "fr": "Plateformes de recrutement (Greenhouse, Lever, Ashby…), avec le nom de l'entreprise dans leurs adresses.",
        },
        fields=(("platform", ""), ("slug", ""), ("pivot_url", "")),
        value=lambda item: item.get("pivot_url") or f"{item.get('platform','')}/{item.get('slug','')}",
        extract="extract:_cat_job_boards",
        rules=LEGACY, value_doc="`pivot_url`, else `platform/slug`",
        other_fields=_CITED,
    ),
    CategorySpec(
        name="auth_providers", level="PIVOT", group="identity",
        label={"en": "Auth providers", "fr": "Fournisseurs d'authentification"},
        description={
            "en": "Identity providers (Auth0, Okta, Cognito, Keycloak…), with the name of the customer account in their addresses.",
            "fr": "Fournisseurs d'identité (Auth0, Okta, Cognito, Keycloak…), avec le nom du compte client dans leurs adresses.",
        },
        fields=(("platform", ""), ("tenant", ""), ("pivot_url", "")),
        # A report saved before kept a console address in pivot_url.
        value=lambda item: item.get("pivot_url") or "/".join(filter(None, (item.get("platform", ""), item.get("tenant", "")))),
        extract="extract:_cat_auth_providers",
        rules=LEGACY, value_doc="`pivot_url`, else `platform/tenant`",
        other_fields="`host` (of the tenant, when the page writes it: acme.eu.auth0.com)",
    ),
    CategorySpec(
        name="support_chat", level="PIVOT", group="analytics",
        label={"en": "Chat & support widgets", "fr": "Chat et support"},
        description={
            "en": "Live chat and helpdesk widgets (Intercom, Crisp, Tawk.to, Drift, Zendesk…) and their account ID. The same ID on several domains points to the same operator.",
            "fr": "Widgets de chat et d'assistance (Intercom, Crisp, Tawk.to, Drift, Zendesk…) et leur ID de compte. Un même ID sur plusieurs domaines désigne le même opérateur.",
        },
        fields=(("vendor", ""), ("tenant_id", ""), ("pivot_url", "")),
        value=_value_support_chat,
        extract="extract:_cat_support_chat",
        rules=LEGACY, value_doc="`vendor:tenant_id`, else `vendor`",
        other_fields="`label`, " + _CITED,
    ),
    CategorySpec(
        name="email_marketing", level="PIVOT", group="analytics",
        label={"en": "Marketing & CRM", "fr": "Marketing et CRM"},
        description={
            "en": "Marketing automation and CRM embeds (Mailchimp, HubSpot, Marketo, Klaviyo, Pardot…) and their account ID. The same ID on several domains points to the same account.",
            "fr": "Intégrations de marketing automatisé et de CRM (Mailchimp, HubSpot, Marketo, Klaviyo, Pardot…) et leur ID de compte. Un même ID sur plusieurs domaines désigne le même compte.",
        },
        fields=(("platform", ""), ("account_id", ""), ("pivot_url", "")),
        value=_value_email_marketing,
        extract="extract:_cat_email_marketing",
        rules=LEGACY, value_doc="`platform:account_id`, else `platform`",
        other_fields="`label`, " + _CITED,
    ),
    CategorySpec(
        name="payment_processors", level="PIVOT", group="tech",
        label={"en": "Payment & commerce", "fr": "Paiement et commerce"},
        description={
            "en": "Payment solutions and merchant IDs (Shopify store, PayPal button, Paddle vendor, Gumroad, Snipcart…). The same ID elsewhere points to the same seller.",
            "fr": "Solutions de paiement et ID marchands (boutique Shopify, bouton PayPal, vendeur Paddle, Gumroad, Snipcart…). Le même ID ailleurs désigne le même vendeur.",
        },
        fields=(("processor", ""), ("merchant_id", ""), ("pivot_url", "")),
        value=_value_payment_processors,
        extract="extract:_cat_payment_processors",
        rules=LEGACY, value_doc="`processor:merchant_id`, else `processor`",
        other_fields="`label`, " + _CITED,
    ),
    CategorySpec(
        name="mobile_apps", level="PIVOT", group="identity",
        label={"en": "Mobile apps", "fr": "Applications mobiles"},
        description={
            "en": "iOS and Android apps linked by app banners, App Links tags and store links.",
            "fr": "Applications iOS et Android liées par les bannières d'application, les balises App Links et les liens vers les magasins.",
        },
        fields=(("store", ""), ("app_id", ""), ("pivot_url", "")),
        value=lambda item: item.get("pivot_url") or f"{item.get('store','')}:{item.get('app_id','')}",
        extract="extract:_cat_mobile_apps",
        rules=LEGACY, value_doc="`pivot_url`, else `store:app_id`",
        other_fields="`kind` (`developer` when the identifier is that of a publisher, not of an app)",
    ),
    CategorySpec(
        name="cdn_accounts", level="PIVOT", group="tech",
        label={"en": "Media & content CDNs", "fr": "Hébergement de médias"},
        description={
            "en": "Account IDs of media, content and search services in the addresses of resources (Cloudinary cloud, Contentful space, Sanity project, Algolia app, imgix…). The same ID on several domains points to the same operator.",
            "fr": "ID de comptes de services de médias, de contenu et de recherche dans les adresses des ressources (cloud Cloudinary, espace Contentful, projet Sanity, application Algolia, imgix…). Un même ID sur plusieurs domaines désigne le même opérateur.",
        },
        fields=(("vendor", ""), ("account_id", ""), ("pivot_url", "")),
        value=_value_cdn_accounts,
        extract="extract:_cat_cdn_accounts",
        rules=LEGACY, value_doc="`vendor:account_id`, else `vendor`",
        other_fields="`label`",
    ),
)
