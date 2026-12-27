"""All regex patterns and constants used by the extractor."""
from __future__ import annotations

import re

# ---------------------------------------------------------------------------
# Core patterns
# ---------------------------------------------------------------------------

# The lookahead caps how far each start position scans for the '@' (64 is the
# RFC 5321 local-part limit). Unbounded, a long '@'-less run such as a minified
# SVG path was rescanned from every word boundary: quadratic, seconds per page.
EMAIL_RE = re.compile(
    r"\b(?=[A-Za-z0-9._%+\-]{1,64}@)"
    r"[A-Za-z0-9._%+\-]{1,64}@[A-Za-z0-9.\-]{1,253}\.[A-Za-z]{2,63}\b"
)

# Cloudflare email protection: the email is XOR'd with the first byte of
# the hex blob. Seen everywhere WP/Drupal + Cloudflare are combined.
# Also with single quotes, and the link form Cloudflare writes into the href.
CF_EMAIL_RE = re.compile(
    r"""data-cfemail\s*=\s*["']([0-9a-fA-F]{8,})["']|/cdn-cgi/l/email-protection#([0-9a-fA-F]{8,})"""
)
# An "@" or a "." written as an escape: mailto:jean%40example.fr,
# {"email": "jean\u0040example.fr"}, "jean\x40example.fr".
EMAIL_ESCAPED_AT_RE = re.compile(r"%40|\\u0040|\\x40", re.IGNORECASE)

# Textual obfuscation: foo [at] bar [dot] com, name(at)x(dot)y, etc.
# Kept strict so prose like "click [at] the [dot] below" is only recognised
# as an email when the reassembled string re-matches EMAIL_RE.
# The lookbehind lets a match start only where a run of local-part characters
# starts. Without it a long run with no "[at]" after it (a hex dump, a minified
# SVG path) was read again from each of its characters: quadratic.
EMAIL_OBFUSCATED_AT_RE = re.compile(
    r"(?<![A-Za-z0-9._%+\-])"
    r"([A-Za-z0-9._%+\-]{2,})\s*[\[\(\{]\s*(?:at|@)\s*[\]\)\}]\s*"
    r"([A-Za-z0-9.\-]+?)\s*[\[\(\{]\s*(?:dot|\.)\s*[\]\)\}]\s*"
    r"([A-Za-z]{2,})",
    re.IGNORECASE,
)

# The one piece of the pattern above no match can do without, "[at]" in its
# spellings: it is looked for first, and most pages have none.
EMAIL_OBFUSCATION_MARK_RE = re.compile(r"[\[\(\{]\s*(?:at|@)\s*[\]\)\}]", re.IGNORECASE)

# JS-concatenation obfuscation: var e = "foo" + "@" + "bar.com".
EMAIL_JS_CONCAT_RE = re.compile(
    r'"([A-Za-z0-9._%+\-]+)"\s*\+\s*"@"\s*\+\s*"([A-Za-z0-9.\-]+\.[A-Za-z]{2,})"'
)

# After the first group, branches 2 and 3 used to read (?:[\s\-.]?\d{2,4})+:
# with the separator optional, an unbroken digit run could be cut into 2-4
# digit chunks in exponentially many ways, and the engine tried them all
# before the trailing lookahead could reject it (minutes for 60 digits and a
# period). _RUNS matches exactly the same strings, runs of 2+ digits joined by
# single separators, at least two chunks in all, but takes each run whole
# (possessive), so there is only one way to read it. Bounding the repeat
# instead was tried and rejected: it cut long digit runs into pieces short
# enough to pass the 7-15 digit filter downstream, i.e. new false positives.
_RUNS = (
    r"(?:\d{4,}+(?:[\s\-.]\d{2,}+)*"
    r"|\d{2,3}+(?:[\s\-.]\d{2,}+)+)"
)

PHONE_RE = re.compile(
    r"(?<![.\d/@])"
    r"(?:"
    # Branch 1: international + prefix, e.g. +33 1 42 68 53 00, +1-800-555-1234
    r"\+\d{1,3}[\s\-.]?\(?\d{1,4}\)?(?:[\s\-.]?\d{2,5}){1,4}"
    r"|"
    # Branch 2: parens area code, e.g. (800) 555-1234
    r"\(\d{2,4}\)[\s\-.]?" + _RUNS +
    r"|"
    # Branch 3: separated groups (≥2 separators), e.g. 01 42 68 53 00
    r"\d{2,4}[\s\-.]" + _RUNS +
    r")"
    # A decimal goes on after its point; a sentence does not, and "+1 (646)
    # 555-0177." was cut to the group before the last.
    r"(?!\d|\.\d)"
)

# A GA4 measurement id holds a digit; one of letters only (a few do) is read
# after a quote or "=": "G-TECHNOLOGY" in a text is a word.
GA4_ID = r"\bG-(?=[A-Z]{0,9}\d)[A-Z0-9]{10}\b|(?<=[\"'=])G-[A-Z]{10}\b"

