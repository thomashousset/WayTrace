"""The patterns rewritten to run in linear time still find what they found.

43 patterns were super-linear (see test_extractor_linearity). Each was
rewritten: a lookbehind so a run is entered once, a scan that stops at the next
occurrence of its own prefix, a bound, or two ``str.find`` in place of a regex.
None of that may change a result on an ordinary page.

So each rewrite is held against the text of the pattern it replaces, kept here
as LEGACY: on hand-written examples, on the synthetic corpus, and on a few
thousand random strings built from the pieces the pattern is made of (its
literals, the characters its classes accept, the separators around them).
Random strings reach the corners a page rarely does: a label glued to an
underscore, two matches back to back, a tag opened twice.

Where a rewrite is deliberately not identical, the case says when (``unless``)
and the difference is spelled out next to it.
"""
from __future__ import annotations

import os
import random
import re
import sys
from dataclasses import dataclass, field
from typing import Callable

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from services.extractor import (  # noqa: E402
    captcha_providers_extract as captcha,
    connstring_extract as connstring,
    dirlist_extract as dirlist,
    email_marketing_extract as email_marketing,
    extract,
    helpers,
    hosting_extract as hosting,
    internal_ips_extract as internal_ips,
    jwt_extract,
    mobile_apps_extract as mobile_apps,
    patterns,
    payment_processors_extract as payment,
    persons_extract as persons,
    pgp_keys_extract as pgp,
    rss_feeds_extract as rss,
    support_chat_extract as support_chat,
)
from tests import extractor_corpus  # noqa: E402
from tests.extractor_patterns import unwrap  # noqa: E402

I = re.IGNORECASE  # noqa: E741
S = re.DOTALL

_FUZZ_STRINGS = 1500


# ---------------------------------------------------------------------------
# Ways to read a pattern, old or new, on a text
# ---------------------------------------------------------------------------

def spans(p, text):
    return [(m.span(), m.groups()) for m in p.finditer(text)]


def groups(p, text):
    return [m.groups() for m in p.finditer(text)]


def first_ids(p, text):
    """The id of each match, whichever form's group holds it."""
    return [next((g for g in m.groups() if g), m.group(0)) for m in p.finditer(text)]


def first_groups(p, text):
    m = p.search(text)
    return m.groups() if m else None


def found(p, text):
    return p.search(text) is not None


def split(p, text):
    return p.split(text)


@dataclass
class Case:
    name: str
    legacy: Callable[[str], object]
    current: Callable[[str], object]
    # What random strings are built from.
    tokens: list[str]
    examples: list[str] = field(default_factory=list)
    # Texts on which the two are allowed to differ.
    unless: Callable[[str], bool] | None = None
    max_tokens: int = 24
    on_corpus: bool = True


def _regex_case(name, legacy_source, flags, current, read, tokens, **kw) -> Case:
    old, new = re.compile(legacy_source, flags), unwrap(current)
    return Case(name, lambda t: read(old, t), lambda t: read(new, t), tokens, **kw)


_LABEL = ["a", "b9", "shop", "-", "--", "_", ".", "é", " ", "/", '"', "x", "<!--"]


