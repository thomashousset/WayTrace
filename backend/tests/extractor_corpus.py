"""Synthetic pages for the extractor's speed and parity tests.

No archived page can be fetched from a test, so the corpus is generated: same
seed, same bytes, every run. The pages cover what an archive really holds: a
small contact page, a WordPress article, a single-page app carrying megabytes
of minified script, a broken one-line page with thousands of links, a page of
third-party embeds, a 1990s page in capitals, and text built to hurt regexes.

``scale`` shrinks the heavy pages so a test can read them without waiting; at
1.0 they are 1.6 MB and 2 MB.
"""
from __future__ import annotations

import json
import random
import string

DOMAIN = "acme-corp.fr"
_SEED = 20261219
R = random.Random(_SEED)

WORDS = ("notre entreprise accompagne les clients depuis plus de vingt ans dans la "
         "transformation de leur systeme d information avec des solutions sur mesure "
         "securite reseau cloud conseil audit formation support equipe projet contact "
         "the quick brown fox jumps over lazy dog and keeps running through forest "
         "product pricing features customers about team careers blog news press legal").split()
FIRST = ["Jean", "Marie", "Pierre", "Sophie", "Luc", "Claire", "Paul", "Anne", "Hugo", "Lea"]
LAST = ["Dupont", "Martin", "Bernard", "Durand", "Petit", "Leroy", "Moreau", "Simon", "Laurent", "Roux"]
SUBS = ["www", "api", "cdn", "static", "blog", "shop", "intranet", "dev", "staging", "mail", "extranet", "assets"]
_HEX = "0123456789abcdef"


def words(n):
    return " ".join(R.choice(WORDS) for _ in range(n))


def ident(n, alphabet=string.ascii_lowercase + string.digits):
    return "".join(R.choice(alphabet) for _ in range(n))


def head(title="Acme Corp", extra=""):
    return f"""<!DOCTYPE html>
<html lang="fr">
<head>
<meta charset="utf-8">
<title>{title} - Solutions informatiques</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="description" content="Acme Corp accompagne les entreprises dans leur transformation numerique depuis 2001.">
<meta name="generator" content="WordPress 6.4.2; WP Rocket 3.15">
<meta name="author" content="Jean Dupont">
<meta property="og:site_name" content="Acme Corp">
<meta property="og:title" content="{title}">
<meta property="og:type" content="website">
<meta property="og:url" content="https://www.{DOMAIN}/">
<meta property="og:image" content="https://cdn.{DOMAIN}/wp-content/uploads/2023/01/logo-acme.png">
<meta name="twitter:card" content="summary_large_image">
<meta name="twitter:site" content="@acmecorp">
<meta name="google-site-verification" content="{ident(43, string.ascii_letters + string.digits)}">
<link rel="canonical" href="https://www.{DOMAIN}/">
<link rel="alternate" type="application/rss+xml" title="Acme Corp Flux" href="https://www.{DOMAIN}/feed/">
<link rel="icon" href="/favicon.ico" sizes="32x32">
<link rel="apple-touch-icon" href="/wp-content/uploads/2023/01/apple-touch-icon.png">
<link rel="dns-prefetch" href="//static.{DOMAIN}">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="stylesheet" href="/wp-content/themes/acme/style.css?ver=6.4.2">
<link rel="stylesheet" href="https://fonts.googleapis.com/css?family=Roboto:400,700">
<script src="/wp-includes/js/jquery/jquery.min.js?ver=3.7.1"></script>
<script src="https://static.{DOMAIN}/wp-content/themes/acme/js/app.min.js"></script>
{extra}
</head>
"""