# Bounded on both sides, with the same bounds as analytics_ids_extract: the
# two read the same identifiers and their results are merged by value. With
# no right bound here, UA-1234567-123 was cut to UA-1234567-12 (another
# property) and listed next to the whole one; GTM-ABCDEFGHI and a 9-digit
# Hotjar id the same way.
TRACKER_PATTERNS = {
    "GA_Universal": re.compile(r"\bUA-\d{4,10}-\d{1,4}\b"),
    # GA4 measurement IDs are always exactly 10 base36 chars after the
    # "G-" prefix. The looser `{8,12}` legacy bound let neighbouring noise
    # (e.g. `G-12345678` from any 8-digit "G-" prefixed string) through
    # while disagreeing with the dedicated extractor in analytics_ids.py.
    "GA4": re.compile(GA4_ID),
    "GTM": re.compile(r"\bGTM-[A-Z0-9]{4,9}\b"),
    "Google_Ads": re.compile(r"\bAW-\d{9,12}"),
    # The arguments are read up to the next "fbq(" at most: "fbq(" repeated
    # with no ")" used to be rescanned to the end of the page from each one.
    # And the <noscript> image of the same pixel, its id after facebook.com/tr.
    "Meta_Pixel": re.compile(r"fbq\((?:(?!fbq\()[^)])*[\"'](\d{14,16})[\"']"
                             r"|facebook\.com/tr/?\?(?:[^\"'\s<>&;#]{0,200}&(?:amp;)?){0,12}id=(\d{14,17})\b"),
    # Hotjar site IDs are 5 to 9 digits; a longer run is something else, not
    # cut to its first digits.
    "Hotjar": re.compile(r"hjid[:=\s]*[\"']?(\d{5,9})(?!\d)"),
    "Mixpanel": re.compile(r"mixpanel\.init\([\"']([a-f0-9]{32})[\"']"),
    "Yandex_Metrica": re.compile(r"ym\((\d{7,10})\s*,"),
    # Advertising and conversion pixels (audit 05, CAT-11: a family of this
    # category rather than one of their own). Each needs the vendor's
    # function name or host; an id passed as a variable is not read.
    "TikTok_Pixel": re.compile(
        r"ttq\.load\(\s{0,3}['\"]([A-Z0-9]{18,24})['\"]"
        r"|analytics\.tiktok\.com/i18n/pixel/(?:events|sdk)\.js\?sdkid=([A-Z0-9]{18,24})"),
    "LinkedIn_Insight": re.compile(
        r"_linkedin_(?:data_)?partner_id\s{0,3}=\s{0,3}['\"]?(\d{4,9})"
        r"|_linkedin_data_partner_ids\.push\(\s{0,3}['\"]?(\d{4,9})"
        r"|(?:px|dc)\.ads\.linkedin\.com/collect/?\?(?:[^\"'\s<>&;#]{0,200}&(?:amp;)?){0,12}pid=(\d{4,9})"),
    "Twitter_Pixel": re.compile(
        r"twq\(\s{0,3}['\"](?:init|config)['\"]\s{0,3},\s{0,3}['\"]([a-z0-9]{5,10})['\"]"
        r"|(?:analytics\.twitter\.com|t\.co)/i/adsct\?(?:[^\"'\s<>&;#]{0,200}&(?:amp;)?){0,12}txn_id=([a-z0-9]{5,10})"),
    "Pinterest_Tag": re.compile(
        r"pintrk\(\s{0,3}['\"]load['\"]\s{0,3},\s{0,3}['\"](\d{13})['\"]"
        r"|ct\.pinterest\.com/v3/\?(?:[^\"'\s<>&;#]{0,200}&(?:amp;)?){0,12}tid=(\d{13})"),
    "Bing_UET": re.compile(
        r"bat\.bing\.com/action/0\?(?:[^\"'\s<>&;#]{0,200}&(?:amp;)?){0,12}ti=(\d{6,9})"
        r"|bat\.bing\.com/bat\.js[^<]{0,800}?\bti\s{0,3}:\s{0,3}['\"](\d{6,9})['\"]"
        r"|\bti\s{0,3}:\s{0,3}['\"](\d{6,9})['\"][^<]{0,800}?bat\.bing\.com/bat\.js"),
    "Criteo": re.compile(
        r"criteo_q\.push\([^)]{0,300}?account\s{0,3}:\s{0,3}['\"]?(\d{3,7})"
        r"|\.criteo\.(?:net|com)/js/ld/ld\.js\?a=(\d{3,7})"),
    "Snap_Pixel": re.compile(
        r"snaptr\(\s{0,3}['\"]init['\"]\s{0,3},\s{0,3}['\"]([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})['\"]"),
    "Reddit_Pixel": re.compile(r"rdt\(\s{0,3}['\"]init['\"]\s{0,3},\s{0,3}['\"]((?:t2|a2)_[a-z0-9]{4,14})['\"]"),
    "Quora_Pixel": re.compile(
        r"qp\(\s{0,3}['\"]init['\"]\s{0,3},\s{0,3}['\"]([0-9a-f]{32})['\"]|q\.quora\.com/_/ad/([0-9a-f]{32})/pixel"),
    "Clarity": re.compile(
        r"clarity\.ms/tag/([a-z0-9]{8,12})\b"
        r"|[\"']clarity[\"']\s{0,3},\s{0,3}[\"']script[\"']\s{0,3},\s{0,3}[\"']([a-z0-9]{8,12})[\"']"),
    "Floodlight": re.compile(
        r"fls\.doubleclick\.net/activityi;src=(\d{5,10});"
        r"|gtag\(\s{0,3}['\"]config['\"]\s{0,3},\s{0,3}['\"](DC-\d{6,10})['\"]"),
    "Taboola_Pixel": re.compile(r"cdn\.taboola\.com/libtrc/unip/(\d{6,8})/tfa\.js"),
    "AdRoll": re.compile(r"adroll_adv_id\s{0,3}=\s{0,3}['\"]([A-Z0-9]{22})['\"]"),
    "TradeDesk": re.compile(r"insight\.adsrvr\.org/track/(?:pxl|up|evnt)/?\?(?:[^\"'\s<>&;#]{0,200}&(?:amp;)?){0,12}adv=([a-z0-9]{6,8})"),
    "VK_Pixel": re.compile(r"\b(VK-RTRG-\d{4,8}-[A-Za-z0-9]{4,8})\b"),
    # Audience counters and sharing widgets of before 2015, by the variable of
    # their snippet or the host it loads from. Xiti and StatCounter number a
    # site; the others name an account (Chartbeat, Quantcast, AddThis) or a
    # forum (Disqus).
    "Xiti": re.compile(
        r"\bxtsite\s{0,3}=\s{0,3}['\"]?(\d{3,8})(?!\d)"
        r"|hit\.xiti\?(?:[^\"'\s<>&;#]{0,200}&(?:amp;)?){0,12}s=(\d{3,8})(?!\d)"),
    "StatCounter": re.compile(
        r"\bsc_project\s{0,3}=\s{0,3}['\"]?(\d{3,9})(?!\d)"
        r"|(?<![\w.\-])c\d{0,2}\.statcounter\.com/(\d{3,9})/"),
    "Chartbeat": re.compile(
        r"_sf_async_config(?:\s{0,3}=\s{0,3}\{(?:[^}]{0,300}?[^\w}])?uid['\"]?\s{0,3}:|\.uid\s{0,3}=)\s{0,3}['\"]?(\d{3,7})(?!\d)"),
    "Quantcast": re.compile(r"\b_?qacct['\"]?\s{0,3}[:=]\s{0,3}['\"](p-[A-Za-z0-9_\-]{10,16})['\"]"),
    "AddThis": re.compile(
        r"addthis_widget\.js[#?](?:[^\"'\s<>&;#]{0,200}&(?:amp;)?){0,12}pubid=(ra-[0-9a-f]{16})(?![0-9a-f])"
        r"|addthis_config\s{0,3}=\s{0,3}\{(?:[^}]{0,300}?[^\w}])?pubid['\"]?\s{0,3}:\s{0,3}['\"](ra-[0-9a-f]{16})['\"]"
        r"|\baddthis_pub\s{0,3}=\s{0,3}['\"]([A-Za-z0-9_.\-]{3,40})['\"]"),
    "Disqus": re.compile(
        r"\bdisqus_shortname\s{0,3}=\s{0,3}['\"]([A-Za-z0-9\-]{2,64})['\"]"
        r"|(?<![\w.\-])([a-z0-9][a-z0-9\-]{1,63})\.disqus\.com/(?:embed|count)\.js"),
}

# Every host is guarded with (?<![A-Za-z0-9]) so a look-alike domain glued to
# the left (notlinkedin.com, mytwitter.com, evilgithub.com) can't match, while
# a real subdomain (www.twitter.com, preceded by '.') still does.
SOCIAL_PATTERNS = {
    "twitter": re.compile(r"(?<![A-Za-z0-9])twitter\.com/(?!share|intent)([A-Za-z0-9_]{1,50})"),
    "x": re.compile(r"(?<![A-Za-z0-9])x\.com/(?!share|intent)([A-Za-z0-9_]{1,50})"),
    "linkedin": re.compile(
        r"(?<![A-Za-z0-9])linkedin\.com/(?:in|company|school|edu|org|pub|profile)/([A-Za-z0-9_\-%.]{1,100})"
    ),
    # Accept both facebook.com and the fb.com shortener; the URL is normalised
    # to facebook.com downstream. Excludes share/dialog/plugin/pixel endpoints.
    # A page without a chosen name is Name-Words-Id, accents included, and
    # pg/<page>/photos is the page.
    "facebook": re.compile(
        r"(?<![A-Za-z0-9])(?:facebook|fb)\.com/(?!sharer|share|dialog|plugins|tr[/?])(?:pg/)?([\w.%\-]{1,100})"
    ),
    "instagram": re.compile(r"(?<![A-Za-z0-9])instagram\.com/([A-Za-z0-9_.]{1,100})"),
    "telegram": re.compile(r"(?<![A-Za-z0-9])t\.me/(?!joinchat)([A-Za-z0-9_]{3,50})"),
    "youtube": re.compile(
        r"(?<![A-Za-z0-9])youtube\.com/(?:channel/|@|user/|c/)([A-Za-z0-9_.\-]{1,100})"
    ),
    "pinterest": re.compile(
        r"(?<![A-Za-z0-9])pinterest\.com/(?!pin/|search/|categories/|ideas/|today/)([A-Za-z0-9_\-]{2,60})"
    ),
    "github": re.compile(r"(?<![A-Za-z0-9])github\.com/([A-Za-z0-9_\-]{1,100})"),
    "tiktok": re.compile(r"(?<![A-Za-z0-9])tiktok\.com/@([A-Za-z0-9_.]{1,50})"),
    "snapchat": re.compile(r"(?<![A-Za-z0-9])snapchat\.com/add/([A-Za-z0-9_.]{1,50})"),
    # Discord server invite codes. `discord.gg/<code>` is the short form,
    # `discord.com/invite/<code>` the long form. Both pivot to a server
    # community that often reveals operator team / followers.
    "discord": re.compile(
        r"(?<![A-Za-z0-9])discord(?:\.gg|\.com/invite)/([A-Za-z0-9\-]{2,32})"
    ),
    # The networks below are read on the hosts written in their pattern and on
    # no other: docs.gitlab.com or about.gitlab.com show no account. Google+
    # by the number of the account only: a +Name page is renamed at will, and
    # /share, /communities/ are no account.
    "google_plus": re.compile(r"(?<![A-Za-z0-9.\-])plus\.google\.com/(?:u/\d/)?(\d{21})(?!\d)"),
    # The same Google account seen as a contributor of Google Maps: most often
    # a customer who left a review. Read only with the personal-data
    # categories (extract.py, _PERSONAL_PLATFORMS).
    "google_maps": re.compile(
        r"(?<![A-Za-z0-9.\-])(?:www\.)?google\.(?:com?\.)?[a-z]{2,3}/maps/contrib/(\d{21})(?!\d)"
    ),
    # The page of a company: a profile on Viadeo or Xing carries a name.
    "viadeo": re.compile(
        r"(?<![A-Za-z0-9.\-])(?:(?:www|[a-z]{2})\.)?viadeo\.com/(?:[a-z]{2}/)?company/([A-Za-z0-9_.%\-]{2,100})"
    ),
    "xing": re.compile(r"(?<![A-Za-z0-9.\-])(?:www\.)?xing\.com/companies/([A-Za-z0-9_.%\-]{2,100})"),
    # The NSID of an account, not one of its photos: a photo is linked to
    # credit its author. An account next to a licence is that author too
    # (extract.py, _LICENCE_RE).
    "flickr": re.compile(
        r"(?<![A-Za-z0-9.\-])(?:(?:www|m|secure)\.)?flickr\.com/(?:photos|people)/(\d{4,12}@N\d{2})(?!\d|/\d)"
    ),
    "gitlab": re.compile(r"(?<![A-Za-z0-9.\-])(?:www\.)?gitlab\.com/([A-Za-z0-9_][A-Za-z0-9_.\-]{0,99})"),
    "bitbucket": re.compile(r"(?<![A-Za-z0-9.\-])(?:www\.)?bitbucket\.org/([A-Za-z0-9_][A-Za-z0-9_.\-]{0,99})"),
    # A user (~name) or an organisation (org/name), on npmjs.org until 2015. A
    # package (/package/) is a library, whoever wrote it.
    "npm": re.compile(
        r"(?<![A-Za-z0-9.\-])(?:www\.)?npmjs\.(?:com|org)/(?:~|org/)([A-Za-z0-9][A-Za-z0-9_.\-]{0,99})"
    ),
    # The page of a user (/u/) or of a repository (/r/<namespace>/<name>), on
    # registry.hub.docker.com until 2015. The official images are under /_/.
    "docker": re.compile(r"(?<![A-Za-z0-9.\-])(?:registry\.)?hub\.docker\.com/[ur]/([a-z0-9][a-z0-9_.\-]{1,99})"),
    # A handle is a domain name; did:plc: names the account whatever its handle.
    "bluesky": re.compile(
        r"(?<![A-Za-z0-9.\-])bsky\.app/profile/(did:plc:[a-z2-7]{24}"
        r"|[A-Za-z0-9][A-Za-z0-9\-]{0,62}(?:\.[A-Za-z0-9][A-Za-z0-9\-]{0,62}){1,8})"
    ),
}