def _label_cases() -> list[Case]:
    """Tenant hosts: \\b + label + vendor domain."""
    out = [
        _regex_case(
            "hosting.shopify",
            r"\bcdn\.shopify\.com\b|\b[a-z0-9-]+\.myshopify\.com\b|\bShopify\.(?:theme|shop|routes|Checkout|analytics)\b",
            I, hosting._HOSTING_SIGNALS[7][0], found,
            _LABEL + [".myshopify.com", ".MYSHOPIFY.COM", "cdn.shopify.com", "Shopify.theme"],
            examples=["https://acme-store.myshopify.com/cart", "<!--acme.myshopify.com-->",
                      "x_acme-store.myshopify.com", "caféshop.myshopify.com", "--a.myshopify.com."],
        ),
        _regex_case(
            "hosting.cloud_run", r"\b[a-z0-9-]+\.run\.app\b", I, hosting._HOSTING_SIGNALS[18][0], found,
            _LABEL + [".run.app", ".RUN.APP", ".a.run.app"],
            examples=["https://acme-app-x7abc-ew.a.run.app/health", "-.run.app", "_x.run.app"],
        ),
        _regex_case(
            "payment.shopify.vendor", r"\b[a-z0-9-]+\.myshopify\.com\b", I,
            payment._VENDOR_PATTERNS["shopify"][1], found, _LABEL + [".myshopify.com", ".MyShopify.com"],
        ),
        _regex_case(
            # The store number in three groups since, as recent shops have it.
            "payment.shopify.id",
            r"cdn\.shopify\.com/s/files/1/(\d+/\d+(?:/\d+)?)/|\b([a-z0-9][a-z0-9-]*)\.myshopify\.com\b",
            I, payment._ID_PATTERNS["shopify"], first_groups,
            _LABEL + [".myshopify.com", "cdn.shopify.com/s/files/1/12/34/", "cdn"],
            examples=["a cdn.shopify.com/s/files/1/0123/4567/t/2/x.js b acme.myshopify.com",
                      "--acme-store.myshopify.com", "x_acme-store.myshopify.com"],
        ),
        _regex_case(
            "payment.gumroad.id",
            r"\b([a-z0-9][a-z0-9-]*)\.gumroad\.com\b|gumroad\.com/l/([a-zA-Z0-9_-]+)",
            I, payment._ID_PATTERNS["gumroad"], first_groups,
            _LABEL + [".gumroad.com", "gumroad.com/l/guide", "gumroad"],
            examples=["https://acme.gumroad.com/l/guide", "https://gumroad.com/l/guide_2",
                      "_gumroad.gumroad.com/l/abc"],
        ),
        _regex_case(
            "payment.lemonsqueezy.id", r"\b([a-z0-9][a-z0-9-]*)\.lemonsqueezy\.com\b", I,
            payment._ID_PATTERNS["lemonsqueezy"], first_groups, _LABEL + [".lemonsqueezy.com"],
        ),
        _regex_case(
            # And the site on the script tag since.
            "payment.chargebee.id", r"\b([a-z0-9][a-z0-9-]*)\.chargebee\.com\b|data-cb-site=[\"']([a-z0-9-]{3,60})[\"']", I,
            payment._ID_PATTERNS["chargebee"], first_groups, _LABEL + [".chargebee.com"],
        ),
        _regex_case(
            "email_marketing.activecampaign.id", r"\b([a-z0-9][a-z0-9-]*)\.activehosted\.com", I,
            email_marketing._ID_PATTERNS["activecampaign"], first_groups,
            _LABEL + [".activehosted.com", ".activehosted.computer"],
        ),
        _regex_case(
            "support_chat.zendesk.vendor", r"\b[a-z0-9][a-z0-9-]*\.zendesk\.com\b", I,
            support_chat._VENDOR_PATTERNS["zendesk"][3], found, _LABEL + [".zendesk.com", ".ZENDESK.COM"],
        ),
        _regex_case(
            "support_chat.zendesk.id",
            # And the key of a Zopim chat since.
            r"zdassets\.com/ekr/snippet\.js\?key=([0-9a-f-]{36})|v2\.zopim\.com/\?([A-Za-z0-9]{20,40})(?![A-Za-z0-9])"
            r"|\b([a-z0-9][a-z0-9-]*)\.zendesk\.com\b",
            I, support_chat._ID_PATTERNS["zendesk"], first_groups,
            _LABEL + [".zendesk.com", "zdassets.com/ekr/snippet.js?key=", "0a1b2c3d-0a1b-4c3d-8e9f-0a1b2c3d4e5f"],
            examples=["static.zdassets.com/ekr/snippet.js?key=0a1b2c3d-0a1b-4c3d-8e9f-0a1b2c3d4e5f acme.zendesk.com"],
        ),
        _regex_case(
            "captcha.aws_waf", r"\b[a-z0-9.\-]+\.(?:token|captcha)\.awswaf\.com/", I,
            captcha._PROVIDER_SCRIPT_PATTERNS[6][0], found,
            _LABEL + [".token.awswaf.com/", ".captcha.awswaf.com/", "token", "awswaf.com/", ".."],
            examples=["https://abc123.token.awswaf.com/abc/challenge.js", "_abc.token.awswaf.com/",
                      "..token.awswaf.com/"],
        ),
        _regex_case(
            "captcha.arkose", r"\b(?:[a-z0-9.\-]+\.)?arkoselabs\.com/|\bfuncaptcha\.com/", I,
            captcha._PROVIDER_SCRIPT_PATTERNS[4][0], found,
            _LABEL + ["arkoselabs.com/", "ARKOSELABS.COM/", "funcaptcha.com/", "client-api."],
            examples=["https://client-api.arkoselabs.com/v2/x/api.js", "evil-arkoselabs.com/",
                      "notarkoselabs.com/", "_arkoselabs.com/"],
        ),
    ]
    return out