GA_SNIPPET = """<script async src="https://www.googletagmanager.com/gtag/js?id=G-AB12CD34EF"></script>
<script>window.dataLayer=window.dataLayer||[];function gtag(){dataLayer.push(arguments);}gtag('js',new Date());gtag('config','G-AB12CD34EF');gtag('config','UA-1234567-2');</script>
<!-- Google Tag Manager -->
<script>(function(w,d,s,l,i){w[l]=w[l]||[];w[l].push({'gtm.start':new Date().getTime(),event:'gtm.js'});var f=d.getElementsByTagName(s)[0],j=d.createElement(s),dl=l!='dataLayer'?'&l='+l:'';j.async=true;j.src='https://www.googletagmanager.com/gtm.js?id='+i+dl;f.parentNode.insertBefore(j,f);})(window,document,'script','dataLayer','GTM-K7XJ2PQ');</script>
<script>!function(f,b,e,v,n,t,s){if(f.fbq)return;n=f.fbq=function(){n.callMethod?n.callMethod.apply(n,arguments):n.queue.push(arguments)};}(window,document,'script','https://connect.facebook.net/en_US/fbevents.js');fbq('init','123456789012345');fbq('track','PageView');</script>
"""


def jsonld():
    data = {
        "@context": "https://schema.org",
        "@graph": [
            {"@type": "Organization", "name": "Acme Corp", "url": f"https://www.{DOMAIN}/",
             "logo": f"https://cdn.{DOMAIN}/logo.png", "telephone": "+33 1 42 68 53 00",
             "sameAs": ["https://www.linkedin.com/company/acme-corp", "https://twitter.com/acmecorp",
                        f"https://blog.{DOMAIN}/"],
             "address": {"@type": "PostalAddress", "streetAddress": "12 rue de la Paix",
                         "addressLocality": "Paris", "postalCode": "75002", "addressCountry": "FR"}},
            {"@type": "Person", "name": "Marie Durand", "jobTitle": "Directrice technique"},
            {"@type": "Article", "author": {"@type": "Person", "name": "Luc Bernard"},
             "headline": "Notre nouvelle offre cloud", "datePublished": "2023-04-12"},
        ],
    }
    return f'<script type="application/ld+json">{json.dumps(data)}</script>\n'


def nav(n=12):
    items = "".join(
        f'<li class="menu-item menu-item-{i}"><a href="/{R.choice(WORDS)}/{R.choice(WORDS)}/">{words(2).title()}</a></li>'
        for i in range(n))
    return f'<nav id="main-nav" class="navbar wp-block-navigation"><ul>{items}</ul></nav>\n'


def article(paragraphs=6, with_people=True):
    out = ['<article class="post type-post hentry">']
    out.append(f"<h1>{words(6).capitalize()}</h1>")
    if with_people:
        out.append(f'<span class="author vcard"><a class="url fn n author-link" rel="author" href="/author/jdupont/">'
                   f'{R.choice(FIRST)} {R.choice(LAST)}</a></span>')
    for _ in range(paragraphs):
        out.append(f"<p>{words(R.randint(40, 90)).capitalize()}. "
                   f'<a href="https://{R.choice(SUBS)}.{DOMAIN}/{R.choice(WORDS)}/{ident(6)}">{words(3)}</a> '
                   f'{words(20)} <img src="/wp-content/uploads/2022/0{R.randint(1,9)}/{ident(8)}.jpg" '
                   f'srcset="/wp-content/uploads/2022/05/{ident(8)}-300x200.jpg 300w, https://cdn.{DOMAIN}/img/{ident(8)}-1024x768.jpg 1024w" alt="{words(3)}"></p>')
    out.append("</article>")
    return "\n".join(out) + "\n"