# --- Left edge of a hostname label -----------------------------------------
#
# "\b[a-z0-9-]+\.vendor\.com" is quadratic on "a-a-a-...": every hyphen is a
# word boundary, so the label is read to its end from each of them. These two
# fragments replace that leading \b. They let a match start only where the run
# of label characters starts, then step to the place \b would have picked:
# the run's first word boundary. Same matches, each run read at most twice.
#
# LABEL_EDGE goes before "[a-z0-9-]+", LABEL_EDGE_ALNUM before
# "[a-z0-9][a-z0-9-]*" (a label that must open on a letter or digit). The match
# may now begin on the skipped characters, so read the label from a group, or
# only test for a match; do not use group(0).
LABEL_EDGE = r"(?<![a-z0-9\-])(?:-++|[a-z0-9]++)??\b"
LABEL_EDGE_ALNUM = r"(?<![a-z0-9\-])(?:-++|[a-z0-9]++-++)??\b"

# --- Cloud Buckets ---

# S3 in two shapes, both anchored on amazonaws.com so a stray ".s3-" label on
# an unrelated host is not mistaken for a bucket:
#   virtual-hosted: <bucket>.s3[.-]<region>.amazonaws.com/...
#   path-style:     s3[.-]<region>.amazonaws.com/<bucket>...
# Region labels are matched unambiguously (each `.`/`-` separator is followed by
# a `[a-z0-9]`-led label) so a run of dashes can't be split many ways: the old
# `(?:[.\-][a-z0-9\-]+)*` overlapped separator and body and backtracked
# exponentially (a ~50-char archived string could freeze the extraction worker).
# The host must start where a name starts: BUCKET_NAME.s3.amazonaws.com (a
# documentation placeholder) used to give the bucket "name", and the
# path-style branch could start inside a virtual-hosted name.
S3_RE = re.compile(
    r"(?<![a-z0-9_.\-])"
    r"(?:[a-z0-9][a-z0-9.\-]{0,62}\.s3(?:[.\-][a-z0-9]+(?:-[a-z0-9]+)*){0,4}\.amazonaws\.com"
    r"|s3(?:[.\-][a-z0-9]+(?:-[a-z0-9]+)*){0,4}\.amazonaws\.com/[a-z0-9._\-]+)"
    r"[^\s\"'<>`]*",
    re.IGNORECASE,
)
# Google Cloud Storage, virtual-hosted (<bucket>.storage.googleapis.com) or
# path-style (storage.googleapis.com/<bucket>, storage.cloud.google.com),
# with the object path kept as for S3. Only the path style was known, so
# acme.storage.googleapis.com/a.png gave the bucket "a.png", and
# firebasestorage.googleapis.com/v0/... the bucket "v0".
GCS_RE = re.compile(
    r"(?<![a-z0-9_.\-])"
    r"(?:[a-z0-9][a-z0-9._\-]{1,62}\.storage\.googleapis\.com"
    r"|storage\.(?:googleapis|cloud\.google)\.com/[a-z0-9][a-z0-9._\-]{1,62})"
    r"[^\s\"'<>`]*",
    re.IGNORECASE,
)
# Firebase Storage: the bucket is the path segment after /v0/b/.
FIREBASE_STORAGE_RE = re.compile(
    r"(?<![a-z0-9_.\-])firebasestorage\.googleapis\.com/v0/b/[a-z0-9][a-z0-9._\-]{1,100}[^\s\"'<>`]*",
    re.IGNORECASE,
)
# Both start on the first character of the host (the lookbehind), not on each
# of its characters in turn: a long run of letters and digits with no bucket
# host at its end was otherwise rescanned from every position.
AZURE_RE = re.compile(r"(?<![a-z0-9])[a-z0-9]+\.blob\.core\.windows\.net[^\s\"'<>`]*", re.IGNORECASE)
DO_SPACES_RE = re.compile(r"(?<![a-z0-9.\-])[a-z0-9.\-]+\.digitaloceanspaces\.com[^\s\"'<>`]*", re.IGNORECASE)

# None reads past a backtick: a template literal of a script ends there, and
# what follows it is code (another string, a password).
CLOUD_BUCKET_PATTERNS = (S3_RE, GCS_RE, AZURE_RE, DO_SPACES_RE, FIREBASE_STORAGE_RE)

# --- API Keys / Secrets ---

# AWS access keys: all documented prefixes per AWS IAM guide.
# AKIA = long-term user, ASIA = temp STS, AIDA/AROA = IAM IDs (lower OSINT
# value but we want parity), ABIA/ACCA/AGPA/AIPA/ANPA/ANVA/ASCA = misc.
AWS_KEY_RE = re.compile(r"\b(?:AKIA|ASIA|ABIA|ACCA|AGPA|AIDA|AIPA|ANPA|ANVA|AROA|ASCA)[0-9A-Z]{16}\b")
GOOGLE_API_RE = re.compile(r"(?<![A-Za-z0-9_\-])AIza[0-9A-Za-z_\-]{35}(?![A-Za-z0-9_\-])")
# Google OAuth client IDs are high-value: appear in archived web apps.
GOOGLE_OAUTH_CLIENT_RE = re.compile(r"\b\d{9,}-[a-z0-9]{32}\.apps\.googleusercontent\.com\b")
# Stripe: sk_/pk_/rk_ (restricted) × test/live. 24+ body chars.
STRIPE_RE = re.compile(r"\b(?:sk|pk|rk)_(?:test|live)_[0-9a-zA-Z]{24,}\b")
# Anchored both sides: a bare `key-<32>` token, not the tail of
# `cache-key-<md5>` / `data-key-<hash>` (md5 is exactly 32 chars, so those
# fragments otherwise read as a leaked Mailgun key and surface in LEAK).
MAILGUN_RE = re.compile(r"(?<![A-Za-z0-9\-])key-[0-9a-zA-Z]{32}\b")
# Twilio Account SID (AC…) and API Key SID (SK…). hex.
TWILIO_RE = re.compile(r"\b(?:AC|SK)[0-9a-fA-F]{32}\b")
SENDGRID_RE = re.compile(r"SG\.[0-9A-Za-z_\-]{22}\.[0-9A-Za-z_\-]{43}")
# Slack: hooks + bot/user/app tokens. xoxb-/xoxp-/xoxa-/xoxr-/xoxs-…
SLACK_WEBHOOK_RE = re.compile(r"hooks\.slack\.com/services/T[A-Z0-9]+/B[A-Z0-9]+/[a-zA-Z0-9]+")
# Bot tokens: xoxb-<team>-<bot>-<24 alnum>; user tokens add a fourth number
# and a 32-hex tail. No length was required: "Tokens start with
# xoxb-1234-5678-abcd" in a guide ranked as a leaked key. Refresh tokens
# (xoxe) are long and opaque.
SLACK_TOKEN_RE = re.compile(
    r"\bxox[bpoasr]-\d{6,15}-\d{6,15}-(?:[A-Za-z0-9]{20,}|\d{6,15}-[a-f0-9]{20,})\b"
    r"|\bxoxe(?:\.xox[bp])?-\d-[A-Za-z0-9]{100,}\b"
)
# App-level token: xapp-<n>-<app id>-<number>-<64 hex>.
SLACK_APP_TOKEN_RE = re.compile(r"\bxapp-\d-[A-Z0-9]{8,14}-\d{8,16}-[a-f0-9]{32,}\b")
# GitHub: classic (gh[pousr]_) + fine-grained (github_pat_…). Fine-grained
# tokens are exactly 82 chars of [A-Za-z0-9_] after the prefix.
GITHUB_TOKEN_RE = re.compile(r"\bgh[pousr]_[A-Za-z0-9_]{36,}\b|\bgithub_pat_[A-Za-z0-9_]{82}\b")