def _run_cases() -> list[Case]:
    """A run of one class before a literal: entered once, by a lookbehind."""
    obfuscated_class = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._%+-")
    obfuscated_old = re.compile(
        r"([A-Za-z0-9._%+\-]{2,})\s*[\[\(\{]\s*(?:at|@)\s*[\]\)\}]\s*"
        r"([A-Za-z0-9.\-]+?)\s*[\[\(\{]\s*(?:dot|\.)\s*[\]\)\}]\s*"
        r"([A-Za-z]{2,})", I)

    def glued(text: str) -> bool:
        # The old pattern could start a second address on the character that
        # follows the first one's TLD ("... [dot] com2x [at] ..."), reading
        # "2x" as a mailbox. The new one starts only where a run of mailbox
        # characters starts, so that second reading is gone.
        return any(m.start() and text[m.start() - 1] in obfuscated_class
                   for m in obfuscated_old.finditer(text))

    reject_old = re.compile(r"\d+\.\d{3,}")
    reject_new = extract._PHONE_REJECT_PATTERNS[6]
    path_old = re.compile(r"[\s,]*(?:[-\d.]|[MmLlHhVvCcSsQqTtAaZz][\s,]*[-\d.])")
    path_new = internal_ips._PATH_AFTER
    return [
        _regex_case(
            "patterns.AZURE_RE", r"[a-z0-9]+\.blob\.core\.windows\.net[^\s\"'<>]*", I, patterns.AZURE_RE, spans,
            ["a", "9", "acme", ".blob.core.windows.net", ".BLOB.CORE.WINDOWS.NET", ".blob", "/x", " ", '"', "<", "-", "."],
            examples=["see https://acmefiles.blob.core.windows.net/backups/db.bak and x-y.acme2.blob.core.windows.net/a"],
        ),
        _regex_case(
            "patterns.DO_SPACES_RE", r"[a-z0-9.\-]+\.digitaloceanspaces\.com[^\s\"'<>]*", I, patterns.DO_SPACES_RE, spans,
            ["a", "9", "cdn", ".fra1", ".digitaloceanspaces.com", ".DigitalOceanSpaces.com", "-", ".", "/x", " ", '"', "<"],
            examples=["https://cdn-assets.fra1.digitaloceanspaces.com/img/a.png fra1.digitaloceanspaces.com/acme-bucket/x"],
        ),
        Case(
            "patterns.EMAIL_OBFUSCATED_AT_RE",
            lambda t: spans(obfuscated_old, t), lambda t: spans(unwrap(patterns.EMAIL_OBFUSCATED_AT_RE), t),
            ["jean", "a", ".", "-", "_", "9", " ", "[at]", "(at)", "{@}", "[dot]", "(.)", "acme", "com", "fr", "x", "\n",
             "jean [at] acme", " [dot] fr", "(at)acme(dot)com"],
            examples=["john.doe [at] acme-corp [dot] fr ; sales(at)acme.co(dot)uk ; a{@}b{.}com ; click [at] the [dot] below"],
            unless=glued,
        ),
        _regex_case(
            "email_marketing.marketo.host", r"\d+\.mktoresp\.com", I, email_marketing._VENDOR_PATTERNS["marketo"][2], found,
            ["1", "23", ".mktoresp.com", ".MKTORESP.COM", "a", ".", " "],
        ),
        Case(
            "extract._PHONE_REJECT_PATTERNS[6]",
            lambda t: bool(reject_old.match(t) or reject_old.search(t)),
            lambda t: bool(reject_new.match(t) or reject_new.search(t)),
            ["1", "23", ".", "456", " ", "a", "-"], examples=["48.856614", "01 42 68 53 00", "12.34"],
        ),
        _regex_case(
            "favicon.tile_size", r"(\d+x\d+)", 0, re.compile(r"(?<!\d)(\d+x\d+)"), first_groups,
            ["1", "70", "x", "X", "logo", "-", " "], examples=["msapplication-square70x70logo"],
        ),
        _regex_case(
            "persons._ROLE_SEPARATOR_RE", r"\s+[-–—|·]\s+|\s*,\s+", 0, persons._ROLE_SEPARATOR_RE, split,
            ["Jean", "Dupont", " ", "  ", "\t", "-", "–", "|", ",", "·", "x"],
            examples=["Sophie Martin - Consulting", "Pierre Lefèvre, Directeur Marketing", "a - , b", "Dupont,Jean"],
        ),
        Case(
            "internal_ips._PATH_AFTER",
            # Always matched over the 8 characters that follow an address.
            lambda t: [bool(path_old.match(t, i, i + 8)) for i in range(len(t))],
            lambda t: [bool(path_new.match(t, i, i + 8)) for i in range(len(t))],
            [" ", ",", "-", "1", ".", "M", "l", "x", "\n"], on_corpus=False,
        ),
    ]