def footer():
    return f"""<footer id="colophon" class="site-footer">
<!-- Footer widgets: updated by j.martin 2023-03-02, TODO remove old staging link -->
<div class="footer-contact">
<p>Acme Corp SAS au capital de 50 000 euros - RCS Paris B 552 100 554 - SIRET 552 100 554 00025 - TVA intracommunautaire FR 40 552100554</p>
<p>Contact : <a href="mailto:contact@{DOMAIN}">contact@{DOMAIN}</a> - Tel : 01 42 68 53 00 - Fax : 01 42 68 53 01</p>
<p>Support : support [at] {DOMAIN.replace('.', ' [dot] ')} - <a href="tel:+33142685300">+33 1 42 68 53 00</a></p>
<p>Presse : marie.durand@{DOMAIN}, luc.bernard@{DOMAIN}</p>
</div>
<ul class="social">
<li><a href="https://www.linkedin.com/company/acme-corp">LinkedIn</a></li>
<li><a href="https://twitter.com/acmecorp">Twitter</a></li>
<li><a href="https://www.facebook.com/acmecorp.fr">Facebook</a></li>
<li><a href="https://github.com/acme-corp/platform">GitHub</a></li>
<li><a href="https://www.youtube.com/channel/UCabcdefghijklmnop">YouTube</a></li>
</ul>
<p><a href="/wp-content/uploads/2023/02/plaquette-acme.pdf">Plaquette (PDF)</a> <a href="/mentions-legales/">Mentions legales</a>
<a href="https://partenaire-externe.com/acme">Partenaire</a> <a href="/sitemap.xml">Plan</a></p>
<form action="/wp-admin/admin-ajax.php" method="post"><input type="hidden" name="_wpnonce" value="{ident(10)}"><input type="hidden" name="action" value="newsletter_subscribe"><input type="email" name="email"></form>
<iframe src="https://www.google.com/maps/embed?pb=!1m18!1m12!1m3!1d2624.9" width="300" height="200"></iframe>
</footer>
<script>var acmeConfig={{"apiUrl":"https://api.{DOMAIN}/v2","ajaxurl":"/wp-admin/admin-ajax.php","endpoint":"https://api.{DOMAIN}/graphql","phone":"+33 1 42 68 53 00"}};fetch("/api/v1/users/me");</script>
<script src="https://js.stripe.com/v3/"></script>
<script src="https://widget.intercom.io/widget/ab12cd34"></script>
</body>
</html>
"""


def small_page():
    """~6 KB contact page."""
    body = "<body class=\"page page-id-12\">\n" + nav(6) + article(2) + footer()
    return head("Contact") + body


def medium_page():
    """~80 KB WordPress-style article page."""
    extra = "".join(
        f'<link rel="stylesheet" id="plugin-{i}-css" href="/wp-content/plugins/{R.choice(WORDS)}-{i}/assets/css/style.min.css?ver=1.{i}">\n'
        f'<script src="/wp-content/plugins/{R.choice(WORDS)}-{i}/assets/js/front.min.js?ver=1.{i}"></script>\n'
        for i in range(25))
    inline_css = "<style>" + "".join(
        f".elementor-{i} .elementor-element-{ident(7)}{{margin:{R.randint(0,40)}px {R.randint(0,40)}px;color:rgba({R.randint(0,255)},{R.randint(0,255)},{R.randint(0,255)},0.{R.randint(1,9)});font-size:{R.randint(10,30)}.5px}}"
        for i in range(160)) + "</style>\n"
    body = ['<body class="home page-template wp-custom-logo elementor-default">\n', GA_SNIPPET, nav(40)]
    for _ in range(8):
        body.append(article(7))
    body.append('<svg viewBox="0 0 24 24"><path d="M' + " ".join(
        f"{R.randint(0,24)}.{R.randint(0,99)} {R.randint(0,24)}.{R.randint(0,99)}L" for _ in range(300)) + 'z"/></svg>\n')
    body.append(jsonld())
    body.append(footer())
    return head("Accueil", extra + inline_css) + "".join(body)


def _minified_js(size):
    """Minified-bundle-like JS: one line of strings, numbers, paths, URLs."""
    low = string.ascii_lowercase
    parts = []
    n = 0
    while n < size:
        k = R.randint(0, 19)
        if k < 9:
            s = f"function {ident(2, low)}({ident(1, low)},{ident(1, low)}){{return {ident(1, low)}.{ident(6, low)}({R.randint(0,9999)},\"{ident(R.randint(3,12), low)}\")}}"
        elif k < 12:
            s = f"var {ident(3, low)}={{{ident(4, low)}:\"/{R.choice(WORDS)}/{R.choice(WORDS)}/{ident(5)}\",{ident(3, low)}:{R.randint(0,10**6)},{ident(5, low)}:!0}};"
        elif k < 14:
            s = f"e.exports=\"https://{R.choice(SUBS)}.{DOMAIN}/static/chunks/{ident(16)}.js\";"
        elif k < 16:
            s = f"{ident(1, low)}.push([{','.join(str(R.randint(0, 99999)) for _ in range(R.randint(3, 12)))}]);"
        elif k < 18:
            s = f"t.d(n,\"{ident(8, string.ascii_letters)}\",function(){{return {ident(2, low)}}});"
        elif k < 19:
            s = f"\"{ident(R.randint(20, 80), string.ascii_letters + string.digits + '+/')}\","
        else:
            s = f"/* {words(4)} */if(void 0==={ident(1, low)})throw new Error(\"{words(5)}\");"
        parts.append(s)
        n += len(s)
    return "".join(parts)


