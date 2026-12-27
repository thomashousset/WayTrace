"""A synthetic Wayback Machine for the capture tool.

It holds the archives of a handful of fictitious sites under the reserved
``.example`` top-level domain (RFC 2606): the capture index of each, the HTML
of every capture, and the bytes of a few icons. Nothing here is real and
nothing is fetched: every page is generated from the tables below, the same
way on every run (no clock, no unseeded randomness), so two captures of the
same screen differ only when the interface does.

The main site, ``acme-industries.example``, is written to look like twenty
years of a mid-sized company's web presence: a hand-made PHP site, then a
WordPress one, then a JavaScript application. Each era plants what a real one
leaves behind (addresses, tracker ids, forgotten test pages, keys pasted into
a script), so the real extractors find something in most categories. Every
secret is a visible fake: keys spell FAKE, passwords say so, phone numbers
come from the ranges reserved for fiction.

The other names exist to reach one state each: an archive with almost nothing
in it, one with no page at all, one the index refuses, one the index never
answers for, and two whose download never finishes (a running scan needs a
site that keeps it busy).
"""
from __future__ import annotations

import base64
import hashlib
import json
import random
import struct
import zlib
from functools import lru_cache
from urllib.parse import urlsplit

import synthetic_files

DOMAIN = "acme-industries.example"
SPARSE_DOMAIN = "quiet-harbour.example"       # three captures, a handful of findings
NO_PAGE_DOMAIN = "paper-archive.example"      # captures, none of them a page
REFUSED_DOMAIN = "walled-garden.example"      # the index answers 403
TIMEOUT_DOMAIN = "slow-index.example"         # the index does not answer in time
RUNNING_DOMAIN = "northwind-logistics.example"   # its download stalls part-way
QUEUED_DOMAINS = ("harbour-freight.example", "lumen-press.example")
# Two sites that have something of the main one: the same people, accounts and
# company number on the first, a tag manager and a mailbox on the second.
SISTER_DOMAIN = "meridian-outillage.example"
SUPPLIER_DOMAIN = "forge-valley.example"

# How many pages of RUNNING_DOMAIN are delivered before its download stalls.
RUNNING_STALLS_AT = 132


class IndexRefused(Exception):
    """The synthetic index refuses this domain, as archive.org does for a few."""


class IndexTimeout(Exception):
    """The synthetic index does not answer for this domain."""


# ---------------------------------------------------------------------------
# Fakes that still have the shape the extractors look for
# ---------------------------------------------------------------------------