def _prefix_cases() -> list[Case]:
    """A prefix that opened a scan to a terminator: the scan now stops at the
    next occurrence of the prefix, or is bounded."""
    password_old = re.compile(r"(://[^:@/]*):([^@]+)@")
    gatsby_old = re.compile(r"/page-data/[^\"']+/page-data\.json|gatsby-chunk", I)
    return [
        _regex_case(
            "patterns.TRACKER_PATTERNS[Meta_Pixel]", r"fbq\([^)]*[\"'](\d{14,16})[\"']", 0,
            patterns.TRACKER_PATTERNS["Meta_Pixel"], first_ids,
            ["fbq(", ")", "'init'", ",", "'123456789012345'", '"1234567890123456"', " ", "x", "'12'", ";"],
            examples=["fbq('init','123456789012345');fbq('track','PageView');",
                      "fbq( 'init', \"1234567890123456\", {em: 'x'} )"],
            # A second "fbq(" before the first one is closed: not JavaScript.
            # The old pattern read across it and kept the last id before the
            # ")"; the new one reads each call on its own.
            # The <noscript> image (facebook.com/tr?id=) is a form the old
            # pattern did not read (audit 05, CAT-11).
            unless=lambda t: re.search(r"fbq\([^)]*fbq\(", t) is not None or "facebook.com/tr" in t,
        ),
        Case(
            "patterns.SCRIPT_TECH_PATTERNS[Gatsby]",
            lambda t: found(gatsby_old, t), lambda t: found(unwrap(patterns.SCRIPT_TECH_PATTERNS["Gatsby"]), t),
            ["/page-data/", "/Page-Data/", "/page-data.json", "index", "/", "a", '"', "'", "gatsby-chunk", " "],
            examples=["/page-data/index/page-data.json", "/page-data/blog/2019/a-post/page-data.json",
                      "/page-data/a/page-data/b/page-data.json", "/page-data//page-data.json"],
            # The page path may no longer be empty right before the file name
            # when the prefix is doubled: no Gatsby site emits that.
            unless=lambda t: "/page-data//page-data.json" in t.lower(),
        ),
        _regex_case(
            # And the user of the connected-site script and of the pop-up form since.
            "email_marketing.mailchimp.id",
            r"list-manage[12]?\.com/[^\"'?]*\?[^\"']*\bu=([0-9a-f]{20,})|chimpstatic\.com/mcjs-connected/js/users/([0-9a-f]{20,})/"
            r"|list-manage[12]?\.com[\"']\s{0,3},\s{0,3}[\"']uuid[\"']\s{0,3}:\s{0,3}[\"']([0-9a-f]{20,})", I,
            email_marketing._ID_PATTERNS["mailchimp"], first_groups,
            # Strings far shorter than the new caps (200 and 500 characters).
            ["list-manage.com/", "subscribe", "/", "?", "u=", "U=", "0123456789abcdef01234567", "&", "id=1", '"', "'", " ", "x", "b",
             "list-manage.com/subscribe?", "?u=0123456789abcdef01234567", "&u=fedcba9876543210fedcba"],
            examples=['action="https://acme.us5.list-manage.com/subscribe/post?u=0123456789abcdef012345678&amp;id=ab12"'],
        ),
        _regex_case(
            "payment.paddle.id", r"Paddle\.Setup\(\s*\{[^}]*\bvendor\s*:\s*(\d{3,})", 0,
            payment._ID_PATTERNS["paddle"], first_groups,
            ["Paddle.Setup(", " ", "{", "}", "vendor", ":", "123456", "12", ",", "x", "debug:1", "\n",
             "Paddle.Setup({", "vendor:123456", "vendor : 4242", "xvendor:999", "});"],
            examples=["Paddle.Setup({ vendor: 123456, debug: false });", "Paddle.Setup( {debug:1,\n vendor : 4242 })"],
            # Two calls with no "}" between them: the old pattern kept the last
            # vendor before the first "}", the new one the first call's own.
            unless=lambda t: re.search(r"Paddle\.Setup\([^}]*Paddle\.Setup\(", t) is not None,
        ),
        _regex_case(
            "mobile_apps._APPLE_LINK_RE", r"(?:apps|itunes)\.apple\.com/[^\s\"']*?/id(\d{6,12})\b", I,
            mobile_apps._APPLE_LINK_RE, groups,
            ["apps.apple.com/", "itunes.apple.com/", "APPS.APPLE.COM/", "fr/app/acme", "/id", "284882215", "12", "/", " ", '"', "x", "?",
             "/id284882215", "/id123456789x", "/id1234567"],
            examples=["https://apps.apple.com/fr/app/acme/id284882215?mt=8",
                      "https://itunes.apple.com/app/id123456789 https://apps.apple.com/x/id987654321"],
        ),
        _regex_case(
            "mobile_apps._PLAY_LINK_RE",
            r"play\.google\.com/store/apps/details\?[^\"'\s]*?\bid=([a-zA-Z][a-zA-Z0-9_]*(?:\.[a-zA-Z][a-zA-Z0-9_]*)+)",
            0, mobile_apps._PLAY_LINK_RE, groups,
            ["play.google.com/store/apps/details?", "hl=fr", "&", "id=", "fr.acme.app", "com", ".", "x", " ", '"', "aid=", "=",
             "id=fr.acme.app", "&id=com.acme", "id=acme"],
            examples=["https://play.google.com/store/apps/details?hl=fr&id=fr.acme.app&gl=FR"],
        ),
        Case(
            "connstring._mask_password",
            lambda t: password_old.sub(r"\1:****@", t), connstring._mask_password,
            # CONNSTRING_RE never lets more than 300 characters through.
            # Built from whole, well-formed URLs only. The mask is no longer
            # the old one on purpose: it ends the userinfo at the last "@" of
            # the authority (a password may hold one) and masks credentials
            # passed as parameters. Loose "@" and ":" tokens produced exactly
            # the strings on which the two must differ; those are covered,
            # with the expected result, by test_credentials_do_not_leak.
            ["postgres://app:s3cr3tpw@db.internal:5432/prod", "redis://:onlypw@cache:6379", "mysql://u@h/db",
             "amqp://svc:pw9@mq.internal/vhost", " ", "x", "/db2", "\n"],
            examples=["postgres://app:s3cr3tpw@db.internal:5432/prod", "redis://:onlypw@cache:6379", "mysql://u@h/db"],
            on_corpus=False,
        ),
    ] + [
        _regex_case(
            f"dirlist.{name}", source, I, current, found,
            ["<a", "<A", " href=x", ">", " ", "Parent Directory", "</a>", "<th", "Name", "</th>", "Last modified", "<", "x", "\n",
             ">Parent Directory</a>", "<th>Name</th>", "<th>Last modified", ">Name</a></th>", "<th>"],
            examples=['<a href="../">Parent Directory</a>', "<th><a href=?C=N>Name</a></th><th>Last modified</th>",
                      "<th>Name</th>\n<th colspan=2>Last modified</th>", "<a <a href=x> Parent Directory </a>"],
        )
        for name, source, current in (
            ("name_modified", r"<th[^>]*>\s*Name\s*</th>\s*<th[^>]*>\s*Last modified", dirlist.SECONDARY_PATTERNS[0]),
            ("name_link", r"<th[^>]*>\s*Name</a>\s*</th>", dirlist.SECONDARY_PATTERNS[1]),
        )
    ]