def _big_json(size):
    """Hydration payload: a list of products."""
    items = []
    n = 0
    i = 0
    while n < size:
        it = {
            "id": i, "sku": ident(10).upper(), "slug": f"{R.choice(WORDS)}-{R.choice(WORDS)}-{i}",
            "title": words(6), "description": words(40) + " <a href=\"/produits/" + ident(6) + "\">voir</a>",
            "price": round(R.uniform(5, 900), 2), "stock": R.randint(0, 5000),
            "image": f"https://cdn.{DOMAIN}/media/catalog/{ident(2)}/{ident(12)}.jpg",
            "url": f"https://shop.{DOMAIN}/p/{ident(8)}",
            "hash": ident(32, _HEX),
            "uuid": f"{ident(8, _HEX)}-{ident(4, _HEX)}-4{ident(3, _HEX)}-a{ident(3, _HEX)}-{ident(12, _HEX)}",
            "coords": [round(R.uniform(-90, 90), 6), round(R.uniform(-180, 180), 6)],
            "tags": [R.choice(WORDS) for _ in range(5)],
            "vendor": {"name": f"{R.choice(FIRST)} {R.choice(LAST)}", "phone": "+33 4 91 55 12 34"},
        }
        s = json.dumps(it)
        items.append(s)
        n += len(s) + 1
        i += 1
    return '{"props":{"pageProps":{"items":[' + ",".join(items) + ']}},"page":"/catalogue","buildId":"' + ident(21) + '"}'


def large_page(scale=1.0):
    """Single-page app: big inline scripts, hydration JSON, big DOM. 1.6 MB
    at scale 1."""
    k = lambda n: max(1, int(n * scale))  # noqa: E731
    extra = "<style>" + "".join(
        f".css-{ident(6)}{{display:flex;padding:{R.randint(0,40)}px;background:url(/static/media/{ident(10)}.svg)}}"
        for _ in range(k(900))) + "</style>\n"
    body = ['<body class="app"><div id="__next">\n', GA_SNIPPET, nav(k(60))]
    for _ in range(k(20)):
        body.append(article(8))
    body.append('<div class="grid">' + "".join(
        f'<div class="card card-{i}" data-id="{i}" data-url="/api/products/{i}" data-sku="{ident(8).upper()}">'
        f'<a class="card-link" href="/produits/{ident(8)}"><img loading="lazy" src="https://cdn.{DOMAIN}/img/{ident(10)}.webp" alt="{words(2)}"></a>'
        f'<span class="price">{R.randint(5,900)},{R.randint(10,99)} EUR</span></div>'
        for i in range(k(1100))) + "</div>\n")
    for size in (150_000, 190_000, 260_000):
        body.append("<script>" + _minified_js(k(size)) + "</script>\n")
    body.append('<script id="__NEXT_DATA__" type="application/json">' + _big_json(k(330_000)) + "</script>\n")
    body.append('<svg viewBox="0 0 512 512">' + "".join(
        '<path d="M' + " ".join(f"{R.randint(0,512)}.{R.randint(0,999)},{R.randint(0,512)}.{R.randint(0,999)}" for _ in range(80)) + 'z"/>'
        for _ in range(k(150))) + "</svg>\n")
    body.append(jsonld())
    body.append("</div>" + footer())
    return head("Catalogue", extra) + "".join(body)