# OpenAI: legacy `sk-` + 48 alnum chars, plus modern project / service-
# account / admin keys (`sk-proj-`, `sk-svcacct-`, `sk-admin-`) which are
# 100+ chars of [A-Za-z0-9_-]. Anchored on prefix so we don't collide
# with Stripe (uses `sk_` underscore) or random 48-char identifiers.
OPENAI_RE = re.compile(
    r"\bsk-(?:proj|svcacct|admin)-[A-Za-z0-9_\-]{20,}\b"
    r"|\bsk-[A-Za-z0-9]{48}\b"
)

# Anthropic: api / session keys are `sk-ant-api01-`, `sk-ant-sid01-`, …
# (numeric version suffix). Body is base64-url-safe, 93+ chars.
ANTHROPIC_RE = re.compile(
    r"\bsk-ant-(?:api|sid|skey)\d{2}-[A-Za-z0-9_\-]{93,}\b"
)

# GitLab tokens: personal (glpat-), SCIM (glsoat-), deploy (gldt-),
# CI/CD (glcbt-), pipeline trigger (glptt-), runner (glrt-).
GITLAB_TOKEN_RE = re.compile(
    r"\bgl(?:pat|soat|dt|cbt|ptt|rt)-[A-Za-z0-9_\-]{20,}\b"
)

# HuggingFace user access token: `hf_` + 34-40 alnum.
HUGGINGFACE_RE = re.compile(r"\bhf_[A-Za-z0-9]{34,40}\b")

# Notion internal-integration secret: `secret_` + 43 alnum, and the format
# Notion moved to in 2024, `ntn_` + about 46 alnum.
NOTION_RE = re.compile(r"\bsecret_[A-Za-z0-9]{43}\b|\bntn_[A-Za-z0-9]{40,50}\b")

# Discord bot token: <id-base64>.<6-char-time>.<27-char-hmac>.
DISCORD_TOKEN_RE = re.compile(
    r"\b[MN][A-Za-z\d_\-]{23,28}\.[A-Za-z\d_\-]{6,7}\.[A-Za-z\d_\-]{27,38}\b"
)

# Supabase personal access token: `sbp_` + 40 hex. (anon/service keys are
# JWTs and are caught by the jwt extractor instead.)
SUPABASE_RE = re.compile(r"\bsbp_[a-f0-9]{40}\b")

# DigitalOcean tokens: personal (dop_v1_), oauth (doo_v1_), refresh (dor_v1_),
# each followed by 64 hex.
DIGITALOCEAN_RE = re.compile(r"\bdo[opr]_v1_[a-f0-9]{64}\b")

# Shopify tokens: access (shpat_), custom-app (shpca_), private-app (shppa_),
# shared-secret (shpss_), each + 32 hex.
SHOPIFY_RE = re.compile(r"\bshp(?:at|ca|pa|ss)_[a-fA-F0-9]{32}\b")

# Linear API key: `lin_api_` + 40 alnum.
LINEAR_RE = re.compile(r"\blin_api_[A-Za-z0-9]{40}\b")

# npm automation/publish token: `npm_` + 36 base62.
NPM_TOKEN_RE = re.compile(r"\bnpm_[A-Za-z0-9]{36}\b")

# Sentry DSN. leaks org slug + project ID even when the public key is
# random. Format: https://<32hex>@<orgslug>.ingest[.<region>].sentry.io/<projectid>
# Also the legacy form with a secret key (<public>:<secret>@), and DSNs of
# a self-hosted Sentry or of the old getsentry.com host.
SENTRY_DSN_RE = re.compile(
    r"https?://[a-f0-9]{32}(?::[a-f0-9]{32})?@"
    r"(?:(?:o\d+\.)?(?:[a-z0-9-]+\.)?ingest(?:\.[a-z]{2})?\.sentry\.io"
    r"|(?:[a-z0-9-]+\.){0,4}(?:get)?sentry\.[a-z0-9-]+(?:\.[a-z0-9-]+){0,3})/\d+",
    re.IGNORECASE,
)

# Mapbox public access token. JWT-shaped, prefixed `pk.`. Distinct from
# Stripe (`pk_` underscore) and OpenAI (`sk-`).
MAPBOX_TOKEN_RE = re.compile(
    r"\bpk\.eyJ[A-Za-z0-9_\-]{15,}\.[A-Za-z0-9_\-]{20,}\b"
)

# Mapbox secret token: the same shape with `sk.`, never meant for a page.
MAPBOX_SECRET_RE = re.compile(r"\bsk\.eyJ[A-Za-z0-9_\-]{15,}\.[A-Za-z0-9_\-]{20,}\b")

# --- Families added with the decoys and table tests in place --------------
# Each is anchored on a fixed vendor prefix and an exact or minimum length;
# extract.plausible_secret refuses the templates of all of them.
# The right edge "(?![A-Za-z0-9_\-])" stands where a key may end on "-".
_KEY_END = r"(?![A-Za-z0-9_\-])"
STRIPE_WEBHOOK_RE = re.compile(r"\bwhsec_[A-Za-z0-9]{24,}\b")
PYPI_TOKEN_RE = re.compile(r"\bpypi-AgEIcHlwaS5vcmc[A-Za-z0-9_\-]{50,}" + _KEY_END)
DOCKERHUB_PAT_RE = re.compile(r"\bdckr_pat_[A-Za-z0-9_\-]{27}" + _KEY_END)
GOOGLE_OAUTH_SECRET_RE = re.compile(r"\bGOCSPX-[A-Za-z0-9_\-]{28}" + _KEY_END)
# Short-lived (an hour), but a live session when the page was captured.
GOOGLE_OAUTH_TOKEN_RE = re.compile(r"\bya29\.[A-Za-z0-9_\-]{30,}" + _KEY_END)
# Mailchimp API key: 32 hex then the data centre.
MAILCHIMP_KEY_RE = re.compile(r"\b[a-f0-9]{32}-us\d{1,2}\b")
# Square access token (exactly EAAA + 60) and application secrets.
SQUARE_TOKEN_RE = re.compile(r"\bEAAA[A-Za-z0-9_\-]{60}" + _KEY_END + r"|\bsq0(?:atp|csp)-[A-Za-z0-9_\-]{22,43}" + _KEY_END)
AGE_SECRET_KEY_RE = re.compile(r"\bAGE-SECRET-KEY-1[QPZRY9X8GF2TVDW0S3JN54KHCE6MUA7L]{58}\b")
POSTMAN_KEY_RE = re.compile(r"\bPMAK-[a-f0-9]{24}-[a-f0-9]{34}\b")
VAULT_TOKEN_RE = re.compile(r"\bhvs\.[A-Za-z0-9_\-]{24,}" + _KEY_END)
GRAFANA_TOKEN_RE = re.compile(r"\bglsa_[A-Za-z0-9]{32}_[a-f0-9]{8}\b|\bglc_[A-Za-z0-9+/]{32,}={0,2}")
DOPPLER_TOKEN_RE = re.compile(r"\bdp\.(?:pt|st|ct|sa|scim|audit)\.[A-Za-z0-9]{40,44}\b")
# NRAK- is a user API key (secret); NRJS- is the browser agent's (public).
NEWRELIC_KEY_RE = re.compile(r"\bNRAK-[A-Z0-9]{27}\b|\bNRJS-[a-f0-9]{19}\b")
AIRTABLE_PAT_RE = re.compile(r"\bpat[A-Za-z0-9]{14}\.[a-f0-9]{64}\b")

# Telegram bot token: <8-10 digit bot id>:<35 base64url chars>.
# Bot tokens grant full bot control. high LEAK value when accidentally
# embedded in archived JS/HTML.
TELEGRAM_BOT_RE = re.compile(r"\b\d{8,10}:[A-Za-z0-9_\-]{35}\b")

# Discord webhook URL. `/api/webhooks/<id>/<token>` lets anyone post
# to the webhook channel. Distinct surface from Slack webhooks we
# already cover.
DISCORD_WEBHOOK_RE = re.compile(
    r"https?://discord(?:app)?\.com/api/webhooks/\d+/[A-Za-z0-9_\-]+",
    re.IGNORECASE,
)
_GUID = r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"
# The other incoming webhooks, with the same right: Teams (both hosts), Google
# Chat (the key and the token of a space), Slack's workflow and trigger links,
# and an HTTP trigger of Power Automate, whose signature lets anyone start it.
TEAMS_WEBHOOK_RE = re.compile(
    r"(?:(?<![a-z0-9\-])[a-z0-9\-]{1,63}\.webhook\.office\.com/webhookb2|outlook\.office(?:365)?\.com/webhook)/"
    + _GUID + "@" + _GUID + r"/IncomingWebhook/[0-9a-f]{32}/" + _GUID,
    re.IGNORECASE,
)
GOOGLE_CHAT_WEBHOOK_RE = re.compile(
    r"chat\.googleapis\.com/v1/spaces/[A-Za-z0-9_\-]{6,40}/messages\?key=AIza[0-9A-Za-z_\-]{35}"
    r"&(?:amp;)?token=[A-Za-z0-9_\-%]{20,120}"
)
SLACK_WORKFLOW_RE = re.compile(
    r"hooks\.slack\.com/(?:workflows|triggers)/T[A-Z0-9]{6,12}/[A-Z0-9]{6,24}(?:/\d{6,24})?/[a-zA-Z0-9]{16,64}")