def _function_cases() -> list[Case]:
    """A regex replaced by a short scan."""
    comment_old = re.compile(r"<!--(.*?)-->", S)
    toolbar_old = re.compile(r"<!-- BEGIN WAYBACK TOOLBAR INSERT -->.*?<!-- END WAYBACK TOOLBAR INSERT -->", S)
    script_old = re.compile(r'<script[^>]+src="/_static/[^"]*"[^>]*>.*?</script>', S | I)
    div_old = re.compile(r'<div\s+id="wm-ipp-base"[^>]*>.*?</div>\s*</div>\s*</div>', S | I)
    stylesheet_old = re.compile(r"<link\b[^>]*\brel\s*=\s*['\"]?stylesheet['\"]?[^>]*>", I)
    feed_old = re.compile(
        r"https?://[^\s\"'<>]+?(?:/feed\.xml|/rss\.xml|/atom\.xml|/index\.xml"
        r"|/feeds/posts/default(?:/?-/[^\s\"'<>]+)?(?:\?[^\s\"'<>]*)?"
        r"|/feed/rss2/?|/feed/atom/?|/feed/?|/rss/?"
        r"|\?feed=(?:rss2?|atom|rdf)(?:&[^\s\"'<>]*)?)(?=[\s\"'<>]|$)", I)
    keyserver_old = re.compile(
        r"https?://(?:[a-z0-9.\-]*\.)?"
        r"(?:keys\.openpgp\.org|pgp\.mit\.edu|keyserver\.ubuntu\.com|keys\.gnupg\.net|"
        r"pgp\.surf(?:net)?\.nl|sks-keyservers\.net|pgpkeys\.eu|keys\.mailvelope\.com)"
        r"[^\s\"'<>]*"
        r"|https?://[^\s\"'<>]*/pks/lookup[^\s\"'<>]*", I)
    block_old = re.compile(r"-----BEGIN PGP (PUBLIC|PRIVATE) KEY BLOCK-----(.*?)-----END PGP \1 KEY BLOCK-----", S)
    generator_split_old = re.compile(r"\s*(?:[,;]|\s+and\s+)\s*")
    generator_split_new = re.compile(r"(?:(?<!\s)\s+)?[,;]\s*|(?<!\s)\s+and(?=\s)\s*")
    generator_chunk = (r"^(?P<tech>[A-Za-z][A-Za-z0-9 .+\-]*?)"
                       r"(?:%s\s+v?(?P<ver>\d+(?:\.\d+){0,3}[A-Za-z0-9.+\-]*))?$")
    chunk_old, chunk_new = re.compile(generator_chunk % ""), re.compile(generator_chunk % r"(?<!\s)")
    # The first bucket shape is capped at a DNS name; the second lost an
    # ambiguity that made it exponential, so the old one only gets short text.
    s3_host_old = re.compile(r"^(?P<b>[a-z0-9][a-z0-9.\-]*)\.s3(?:[.\-][a-z0-9]+)*\.amazonaws\.com(?:[/:?#]|$)")
    s3_path_old = re.compile(r"^s3(?:[.\-][a-z0-9\-]+)*\.amazonaws\.com/(?P<b>[a-z0-9._\-]+)")
    begin, end = "-----BEGIN PGP %s KEY BLOCK-----", "-----END PGP %s KEY BLOCK-----"

    def strip_old(text: str) -> str:
        return div_old.sub("", script_old.sub("", toolbar_old.sub("", text)))

    def match_groups(p, text):
        m = p.match(text)
        return m.groupdict() if m else None

    return [
        Case(
            "comment_credentials.iter_comments",
            lambda t: [m.group(1) for m in comment_old.finditer(t)], lambda t: [body for _start, body in extract.iter_comments(t)],
            ["<!--", "-->", "a", " ", "-", ">", "<!", "\n", "text", "--"],
            examples=["<!--a--><!-- b <!-- c -->x<!---->y<!--z", "<!-->x-->", "<!--->", "<!---->"],
        ),
        Case(
            "helpers.strip_wayback_artifacts", strip_old, helpers.strip_wayback_artifacts,
            ["<script", "<SCRIPT", " ", "x", 'src="/_static/', 'SRC="/_STATIC/', "js/a.js", '"', ">", "</script>", "</SCRIPT>", "\n",
             "<!-- BEGIN WAYBACK TOOLBAR INSERT -->", "<!-- END WAYBACK TOOLBAR INSERT -->",
             '<div id="wm-ipp-base"', '<div\n ID="WM-IPP-BASE"', "</div>", "</DIV>", "<p>"],
            examples=[extractor_corpus.wayback_page(),
                      '<script src="/_static/a.js"></script>', '<scriptsrc="/_static/a.js"></script>',
                      '<script a src="/_static/a" src="/_static/b></script><script>"</script>',
                      '<script <script x src="/_static/a.js">1</script>2</script>'],
            max_tokens=30,
        ),
        Case(
            "rss._strip_stylesheet_links", lambda t: stylesheet_old.sub("", t), rss._strip_stylesheet_links,
            ["<link", "<LINK", "<linkx", " ", "rel", "REL", "=", '"', "'", "stylesheet", "StyleSheet", ">", "href=x", "a", "\n",
             " rel=stylesheet", ' rel="stylesheet"', "<link ", " REL = 'STYLESHEET' "],
            examples=['<link rel="stylesheet" href="/feed.xml"><link rel=alternate href=/rss>',
                      "<link href=a <link rel=stylesheet>b", "<LINK REL=STYLESHEET HREF=/style.css>"],
        ),
        Case(
            "rss._feed_urls", lambda t: [m.group(0) for m in feed_old.finditer(t)], lambda t: list(rss._feed_urls(t)),
            ["http://", "https://", "HTTP://", "a.fr", "/feed", "/feed/", "/rss.xml", "/RSS", "/feeds/posts/default",
             "?", "/-/x", "?feed=rss2", "&a=1", " ", '"', "<", "x", "/"],
            examples=["https://blog.acme.fr/feed/ http://acme.fr/rss.xml", "href=http://news.acme.fr/rss.xml>",
                      "https://feedly.com/i/subscription/feed/https://blog.acme.fr/feed/",
                      "https://a.blogspot.com/feeds/posts/default/-/tag?alt=rss", "https:///feed", "http://feed"],
        ),
        Case(
            "pgp._keyserver_urls", lambda t: [m.group(0) for m in keyserver_old.finditer(t)], lambda t: list(pgp._keyserver_urls(t)),
            ["https://", "http://", "HTTPS://PGP.MIT.EDU", "keys.openpgp.org", "pgp.mit.edu", "a.", "x", "/pks/lookup", "/PKS/Lookup",
             "?q=1", " ", '"', "/", ".", "-"],
            examples=["https://keys.openpgp.org/search?q=0xDEADBEEF", "https://pgp.example.org/pks/lookup?op=get&search=0x12",
                      "https://web.archive.org/web/2015/http://pgp.mit.edu/pks/lookup?search=a",
                      "https://example.org/x?u=https://keys.openpgp.org/a"],
        ),
        Case(
            "pgp._pgp_blocks", lambda t: [m.groups() for m in block_old.finditer(t)], lambda t: list(pgp._pgp_blocks(t)),
            [begin % "PUBLIC", begin % "PRIVATE", end % "PUBLIC", end % "PRIVATE", "abc", "\n", " ", "-----"],
            examples=[f"{begin % 'PUBLIC'}\nmQEN\n{end % 'PUBLIC'}", f"{begin % 'PUBLIC'}a{begin % 'PRIVATE'}b{end % 'PRIVATE'}c{end % 'PUBLIC'}"],
        ),
        Case(
            "jwt_extract.jwt_matches",
            lambda t: [m.span() for m in patterns.JWT_RE.finditer(t)], lambda t: [m.span() for m in jwt_extract.jwt_matches(t)],
            ["eyJ", "hbGciOiJIUzI1", "abc", ".", "-", "_", " ", '"', "0123456789", "x",
             "eyJhbGciOiJIUzI1NiJ9", ".eyJzdWIiOiIxMjM0NTY3", ".abcdefghijkl", ".eyJ"],
            examples=['"eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c"',
                      "Bearer_eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.abcdefghijklmnop"],
        ),
        Case(
            "technologies.generator_split",
            lambda t: generator_split_old.split(t), lambda t: generator_split_new.split(t),
            ["WordPress", "6.4", " ", "  ", ",", ";", "and", "\t", "a", "n", "d"],
            examples=["WordPress 6.4; WP Rocket 3.17; Yoast SEO", "Hugo and Netlify", "a, ,b", "a ,  b and  c;d"],
            on_corpus=False,
        ),
        Case(
            "technologies.generator_chunk",
            lambda t: match_groups(chunk_old, t), lambda t: match_groups(chunk_new, t),
            ["WP", "Rocket", " ", "  ", "\t", "v", "3.17", "1", ".", "-", "+", "!", "a"],
            examples=["WP Rocket 3.17.1.4", "Joomla 1.5", "Drupal", "Hugo  v0.118.2", "plugin-name:5.5.6"],
            on_corpus=False,
        ),
        Case(
            "helpers._BUCKET_SHAPES[s3 host]",
            lambda t: match_groups(s3_host_old, t), lambda t: match_groups(helpers._BUCKET_SHAPES[0][0], t),
            ["acme", "a", ".", "-", ".s3", "eu-west-1", ".amazonaws.com", "/", ":", "x", "?",
             "acme.s3", ".s3.amazonaws.com", ".s3-eu-west-1.amazonaws.com/"],
            examples=["acme.s3.amazonaws.com/a.png", "acme.s3-backup.s3.eu-west-1.amazonaws.com", "a.s3.s3x.eu.amazonaws.com:443"],
            on_corpus=False,
        ),
        Case(
            "helpers._BUCKET_SHAPES[s3 path]",
            lambda t: match_groups(s3_path_old, t), lambda t: match_groups(helpers._BUCKET_SHAPES[1][0], t),
            ["s3", "-", ".", "eu", "west", "1", "amazonaws", ".amazonaws.com/", "bucket", "/",
             "s3.amazonaws.com/", "s3-eu-west-1", "s3.eu"],
            examples=["s3.amazonaws.com/my.bucket/a", "s3-eu-west-1.amazonaws.com/b", "s3.dualstack.us-east-1.amazonaws.com/b/c",
                      "s3--x.amazonaws.com/b", "s3.-.a-.amazonaws.com/b"],
            max_tokens=14, on_corpus=False,
        ),
    ]