def patho_page(scale=1.0):
    """One minified line of broken HTML: tags never closed, mixed quoting,
    20 000 links, a base64 image, a script never closed. 2 MB at scale 1."""
    k = lambda n: max(1, int(n * scale))  # noqa: E731
    chunks = ["<html><head><title>Index</title><meta name=description content=x><body><div><table><tr><td>"]
    for i in range(k(20_000)):
        kind = i % 5
        if kind == 0:
            chunks.append(f'<a href="/archive/{i}/{ident(6)}.html">{ident(5)}')
        elif kind == 1:
            chunks.append(f"<a href='https://{R.choice(SUBS)}.{DOMAIN}/p/{i}?id={ident(8)}'>{ident(4)}</a>")
        elif kind == 2:
            chunks.append(f'<a href=http://ext-{i % 300}.example-partner.net/{ident(6)}>{ident(4)}</a><b><i>')
        elif kind == 3:
            chunks.append(f'<li><a href="/docs/{ident(6)}.pdf">{ident(4)}</a><p>')
        else:
            chunks.append(f'<a href="//static.{DOMAIN}/f/{ident(10)}.zip" data-url="/dl/{i}">{ident(4)}</a></div>')
    chunks.append('<img src="data:image/png;base64,' + ident(k(250_000), string.ascii_letters + string.digits + "+/") + '">')
    chunks.append("<script>var x=[" + ",".join(str(R.randint(0, 10**9)) for _ in range(k(30_000))) + "];" + _minified_js(k(350_000)))
    return "".join(chunks).replace("\n", " ")


def hostile_page(scale=1.0):
    """Long unbroken runs, what a hex dump or a data blob looks like once
    archived: hexadecimal, dotted numbers, letters and digits. 450 KB at
    scale 1. No link, no script."""
    k = lambda n: max(1, int(n * scale))  # noqa: E731
    return ("<html><head><title>dump</title></head><body><pre>"
            + ident(k(150_000), _HEX) + "</pre><span>"
            + ".".join(str(R.randint(0, 255)) for _ in range(k(30_000))) + "</span><p>"
            + ident(k(200_000), string.ascii_lowercase + string.digits) + "</p></body></html>")