POWER_AUTOMATE_RE = re.compile(
    r"(?<![a-z0-9\-])prod-\d{1,3}\.[a-z0-9]{2,30}\.logic\.azure\.com(?::443)?/workflows/[0-9a-f]{32}/triggers/"
    r"[A-Za-z0-9_\-]{1,80}/paths/invoke\?(?:[^\s\"'<>`#]{0,300}?[&;])?sig=[A-Za-z0-9_\-%]{20,100}",
    re.IGNORECASE,
)
# Zapier's and Make's catch hooks are often the action of a form, there to be
# sent to: a lead (tiered public), not a leak.
ZAPIER_WEBHOOK_RE = re.compile(r"hooks\.zapier\.com/hooks/catch/\d{3,12}/[a-z0-9]{4,12}")
MAKE_WEBHOOK_RE = re.compile(r"(?<![a-z0-9.\-])hook\.(?:[a-z]{2}\d{1,2}\.)?make\.com/[a-z0-9]{24,40}")

# --- Job boards (ATS tenants) --------------------------------------------
# Each match resolves to the company slug on the platform. Reveals
# hiring activity, often surfaces employee names on job postings.
JOB_BOARD_PATTERNS = {
    # Also the embedded board (embed/job_board/js?for=<slug>), the board of
    # the European data centre and the API of a board.
    "greenhouse": re.compile(
        r"\b(?:boards(?:-api)?(?:\.eu)?|api)\.greenhouse\.io/"
        r"(?:embed/job_(?:board|app)(?:/js)?\?(?:[^\"'\s<>]{0,200}&(?:amp;)?)?for=|v1/boards/)?([a-z0-9_\-]{2,60})\b",
        re.IGNORECASE,
    ),
    "lever": re.compile(
        r"\b(?:jobs|api)(?:\.eu)?\.lever\.co/(?:v0/postings/)?([a-z0-9_\-]{2,60})\b",
        re.IGNORECASE,
    ),
    "workable": re.compile(
        r"\bapply\.workable\.com/([a-z0-9_\-]{2,60})\b"
        r"|\b([a-z0-9_\-]{2,60})\.workable\.com\b",
        re.IGNORECASE,
    ),
    "ashby": re.compile(
        r"\bjobs\.ashbyhq\.com/([a-z0-9_\-]{2,60})\b",
        re.IGNORECASE,
    ),
    "personio": re.compile(
        r"\b([a-z0-9_\-]{2,60})\.jobs\.personio\.(?:com|de)\b",
        re.IGNORECASE,
    ),
    "recruitee": re.compile(
        r"\b([a-z0-9_\-]{2,60})\.recruitee\.com\b",
        re.IGNORECASE,
    ),
    "bamboohr": re.compile(
        r"\b([a-z0-9_\-]{2,60})\.bamboohr\.com/(?:jobs|careers|js/embed\.js)\b",
        re.IGNORECASE,
    ),
    # jobs.: the address of an offer; oneclick-ui/company/<slug>: its form.
    "smartrecruiters": re.compile(
        r"\b(?:careers|jobs)\.smartrecruiters\.com/(?:oneclick-ui/company/)?([a-z0-9_\-]{2,60})\b",
        re.IGNORECASE,
    ),
}

# --- Auth provider tenants -----------------------------------------------
# Identity infrastructure fingerprint: which IdP / SSO platform fronts
# the org's authentication. Pivot to tenant management UI.
AUTH_PROVIDER_PATTERNS = {
    "auth0": re.compile(
        r"\bhttps?://([a-z0-9_\-]{2,60})(?:\.[a-z]{2})?\.auth0\.com\b",
        re.IGNORECASE,
    ),
    "okta": re.compile(
        r"\bhttps?://([a-z0-9_\-]{2,60})\.(?:okta|oktapreview)\.com\b",
        re.IGNORECASE,
    ),
    # AWS Cognito user pool URLs: <region>.amazoncognito.com/<userpool>
    "cognito": re.compile(
        r"\bhttps?://(?:cognito-idp\.[a-z0-9-]+\.amazonaws\.com/([a-z0-9-]+_[A-Za-z0-9]+)"
        r"|([a-z0-9_\-]{2,60})\.auth\.[a-z0-9-]+\.amazoncognito\.com)\b",
        re.IGNORECASE,
    ),
    # Keycloak: realm name lives in the URL path /auth/realms/<realm>/
    "keycloak": re.compile(
        r"/auth/realms/([a-zA-Z0-9_\-]{2,60})/",
    ),
    # WorkOS / Stytch / Clerk modern alternatives.
    "workos": re.compile(
        r"\bhttps?://api\.workos\.com\b|\bworkos_[A-Za-z0-9_\-]+\b",
        re.IGNORECASE,
    ),
    "clerk": re.compile(
        r"\bhttps?://([a-z0-9_\-]{2,60})\.clerk\.accounts\.dev\b"
        r"|\bclerk\.[a-z0-9_\-]+\.com\b",
        re.IGNORECASE,
    ),
}

# --- Bug bounty / disclosure programs --------------------------------------
# Each match resolves to the program slug on the platform. Reserved
# slugs (FAQ, signup, listings) are excluded so we don't emit ghosts
# from generic site links.
BUG_BOUNTY_PATTERNS = {
    "hackerone": re.compile(
        r"\bhackerone\.com/(?!hacktivity|opportunities|reports|directory|"
        r"sitemap|signup|users|login|leaderboard|teams)"
        r"([a-z0-9_\-]{2,60})\b",
        re.IGNORECASE,
    ),
    "bugcrowd": re.compile(
        r"\bbugcrowd\.com/(?!faq|leaderboard|program-list|signin|"
        r"engagements|sign-up|disclosures|crowdcontrol)"
        r"([a-z0-9_\-]{2,60})\b",
        re.IGNORECASE,
    ),
    "intigriti": re.compile(
        r"\bintigriti\.com/(?:companies/|programs/|researcher/programs/)?"
        r"(?!login|signup|search|api|hall-of-fame|company)"
        r"([a-z0-9_\-]{2,60})\b",
        re.IGNORECASE,
    ),
    "yeswehack": re.compile(
        r"\byeswehack\.com/(?:programs/)?"
        r"(?!login|signup|hall-of-fame|directory)"
        r"([a-z0-9_\-]{2,60})\b",
        re.IGNORECASE,
    ),
}

# --- Captcha provider site keys --------------------------------------------
# reCAPTCHA v2/v3 site keys: `6L` + 38 base64url chars. Distinguishable
# format. Tested against archived live sites. A key may end with "-": no
# word boundary there, so the edges are written out.
RECAPTCHA_SITEKEY_RE = re.compile(r"(?<![\w\-])6L[A-Za-z0-9_\-]{38}(?![\w\-])")
# Cloudflare Turnstile: `0x4AAAAAA` prefix (six A, recent keys have no
# seventh) + base64url body.
TURNSTILE_SITEKEY_RE = re.compile(r"(?<![\w\-])0x4AAAAAA[A-Za-z0-9_\-]{14,31}(?![\w\-])")
# hCaptcha: site keys are UUIDv4-shaped. too generic on its own, so we
# only match when the keyword "hcaptcha" appears within ~80 chars before
# the candidate UUID. Caller does the windowing in the extractor.
HCAPTCHA_UUID_RE = re.compile(
    r"\b[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}\b",
    re.IGNORECASE,
)

# Arkose Labs / FunCaptcha: the public key is a UUID embedded directly in the
# enforcement script URL (client-api.arkoselabs.com/v2/<PUBLIC_KEY>/api.js).
# Reading it from the URL is unambiguous, so no context window is needed.
ARKOSE_PUBKEY_RE = re.compile(
    r"arkoselabs\.com/v2/([0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-"
    r"[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12})/",
    re.IGNORECASE,
)
# GeeTest: the `gt` id is a 32-char hex string, indistinguishable from an md5,
# so the extractor only accepts it with a GeeTest context keyword nearby.
GEETEST_ID_RE = re.compile(r"\b[a-f0-9]{32}\b", re.IGNORECASE)
# Friendly Captcha: sitekeys are uppercase base36 prefixed `FC`. Collides with
# little else but still gated on a friendlycaptcha/frc context to be safe.
FRIENDLY_CAPTCHA_SITEKEY_RE = re.compile(r"\bFC[A-Z0-9]{10,30}\b")