CASES = _label_cases() + _run_cases() + _prefix_cases() + _function_cases()


def _corpus() -> dict[str, str]:
    pages = extractor_corpus.build(scale=0.05)
    pages["hostile"] = extractor_corpus.hostile_page(scale=0.01)
    return pages


_CORPUS = _corpus()


def _random_texts(case: Case):
    rng = random.Random(case.name)
    for _ in range(_FUZZ_STRINGS):
        yield "".join(rng.choice(case.tokens) for _ in range(rng.randint(1, case.max_tokens)))


@pytest.mark.parametrize("case", CASES, ids=[c.name for c in CASES])
def test_rewrite_finds_what_the_old_pattern_found(case):
    texts = list(case.examples) + list(_random_texts(case))
    if case.on_corpus:
        texts += list(_CORPUS.values())
    compared = 0
    for text in texts:
        if case.unless is not None and case.unless(text):
            continue
        compared += 1
        assert case.current(text) == case.legacy(text), f"{case.name} differs on {text[:300]!r}"
    # The exclusions must stay the exception, or the test proves nothing.
    assert compared > 0.6 * len(texts)


def test_random_strings_do_exercise_the_patterns():
    """A fuzz that never produces a match would pass whatever the rewrite."""
    for case in CASES:
        hits = sum(1 for text in _random_texts(case) if case.legacy(text) not in (None, False, [], text, [text]))
        assert hits >= 60, f"{case.name}: only {hits} random strings matched"


def test_obfuscated_email_no_longer_reads_a_second_address_out_of_the_first():
    """The one result that changes, on purpose (see ``glued`` above)."""
    text = "jean [at] acme [dot] com2x [at] bar [dot] org"
    assert [m.group(1) for m in unwrap(patterns.EMAIL_OBFUSCATED_AT_RE).finditer(text)] == ["jean"]


def test_bucket_key_no_longer_hangs_on_a_run_of_hyphens():
    """``s3`` plus 60 hyphens used to split 2^60 ways in the path-style shape:
    one 130-byte page held the extraction thread for hours."""
    assert helpers.bucket_key("s3" + "-" * 60 + "x.s3.amazonaws.comX") == "s3" + "-" * 60 + "x.s3.amazonaws.comx"
    assert helpers.bucket_key("https://s3-eu-west-1.amazonaws.com/my.bucket/a.png") == "s3:my.bucket"