def vendors_page():
    """A page that embeds one of everything: third-party widgets, tenant
    hosts, keys, buckets. Most vendor patterns find something here, which the
    other pages, mostly silent, cannot check."""
    key = lambda n, alphabet=string.ascii_letters + string.digits: ident(n, alphabet)  # noqa: E731
    uuid = f"{ident(8, _HEX)}-{ident(4, _HEX)}-4{ident(3, _HEX)}-a{ident(3, _HEX)}-{ident(12, _HEX)}"
    parts = [head("Boutique"), "<body>\n", GA_SNIPPET, nav(8), f"""
<script src="https://cdn.shopify.com/s/files/1/0123/4567/t/2/assets/theme.js"></script>
<a href="https://acme-store.myshopify.com/cart">Panier</a>
<script>window.intercomSettings={{app_id:"a1b2c3d4"}};</script>
<script src="https://static.zdassets.com/ekr/snippet.js?key={uuid}"></script>
<a href="https://acme.zendesk.com/hc/fr">Aide</a>
<script src="//js.hs-scripts.com/1234567.js"></script>
<form action="https://acme.us5.list-manage.com/subscribe/post?u={ident(25, _HEX)}&amp;id={ident(10, _HEX)}" method="post"></form>
<script>Munchkin.init('123-ABC-456');</script><img src="https://123.mktoresp.com/pixel.gif">
<a href="https://acme.activehosted.com/f/1">Newsletter</a>
<a href="https://acme.gumroad.com/l/guide">Guide</a> <a href="https://acme.lemonsqueezy.com/checkout">Acheter</a>
<a href="https://acme.chargebee.com/portal">Abonnement</a>
<script>Paddle.Setup({{ vendor: 123456, debug: false }});</script>
<form action="https://www.paypal.com/cgi-bin/webscr"><input type="hidden" name="hosted_button_id" value="ABCDEFGH12345"></form>
<script src="https://www.google.com/recaptcha/api.js"></script><div class="g-recaptcha" data-sitekey="6L{key(38)}"></div>
<script src="https://client-api.arkoselabs.com/v2/{uuid.upper()}/api.js"></script>
<script src="https://abc123.token.awswaf.com/abc/challenge.js"></script>
<script src="https://cdn.cookielaw.org/scripttemplates/otSDKStub.js" data-domain-script="{uuid}"></script>
<a href="https://boards.greenhouse.io/acmecorp">Jobs</a> <a href="https://acmecorp.workable.com/">Jobs</a>
<a href="https://jobs.lever.co/acme-corp/12345">Poste</a> <a href="https://acme.recruitee.com/o/dev">Poste</a>
<a href="https://acme.statuspage.io">Statut</a> <a href="https://acmecorp.auth0.com/login">Connexion</a>
<a href="https://acme.okta.com/app">SSO</a> <a href="https://hackerone.com/acme-corp">Bug bounty</a>
<a href="https://apps.apple.com/fr/app/acme/id284882215">iOS</a>
<a href="https://play.google.com/store/apps/details?hl=fr&id=fr.acme.app">Android</a>
<img src="https://acme.imgix.net/hero.jpg"> <img src="https://res.cloudinary.com/acmecorp/image/upload/v1/hero.jpg">
<a href="https://acme-backups.s3.eu-west-1.amazonaws.com/2023/db.sql.gz">Sauvegarde</a>
<a href="https://s3.amazonaws.com/acme-public/logo.png">Logo</a>
<a href="https://storage.googleapis.com/acme-assets/a.png">a</a>
<a href="https://acmefiles.blob.core.windows.net/exports/2023.csv">Export</a>
<a href="https://acme-cdn.fra1.digitaloceanspaces.com/img/a.png">a</a>
<a href="https://acme-app-x7abc-ew.a.run.app/health">Cloud Run</a> <a href="https://d1234abcd.cloudfront.net/x.js">CDN</a>
<a href="https://keys.openpgp.org/search?q=0xDEADBEEF12345678">Clef PGP</a>
<a href="https://pgp.example.org/pks/lookup?op=get&search=0x1234ABCD">Clef</a> <a href="https://keybase.io/jdupont">Keybase</a>
<pre>PGP fingerprint: 0123 4567 89AB CDEF 0123  4567 89AB CDEF 0123 4567</pre>
<a href="https://feedly.com/i/subscription/feed/https://blog.{DOMAIN}/feed/">S'abonner</a>
<a href=http://news.{DOMAIN}/rss.xml>RSS</a> <a href="https://blog.{DOMAIN}/atom.xml">Atom</a>
<a href="https://github.com/acme-corp/platform/blob/main/README.md">Code</a>
<script>
var cfg = {{
  aws: "AKIA{key(16, string.ascii_uppercase + string.digits)}",
  stripe: "pk_live_{key(24)}", maps: "AIza{key(35)}",
  sentry: "https://{ident(32, _HEX)}@o123456.ingest.sentry.io/7654321",
  hook: "https://hooks.slack.com/services/T{key(8, string.ascii_uppercase)}/B{key(8, string.ascii_uppercase)}/{key(24)}",
  db: "postgres://app:s3cr3tpw@db.internal.{DOMAIN}:5432/prod",
  jwt: "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIxMjM0NTY3ODkwIiwibmFtZSI6IkpvaG4gRG9lIn0.{key(43)}",
  backend: "http://10.12.0.45:8080/api", proxy: "192.168.1.20"
}};
fbq('init', '1234567890123456'); ym(12345678, "init", {{}}); mixpanel.init("{ident(32, _HEX)}");
</script>
<p>Wallet: 0x52908400098527886E0F7030069857D2E4169EE7 - joindre j.dupont (at) {DOMAIN.replace('.', ' (dot) ')}</p>
<!-- BEGIN PGP block for tests -->
<pre>-----BEGIN PGP PUBLIC KEY BLOCK-----

mQENBFxyz{key(60)}
={key(4)}
-----END PGP PUBLIC KEY BLOCK-----</pre>
<table><tr><th>Name</th><th>Last modified</th></tr><tr><td><a href="../">Parent Directory</a></td></tr></table>
""", article(3), footer()]
    return "".join(parts)