# --- Public status pages ---------------------------------------------------
# Each matches a tenant slug on a known status-page provider; surfacing
# them lets the investigator fetch the public incident history.
STATUS_PAGE_PATTERNS = {
    # Also the page id of the widget, StatusPage.page({page: "..."}).
    "statuspage.io": re.compile(
        r"\bhttps?://([a-z0-9][a-z0-9-]{1,40})\.statuspage\.io\b"
        r"|StatusPage\.page\(\s{0,5}\{\s{0,5}page\s{0,5}:\s{0,5}[\"']([a-z0-9]{8,20})[\"']",
        re.IGNORECASE,
    ),
    "instatus.com": re.compile(
        r"\bhttps?://([a-z0-9][a-z0-9-]{1,40})\.instatus\.com\b",
        re.IGNORECASE,
    ),
    # Better Stack hosted pages live on *.betteruptime.com (legacy) or
    # status.betterstack.com. The old `|status` alternation also matched
    # any *.status.com host, an unrelated domain, so it is dropped.
    "betterstack": re.compile(
        r"\bhttps?://([a-z0-9][a-z0-9-]{1,40})\.betteruptime\.com\b",
        re.IGNORECASE,
    ),
    "freshstatus": re.compile(
        r"\bhttps?://([a-z0-9][a-z0-9-]{1,40})\.freshstatus\.io\b",
        re.IGNORECASE,
    ),
    "statushub": re.compile(
        r"\bhttps?://([a-z0-9][a-z0-9-]{1,40})\.statushub\.io\b",
        re.IGNORECASE,
    ),
}

# First line of a PEM private key. The PGP armor ("BEGIN PGP PRIVATE KEY
# BLOCK") is not one of these and stays with pgp_keys; PUBLIC KEY and
# CERTIFICATE are not secrets. extract._pem_private_keys reads the block that
# follows; this pattern is not in API_KEY_PATTERNS because the value kept is a
# fingerprint of the block, never the match itself.
PEM_PRIVATE_KEY_BEGIN_RE = re.compile(
    r"-----BEGIN ((?:RSA |EC |DSA |OPENSSH |ENCRYPTED )?PRIVATE KEY)-----"
)

API_KEY_PATTERNS = {
    "AWS": AWS_KEY_RE,
    "Google_API": GOOGLE_API_RE,
    "Google_OAuth_Client": GOOGLE_OAUTH_CLIENT_RE,
    "Stripe": STRIPE_RE,
    "Mailgun": MAILGUN_RE,
    "Twilio": TWILIO_RE,
    "SendGrid": SENDGRID_RE,
    "Slack_Webhook": SLACK_WEBHOOK_RE,
    "Slack_Token": SLACK_TOKEN_RE,
    "GitHub": GITHUB_TOKEN_RE,
    "OpenAI": OPENAI_RE,
    "Anthropic": ANTHROPIC_RE,
    "GitLab": GITLAB_TOKEN_RE,
    "HuggingFace": HUGGINGFACE_RE,
    "Notion": NOTION_RE,
    "Discord_Token": DISCORD_TOKEN_RE,
    "Sentry_DSN": SENTRY_DSN_RE,
    "Mapbox": MAPBOX_TOKEN_RE,
    "Telegram_Bot": TELEGRAM_BOT_RE,
    "Discord_Webhook": DISCORD_WEBHOOK_RE,
    "Supabase": SUPABASE_RE,
    "DigitalOcean": DIGITALOCEAN_RE,
    "Shopify": SHOPIFY_RE,
    "Linear": LINEAR_RE,
    "npm": NPM_TOKEN_RE,
    "Slack_App_Token": SLACK_APP_TOKEN_RE,
    "Mapbox_Secret": MAPBOX_SECRET_RE,
    "Stripe_Webhook": STRIPE_WEBHOOK_RE,
    "PyPI": PYPI_TOKEN_RE,
    "DockerHub": DOCKERHUB_PAT_RE,
    "Google_OAuth_Secret": GOOGLE_OAUTH_SECRET_RE,
    "Google_OAuth_Token": GOOGLE_OAUTH_TOKEN_RE,
    "Mailchimp": MAILCHIMP_KEY_RE,
    "Square": SQUARE_TOKEN_RE,
    "age_Secret_Key": AGE_SECRET_KEY_RE,
    "Postman": POSTMAN_KEY_RE,
    "Vault": VAULT_TOKEN_RE,
    "Grafana": GRAFANA_TOKEN_RE,
    "Doppler": DOPPLER_TOKEN_RE,
    "NewRelic": NEWRELIC_KEY_RE,
    "Airtable": AIRTABLE_PAT_RE,
    "Teams_Webhook": TEAMS_WEBHOOK_RE,
    "Google_Chat_Webhook": GOOGLE_CHAT_WEBHOOK_RE,
    "Slack_Workflow": SLACK_WORKFLOW_RE,
    "Power_Automate": POWER_AUTOMATE_RE,
    "Zapier_Webhook": ZAPIER_WEBHOOK_RE,
    "Make_Webhook": MAKE_WEBHOOK_RE,
}

# --- Constants ---

# Placeholder local parts. Matched as whole words of the local part (split on
# . - _ + and digits), not as substrings: as substrings "user" dropped
# j.hauser@, "test" dropped lauren.testard@ and contestation@, "your" dropped
# sophie.yourcenar@, "sample" dropped anne.lesample@, "email" dropped
# emailing@, all real mailboxes.
EMAIL_EXCLUDE = {
    "example", "email", "user", "test", "your", "sample",
}
# Refused only as the whole local part (name@, name2@): as a word it drops
# domain-name@, brand.name@ and name.service@.
EMAIL_EXCLUDE_WHOLE = {"name"}
# Run together, these never occur inside a real name. They match as a plain
# substring, or across separators when they start on a word of the local
# part (no.reply@, noreply-billing@, your-email@), not in mid-word:
# exchange-members@ squashes to "exchangemembers", which holds "changeme".
EMAIL_EXCLUDE_ANYWHERE = {
    "noreply", "placeholder", "changeme", "youremail", "yourname",
}

# Placeholder email patterns (full addresses). covers RFC2606 reserved
# names + common template dummies seen in CMS defaults and starter kits.
EMAIL_PLACEHOLDER_DOMAINS = {
    "example.com", "example.org", "example.net",
    "email.com", "email.fr", "domain.com", "domain.fr",
    "test.com", "test.org", "mail.com",
    "yourdomain.com", "yourcompany.com", "company.com",
    "acme.com", "localhost",
    "domaine.fr", "domaine.com", "exemple.fr", "exemple.com", "votredomaine.fr", "votredomaine.com", "mondomaine.fr", "mondomaine.com",
    "dominio.com", "dominio.es", "ejemplo.com", "ejemplo.es", "beispiel.de", "musterfirma.de",
}
IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp"}

# Code / asset file extensions. A "name@version.ext" string (e.g.
# ``lodash@4.17.15-<hash>.js`` from a bundler manifest) trivially matches the
# email regex (``.js`` reads as a TLD). These are never real email addresses.
ASSET_EXTENSIONS = {
    ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".css", ".scss", ".less",
    ".map", ".json", ".woff", ".woff2", ".ttf", ".eot", ".otf", ".vue",
    ".wasm", ".min", ".html", ".htm", ".php", ".xml",
}

# A domain part that starts with a version number (``4.17.15``, ``10.3.3``)
# is a JS module spec (``pkg@1.2.3``), not an email domain.
EMAIL_SEMVER_DOMAIN_RE = re.compile(r"^\d+\.\d+")

# --- Technology detection from script/link URLs ---