def _fake(prefix: str, length: int, alphabet: str = "FAKEfake0000") -> str:
    """``prefix`` followed by ``length`` characters that spell FAKE."""
    return prefix + (alphabet * (length // len(alphabet) + 1))[:length]


def _luhn_digit(digits: str) -> str:
    total = 0
    for i, ch in enumerate(reversed(digits)):
        n = int(ch)
        if i % 2 == 0:
            n *= 2
            if n > 9:
                n -= 9
        total += n
    return str((10 - total % 10) % 10)


# A SIREN is nine digits passing the Luhn check. This one is built from a
# counting sequence, so it reads as a placeholder and still validates.
SIREN = "12345678" + _luhn_digit("12345678")
SIRET = SIREN + "0001" + _luhn_digit(SIREN + "0001")
TVA = "FR%02d%s" % ((12 + 3 * (int(SIREN) % 97)) % 97, SIREN)


def _b64url(obj: dict) -> str:
    raw = json.dumps(obj, separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


JWT = ".".join((
    _b64url({"alg": "HS256", "typ": "JWT"}),
    _b64url({"sub": "svc-reporting", "role": "admin", "email": "reporting@" + DOMAIN,
             "iss": "intranet." + DOMAIN, "iat": 1552000000, "exp": 1867360000}),
    _fake("", 43, "FAKEsignatureFAKE"),
))

KEYS = {
    "google_maps": _fake("AIza", 35, "SyFAKE_waytrace_demo_key_"),
    "google_maps_old": _fake("AIza", 35, "SyFAKE_old_site_map_key_"),
    "stripe_secret": _fake("sk_live_", 32),
    "stripe_public": _fake("pk_live_", 32),
    "stripe_test": _fake("pk_test_", 28),
    "aws": _fake("AKIA", 16, "FAKEFAKE0000"),
    "sendgrid": "SG." + _fake("", 22) + "." + _fake("", 43),
    "mailgun": _fake("key-", 32, "fake0000"),
    "github": _fake("ghp_", 36),
    "twilio": "AC" + "0123456789abcdef" * 2,
    "slack": "hooks.slack.com/services/TFAKE0000/BFAKE0000/" + _fake("", 24),
}

# Numbers nobody can be reached at: the ranges ARCEP, Ofcom and the NANP set
# aside for fiction.
PHONES_FR = ["01 99 00 12 34", "01 99 00 56 78", "04 65 71 20 20", "05 36 49 10 10", "06 39 98 12 12"]
PHONES_INTL = ["+33 1 99 00 12 34", "+33 4 65 71 20 20", "+44 20 7946 0958", "+1 212 555 0147"]

PEOPLE = [
    # (name, role, mailbox, first year on the site, last year on the site)
    ("Jeanne Martin", "Directrice générale", "j.martin", 2004, 2025),
    ("Alain Durand", "Directeur technique", "a.durand", 2004, 2013),
    ("Sofia Keller", "Head of Engineering", "sofia.keller", 2014, 2025),
    ("Marc Petit", "Responsable commercial", "m.petit", 2006, 2018),
    ("Nora Haddad", "Head of Sales EMEA", "nora.haddad", 2019, 2025),
    ("Pierre Lefebvre", "Webmaster", "p.lefebvre", 2004, 2009),
    ("Camille Rousseau", "Responsable RH", "camille.rousseau", 2010, 2022),
    ("Luca Moretti", "Security Lead", "luca.moretti", 2018, 2025),
    ("Hannah Vogel", "Product Manager", "hannah.vogel", 2016, 2024),
    ("Thomas Girard", "Responsable qualité", "t.girard", 2007, 2016),
    ("Aïcha Benali", "Customer Success", "aicha.benali", 2020, 2025),
    ("Oliver Grant", "Press Officer", "oliver.grant", 2012, 2021),
    ("Inès Fontaine", "Juriste", "ines.fontaine", 2015, 2025),
    ("Mateo Alvarez", "Data Engineer", "mateo.alvarez", 2021, 2025),
    ("Claire Dubois", "Assistante de direction", "c.dubois", 2005, 2012),
    ("Yann Le Gall", "DevOps", "yann.legall", 2017, 2023),
]

MAILBOXES = [
    # (mailbox, first year, last year)
    ("contact", 2004, 2025), ("webmaster", 2004, 2009), ("commercial", 2004, 2016),
    ("sales", 2012, 2025), ("press", 2010, 2025), ("presse", 2006, 2011),
    ("careers", 2014, 2025), ("recrutement", 2007, 2015), ("rh", 2007, 2019),
    ("support", 2010, 2025), ("sav", 2005, 2012), ("billing", 2015, 2025),
    ("security", 2018, 2025), ("privacy", 2018, 2025), ("dpo", 2018, 2025),
    ("partners", 2013, 2025), ("export", 2006, 2014), ("qualite", 2007, 2016),
    ("sales-emea", 2019, 2025), ("investors", 2016, 2025), ("legal", 2015, 2025),
]

PRODUCT_WORDS = [
    "valve", "actuator", "sensor", "pump", "relay", "gauge", "manifold", "coupling",
    "filter", "bearing", "gearbox", "controller", "encoder", "damper", "nozzle",
]
PRODUCT_SERIES = ["AX", "BR", "CT", "DL", "EV"]
PRODUCTS = [
    (f"{series.lower()}-{n * 100}-{word}", f"{series}-{n * 100} {word.title()}")
    for i, word in enumerate(PRODUCT_WORDS[:12])
    for series, n in ((PRODUCT_SERIES[i % 5], 1 + i % 4), (PRODUCT_SERIES[(i + 2) % 5], 5 + i % 3))
]

PARTNERS = [
    "aldergrove-steel", "baltic-hydraulics", "cobalt-robotics", "delta-foundry", "everest-polymers",
    "fairwind-energy", "granite-tooling", "helix-automation", "ironbridge-logistics", "juniper-controls",
    "kestrel-avionics", "lakeside-machining", "meridian-sensors", "northgate-plastics", "orchard-labs",
    "pinnacle-castings", "quartz-instruments", "redwood-pneumatics", "silverline-rail", "tidewater-marine",
    "umbra-optics", "vanguard-forge", "westfield-composites", "yellowstone-drives", "zenith-metrology",
    "ambergate-chemicals", "bluepeak-mining", "crestline-packaging", "dovetail-carpentry", "emberglow-furnaces",
]

BLOG_TOPICS = [
    "new-production-line", "iso-9001-certification", "hannover-messe", "open-day", "annual-results",
    "predictive-maintenance", "apprenticeship-programme", "energy-savings", "customer-story", "factory-tour",
    "safety-record", "plant-extension", "export-award", "sustainability-report", "digital-twin",
    "supplier-day", "new-catalogue", "service-contract", "training-centre", "research-partnership",
]

COMMENTS = {
    1: [
        "TODO: retirer le compte de test admin / changeme-not-real avant la mise en ligne",
        "Mirrored from intranet.acme-industries.example/site_v2 by plefebvre",
        "Ancien menu, a garder pour retour arriere",
        "Page generee par backoffice v3 sur srv-web-02 (10.12.4.21)",
        "FIXME le formulaire poste encore vers /cgi-bin/formmail.pl",
        "Compteur de visites desactive le 12/03/2007",
    ],
    2: [
        "TODO: remove the staging banner before go-live",
        "build 4.2.1 by jmartin on srv-build-02",
        "Temporary fix for IE8, see ticket ACME-1482",
        "Theme acme2012 child, do not edit: changes are overwritten by the deploy script",
        "Debug: db host is 10.12.4.17, replica 10.12.4.18",
        "Legacy tracking kept for the sales dashboard, ask Marc before removing",
    ],
    3: [
        "TODO(sofia): move the feature flags out of the page before the audit",
        ("Deployment note left by the agency: the pricing table below is rendered from the staging "
         "feed until the ERP export is fixed, so the figures shown to visitors may lag the catalogue "
         "by up to a day; do not announce the new tariffs before the nightly job on web-prod-3 has "
         "run twice without errors, and ask Yann before touching the cache rules, the purge takes "
         "forty minutes and the old /backoffice/ redirects break while it runs"),
        "SSR cache key v7, purge with /internal/purge?token=not-a-real-token",
        "Rendered by web-prod-3 in eu-west-3",
        "A/B test checkout-v2 running until the end of Q3",
        "Fallback for the old /backoffice/ links, remove once redirects are in place",
        "i18n: strings missing for de-DE and it-IT, see ACME-9920",
    ],
}

LONG_QUERY = ("utm_source=newsletter&utm_medium=email&utm_campaign=spring-catalogue-2019"
              "&utm_content=hero-banner-variant-b&session=FAKEfake0000FAKEfake0000FAKEfake0000"
              "&redirect=%2Fcustomer%2Forders%2Fhistory%3Fpage%3D12%26sort%3Ddate_desc%26filter%3Dunpaid"
              "&locale=fr-FR&currency=EUR&ref=partner-portal-homepage-carousel-slot-3")


def era(ts: str) -> int:
    """1: the hand-made site, 2: the WordPress years, 3: the application."""
    year = int(ts[:4])
    return 1 if year <= 2009 else 2 if year <= 2016 else 3


# ---------------------------------------------------------------------------
# What was captured, and when
# ---------------------------------------------------------------------------

def _stamp(year: int, month: int, salt: str) -> str:
    """A full 14-digit timestamp for a month, stable for a given salt."""
    h = int(hashlib.md5(f"{year}{month}{salt}".encode()).hexdigest(), 16)
    return "%04d%02d%02d%02d%02d%02d" % (year, month, 1 + h % 27, h // 27 % 24, h // 648 % 60, h // 38880 % 60)


def _months(first: tuple[int, int], last: tuple[int, int], every: int, salt: str) -> list[str]:
    """One capture every ``every`` months from ``first``, and one in ``last``:
    a page that was still up at the end was crawled in the final month."""
    out = []
    y, m = first
    while (y, m) < last:
        out.append(_stamp(y, m, salt))
        m += every
        while m > 12:
            m -= 12
            y += 1
    out.append(_stamp(last[0], last[1], salt))
    return out


def digest_of(html: str) -> str:
    """The digest an index gives a body: its SHA-1, in base 32. A file this
    archive has no body for (a style sheet, a PDF, an error page) has one made
    from its address and date instead."""
    return base64.b32encode(hashlib.sha1(html.encode("utf-8")).digest()).decode()


# The last crawl of the main site: what it carries is "still there".
LAST_CRAWL = (2025, 6)


def _acme_pages() -> list[tuple[str, str, list[str]]]:
    """(host, path, capture timestamps) for every page of the main site."""
    rng = random.Random(7)
    www, bare = "www." + DOMAIN, DOMAIN
    end = LAST_CRAWL
    pages: list[tuple[str, str, list[str]]] = []

    def add(host, path, first, last, every):
        pages.append((host, path, _months(first, last, every, host + path)))

    # The pages that lived through every redesign.
    add(www, "/", (2004, 3), end, 5)
    add(bare, "/", (2004, 3), end, 30)
    add(www, "/contact", (2004, 4), end, 14)
    add(www, "/about", (2004, 5), end, 26)
    add(www, "/team", (2005, 1), end, 13)
    add(www, "/legal", (2006, 2), end, 40)
    add(www, "/partners", (2006, 6), end, 17)
    add(www, "/press", (2006, 9), end, 21)
    add(www, "/downloads", (2005, 3), (2024, 11), 23)
    add(www, "/careers", (2007, 1), end, 19)
    add(www, "/products", (2004, 6), end, 31)
    add(www, "/security", (2018, 5), end, 20)
    add(www, "/privacy", (2018, 5), end, 44)
    # Era 1 leftovers.
    add(www, "/index.php", (2004, 3), (2009, 11), 22)
    add(www, "/produits.php", (2004, 3), (2009, 10), 34)
    add(www, "/contact.php", (2004, 3), (2009, 12), 35)
    add(www, "/backoffice/", (2008, 2), (2011, 8), 21)
    add(www, "/backup/", (2011, 3), (2011, 3), 1)
    add(www, "/debug.php", (2012, 9), (2012, 9), 1)
    add(www, "/phpinfo.php", (2009, 5), (2009, 5), 1)
    # Era 2 and 3.
    add(www, "/login", (2010, 3), end, 46)
    add(www, "/checkout", (2015, 3), end, 12)
    add(www, "/account", (2017, 2), end, 50)
    add(www, "/support", (2010, 6), end, 23)
    add(www, "/developers", (2019, 1), end, 12)
    add(www, "/newsletter", (2012, 4), (2023, 9), 45)
    add(www, "/sitemap", (2010, 2), (2025, 1), 60)

    for slug, _name in PRODUCTS:
        first = (2004 + rng.randrange(0, 14), 1 + rng.randrange(12))
        last = (min(2025, first[0] + 3 + rng.randrange(0, 14)), 1 + rng.randrange(6))
        add(www, f"/products/{slug}", first, last, 70 + rng.randrange(60))
    for i, topic in enumerate(BLOG_TOPICS + BLOG_TOPICS[:10]):
        year = 2008 + (i * 17) // len(BLOG_TOPICS) % 17
        month = 1 + (i * 5) % 12
        host = "blog." + DOMAIN if year >= 2011 else www
        # Most posts were captured once, soon after publication: nothing can
        # be said later about what they stopped saying.
        last = (year, month) if i % 3 else (min(2025, year + 4), 1 + month % 6)
        add(host, f"/{year}/{month:02d}/{topic}-{i + 1}", (year, month), last, 200)

    add("blog." + DOMAIN, "/", (2011, 1), end, 40)
    add("shop." + DOMAIN, "/", (2012, 1), (2021, 5), 28)
    add("shop." + DOMAIN, "/cart", (2013, 2), (2021, 5), 60)
    add("shop." + DOMAIN, "/catalogue", (2012, 4), (2021, 2), 50)
    add("careers." + DOMAIN, "/", (2019, 2), end, 30)
    add("support." + DOMAIN, "/", (2016, 4), end, 34)
    add("docs." + DOMAIN, "/", (2019, 6), end, 25)
    add("docs." + DOMAIN, "/api/authentication", (2019, 8), (2025, 4), 40)
    add("docs." + DOMAIN, "/api/webhooks", (2020, 2), (2025, 4), 45)
    add("status." + DOMAIN, "/", (2020, 1), end, 33)
    add("staging." + DOMAIN, "/", (2021, 6), (2021, 8), 2)
    add("staging." + DOMAIN, "/checkout", (2021, 7), (2021, 7), 1)
    add("intranet." + DOMAIN, "/", (2009, 3), (2011, 4), 25)
    add("intranet." + DOMAIN, "/annuaire", (2010, 1), (2010, 1), 1)
    add("extranet." + DOMAIN, "/", (2013, 5), (2018, 9), 40)
    add("old." + DOMAIN, "/", (2010, 2), (2012, 6), 28)
    add("m." + DOMAIN, "/", (2012, 9), (2016, 3), 30)
    add("dev." + DOMAIN, "/", (2018, 3), (2018, 3), 1)
    return pages


@lru_cache(maxsize=1)
def _acme_index() -> tuple[tuple[dict, ...], dict]:
    """The capture index of the main site, and its pages by (url, timestamp)."""
    rows: list[dict] = []
    known: dict[tuple[str, str], tuple[str, str]] = {}
    for host, path, stamps in _acme_pages():
        for ts in stamps:
            scheme = "https" if int(ts[:4]) >= 2017 else "http"
            url = f"{scheme}://{host}{path}"
            again = int(hashlib.md5((url + ts).encode()).hexdigest(), 16)
            stamps_this_year = [ts] + [
                _stamp(int(ts[:4]), month, url + str(k))
                for k, month in enumerate(range(int(ts[4:6]) + 1, 13)) if (again >> k) % 3 == 0]
            for stamp in stamps_this_year:
                if (int(stamp[:4]), int(stamp[4:6])) > LAST_CRAWL:
                    continue
                # The digest is that of the page itself, as in a real index: two
                # captures share one when they read the same, whatever the date
                # and the address, and only then.
                rows.append({"timestamp": stamp, "url": url, "status": "200", "mimetype": "text/html",
                             "digest": digest_of(_acme_html(host, path, stamp)[0])})
                known[(url, stamp)] = (host, path)
    # What an index also holds and a scan never reads: style sheets, scripts,
    # images, documents, redirects and dead links.
    rng = random.Random(11)
    extras = [("/css/style.css", "text/css"), ("/js/menu.js", "application/javascript"),
              ("/wp-content/themes/acme2012/style.css", "text/css"),
              ("/_next/static/chunks/main.js", "application/javascript"),
              ("/favicon.ico", "image/vnd.microsoft.icon"), ("/images/logo.gif", "image/gif"),
              ("/docs/catalogue.pdf", "application/pdf"), ("/robots.txt", "text/plain"),
              ("/sitemap.xml", "text/xml"), ("/feed/", "application/rss+xml")]
    for path, mime in extras:
        for ts in _months((2004 + rng.randrange(8), 1 + rng.randrange(12)), (2025, 5), 1 + rng.randrange(3), path):
            text = synthetic_files.body(path, ts, DOMAIN)
            rows.append({"timestamp": ts, "url": f"http://www.{DOMAIN}{path}", "status": "200", "mimetype": mime,
                         "digest": (hashlib.sha1((path + ts).encode()).hexdigest()[:32].upper() if text is None
                                    else synthetic_files.digest(text))})
    rows.extend(synthetic_files.rows(DOMAIN))
    for i in range(260):
        ts = _stamp(2005 + i % 20, 1 + i % 12, f"gone{i}")
        rows.append({"timestamp": ts, "url": f"http://www.{DOMAIN}/old/page-{i}.php",
                     "status": "404" if i % 2 else "301", "mimetype": "text/html",
                     "digest": hashlib.sha1(f"gone{i}".encode()).hexdigest()[:32].upper()})
    rows.extend(_acme_inventory_rows())
    rows.sort(key=lambda r: (r["timestamp"], r["url"]))
    return tuple(rows), known


def _acme_inventory_rows() -> list[dict]:
    """What the URL inventory of the main site is made of beyond its pages:
    pages that went away with a capture to show it, files nobody linked to,
    and old forms of an address that only redirect to the one that answers.
    None of these rows is an HTML page answered 200, so none of them changes
    what a scan downloads or what the report finds: only the inventory."""
    www = f"www.{DOMAIN}"
    out: list[dict] = []

    def row(year: int, month: int, url: str, status: str, mime: str) -> None:
        out.append({"timestamp": _stamp(year, month, url + status), "url": url, "status": status,
                    "mimetype": mime,
                    "digest": hashlib.sha1(f"{url}{year}{month}{status}".encode()).hexdigest()[:32].upper()})

    def scheme(year: int) -> str:
        return "https" if year >= 2017 else "http"

    # Pages of the site that the archive came back to and did not find: each
    # one's last capture answered 200 is in _acme_pages, these come after.
    for path, captures, status in (
            ("/backoffice/", ((2012, 2), (2013, 5)), "404"),
            ("/phpinfo.php", ((2010, 1),), "404"),
            ("/debug.php", ((2013, 3),), "410"),
            ("/downloads", ((2025, 3),), "404"),
            ("/backup/", ((2012, 6),), "404")):
        for year, month in captures:
            row(year, month, f"{scheme(year)}://{www}{path}", status, "text/html")
    # The newsletter page now redirects, from the very URL that answered 200.
    row(2024, 2, f"https://{www}/newsletter", "301", "text/html")
    # The old http:// links of pages that are still there: they redirect to
    # the https:// form, which answers. Not a removal.
    for path in ("/contact", "/about", "/team", "/careers", "/products"):
        for year in (2019, 2022, 2025):
            row(year, 3, f"http://{www}{path}", "301", "text/html")
    # The staging host started asking for a password: proves nothing.
    row(2021, 11, f"https://staging.{DOMAIN}/", "401", "text/html")
    # Files whose name alone says they should not have been public.
    row(2011, 3, f"http://{www}/backup/acme-site-2011.sql.gz", "200", "application/gzip")
    row(2012, 2, f"http://{www}/old/wp-config.php.bak", "200", "text/plain")
    row(2013, 1, f"http://{www}/old/wp-config.php.bak", "404", "text/html")
    row(2020, 2, f"https://{www}/.git/config", "200", "text/plain")
    row(2020, 9, f"https://{www}/.git/config", "404", "text/html")
    row(2019, 5, f"https://{www}/.env", "404", "text/html")
    row(2016, 6, f"http://{www}/exports/clients-2016.xlsx", "200",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    row(2014, 7, f"http://{www}/logs/error.log", "200", "text/plain")
    # Documents, one of them withdrawn.
    for year, month in ((2015, 2), (2015, 9), (2016, 8)):
        row(year, month, f"http://{www}/docs/tarifs-2015.pdf", "200", "application/pdf")
    row(2017, 4, f"https://{www}/docs/tarifs-2015.pdf", "404", "text/html")
    row(2018, 10, f"https://{www}/press/kit-presse-2018.zip", "200", "application/zip")
    row(2023, 5, f"https://docs.{DOMAIN}/openapi.json", "200", "application/json")
    return out


def _simple_index(domain: str, stamps: list[str], mime: str = "text/html") -> list[dict]:
    return [{"timestamp": ts, "url": f"http://{domain}/", "status": "200", "mimetype": mime,
             "digest": digest_of(_sparse_html(ts) if mime == "text/html" else domain + ts)} for ts in stamps]


_RELATED = {
    # domain -> its paths, and the captures of each
    SISTER_DOMAIN: (("/", "/contact", "/mentions-legales", "/equipe"),
                    ["20090314101500", "20100622080000", "20110918093000", "20130405160000", "20141120110000", "20160212140000"]),
    SUPPLIER_DOMAIN: (("/", "/contact"), ["20150908101500", "20180419080000", "20200703093000", "20230516160000"]),
}


def _related_index(domain: str) -> list[dict]:
    paths, stamps = _RELATED[domain]
    rows = [{"timestamp": ts, "url": f"http://www.{domain}{path}", "status": "200", "mimetype": "text/html",
             "digest": digest_of(_related_html(domain, path, ts))} for ts in stamps for path in paths]
    rows.sort(key=lambda r: (r["timestamp"], r["url"]))
    return rows


def _running_index(domain: str) -> list[dict]:
    rows = []
    for i in range(400):
        ts = _stamp(2009 + i % 16, 1 + (i * 7) % 12, f"{domain}{i}")
        path = "/" if i % 9 == 0 else f"/services/{PRODUCT_WORDS[i % 15]}-{i}"
        url = f"https://www.{domain}{path}"
        rows.append({"timestamp": ts, "url": url, "status": "200", "mimetype": "text/html",
                     "digest": digest_of(_running_html(domain, url, ts))})
    rows.sort(key=lambda r: (r["timestamp"], r["url"]))
    return rows


def index(domain: str) -> list[dict]:
    """Every capture the synthetic archive holds for ``domain``, as the rows
    the real index parser produces (timestamp, url, status, mimetype, digest).

    Raises IndexRefused or IndexTimeout for the two domains that exist to
    show those states. A domain nobody declared has no capture at all."""
    domain = (domain or "").lower()
    if domain == REFUSED_DOMAIN:
        raise IndexRefused(domain)
    if domain == TIMEOUT_DOMAIN:
        raise IndexTimeout(domain)
    if domain == DOMAIN:
        return [dict(row) for row in _acme_index()[0]]
    if domain == SPARSE_DOMAIN:
        return _simple_index(domain, ["20190412101500", "20210903080000", "20240118160000"])
    if domain in _RELATED:
        return _related_index(domain)
    if domain == NO_PAGE_DOMAIN:
        return _simple_index(domain, ["20150607120000", "20180220093000"], mime="application/pdf")
    if domain == RUNNING_DOMAIN or domain in QUEUED_DOMAINS:
        return _running_index(domain)
    return []


# ---------------------------------------------------------------------------
# The pages
# ---------------------------------------------------------------------------

def _on_site(first: int, last: int, year: int) -> bool:
    return first <= year <= last


def _head(ts: str, title: str, host: str, path: str, *, description: str = "") -> str:
    year, e = int(ts[:4]), era(ts)
    canonical = f"http{'s' if e == 3 else ''}://{host}{path}"
    out = [f"<title>{title}</title>"]
    if description:
        out.append(f'<meta name="description" content="{description}">')
    if e == 1:
        out += [
            '<meta http-equiv="Content-Type" content="text/html; charset=iso-8859-1">',
            '<meta name="generator" content="Microsoft FrontPage 6.0">',
            '<meta name="author" content="Pierre Lefebvre">',
            '<meta name="keywords" content="vannes, actionneurs, capteurs, pompes, industrie, Lyon">',
            '<link rel="shortcut icon" href="/favicon.ico">',
            '<link rel="stylesheet" type="text/css" href="/css/style.css">',
            '<link rel="stylesheet" type="text/css" href="/css/print.css" media="print">',
            '<script type="text/javascript" src="/js/menu.js"></script>',
            '<script type="text/javascript" src="/js/swfobject.js"></script>',
        ]
    elif e == 2:
        # The WordPress out before the first capture of the year, as for jQuery:
        # each year showed from January a release of later on (4.7.2 in 2016).
        wp = {2010: "2.9", 2011: "3.0.4", 2012: "3.3", 2013: "3.5", 2014: "3.8", 2015: "4.1", 2016: "4.4"}[year]
        # The jQuery out before the first capture of the year: 1.{year - 2003}.2
        # gave versions never published (1.9.2, 1.13.2), or not yet (1.7.2 in 2010).
        jquery = {2010: "1.3.2", 2011: "1.4.4", 2012: "1.7.1", 2013: "1.8.3", 2014: "1.10.2", 2015: "1.11.1",
                  2016: "1.11.3"}[year]
        out += [
            '<meta charset="UTF-8">',
            f'<meta name="generator" content="WordPress {wp}">',
            '<meta name="google-site-verification" content="FAKEgoogleverificationtoken0000000000000000">',
            '<meta name="msvalidate.01" content="FAKE0000FAKE0000FAKE0000FAKE0000">',
            '<meta property="og:site_name" content="Acme Industries">',
            f'<link rel="canonical" href="{canonical}">',
            '<link rel="shortcut icon" href="/wp-content/themes/acme2012/favicon.ico">',
            '<link rel="apple-touch-icon" href="/wp-content/themes/acme2012/apple-touch-icon.png">',
            f'<link rel="alternate" type="application/rss+xml" title="Acme Industries &raquo; Feed" href="http://www.{DOMAIN}/feed/">',
            f'<link rel="alternate" type="application/rss+xml" title="Acme Industries &raquo; Comments Feed" href="http://www.{DOMAIN}/comments/feed/">',
            f'<link rel="pingback" href="http://www.{DOMAIN}/xmlrpc.php">',
            f'<link rel="stylesheet" href="/wp-content/themes/acme2012/style.css?ver={wp}">',
            '<link rel="stylesheet" href="/wp-content/plugins/contact-form-7/includes/css/styles.css?ver=3.3.2">',
            '<link rel="stylesheet" href="//fonts.googleapis.com/css?family=Open+Sans:400,700">',
            f'<script src="/wp-includes/js/jquery/jquery.js?ver={jquery}"></script>',
            '<script src="/wp-content/themes/acme2012/js/slider.min.js"></script>',
            '<script src="//s7.addthis.com/js/300/addthis_widget.js#pubid=ra-fake0000fake0000"></script>',
        ]
    else:
        build = hashlib.md5(ts[:6].encode()).hexdigest()[:16]
        out += [
            '<meta charset="utf-8">',
            '<meta name="viewport" content="width=device-width, initial-scale=1">',
            '<meta name="google-site-verification" content="FAKEgoogleverificationtoken0000000000000000">',
            '<meta name="facebook-domain-verification" content="fake0000fake0000fake0000fake00">',
            f'<meta property="og:image" content="https://www.{DOMAIN}/static/brand/acme-logo-social.png">',
            '<meta name="twitter:site" content="@acme_ind">',
            '<meta name="apple-itunes-app" content="app-id=1234567890">',
            f'<link rel="canonical" href="{canonical}">',
            '<link rel="icon" type="image/png" sizes="32x32" href="/static/brand/favicon-32.png">',
            '<link rel="apple-touch-icon" sizes="180x180" href="/static/brand/apple-touch-icon.png">',
            '<link rel="mask-icon" href="/static/brand/safari-pinned-tab.svg" color="#0b5fff">',
            '<link rel="manifest" href="/site.webmanifest">',
            f'<link rel="alternate" type="application/atom+xml" title="Acme Engineering Blog" href="https://blog.{DOMAIN}/atom.xml">',
            '<link rel="preconnect" href="https://cdn.acme-industries.example">',
            f'<link rel="stylesheet" href="/_next/static/css/{build}.css">',
            f'<script src="/_next/static/chunks/webpack-{build}.js" defer></script>',
            f'<script src="/_next/static/chunks/main-{build[::-1]}.js" defer></script>',
            f'<script src="https://cdn.{DOMAIN}/js/vendor.{build[:6]}.js" defer></script>',
            '<script src="https://js.stripe.com/v3/" async></script>',
            '<script src="https://cdn.cookielaw.org/scripttemplates/otSDKStub.js" data-domain-script="0f0f0f0f-fake-4000-8000-000000000000"></script>',
        ]
    return "\n".join(out)


def _trackers(ts: str) -> str:
    year, e = int(ts[:4]), era(ts)
    if e == 1:
        if year < 2006:
            return ""
        return ('<script src="http://www.google-analytics.com/urchin.js" type="text/javascript"></script>\n'
                '<script type="text/javascript">_uacct = "UA-381234-1"; urchinTracker();</script>')
    if e == 2:
        out = ["<script>var _gaq = _gaq || []; _gaq.push(['_setAccount', 'UA-3812345-1']); _gaq.push(['_trackPageview']);</script>"]
        if year >= 2013:
            out.append("<script>!function(f,b,e,v,n,t,s){}(window,document,'script','//connect.facebook.net/en_US/fbevents.js'); fbq('init', '1234567890123456'); fbq('track', 'PageView');</script>")
        if year >= 2014:
            out.append('<script>(function(h,o,t,j,a,r){h._hjSettings={hjid:123456,hjsv:5};})(window,document,"//static.hotjar.com/c/hotjar-",".js?sv=");</script>')
        return "\n".join(out)
    out = [
        "<script>(function(w,d,s,l,i){w[l]=w[l]||[];})(window,document,'script','dataLayer','GTM-ACME123');</script>",
        '<script async src="https://www.googletagmanager.com/gtag/js?id=G-ACME0FAKE1"></script>',
        "<script>window.dataLayer = window.dataLayer || []; function gtag(){dataLayer.push(arguments);} gtag('config', 'G-ACME0FAKE1');</script>",
        '<script type="text/javascript" id="hs-script-loader" async defer src="//js.hs-scripts.com/1234567.js"></script>',
        "<script>window.intercomSettings = {app_id: 'fake0abc'}; (function(){var w=window;var ic=w.Intercom;})();</script>",
        '<script src="https://widget.intercom.io/widget/fake0abc" async></script>',
        "<script>Sentry.init({dsn: 'https://0123456789abcdef0123456789abcdef@o123456.ingest.sentry.io/1234567'});</script>",
    ]
    if year >= 2019:
        out.append('<script>_linkedin_partner_id = "1234567"; window._linkedin_data_partner_ids = ["1234567"];</script>')
        out.append("<script>!function(f,b,e,v,n,t,s){}(window,document,'script','https://connect.facebook.net/en_US/fbevents.js'); fbq('init', '1234567890123456');</script>")
    if year >= 2021:
        out.append('<script defer data-domain="acme-industries.example" src="https://plausible.io/js/script.js"></script>')
        out.append('<script>var _paq = window._paq = window._paq || []; _paq.push(["setTrackerUrl", "https://matomo.acme-industries.example/matomo.php"]); _paq.push(["setSiteId", "7"]);</script>')
    return "\n".join(out)


def _nav(ts: str) -> str:
    e = era(ts)
    if e == 1:
        links = [("index.php", "Accueil"), ("produits.php", "Produits"), ("contact.php", "Contact"),
                 ("/about", "Société"), ("/downloads", "Téléchargements"), ("/partners", "Partenaires")]
    else:
        links = [("/", "Home"), ("/products", "Products"), ("/about", "About"), ("/team", "Team"),
                 ("/careers", "Careers"), ("/press", "Press"), ("/support", "Support"), ("/contact", "Contact")]
        if e == 3:
            links += [("/developers", "Developers"), ("/security", "Security"), (f"https://status.{DOMAIN}/", "Status"),
                      (f"https://docs.{DOMAIN}/", "Docs")]
        else:
            links += [(f"http://shop.{DOMAIN}/", "Shop"), (f"http://blog.{DOMAIN}/", "Blog")]
    return "<ul class=\"nav\">" + "".join(f'<li><a href="{h}">{t}</a></li>' for h, t in links) + "</ul>"


def _socials(ts: str) -> str:
    year = int(ts[:4])
    out = []
    if year >= 2009:
        out.append('<a href="http://twitter.com/acme_ind">Twitter</a>')
        out.append('<a href="http://www.facebook.com/acmeindustries">Facebook</a>')
    if year >= 2011:
        out.append('<a href="https://www.linkedin.com/company/acme-industries">LinkedIn</a>')
        out.append('<a href="https://www.youtube.com/user/acmeindustriestv">YouTube</a>')
    if year >= 2015:
        out.append('<a href="https://www.instagram.com/acme.industries/">Instagram</a>')
        out.append('<a href="https://github.com/acme-industries">GitHub</a>')
    if year >= 2023:
        out.append('<a href="https://www.tiktok.com/@acmeindustries">TikTok</a>')
        out.append('<a href="https://mastodon.social/@acme_industries">Mastodon</a>')
    return '<div class="social">' + " ".join(out) + "</div>"


def _footer(ts: str) -> str:
    year, e = int(ts[:4]), era(ts)
    mail = "webmaster" if e == 1 else "contact"
    parts = [f'<div class="footer">&copy; {year} Acme Industries SA &middot; '
             f'<a href="mailto:{mail}@{DOMAIN}">{mail}@{DOMAIN}</a> &middot; Tél. {PHONES_FR[0]}</div>',
             _socials(ts)]
    if e == 2:
        parts.append('<a href="/sitemap">Sitemap</a> <a href="/sitemap.xml">sitemap.xml</a> <a href="/feed/">RSS</a>')
    if e == 3:
        parts.append(f'<a href="https://apps.apple.com/app/acme-field-service/id1234567890">App Store</a> '
                     f'<a href="https://play.google.com/store/apps/details?id=example.acmeindustries.fieldservice">Google Play</a> '
                     f'<a href="https://acmeindustries.statuspage.io/">System status</a> '
                     f'<a href="https://hackerone.com/acme-industries">Report a vulnerability</a> '
                     f'<a href="/sitemap.xml">Sitemap</a> <a href="/robots.txt">robots.txt</a>')
    return "\n".join(parts)


def _comment(ts: str, salt: str) -> str:
    pool = COMMENTS[era(ts)]
    pick = int(hashlib.md5((salt + ts[:4]).encode()).hexdigest(), 16)
    return f"<!-- {pool[pick % len(pool)]} -->"


def _org_jsonld(ts: str) -> str:
    if era(ts) < 3:
        return ""
    data = {
        "@context": "https://schema.org", "@type": "Organization", "name": "Acme Industries SA",
        "url": f"https://www.{DOMAIN}/", "logo": f"https://www.{DOMAIN}/static/brand/acme-logo.svg",
        "telephone": PHONES_INTL[0], "email": f"contact@{DOMAIN}",
        "address": {"@type": "PostalAddress", "streetAddress": "12 rue des Forges",
                    "addressLocality": "Lyon", "postalCode": "69007", "addressCountry": "FR"},
        "sameAs": ["https://www.linkedin.com/company/acme-industries", "https://twitter.com/acme_ind",
                   "https://github.com/acme-industries"],
        "founder": {"@type": "Person", "name": "Jeanne Martin"},
        "parentOrganization": {"@type": "Organization", "name": "Meridian Industrial Holding"},
    }
    return f'<script type="application/ld+json">{json.dumps(data)}</script>'


def _body(kind: str, host: str, path: str, ts: str) -> tuple[str, str, str]:
    """(title, description, inner HTML) of one page at one date."""
    year, e = int(ts[:4]), era(ts)
    brand = "Acme Industries"
    if kind == "home":
        news = "".join(
            f'<li><a href="/products/{slug}">{name}</a></li>'
            for slug, name in PRODUCTS[(year * 3) % 20:(year * 3) % 20 + 6])
        extra = ""
        if e == 1:
            extra = ('<img src="/images/logo.gif" alt="Acme"> <img src="/images/bandeau_accueil.jpg" alt="">'
                     '<img src="/images/compteur.gif" alt=""> <a href="/backoffice/">Espace réservé</a>'
                     f'<p>Site optimisé pour Internet Explorer 6. Contact : <a href="mailto:webmaster@{DOMAIN}">webmaster</a></p>')
        elif e == 2:
            extra = ('<img src="/wp-content/uploads/%d/03/slider-usine.jpg" alt="">' % year
                     + '<img src="/wp-content/uploads/%d/03/slider-salon.jpg" alt="">' % year
                     + '<iframe src="https://www.youtube.com/embed/FAKEvideo01" width="560" height="315"></iframe>'
                     + '<ins class="adsbygoogle" data-ad-client="ca-pub-1234567890123456" data-ad-slot="1234567890"></ins>')
        else:
            extra = ('<img src="/static/hero/plant-%d.webp" alt="">' % year
                     + f'<script id="__NEXT_DATA__" type="application/json">{{"props":{{"apiBase":"https://api.{DOMAIN}/v2","cdn":"https://cdn.{DOMAIN}","assetBucket":"https://acme-industries-assets.s3.eu-west-3.amazonaws.com/web/"}},"buildId":"{ts[:8]}"}}</script>'
                     + "<script>fetch('/api/v2/catalogue/featured?limit=6'); fetch('/api/v2/session/refresh', {method: 'POST'});</script>")
        title = {1: f"{brand} - Accueil", 2: f"{brand} | Solutions industrielles", 3: f"{brand} · Industrial components & services"}[e]
        return title, "Leader des solutions industrielles depuis 1987", f"<h1>{brand}</h1>{extra}<ul>{news}</ul>"

    if kind == "contact":
        boxes = "".join(f'<li><a href="mailto:{box}@{DOMAIN}">{box}@{DOMAIN}</a></li>'
                        for box, a, b in MAILBOXES if _on_site(a, b, year))
        phones = PHONES_FR[: 2 + e] if e < 3 else PHONES_INTL
        form = ('<form action="/cgi-bin/formmail.pl" method="post"><input type="hidden" name="recipient" value="webmaster@acme-industries.example">'
                '<input type="hidden" name="redirect" value="/merci.html"><input type="hidden" name="env_report" value="REMOTE_HOST,HTTP_USER_AGENT"></form>'
                if e == 1 else
                '<form action="/wp-admin/admin-ajax.php" method="post"><input type="hidden" name="action" value="acme_contact">'
                '<input type="hidden" name="_wpnonce" value="fake0000aa"><input type="hidden" name="env" value="preprod"></form>'
                if e == 2 else
                '<form action="/api/v2/contact" method="post"><input type="hidden" name="csrf_token" value="FAKEcsrf0000FAKEcsrf0000">'
                '<input type="hidden" name="form_id" value="contact-main"><input type="hidden" name="user_role" value="guest">'
                '<div class="g-recaptcha" data-sitekey="%s"></div></form>' % _fake("6L", 38))
        gmap = ""
        if year >= 2008:
            key = KEYS["google_maps_old"] if e == 2 else KEYS["google_maps"]
            gmap = (f'<script src="https://maps.googleapis.com/maps/api/js?key={key}&amp;callback=initMap"></script>'
                    '<iframe src="https://www.google.com/maps/embed?pb=!1m18!1m12!1m3!1d2784.0!2d4.84!3d45.74" width="600" height="450"></iframe>')
        address = "<address>Acme Industries SA, 12 rue des Forges, 69007 Lyon, France</address>"
        tel = "".join(f"<p>Tél. : {p}</p>" for p in phones) + f"<p>Fax : {PHONES_FR[1]}</p>"
        return f"Contact - {brand}", "Nous contacter", f"<h1>Contact</h1>{address}{tel}<ul>{boxes}</ul>{form}{gmap}"

    if kind == "team":
        people = [p for p in PEOPLE if _on_site(p[3], p[4], year)]
        cards = "".join(
            f'<div class="team-member"><h3 class="author">{name}</h3><p class="role">{role}</p>'
            f'<a href="mailto:{box}@{DOMAIN}">{box}@{DOMAIN}</a></div>' for name, role, box, _a, _b in people)
        ld = ""
        if e == 3:
            ld = '<script type="application/ld+json">' + json.dumps([
                {"@context": "https://schema.org", "@type": "Person", "name": name, "jobTitle": role,
                 "worksFor": {"@type": "Organization", "name": "Acme Industries SA"},
                 # Some give their address there, the others only beside their name.
                 **({"email": f"mailto:{box}@{DOMAIN}"} if first % 2 else {})}
                for name, role, box, first, _b in people]) + "</script>"
        return f"L'équipe - {brand}" if e < 3 else f"Leadership team · {brand}", "", f"<h1>Team</h1>{cards}{ld}"

    if kind == "about":
        text = ("<p>Fondée en 1987 à Lyon, Acme Industries SA conçoit et fabrique des composants "
                "pour l'industrie. Filiale de Meridian Industrial Holding depuis 2015.</p>")
        imgs = "".join(f'<img src="/media/about/usine-{year}-{i}.jpg" alt="">' for i in range(1, 4))
        video = '<iframe src="https://player.vimeo.com/video/123456789" width="640" height="360"></iframe>' if e >= 2 else ""
        return f"Qui sommes-nous - {brand}" if e < 3 else f"About us · {brand}", "Notre histoire", f"<h1>About</h1>{text}{imgs}{video}"

    if kind == "legal":
        ids = (f"<p>Acme Industries SA au capital de 1 200 000 euros. SIREN {SIREN[:3]} {SIREN[3:6]} {SIREN[6:]}, "
               f"SIRET {SIRET[:3]} {SIRET[3:6]} {SIRET[6:9]} {SIRET[9:]}, RCS Lyon B {SIREN[:3]} {SIREN[3:6]} {SIREN[6:]}. "
               f"TVA intracommunautaire : {TVA[:4]} {TVA[4:]}. Code APE 2812Z.</p>")
        host_line = {1: "Hébergeur : OVH SAS, 2 rue Kellermann, 59100 Roubaix.",
                     2: "Hébergeur : OVH SAS, 2 rue Kellermann, 59100 Roubaix.",
                     3: "Hosting: Amazon Web Services EMEA SARL, region eu-west-3. CDN: Cloudflare, Inc."}[e]
        dpo = f'<p>DPO : <a href="mailto:dpo@{DOMAIN}">dpo@{DOMAIN}</a></p>' if year >= 2018 else ""
        return f"Mentions légales - {brand}", "", f"<h1>Mentions légales</h1>{ids}<p>{host_line}</p>{dpo}"

    if kind == "partners":
        n = min(len(PARTNERS), 6 + (year - 2006) * 2)
        start = (year - 2006) % 5
        links = "".join(
            f'<li><a href="http://www.{p}.example/">{p.replace("-", " ").title()}</a> '
            f'<a href="https://www.{p}.example/partners/acme?ref=acme-industries">fiche</a></li>'
            for p in PARTNERS[start:start + n])
        logos = "".join(f'<img src="/media/partners/{p}.png" alt="">' for p in PARTNERS[start:start + n])
        return f"Partenaires - {brand}" if e < 3 else f"Partners · {brand}", "", f"<h1>Partners</h1><ul>{links}</ul>{logos}"

    if kind == "press":
        docs = "".join(
            f'<li><a href="/docs/presse/communique-{y}-{i}.pdf">Communiqué {y} n°{i}</a></li>'
            for y in range(max(2006, year - 2), year + 1) for i in (1,))
        kit = ('<a href="/docs/presse/kit-media.zip">Kit média</a> <a href="/docs/presse/logos-hd.zip">Logos HD</a> '
               f'<a href="/docs/rapport-annuel-{year - 1}.pdf">Rapport annuel {year - 1}</a>')
        who = next((p for p in PEOPLE if p[1] == "Press Officer" and _on_site(p[3], p[4], year)), None)
        contact = (f'<p class="byline">Contact presse : <span class="author">{who[0]}</span>, '
                   f'<a href="mailto:{who[2]}@{DOMAIN}">{who[0]}</a>, {PHONES_INTL[2]}</p>' if who else
                   f'<p>Contact presse : <a href="mailto:presse@{DOMAIN}">presse@{DOMAIN}</a></p>')
        return f"Espace presse - {brand}" if e < 3 else f"Newsroom · {brand}", "", f"<h1>Press</h1><ul>{docs}</ul>{kit}{contact}"

    if kind == "downloads":
        docs = "".join(
            f'<li><a href="/docs/{name}">{name}</a></li>' for name in (
                [f"catalogue-{year}.pdf", f"tarifs-{year}.xls", "cgv.pdf", "plaquette.pdf",
                 f"fiche-securite-{year % 7}.doc", "organigramme.ppt", f"certificat-iso-9001-{year - year % 3}.pdf",
                 "note-interne-rh.docx", f"audit-interne-{year - 1}.xlsx", "plan-acces.pdf"]))
        return f"Téléchargements - {brand}", "", f"<h1>Downloads</h1><ul>{docs}</ul>"

    if kind == "careers":
        mail = "recrutement" if year <= 2013 else "careers"
        boards = ""
        if year >= 2016:
            boards = ('<a href="https://jobs.lever.co/acme-industries">Open positions</a> '
                      '<a href="https://boards.greenhouse.io/acmeindustries">All jobs</a> '
                      '<a href="https://acme-industries.welcomekit.co/">Welcome to the Jungle</a>')
        leak = ""
        if year == 2018:
            leak = f"<script>var mailer = {{provider: 'sendgrid', apiKey: '{KEYS['sendgrid']}'}};</script>"
        jobs = "".join(f"<li>{t}</li>" for t in ("Technicien de maintenance", "Ingénieur méthodes", "Chargé d'affaires export"))
        return (f"Recrutement - {brand}" if e < 3 else f"Careers · {brand}", "Rejoignez-nous",
                f'<h1>Careers</h1><ul>{jobs}</ul><a href="mailto:{mail}@{DOMAIN}">{mail}@{DOMAIN}</a>{boards}{leak}')

    if kind == "products":
        items = "".join(f'<li><a href="/products/{slug}">{name}</a></li>' for slug, name in PRODUCTS)
        return f"Produits - {brand}" if e < 3 else f"Products · {brand}", "Catalogue", f"<h1>Products</h1><ul>{items}</ul>"

    if kind == "product":
        slug = path.rsplit("/", 1)[-1]
        name = dict(PRODUCTS).get(slug, slug)
        pid = 1000 + [s for s, _ in PRODUCTS].index(slug)
        imgs = "".join(f'<img src="/media/products/{slug}-{i}.jpg" alt="{name}">' for i in (1, 2, 3))
        docs = (f'<a href="/docs/fiches/{slug}.pdf">Fiche technique</a> '
                f'<a href="/docs/cao/{slug}.step">Modèle CAO</a>')
        api = ""
        if e >= 2:
            api = (f"<script>jQuery.get('/wp-json/acme/v1/products/{pid}/stock');</script>" if e == 2 else
                   f"<script>fetch('/api/v2/products/{pid}/availability');</script>")
        buy = ""
        if year >= 2015:
            buy = (f'<a href="/checkout?sku={slug}&amp;{LONG_QUERY}">Order</a> '
                   f'<a href="https://www.{PARTNERS[pid % len(PARTNERS)]}.example/distributors/acme-industries/'
                   f'{slug}/request-a-quote?{LONG_QUERY}">Find a distributor</a>'
                   f"<script>var tracking = 'https://cdn.{DOMAIN}/collect/v3/events/product-view/{slug}/"
                   f"session-FAKEfake0000FAKEfake0000FAKEfake0000/variant-b/hero-carousel-slot-3/"
                   f"render-server-side/locale-fr-FR/currency-EUR/segment-industrial-buyers.gif';</script>")
        return f"{name} - {brand}", f"{name}: caractéristiques techniques", f"<h1>{name}</h1>{imgs}{docs}{api}{buy}"

    if kind == "blog-post":
        published, slug = path.rsplit("/", 1)     # "/2014/03", "open-day-12"
        n = int(slug.rsplit("-", 1)[-1])
        author = PEOPLE[n % len(PEOPLE)]
        head = slug.rsplit("-", 1)[0].replace("-", " ").capitalize()
        ld = json.dumps({"@context": "https://schema.org", "@type": "BlogPosting", "headline": head,
                         "author": {"@type": "Person", "name": author[0]},
                         "publisher": {"@type": "Organization", "name": "Acme Industries SA"}})
        gift = ""
        if n % 13 == 5:
            gift = ("<p>Soutenir l'association des apprentis : BTC 1BitcoinEaterAddressDontSendf59kuE, "
                    "ETH 0x000000000000000000000000000000000000dEaD</p>")
        ext = PARTNERS[n % len(PARTNERS)]
        return (f"{head} - Blog {brand}", head,
                f'<h1>{head}</h1><p class="byline">Par <span class="author vcard">{author[0]}</span></p>'
                f'<meta name="author" content="{author[0]}">'
                f'<img src="/wp-content/uploads{published}/{slug}.jpg" alt="">'
                f'<img src="/wp-content/uploads{published}/{slug}-2.jpg" alt="">'
                f'<p>Voir aussi <a href="https://www.{ext}.example/news/{slug}">{ext}</a>.</p>'
                f'<script type="application/ld+json">{ld}</script>{gift}'
                f'<div id="disqus_thread"></div><script>var disqus_shortname = "acmeindustries";</script>')

    if kind == "backoffice":
        return ("Backoffice v3 - Identification", "",
                '<h1>Backoffice</h1><form action="/backoffice/login.php" method="post">'
                '<input type="hidden" name="redirect" value="/backoffice/index.php"><input type="hidden" name="lang" value="fr">'
                '<input type="hidden" name="debug" value="1"></form>'
                '<a href="/backoffice/export_csv.php?table=clients">Export clients</a> '
                '<a href="/backoffice/users_list.php">Utilisateurs</a> <a href="/backoffice/config.php">Configuration</a> '
                '<a href="/phpmyadmin/">phpMyAdmin</a>')

    if kind == "dirlist":
        rows = "".join(
            f'<tr><td><a href="{name}">{name}</a></td><td align="right">{date}</td><td align="right">{size}</td></tr>'
            for name, date, size in (("clients_2010.sql.gz", "12-Jan-2011 03:12", "48M"),
                                     ("site_v2.tar.gz", "02-Feb-2011 22:40", "310M"),
                                     ("wp-config.php.bak", "14-Mar-2011 09:05", "3.1K"),
                                     ("export_compta.xls", "28-Feb-2011 17:30", "1.2M")))
        return ("Index of /backup", "",
                f'<h1>Index of /backup</h1><table><tr><th><a href="?C=N;O=D">Name</a></th><th><a href="?C=M;O=A">Last modified</a></th>'
                f'<th><a href="?C=S;O=A">Size</a></th></tr><tr><td><a href="/">Parent Directory</a></td></tr>{rows}</table>'
                '<address>Apache/2.2.16 (Debian) Server at www.acme-industries.example Port 80</address>')

    if kind == "debug":
        return ("debug", "",
                "<pre>DB_DSN = mysql://acme_app:not-a-real-password@10.12.4.17:3306/acme_prod\n"
                "REPORTING = mongodb://reporting:not-a-real-secret@mongo-int.acme-industries.example:27017/reports\n"
                "CACHE = redis://:not-a-real-password@192.168.1.254:6379/0\n"
                f"AWS_ACCESS_KEY_ID = {KEYS['aws']}\nBACKUP_BUCKET = s3://acme-backups-2012/nightly/\n"
                "https://acme-backups-2012.s3.amazonaws.com/nightly/dump.sql.gz\n"
                f"MAILGUN_KEY = {KEYS['mailgun']}\nSMTP_HOST = 172.16.30.5\n"
                f"SESSION = {JWT}\n</pre>"
                "<?php $db_pass = 'not-a-real-password'; mysql_connect('10.12.4.17', 'acme_app', $db_pass); ?>"
                '<a href="https://deploy:not-a-real-pass@staging.acme-industries.example/admin/">deploy</a> '
                '<a href="/.git/config">git</a> <a href="/backup/acme_prod.sql.gz">dump</a> <a href="/.env">env</a>'
                "<!-- generated by debug.php, remove before production; deployed from /home/acmeweb/public_html/ -->")

    if kind == "phpinfo":
        return ("phpinfo()", "",
                "<b>Warning</b>:  mysql_connect() [<a href='function.mysql-connect'>function.mysql-connect</a>]: Access denied "
                "for user 'acme_app'@'10.12.4.21' (using password: YES) in <b>/home/acmeweb/public_html/inc/db.php</b> on line "
                "<b>12</b><br />"
                '<h1 class="p">PHP Version 5.2.6-1+lenny16</h1><table><tr><td class="e">System</td><td class="v">Linux srv-web-02 2.6.26-2-amd64</td></tr>'
                '<tr><td class="e">SERVER_ADDR</td><td class="v">10.12.4.21</td></tr>'
                '<tr><td class="e">DOCUMENT_ROOT</td><td class="v">/var/www/acme/htdocs</td></tr>'
                '<tr><td class="e">SERVER_ADMIN</td><td class="v">p.lefebvre@acme-industries.example</td></tr></table>')

    if kind == "login":
        sso = ""
        if e == 3:
            sso = ('<a href="https://acme-industries.okta.com/app/acme/sso/saml">Sign in with Okta</a> '
                   '<a href="https://acme-industries.eu.auth0.com/authorize?client_id=FAKEclient0000FAKEclient0000FAKE">Customer login</a> '
                   '<a href="https://login.microsoftonline.com/0f0f0f0f-fa4e-4000-8000-000000000000/oauth2/v2.0/authorize">Microsoft</a>')
        action = "/wp-login.php" if e == 2 else "/api/v2/session"
        return (f"Connexion - {brand}" if e < 3 else f"Sign in · {brand}", "",
                f'<h1>Login</h1><form action="{action}" method="post"><input type="hidden" name="redirect_to" value="/account">'
                f'<input type="hidden" name="testcookie" value="1"></form>{sso}')

    if kind == "checkout":
        leak = ""
        # A secret key pasted next to the public one, for the length of 2019.
        if year == 2019:
            leak = f" var STRIPE_SECRET = '{KEYS['stripe_secret']}'; // TODO remove, server only"
        pk = KEYS["stripe_public"] if year >= 2018 else KEYS["stripe_test"]
        paypal = '<script src="https://www.paypal.com/sdk/js?client-id=FAKEpaypalclient0000FAKEpaypalclient0000&amp;merchant-id=FAKEMERCHANT00"></script>'
        return (f"Commande - {brand}" if e < 3 else f"Checkout · {brand}", "",
                f"<h1>Checkout</h1><script>var stripe = Stripe('{pk}');{leak} "
                "fetch('/api/v2/checkout/session', {method: 'POST'}); fetch('/api/v2/checkout/shipping-rates');</script>"
                f'{paypal}<form action="/api/v2/checkout/confirm" method="post"><input type="hidden" name="cart_id" value="c-000042">'
                '<input type="hidden" name="currency" value="EUR"></form>')

    if kind == "account":
        return (f"My account · {brand}", "",
                "<h1>Account</h1><script>fetch('/api/v2/users/me'); fetch('/api/v2/orders?page=1'); "
                "fetch('/api/v2/invoices/latest'); fetch('/graphql', {method: 'POST'});</script>"
                '<a href="/api/v2/export/orders.csv">Export</a> <a href="/account/api-tokens">API tokens</a>')

    if kind == "support":
        chat = ""
        if e == 2:
            chat = ('<script src="//assets.zendesk.com/external/zenbox/v2.6/zenbox.js"></script>'
                    '<script>Zenbox.init({dropboxID: "20012345", url: "https://acmeindustries.zendesk.com"});</script>'
                    '<a href="https://acmeindustries.zendesk.com/hc/fr">Centre d\'aide</a>')
        if e == 3:
            chat = ('<script id="ze-snippet" src="https://static.zdassets.com/ekr/snippet.js?key=0f0f0f0f-fa4e-4000-8000-000000000001"></script>'
                    '<a href="https://acmeindustries.zendesk.com/hc/en-us">Help center</a>'
                    '<script>window.$crisp=[];window.CRISP_WEBSITE_ID="0f0f0f0f-fa4e-4000-8000-000000000002";</script>'
                    '<script src="//code.tidio.co/fakefakefakefakefakefakefakefake.js" async></script>')
            if year == 2020:
                chat += f"<script>var alertHook = 'https://{KEYS['slack']}';</script>"
        return (f"Support - {brand}" if e < 3 else f"Support · {brand}", "",
                f'<h1>Support</h1><a href="mailto:support@{DOMAIN}">support@{DOMAIN}</a> {PHONES_FR[2]}{chat}')

    if kind == "developers":
        # In the capture of January 2022: tokens took the ghp_ prefix in April 2021.
        token = f"<pre>curl -H 'Authorization: token {KEYS['github']}' https://api.{DOMAIN}/v2/ping</pre>" if year == 2022 else ""
        return (f"Developers · {brand}", "API and SDKs",
                f'<h1>Developers</h1><a href="https://github.com/acme-industries/acme-sdk-python">Python SDK</a> '
                f'<a href="https://github.com/acme-industries/acme-sdk-js">JavaScript SDK</a> '
                f'<a href="https://github.com/acme-industries/terraform-provider-acme">Terraform provider</a> '
                f'<a href="https://www.npmjs.com/package/@acme-industries/sdk">npm</a> '
                f"<script>const api = 'https://api.{DOMAIN}/v2'; fetch(api + '/openapi.json'); "
                f"fetch('/api/v2/tokens/introspect'); fetch('/api/v2/webhooks/subscriptions');</script>{token}"
                f'<img src="https://res.cloudinary.com/acme-industries/image/upload/v1/docs/architecture.png" alt="">'
                f'<img src="https://images.ctfassets.net/fake0space00/0000FAKE/architecture-overview.png" alt="">'
                f'<a href="https://join.slack.com/t/acme-developers/shared_invite/zt-1fake00-FAKEfake0000FAKEfake00">Community</a> '
                f'<a href="https://docs.google.com/spreadsheets/d/1FAKEfake0000FAKEfake0000FAKEfake0000FAKEf/edit#gid=0">API changelog</a>')

    if kind == "security":
        return (f"Security · {brand}", "Responsible disclosure",
                f'<h1>Security</h1><p>Report to <a href="mailto:security@{DOMAIN}">security@{DOMAIN}</a>. '
                'PGP fingerprint: 0F0F 0F0F FA4E 4000 8000  0000 0000 0000 0000 0001</p>'
                '<a href="https://keys.openpgp.org/vks/v1/by-fingerprint/0F0F0F0FFA4E40008000000000000000000000001">Public key</a> '
                '<a href="https://hackerone.com/acme-industries">HackerOne programme</a> '
                '<a href="https://bugcrowd.com/acme-industries">Bugcrowd</a> <a href="/.well-known/security.txt">security.txt</a>'
                '<pre>-----BEGIN PGP PUBLIC KEY BLOCK-----\n\nmQENBFAKEFAKEFAKEFAKEFAKEFAKEFAKEFAKEFAKEFAKEFAKEFAKEFAKEFAKE\n=FAKE\n-----END PGP PUBLIC KEY BLOCK-----</pre>')

    if kind == "privacy":
        return (f"Privacy · {brand}", "",
                f'<h1>Privacy</h1><a href="mailto:privacy@{DOMAIN}">privacy@{DOMAIN}</a> <a href="mailto:dpo@{DOMAIN}">dpo@{DOMAIN}</a>'
                '<script src="https://consent.cookiebot.com/uc.js" data-cbid="0f0f0f0f-fa4e-4000-8000-000000000003"></script>'
                '<script src="https://cdn-cookieyes.com/client_data/fake0000fake0000fake0000/script.js"></script>')

    if kind == "newsletter":
        return (f"Newsletter - {brand}", "",
                '<h1>Newsletter</h1><form action="https://acme-industries.us7.list-manage.com/subscribe/post?u=fake0000fake0000fake00000&amp;id=fake000000" method="post">'
                '<input type="hidden" name="b_fake0000fake0000fake00000_fake000000" value=""></form>'
                '<script src="//js.hsforms.net/forms/v2.js"></script><script>hbspt.forms.create({portalId: "1234567", formId: "0f0f0f0f-fa4e-4000-8000-000000000004"});</script>'
                '<script src="https://static.klaviyo.com/onsite/js/klaviyo.js?company_id=FAKE00"></script>')

    if kind == "sitemap":
        items = "".join(f'<li><a href="{p}">{p}</a></li>' for p in (
            "/sitemap.xml", "/sitemap_index.xml", "/post-sitemap.xml", "/robots.txt", "/feed/", "/products", "/press"))
        return f"Plan du site - {brand}", "", f"<h1>Sitemap</h1><ul>{items}</ul>"

    if kind == "blog-home":
        return (f"Blog - {brand}", "Actualités",
                "<h1>Blog</h1>" + "".join(f'<a href="/{2011 + i}/0{1 + i % 9}/{BLOG_TOPICS[i]}-{i + 1}">{BLOG_TOPICS[i]}</a> ' for i in range(12))
                + '<ins class="adsbygoogle" data-ad-client="ca-pub-1234567890123456" data-ad-slot="9876543210"></ins>')

    if kind == "shop":
        cart = "/cart" in path
        return (f"Boutique - {brand}", "",
                "<h1>Shop</h1><script src=\"/skin/frontend/acme/default/js/prototype.js\"></script>"
                '<script src="https://cdn.shopify.com/s/files/1/0000/0001/t/2/assets/theme.js"></script>'
                + ("<script>var Mage = {}; Mage.Cookies = {path: '/'};</script>" if not cart else
                   f"<script>var stripeKey = '{KEYS['stripe_test']}';</script>")
                + "".join(f'<a href="/catalogue/{slug}.html">{name}</a> ' for slug, name in PRODUCTS[:14])
                + '<a href="/customer/account/login/">Mon compte</a> <a href="/checkout/onepage/">Commander</a>')

    if kind == "docs":
        return (f"Documentation · {brand}", "",
                "<h1>Docs</h1><pre>POST /v2/tokens\nGET /v2/orders/{id}\nGET /v2/products?page=1</pre>"
                f"<script>const base = 'https://api.{DOMAIN}/v2'; fetch('/v2/orders/42'); fetch('/v2/webhooks/test', {{method: 'POST'}});</script>"
                '<a href="https://github.com/acme-industries/api-docs">Edit on GitHub</a> '
                '<script src="https://cdn.jsdelivr.net/npm/docsearch.js@2/dist/cdn/docsearch.min.js"></script>'
                "<script>docsearch({appId: 'FAKE0APPID', apiKey: 'fake0000fake0000fake0000fake0000', indexName: 'acme'});</script>")

    if kind == "status":
        return (f"{brand} Status", "",
                '<h1>All systems operational</h1><a href="https://acmeindustries.statuspage.io/history">Incident history</a> '
                '<a href="https://stats.uptimerobot.com/FAKE0000">Uptime</a> '
                f'<a href="https://status.{DOMAIN}/history.rss">RSS</a>')

    if kind == "staging":
        return ("[STAGING] Acme Industries", "",
                "<h1>Staging</h1><!-- staging build 2021.07.3, basic auth disabled for the agency demo -->"
                "<script>window.__CONFIG__ = {env: 'staging', api: 'https://api-staging.acme-industries.example/v2', "
                "db: 'postgres://acme_stg:not-a-real-password@10.12.8.40:5432/acme_staging', "
                f"twilioSid: '{KEYS['twilio']}', bucket: 'https://storage.googleapis.com/acme-industries-staging/uploads/', "
                "blob: 'https://acmeindustries.blob.core.windows.net/exports/', spaces: 'https://acme-static.fra1.digitaloceanspaces.com/img/'};</script>"
                '<form action="/api/v2/checkout/confirm" method="post"><input type="hidden" name="feature_flags" value="checkout-v2,debug-toolbar">'
                '<input type="hidden" name="impersonate" value="0"></form>')

    if kind == "intranet":
        people = "".join(f"<tr><td class=\"author\">{name}</td><td>{role}</td><td>{box}@{DOMAIN}</td><td>poste {4100 + i}</td></tr>"
                         for i, (name, role, box, a, b) in enumerate(PEOPLE) if _on_site(a, b, 2010))
        return ("Intranet Acme - Annuaire" if "annuaire" in path else "Intranet Acme", "",
                f"<h1>Intranet</h1><table>{people}</table><a href=\"http://10.12.4.30/glpi/\">GLPI</a> "
                '<a href="http://srv-files.acme.local/partage/">Partage</a> <a href="/webmail/">Webmail</a>'
                "<!-- serveur intranet 10.12.4.30, sauvegarde sur 10.12.4.31 -->")

    if kind == "extranet":
        return ("Extranet partenaires - Acme", "",
                '<h1>Extranet</h1><form action="/extranet/login" method="post"><input type="hidden" name="partner_id" value="">'
                '<input type="hidden" name="return_url" value="/extranet/commandes"></form>'
                '<a href="/extranet/tarifs-confidentiels.pdf">Tarifs</a> <a href="/extranet/commandes">Commandes</a>')

    return f"{brand}", "", f"<h1>{brand}</h1><p>{host}{path}</p>"


def _kind(host: str, path: str) -> str:
    sub = host[: -len(DOMAIN)].rstrip(".")
    if sub == "blog":
        return "blog-home" if path == "/" else "blog-post"
    if sub in ("shop", "docs", "status", "staging", "intranet", "extranet"):
        return sub
    if sub == "careers":
        return "careers"
    if sub == "support":
        return "support"
    if path.startswith("/products/"):
        return "product"
    if path.count("/") == 3 and path[1:5].isdigit():
        return "blog-post"
    return {
        "/": "home", "/index.php": "home", "/contact": "contact", "/contact.php": "contact",
        "/team": "team", "/about": "about", "/legal": "legal", "/partners": "partners",
        "/press": "press", "/downloads": "downloads", "/careers": "careers", "/products": "products",
        "/produits.php": "products", "/backoffice/": "backoffice", "/backup/": "dirlist",
        "/debug.php": "debug", "/phpinfo.php": "phpinfo", "/login": "login", "/checkout": "checkout",
        "/account": "account", "/support": "support", "/developers": "developers",
        "/security": "security", "/privacy": "privacy", "/newsletter": "newsletter", "/sitemap": "sitemap",
    }.get(path, "home")


def _headers(ts: str, kind: str) -> dict:
    e = era(ts)
    if e == 1:
        return {"server": "Apache/2.2.3 (Debian)", "x-powered-by": "PHP/5.2.6-1+lenny16"}
    if e == 2:
        return {"server": "Apache/2.2.22 (Debian)", "x-powered-by": "PHP/5.4.45", "x-pingback": f"http://www.{DOMAIN}/xmlrpc.php",
                "link": f'<http://www.{DOMAIN}/wp-json/>; rel="https://api.w.org/"'}
    out = {"server": "cloudflare", "cf-ray": "0f0f0f0f0f0f0f0f-CDG", "x-powered-by": "Next.js",
           "x-amz-cf-id": "FAKEfake0000FAKEfake0000", "via": "1.1 0f0f0f0f.cloudfront.net (CloudFront)",
           "strict-transport-security": "max-age=31536000"}
    if kind == "staging":
        out.update({"server": "nginx/1.18.0 (Ubuntu)", "x-backend-server": "web-stg-1.internal", "x-debug-token": "fake00"})
    return out


def _acme_html(host: str, path: str, ts: str) -> tuple[str, dict]:
    kind = _kind(host, path)
    title, description, inner = _body(kind, host, path, ts)
    raw = kind in ("dirlist", "debug", "phpinfo")
    if raw:
        html = f"<html><head><title>{title}</title></head><body>{inner}</body></html>"
    else:
        html = (
            "<!DOCTYPE html>\n<html><head>\n" + _head(ts, title, host, path, description=description)
            + "\n" + _trackers(ts) + "\n</head><body>\n" + _comment(ts, host + path) + "\n" + _nav(ts) + "\n"
            + inner + "\n" + _org_jsonld(ts) + "\n" + _footer(ts) + "\n</body></html>")
    return html, _headers(ts, kind)


def _sparse_html(ts: str) -> str:
    year = ts[:4]
    return ("<!DOCTYPE html><html><head><title>Quiet Harbour Sailing Club</title>"
            '<meta name="generator" content="Hugo 0.55"></head><body><h1>Quiet Harbour Sailing Club</h1>'
            f"<p>Season {year}. The clubhouse opens at weekends.</p>"
            f'<p><a href="mailto:harbourmaster@{SPARSE_DOMAIN}">harbourmaster@{SPARSE_DOMAIN}</a></p></body></html>')


def _related_html(domain: str, path: str, ts: str) -> str:
    year = int(ts[:4])
    if domain == SUPPLIER_DOMAIN:
        body = (f'<p>Forged parts since 1962. <a href="mailto:hello@{domain}">hello@{domain}</a></p>'
                f'<p>Orders for Acme: <a href="mailto:export@{DOMAIN}">export@{DOMAIN}</a>, +44 20 7946 0958.</p>'
                if path == "/contact" else "<p>Forged parts since 1962.</p>")
        return (f'<!DOCTYPE html><html><head><title>Forge Valley</title><link rel="icon" href="/favicon.png">'
                + ("<script src=\"https://www.googletagmanager.com/gtm.js?id=GTM-ACME123\"></script>" if year >= 2018 else "")
                + f"</head><body><h1>Forge Valley</h1>{body}"
                f'<a href="https://www.linkedin.com/company/acme-industries">LinkedIn</a></body></html>')
    # Still run by the webmaster of the main site, on its accounts.
    text = {
        "/": "<p>Outillage de précision pour l'atelier.</p>",
        "/contact": (f'<p>T&eacute;l. {PHONES_FR[0]}</p><p><a href="mailto:contact@{domain}">contact@{domain}</a>, webmaster : '
                     f'<a href="mailto:p.lefebvre@{DOMAIN}">p.lefebvre@{DOMAIN}</a></p>'
                     + (f'<p><a href="mailto:commercial@{DOMAIN}">commercial@{DOMAIN}</a></p>' if year >= 2011 else "")),
        "/mentions-legales": (f"<p>Meridian Outillage, une marque d'Acme Industries SA, RCS Lyon B {SIREN[:3]} {SIREN[3:6]} {SIREN[6:]}, "
                              f"SIRET {SIRET[:3]} {SIRET[3:6]} {SIRET[6:9]} {SIRET[9:]}.</p>"
                              "<p>Hébergeur : OVH, RCS Lille Métropole 424 761 419 00045.</p>"),
        "/equipe": "".join(
            '<script type="application/ld+json">%s</script>' % json.dumps({"@context": "https://schema.org", "@type": "Person", "name": n, "jobTitle": r})
            for n, r, _m, first, last in PEOPLE[:6] if first <= year <= last),
    }[path]
    tag = (f'<script>var _gaq = _gaq || []; _gaq.push(["_setAccount", "UA-3812345-4"]);</script>'
           + (f'<script>var s3 = {{key: "{KEYS["aws"]}", bucket: "acme-backups-2012.s3.amazonaws.com"}};</script>' if year == 2013 else ""))
    return (f'<!DOCTYPE html><html lang="fr"><head><title>Meridian Outillage</title><link rel="shortcut icon" href="/favicon.ico">{tag}</head>'
            f"<body><h1>Meridian Outillage</h1>{text}</body></html>")


def _running_html(domain: str, url: str, ts: str) -> str:
    n = int(hashlib.md5(url.encode()).hexdigest(), 16)
    name = domain.split(".")[0].replace("-", " ").title()
    return ("<!DOCTYPE html><html><head><title>%s - %s</title><meta name=\"generator\" content=\"WordPress 5.%d\">"
            "<link rel=\"icon\" href=\"/favicon.ico\"><script src=\"/wp-includes/js/jquery/jquery.min.js\"></script>"
            "<script src=\"/assets/app-%d.js\"></script></head><body><h1>%s</h1>"
            "<a href=\"mailto:%s@%s\">write to us</a> <a href=\"/track/%d\">Track a parcel</a> "
            "<a href=\"https://www.linkedin.com/company/%s\">LinkedIn</a> <img src=\"/media/depot-%d.jpg\" alt=\"\">"
            "<script>fetch('/api/v1/shipments/%d/status');</script><!-- depot %d, rendered %s -->"
            "<a href=\"https://www.%s.example/\">partner</a></body></html>") % (
        name, url.rsplit("/", 1)[-1] or "Home", n % 9, n % 40, name,
        ("contact", "sales", "dispatch", "claims", "billing", "hr")[n % 6], domain, n % 500,
        domain.split(".")[0], n % 60, n % 300, n % 25, ts[:8], PARTNERS[n % len(PARTNERS)])


# One capture in this many cannot be served any more, as on the real archive.
GAP_EVERY = 23


def page(url: str, timestamp: str) -> dict:
    """One capture as the downloader returns it: the page and the headers the
    site sent that day, or ``html: None`` with a reason when the archive no
    longer serves it."""
    host = (urlsplit(url).hostname or "").lower()
    path = urlsplit(url).path or "/"
    result = {"timestamp": timestamp, "url": url}
    if int(hashlib.md5((url + timestamp).encode()).hexdigest(), 16) % GAP_EVERY == 0 and path not in ("/", "/checkout"):
        return {**result, "html": None, "error": "http_404"}
    if host == DOMAIN or host.endswith("." + DOMAIN):
        text = synthetic_files.body(path, timestamp, DOMAIN)
        if text is not None:
            return {**result, "html": text, "response_headers": {}}
        if (url, timestamp) not in _acme_index()[1]:
            return {**result, "html": None, "error": "http_404"}
        html, headers = _acme_html(host, path, timestamp)
        return {**result, "html": html, "response_headers": headers}
    if host == SPARSE_DOMAIN:
        return {**result, "html": _sparse_html(timestamp), "response_headers": {"server": "nginx"}}
    if host.removeprefix("www.") in _RELATED:
        return {**result, "html": _related_html(host.removeprefix("www."), path, timestamp), "response_headers": {"server": "Apache"}}
    for domain in (RUNNING_DOMAIN,) + QUEUED_DOMAINS:
        if host == domain or host.endswith("." + domain):
            return {**result, "html": _running_html(domain, url, timestamp),
                    "response_headers": {"server": "nginx/1.24.0", "x-powered-by": "PHP/8.1.2"}}
    return {**result, "html": None, "error": "http_404"}


# ---------------------------------------------------------------------------
# Icons
# ---------------------------------------------------------------------------

def _png(size: int, colour: tuple[int, int, int], accent: tuple[int, int, int]) -> bytes:
    """A small square icon: a field of one colour with a diagonal band."""
    rows = []
    for y in range(size):
        row = bytearray([0])
        for x in range(size):
            band = abs(x - y) < size // 5 or (x + y) % size < 2
            row += bytes(accent if band else colour)
        rows.append(bytes(row))

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(b"".join(rows), 9)) + chunk(b"IEND", b""))


_ICON_ERAS = {1: ((20, 60, 140), (230, 230, 230)), 2: ((200, 40, 40), (250, 240, 220)), 3: ((11, 95, 255), (255, 255, 255))}


def icon(url: str, timestamp: str = "") -> bytes | None:
    """The bytes of an icon of one of the synthetic sites, or None when the
    address is not an icon (a page, a style sheet: the real archive would not
    return an image for those either)."""
    path = urlsplit(url).path.lower()
    name = path.rsplit("/", 1)[-1]
    if not any(word in name for word in ("favicon", "apple-touch-icon", "logo")):
        return None
    if not name.endswith((".ico", ".png", ".gif")):
        return None
    year = int(timestamp[:4]) if timestamp[:4].isdigit() else 2020
    if "wp-content" in path:
        colours = _ICON_ERAS[2]
    elif "/static/brand/" in path:
        colours = _ICON_ERAS[3]
    else:
        colours = _ICON_ERAS[1 if year <= 2009 else 2 if year <= 2016 else 3]
    return _png(32, *colours)


# ---------------------------------------------------------------------------
# Common Crawl, for an instance where COMMONCRAWL_ENABLED is on
# ---------------------------------------------------------------------------
# A second archive of the main site, thinner than the first, as Common Crawl
# is: one crawl a year from 2014, and in each a third of the pages the site
# had that year, captured on the crawl's own dates. The shapes are those the
# backend reads (services/commoncrawl.py, services/cc_fetch.py): index rows
# with a crawl file, an offset and a length, and WARC records, one gzip member
# each, laid end to end in one crawl file per crawl. Nothing is fetched and
# nothing here imports the backend.

CC_INDEX_ORIGIN = "https://index.commoncrawl.org"
CC_FIRST_YEAR = 2014


def cc_crawls() -> list[dict]:
    """The crawl list, newest first, in the shape of collinfo.json."""
    out = []
    for year in range(LAST_CRAWL[0], CC_FIRST_YEAR - 1, -1):
        week = 5 + (year * 7) % 40
        month = 1 + week // 5
        out.append({"id": f"CC-MAIN-{year}-{week:02d}", "name": f"{year} crawl",
                    "from": f"{year}-{month:02d}-02T00:00:00", "to": f"{year}-{month:02d}-15T00:00:00",
                    "cdx-api": f"{CC_INDEX_ORIGIN}/CC-MAIN-{year}-{week:02d}-index"})
    return out


def _cc_file(crawl: str) -> str:
    return f"crawl-data/{crawl}/segments/1700000000000.{crawl[8:12]}/warc/{crawl}-00000.warc.gz"


def _cc_warc(url: str, timestamp: str, html: str, headers: dict) -> bytes:
    body = html.encode("utf-8")
    head = "HTTP/1.1 200 \r\n" + "".join(f"{k}: {v}\r\n" for k, v in sorted(headers.items())
                                         if k.lower() not in ("content-length", "transfer-encoding",
                                                              "content-encoding"))
    head += "X-Crawler-Content-Encoding: gzip\r\n" + f"Content-Length: {len(body)}\r\n\r\n"
    block = head.encode("latin-1", "replace") + body
    ts = timestamp
    warc = (f"WARC/1.0\r\nWARC-Type: response\r\n"
            f"WARC-Date: {ts[:4]}-{ts[4:6]}-{ts[6:8]}T{ts[8:10]}:{ts[10:12]}:{ts[12:14]}Z\r\n"
            f"WARC-Target-URI: {url}\r\n"
            "Content-Type: application/http; msgtype=response\r\n"
            f"Content-Length: {len(block)}\r\n\r\n").encode()
    # mtime 0 and level 9: the same bytes on every run.
    c = zlib.compressobj(9, zlib.DEFLATED, 31)
    return c.compress(warc + block + b"\r\n\r\n") + c.flush()


@lru_cache(maxsize=1)
def _cc_archive() -> tuple[tuple[dict, ...], dict[str, bytes], dict[tuple[str, str], tuple[str, int, int]]]:
    """(index rows, crawl files by name, record place by (url, timestamp))."""
    rows: list[dict] = []
    files: dict[str, bytearray] = {}
    places: dict[tuple[str, str], tuple[str, int, int]] = {}
    for crawl in sorted(cc_crawls(), key=lambda c: c["id"]):
        year, day = int(crawl["id"][8:12]), crawl["from"][:10].replace("-", "")
        name = _cc_file(crawl["id"])
        data = files.setdefault(name, bytearray())
        for host, path, stamps in _acme_pages():
            if not any(ts[:4] == str(year) for ts in stamps):
                continue
            pick = int(hashlib.md5(f"cc{crawl['id']}{host}{path}".encode()).hexdigest(), 16)
            if pick % 3:
                continue
            ts = f"{day}{(pick >> 8) % 24:02d}{(pick >> 16) % 60:02d}{(pick >> 24) % 60:02d}"
            url = f"{'https' if year >= 2017 else 'http'}://{host}{path}"
            html, headers = _acme_html(host, path, ts)
            member = _cc_warc(url, ts, html, headers)
            offset = len(data)
            data += member
            places[(url, ts)] = (name, offset, len(member))
            rows.append({"timestamp": ts, "url": url, "status": "200", "mimetype": "text/html",
                         "digest": digest_of(html),
                         "crawl": crawl["id"], "filename": name, "offset": offset,
                         "length": len(member), "source": "commoncrawl"})
    rows.sort(key=lambda r: (r["timestamp"], r["url"]))
    return tuple(rows), {k: bytes(v) for k, v in files.items()}, places


def cc_index(domain: str) -> dict:
    """What services/commoncrawl.read_index returns for ``domain``: the main
    site has its thin second archive, every other name has nothing."""
    domain = (domain or "").lower()
    rows = [dict(r) for r in _cc_archive()[0]] if domain == DOMAIN else []
    crawls = []
    for c in sorted(cc_crawls(), key=lambda c: c["from"]):
        mine = [r for r in rows if r["crawl"] == c["id"]]
        crawls.append({"id": c["id"], "from": c["from"][:10], "to": c["to"][:10],
                       "pages_total": 1 if mine else 0, "pages_read": 1 if mine else 0,
                       "pages_planned": 1 if mine else 0, "rows": len(mine), "usable": len(mine),
                       "complete": True, "error": None})
    hosts = sorted({(urlsplit(r["url"]).hostname, r["timestamp"][:6]): r["timestamp"]
                    for r in rows}.items())
    return {"snapshots": rows, "total_found": len(rows), "crawls": crawls,
            "host_rows": [{"url": f"https://{h}/", "timestamp": ts} for (h, _m), ts in hosts],
            "partial": False, "stopped": None, "requests": 0}


def cc_record(filename: str, offset: int, length: int) -> bytes | None:
    """The bytes a range request on data.commoncrawl.org would return."""
    data = _cc_archive()[1].get(filename)
    if data is None or offset < 0 or length <= 0 or offset + length > len(data):
        return None
    return data[offset:offset + length]