def legacy_page():
    """A 1990s page: capitals, unquoted attributes, no doctype, a FrontPage
    generator tag, table layout."""
    rows = "".join(
        f"<TR><TD><A HREF=http://www.{DOMAIN}/{R.choice(WORDS)}.htm>{words(2).upper()}</A></TD>"
        f"<TD><FONT SIZE=2>{words(8)}</FONT></TD></TR>\n" for _ in range(40))
    return f"""<HTML><HEAD><TITLE>ACME CORP - Bienvenue</TITLE>
<META NAME="GENERATOR" CONTENT="Microsoft FrontPage 4.0">
<META NAME="Author" CONTENT="Pierre Leroy, Webmaster">
<META HTTP-EQUIV="refresh" CONTENT="30; URL=/accueil.htm">
<LINK REL=STYLESHEET HREF=/style.css><LINK REL="alternate" TYPE="application/rss+xml" HREF="http://www.{DOMAIN}/RSS.XML">
</HEAD><BODY BGCOLOR=#FFFFFF>
<TABLE BORDER=0 WIDTH=600>{rows}</TABLE>
<P>Contactez-nous : <A HREF="MAILTO:Webmaster@{DOMAIN.upper()}">Webmaster@{DOMAIN.upper()}</A> - T&eacute;l. 01.42.68.53.00
<P>Voir aussi HTTP://INTRANET.{DOMAIN.upper()}/ et <A HREF=HTTPS://ACME.ZENDESK.COM/>le support</A>,
<A HREF="HTTP://CDN.SHOPIFY.COM/S/FILES/1/0123/4567/">la boutique</A>.
<P><IMG SRC=/images/logo.gif WIDTH=120 HEIGHT=60> Derni&egrave;re mise &agrave; jour : 12/03/1999
</BODY></HTML>
"""


def wayback_page():
    """A page as the Wayback Machine replays it: injected scripts and toolbar
    around the original markup."""
    return ('<html><head><script type="text/javascript" src="/_static/js/bundle-playback.js?v=1" charset="utf-8"></script>\n'
            '<script type="text/javascript" src="/_static/js/wombat.js?v=1" charset="utf-8"></script>\n'
            '<link rel="stylesheet" type="text/css" href="/_static/css/banner-styles.css?v=1" />\n'
            "<title>Acme</title></head><body>"
            "<!-- BEGIN WAYBACK TOOLBAR INSERT --><style>#wm-ipp{}</style>"
            '<div id="wm-ipp-base" lang="en" style="display:none;direction:ltr;"><div id="wm-ipp"><div id="wm-toolbar">'
            "20230412 capture</div></div></div><!-- END WAYBACK TOOLBAR INSERT -->\n"
            + nav(5) + article(2) +
            '<script src="/js/app.js"></script><p>contact@' + DOMAIN + "</p>"
            '<div id="wm-ipp-base" class="again"><div><div>late toolbar</div>\n </div> </div><p>fin</p></body></html>')


def unicode_page():
    """Vendor names written with the few characters that fold onto ASCII
    letters under re.IGNORECASE but not under str.lower() (long s, dotless i,
    dotted capital I, kelvin sign), next to accented text."""
    return ("<html><head><title>Café élégant – à propos</title></head><body>"
            f"<p>{words(120)}</p>"
            "<p>Boutique : https://acme.myſhopify.com/ et https://ACME.MYSHOPİFY.COM/ "
            "ou https://acme.zendeſk.com/ ; statut https://acme.ſtatuspage.io ; "
            "Keybase https://Keybase.io/jdupont ; support https://acme.zendesK.com/ ; "
            "https://acme.ımgix.net/a.jpg ; CDN.SHOPİFY.COM</p>"
            f"<p>{words(200)}</p><p>Straße 12, İstanbul, ışık — KÖLN ſſ</p>"
            f"<p>{words(120)}</p></body></html>")


def build(scale=1.0):
    """All pages, by name. ``hostile`` is left out: before the patterns were
    made linear it took minutes, and tests that need it ask for it."""
    global R
    R = random.Random(_SEED)
    return {
        "small": small_page(),
        "medium": medium_page(),
        "large": large_page(scale),
        "patho": patho_page(scale),
        "vendors": vendors_page(),
        "legacy": legacy_page(),
        "wayback": wayback_page(),
        "unicode": unicode_page(),
    }