SCRIPT_TECH_PATTERNS = {
    # JS frameworks
    "jQuery": re.compile(r"jquery[.\-/]", re.IGNORECASE),
    "React": re.compile(r"(?<![a-z])react(?:\.min)?\.js|react-dom", re.IGNORECASE),
    "Angular": re.compile(r"angular(?:\.min)?\.js|angular\.io", re.IGNORECASE),
    "Vue.js": re.compile(r"\bvue(?:\.min)?\.js|vuejs\.org", re.IGNORECASE),
    # "svelte" only as a delimited package/file token (/svelte@, /svelte/,
    # svelte.min.js, svelte.dev) - never glued into a blog/asset slug like
    # "why-we-left-svelte" or "svelte-island-page.js".
    "Svelte": re.compile(r"[/@]svelte[@/.]|\bsvelte\.dev\b", re.IGNORECASE),
    # Meta-frameworks
    "Next.js": re.compile(r"_next/static|__next", re.IGNORECASE),
    "Nuxt": re.compile(r"_nuxt/", re.IGNORECASE),
    "Remix": re.compile(r"/build/_shared/|__remixContext", re.IGNORECASE),
    # The page path stops at the next "/page-data/": the attribute this reads
    # can be long, and the prefix repeated was rescanned from each occurrence.
    "Gatsby": re.compile(r"/page-data/(?:(?!/page-data/)[^\"'])+/page-data\.json|gatsby-chunk", re.IGNORECASE),
    "Astro": re.compile(r"/_astro/|astro-island", re.IGNORECASE),
    # UI kits
    "Bootstrap": re.compile(r"bootstrap(?:\.min)?\.(?:js|css)", re.IGNORECASE),
    "Tailwind": re.compile(r"tailwindcss|tailwind\.min\.css", re.IGNORECASE),
    "Font Awesome": re.compile(r"font-awesome|fontawesome", re.IGNORECASE),
    # Utilities
    "Lodash": re.compile(r"lodash(?:\.min)?\.js", re.IGNORECASE),
    "D3.js": re.compile(r"\bd3(?:\.min)?\.js|d3js\.org", re.IGNORECASE),
    "Moment.js": re.compile(r"moment(?:\.min)?\.js", re.IGNORECASE),
    # CDN & fonts
    "Google Fonts": re.compile(r"fonts\.googleapis\.com", re.IGNORECASE),
    "Cloudflare cdnjs": re.compile(r"cdnjs\.cloudflare\.com", re.IGNORECASE),
    "Unpkg": re.compile(r"unpkg\.com", re.IGNORECASE),
    "jsDelivr": re.compile(r"cdn\.jsdelivr\.net", re.IGNORECASE),
    # --- Observability / error tracking ------------------------------
    "Sentry": re.compile(r"@sentry/|browser\.sentry-cdn\.com|sentry-trace", re.IGNORECASE),
    "LogRocket": re.compile(r"cdn\.lr-(?:ingest|in|intake)|logrocket", re.IGNORECASE),
    "Datadog RUM": re.compile(r"datadog(?:hq)?-browser-(?:agent|logs|rum)", re.IGNORECASE),
    "New Relic": re.compile(r"js-agent\.newrelic\.com|nr-data\.net", re.IGNORECASE),
    # --- Product analytics (distinct from TRACKER_PATTERNS IDs) ------
    "Segment": re.compile(r"cdn\.segment\.com/analytics\.js", re.IGNORECASE),
    "PostHog": re.compile(r"posthog(?:-js|\.com/static)", re.IGNORECASE),
    "Amplitude": re.compile(r"cdn\.amplitude\.com|amplitude-js", re.IGNORECASE),
    "FullStory": re.compile(r"fullstory\.com/s/fs\.js|edge\.fullstory\.com", re.IGNORECASE),
    "Plausible": re.compile(r"plausible\.io/js/", re.IGNORECASE),
    "Matomo": re.compile(r"matomo\.(?:js|php)|piwik\.(?:js|php)", re.IGNORECASE),
    # --- Payment ------------------------------------------------------
    "Stripe.js": re.compile(r"js\.stripe\.com/v\d", re.IGNORECASE),
    "PayPal SDK": re.compile(r"paypal\.com/sdk/js|paypalobjects\.com", re.IGNORECASE),
    # --- Chat / support ----------------------------------------------
    "Intercom": re.compile(r"widget\.intercom\.io|js\.intercomcdn\.com", re.IGNORECASE),
    "Zendesk Widget": re.compile(r"static\.zdassets\.com|ekr\.zdassets\.com", re.IGNORECASE),
    "Drift": re.compile(r"js\.driftt\.com|widget\.drift\.com", re.IGNORECASE),
    # --- Marketing automation ----------------------------------------
    "HubSpot": re.compile(r"js(?:-[a-z]{2}\d)?\.hs-scripts\.com|js(?:-[a-z]{2}\d)?\.hsforms\.net|js(?:-[a-z]{2}\d)?\.hubspot\.com",
                          re.IGNORECASE),
    # --- Auth ---------------------------------------------------------
    "Auth0": re.compile(r"cdn\.auth0\.com|auth0-spa-js", re.IGNORECASE),
    "Okta": re.compile(r"okta-(?:signin|auth)-js|\.okta\.com/", re.IGNORECASE),
    # --- Feature flags / A-B -----------------------------------------
    "Optimizely": re.compile(r"cdn\.optimizely\.com", re.IGNORECASE),
    "LaunchDarkly": re.compile(r"launchdarkly(?:-js-client-sdk|\.com/sdk)", re.IGNORECASE),
    # --- Search -------------------------------------------------------
    "Algolia": re.compile(r"algoliasearch|@algolia/", re.IGNORECASE),
    # --- Tag managers -------------------------------------------------
    "Tealium": re.compile(r"tags\.tiqcdn\.com", re.IGNORECASE),
    # --- Headless CMS -------------------------------------------------
    "Contentful": re.compile(r"cdn\.contentful\.com|images\.ctfassets\.net", re.IGNORECASE),
    "Sanity": re.compile(r"cdn\.sanity\.io|@sanity/client", re.IGNORECASE),
    # --- Website builders --------------------------------------------
    "Webflow": re.compile(r"assets\.website-files\.com|webflow\.com/(?:css|js)", re.IGNORECASE),
    "Framer": re.compile(r"framerusercontent\.com|framer\.com/m/", re.IGNORECASE),
}

TECH_COMMENT_RE = re.compile(
    r"<!--\s*(WordPress|Joomla|Drupal|Typo3|Magento)[\s\d.]*-->", re.IGNORECASE
)

# --- Wayback artifact patterns ---
#
# What the Wayback Machine injects into a replayed page. The three removals
# used to be one regex each; the script one was cubic on a page repeating
# '<script src="/_static/', and it ran on every page before anything else.
# helpers.strip_wayback_artifacts now walks the page once with these.

WAYBACK_TOOLBAR_BEGIN = "<!-- BEGIN WAYBACK TOOLBAR INSERT -->"
WAYBACK_TOOLBAR_END = "<!-- END WAYBACK TOOLBAR INSERT -->"
WAYBACK_SCRIPT_OPEN_RE = re.compile(r"<script", re.IGNORECASE)
WAYBACK_SCRIPT_SRC_RE = re.compile(r'src="/_static/', re.IGNORECASE)
WAYBACK_SCRIPT_CLOSE_RE = re.compile(r"</script>", re.IGNORECASE)
WAYBACK_DIV_OPEN_RE = re.compile(r'<div\s+id="wm-ipp-base"', re.IGNORECASE)
WAYBACK_DIV_CLOSE_RE = re.compile(r"</div>\s*</div>\s*</div>", re.IGNORECASE)

# --- CMS class indicators ---

CMS_CLASS_INDICATORS = {
    "wp-content": "WordPress",
    "wp-includes": "WordPress",
    "drupal": "Drupal",
    "joomla": "Joomla",
}
# A word is no sign: "/blog/drupal-ou-wordpress/" is an article. These paths
# are the CMS's own (technologies_extract._names_cms).
CMS_OWN_PATHS = {
    "drupal": re.compile(r"/sites/(?:default/files|all)/|(?<![a-z])drupal(?:\.min)?\.js"),
    "joomla": re.compile(r"/components/com_|/media/(?:jui|system/js)/"),
}

# Do not run this with finditer/search on a whole page: "eyJ" repeated in one
# long base64 run is rescanned from each occurrence (quadratic). Use
# jwt_extract.jwt_matches, which tries it once per run.
JWT_RE = re.compile(
    r"eyJ[a-zA-Z0-9_-]{10,}\.eyJ[a-zA-Z0-9_-]{10,}\.[a-zA-Z0-9_-]{10,}"
)

# --- Internal IPs (RFC1918 + localhost + link-local + CGNAT) ---

# Link-local 169.254.0.0/16 is a HIGH-value signal: the AWS IMDS address
# (169.254.169.254) and SSRF evidence live here. CGNAT 100.64.0.0/10
# appears in mobile carrier infra and modern k8s CNIs.
INTERNAL_IP_RE = re.compile(
    r"(?<![.\d])"
    r"(?:"
    r"10\.\d{1,3}\.\d{1,3}\.\d{1,3}"
    r"|192\.168\.\d{1,3}\.\d{1,3}"
    r"|172\.(?:1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3}"
    r"|127\.\d{1,3}\.\d{1,3}\.\d{1,3}"
    r"|169\.254\.\d{1,3}\.\d{1,3}"
    r"|100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7])\.\d{1,3}\.\d{1,3}"
    r")"
    r"(?!\.\d)"
)

# --- Google Adsense ---

ADSENSE_PUB_RE = re.compile(r"ca-pub-(\d{10,16})")
ADSENSE_OLD_CLIENT_RE = re.compile(r"google_ad_client\s{0,5}=\s{0,5}[\"'](pub-\d{10,16})[\"']")
ADSENSE_SLOT_RE = re.compile(r"""data-ad-slot\s*=\s*["'](\d{10,})["']""")
# Google AdMob app publisher id (mobile ad SDK). Same keyspace as AdSense but a
# distinct "ca-app-pub-" prefix, so it must be matched before/separately.
ADMOB_RE = re.compile(r"ca-app-pub-(\d{10,16})")

# --- JS inline URLs ---

JS_URL_RE = re.compile(r"""https?://[^\s"'`<>)\]},;]{15,500}""")

JS_API_ASSIGNMENT_RE = re.compile(
    r"""(?:apiUrl|api_url|baseUrl|base_url|API_URL|BASE_URL|API_BASE|"""
    r"""api_base|endpoint|apiEndpoint|api_endpoint|serverUrl|server_url)"""
    r"""\s*[:=]\s*["'`](https?://[^\s"'`<>]+)["'`]""",
    re.IGNORECASE,
)

# --- Connection strings ---

CONNSTRING_RE = re.compile(
    # Left boundary so a scheme name glued to a longer word (custommysql://) or
    # a db URL embedded inside another URL's path/query is not extracted.
    r"(?<![A-Za-z0-9+.\-])"
    r"(mysql2?|mariadb|postgres(?:ql)?|cockroachdb|mongodb(?:\+srv)?|rediss?|"
    r"amqps?|smtps?|ftp|ldaps?|mssql|sqlserver|oracle|cassandra|neo4j(?:\+s)?|"
    r"clickhouse)"
    # The driver SQLAlchemy names after the database: mysql+pymysql://.
    r"(?:\+[a-z0-9]{2,15})?"
    r"://[^\s\"'<>`]{5,300}",
    re.IGNORECASE,
)

# --- Cryptocurrency addresses ---
#
# Candidate-finding regexes only. Every hit is *gated* through a checksum or
# context validator in ``crypto_extract.py``. these patterns will happily
# match MD5 hashes, UUIDs, commit SHAs, etc., so never trust the raw match.

# Bitcoin
# The character before is looked at once the first one is there: a pattern that
# starts on a character is not tried on every other.
BTC_LEGACY_RE = re.compile(r"[13](?<![A-Za-z0-9].)[a-km-zA-HJ-NP-Z1-9]{25,34}(?![A-Za-z0-9])")
BTC_BECH32_RE = re.compile(r"(?<![A-Za-z0-9])bc1[ac-hj-np-z02-9]{6,87}(?![A-Za-z0-9])", re.IGNORECASE)
# Ethereum (and EVM-compatible chains)
ETH_RE = re.compile(r"0x(?<![A-Za-z0-9]0x)[0-9a-fA-F]{40}(?![0-9a-fA-F])")
# Monero (95 chars after the leading 4)
XMR_RE = re.compile(r"(?<![A-Za-z0-9])4[0-9AB][1-9A-HJ-NP-Za-km-z]{93}(?![A-Za-z0-9])")
# Litecoin
LTC_LEGACY_RE = re.compile(r"[LM3](?<![A-Za-z0-9].)[a-km-zA-HJ-NP-Z1-9]{25,34}(?![A-Za-z0-9])")
LTC_BECH32_RE = re.compile(r"(?<![A-Za-z0-9])ltc1[ac-hj-np-z02-9]{6,87}(?![A-Za-z0-9])", re.IGNORECASE)
# Dogecoin (P2PKH starts with D, length 34)
DOGE_RE = re.compile(r"D(?<![A-Za-z0-9]D)[5-9A-HJ-NP-U][a-km-zA-HJ-NP-Z1-9]{32}(?![A-Za-z0-9])")
# Tron (T followed by 33 base58 chars, total 34)
TRX_RE = re.compile(r"T(?<![A-Za-z0-9]T)[a-km-zA-HJ-NP-Z1-9]{33}(?![A-Za-z0-9])")
# Solana (Base58, 32-44 chars). No checksum. gated by context keyword.
SOL_RE = re.compile(r"(?<![A-Za-z0-9])[1-9A-HJ-NP-Za-km-z]{32,44}(?![A-Za-z0-9])")
# Ripple/XRP (r + 24-34 base58 chars, ripple alphabet)
XRP_RE = re.compile(r"r(?<![A-Za-z0-9]r)[rpshnaf39wBUDNEGHJKLM4PQRST7VWXYZ2bcdeCg65jkm8oFqi1tuvAxyz]{24,34}(?![A-Za-z0-9])")

# --- French business / training identifiers ---
# SIREN: 9 digits, Luhn-validated. SIRET: 14 digits (SIREN + 5-digit
# establishment), Luhn-validated. TVA intracommunautaire: FR + 2 control
# chars (digit/letter) + SIREN. RCS: free-form "RCS <city> B|A <SIREN>".
# Qualiopi: French training-org cert, "<YY>FOR<NNNNN>" optionally followed
# by ".<sub>". Anchored on word boundaries to avoid grabbing portions of
# longer numeric runs.
#
# The group separator is captured as a backreference so all positions
# agree: real SIRENs are written either ``123 456 789`` (spaces),
# ``123.456.789`` (dots), or ``123456789`` (bare). Mixed/asymmetric
# formatting like ``867.852832`` is almost always a floating-point
# number, not a SIREN, and is rejected by the backreference.
SIREN_RE = re.compile(r"\d(?<!\d\d)\d{2}([ .]?)\d{3}\1\d{3}(?![\d])")
SIRET_RE = re.compile(r"\d(?<!\d\d)\d{2}([ .]?)\d{3}\1\d{3}\1\d{5}(?![\d])")
TVA_FR_RE = re.compile(r"FR(?<!\wFR)[ \-]?[0-9A-HJ-NP-Z]{2}[ .\-]?\d{3}[ .\-]?\d{3}[ .\-]?\d{3}\b")
# "RCS Nantes 512 340 084", "RCS de Nantes n° 512 340 084", "RCS Nantes : ...".
RCS_RE = re.compile(
    r"\bRCS\s+(?:de\s{1,3})?([A-ZÀ-ÖØ-Þ][A-Za-zÀ-ÖØ-öø-ÿ\-]{1,40}(?:\s[A-ZÀ-ÖØ-Þ][A-Za-zÀ-ÖØ-öø-ÿ\-]{1,40}){0,3})"
    r"(?:\s{0,3}(?::|,|n[°ºo]\.?|sous le n(?:um[ée]ro|[°ºo])))?\s{1,3}(?:[AB]\s+)?(\d{3}[ .]?\d{3}[ .]?\d{3})\b",
    re.IGNORECASE,
)
# The number first: "512 340 084 RCS Nantes", "501 938 476 R.C.S. LYON". The
# sign and the town in capitals: "RCS messaging" opens nothing. Nothing ends
# the town but the sentence: the words of a legal notice that follow it are
# not part of it ("RCS Nantes Siège social", "R.C.S. LYON TVA FR...").
_NOT_THE_TOWN = (r"(?!(?i:Si[èe]ge|TVA|Code|APE|NAF|Capital|SIRE[NT]|T[ée]l|T[ée]l[ée]phone|Fax|E-?mail|Mail"
                 r"|Courriel|Adresse|Contact|Responsable|Num[ée]ro)\b|(?i:Direct|Pr[ée]sid|G[ée]ran|H[ée]berg))")
RCS_AFTER_RE = re.compile(
    r"(?<![\d.])(\d{3}[ .]?\d{3}[ .]?\d{3})\s{1,3}(?:au\s)?(?:RCS|R\.\s?C\.\s?S\.?)\s{1,3}(?:de\s|d['’])?"
    r"([A-ZÀ-ÖØ-Þ][A-Za-zÀ-ÖØ-öø-ÿ\-]{1,40}(?:\s" + _NOT_THE_TOWN + r"[A-ZÀ-ÖØ-Þ][A-Za-zÀ-ÖØ-öø-ÿ\-]{1,40}){0,3})"
)
# "R.C.S. Rodez 299 412 759". The dots first: a pattern of its own.
RCS_DOTTED_RE = re.compile(
    r"R\.(?<!\w\w\.)\s?C\.\s?S\.?\s{1,3}([A-ZÀ-ÖØ-Þ][A-Za-zÀ-ÖØ-öø-ÿ\-]{1,40}(?:\s[A-ZÀ-ÖØ-Þ][A-Za-zÀ-ÖØ-öø-ÿ\-]{1,40}){0,3})"
    r"\s{1,3}(?:[AB]\s{1,3})?(\d{3}[ .]?\d{3}[ .]?\d{3})\b"
)
QUALIOPI_RE = re.compile(r"(?<![A-Za-z0-9])(\d{2})FOR(\d{5})(?:\.(\d+))?(?![A-Za-z0-9])")

# RNCP (Répertoire National des Certifications Professionnelles) -
# France Compétences certification IDs. Two surface forms:
#   1. Bare token "RNCP12345" or "RNCP 12345" in prose / footers.
#   2. URL on the official registry: francecompetences.fr/recherche/rncp/<id>.
# Codes are 4-6 digits. old certs are 4-digit, recent ones 5-6.
RNCP_BARE_RE = re.compile(r"\bRNCP[\s\-]?(\d{4,6})\b", re.IGNORECASE)
RNCP_URL_RE = re.compile(
    r"francecompetences\.fr/(?:[a-z\-/]+/)?rncp/?(\d{4,6})\b", re.IGNORECASE
)
