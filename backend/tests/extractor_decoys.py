"""Decoys: values that look like a finding and are not one.

One entry per false positive the extractor once produced, or would produce
without a guard. ``test_extractor_decoys`` runs each page through the whole
extractor and the highlights, and checks that nothing forbidden comes out.
A false positive reported by a user goes here before it is fixed.

Each decoy:
    html     the page (or a fragment of it)
    headers  response headers, optional
    forbid   {category: "*"} for "this category stays empty", or
             {category: [values]} for "none of these values"
    no_leak  categories that must raise no leak-level highlight
    personal False to read the page with the personal-data categories off,
             optional (they are on otherwise)
    file     the kind of file of the site it is read as (site_files.KINDS),
             optional: a page otherwise
    why      what the decoy is
    ref      the audit finding (audit/06, EXT-nn) or a short tag

Secrets are made up and assembled from pieces (tests/fake_secrets.py).
"""
from __future__ import annotations

from tests.fake_secrets import BASE62, HEX, token

_D = "-" * 5
_X = "x"

DECOYS: list[dict] = [
    # ---- api_keys: documentation templates (EXT-07) ---------------------
    {"html": "<pre>STRIPE_KEY=sk_" + "live_" + _X * 24 + "</pre>", "forbid": {"api_keys": "*"},
     "no_leak": ["api_keys"], "why": "Stripe key template", "ref": "EXT-07"},
    {"html": "<pre>AKIA" + "X" * 16 + "</pre><pre>AKIA" + "0" * 16 + "</pre>", "forbid": {"api_keys": "*"},
     "why": "AWS key id templates", "ref": "EXT-07"},
    {"html": "<pre>aws_access_key_id = AKIAIOSFODNN7EXAMPLE</pre>", "forbid": {"api_keys": "*"},
     "why": "AWS documentation key", "ref": "EXT-07"},
    {"html": "<pre>gh" + "p_" + _X * 36 + "</pre>", "forbid": {"api_keys": "*"},
     "why": "GitHub token template", "ref": "EXT-07"},
    {"html": "<pre>sk-" + "proj-YOUR_API_KEY_HERE_REPLACE_ME</pre>", "forbid": {"api_keys": "*"},
     "why": "OpenAI key template", "ref": "EXT-07"},
    {"html": "<pre>SG." + _X * 22 + "." + _X * 43 + "</pre>", "forbid": {"api_keys": "*"},
     "why": "SendGrid key template", "ref": "EXT-07"},
    {"html": "<code>sk_" + "test_" + "4eC39HqLyjWD" + "arjtT1zdp7dc</code>", "forbid": {"api_keys": "*"},
     "why": "Stripe's own documentation key", "ref": "EXT-07"},
    {"html": "<pre>hf" + "_abcdefghijklmnopqrstuvwxyz0123456789</pre>", "forbid": {"api_keys": "*"},
     "why": "the alphabet in order", "ref": "EXT-08"},
    {"html": '<li id="cache-key-5d41402abc4b2a76b9719d911017c592">x</li>', "forbid": {"api_keys": "*"},
     "why": "an md5 after key-", "ref": "EXT-08"},
    {"html": "<p>Your file starts with " + _D + "BEGIN RSA PRIVATE KEY" + _D + ".</p>", "forbid": {"api_keys": "*"},
     "why": "PEM header quoted by a tutorial", "ref": "EXT-09"},
    {"html": "<pre>" + _D + "BEGIN PRIVATE KEY" + _D + "\n" + "X" * 64 + "\n" + _D + "END PRIVATE KEY" + _D + "</pre>",
     "forbid": {"api_keys": "*"}, "why": "PEM block of X's", "ref": "EXT-09"},
    {"html": "<p>sid=AC" + token(32, HEX, "decoy-twilio") + "</p>", "forbid": {"api_keys": "*"},
     "why": "Twilio-shaped md5 with no Twilio word", "ref": "EXT-08"},

    # ---- connection strings and emails (EXT-36, EXT-10, EXT-13) ------------
    {"html": "<pre>mysql://root:S3cretFAKE@db.example.fr:3306/prod</pre>",
     "forbid": {"emails": "*"}, "why": "password@host read as a mailbox", "ref": "EXT-36"},
    {"html": 'var api = "https://admin:S3cretFAKE@intranet.example.fr/api/";', "forbid": {"emails": "*"},
     "why": "URL credentials read as a mailbox", "ref": "EXT-10"},
    {"html": '<a href="https://deploy:S3cr3tPass@staging.example.com/">x</a>', "forbid": {"emails": "*"},
     "why": "URL credentials read as a mailbox", "ref": "audit-05 #1"},
    {"html": '<a href="https://user:pass@files.example.fr/x">x</a>', "forbid": {"emails": "*"},
     "why": "URL credentials read as a mailbox", "ref": "EXT-13"},
    {"html": "<pre>mysql://root:p@ss:w0rd@db.example.fr/prod</pre>", "forbid": {"emails": "*"},
     "why": "password holding an @", "ref": "EXT-36"},
    {"html": '<img src="/img/logo@2x.png"><img src="/img/hero@2x.webp">', "forbid": {"emails": "*"},
     "why": "retina image names", "ref": "emails"},

    # ---- cloud buckets (EXT-35, EXT-32) ------------------------------------
    {"html": '<img src="https://acme-site-assets.s3.amazonaws.com/img/logo.png">', "no_leak": ["cloud_buckets"],
     "why": "an image served from S3", "ref": "EXT-35"},
    {"html": '<script src="https://s3.amazonaws.com/static.hotjar.com/h.js"></script>', "no_leak": ["cloud_buckets"],
     "why": "a third party's bucket", "ref": "EXT-35"},
    {"html": "<pre>https://BUCKET_NAME.s3.amazonaws.com/</pre>", "forbid": {"cloud_buckets": "*"},
     "why": "bucket name placeholder", "ref": "EXT-32"},

    # ---- internal IPs (EXT-30) ---------------------------------------------
    {"html": '<script>ua="Mozilla/5.0 (X11; Linux x86_64) Chrome/127.0.0.0 Safari/537.36"</script>',
     "forbid": {"internal_ips": "*"}, "no_leak": ["internal_ips"], "why": "Chrome's reduced user agent", "ref": "EXT-30"},
    {"html": "<p>Mac OS X 10.15.7.1</p>", "forbid": {"internal_ips": "*"}, "why": "OS version", "ref": "EXT-30"},
    {"html": "<p>Article 10.1.2.3 du règlement</p>", "forbid": {"internal_ips": "*"}, "why": "clause number", "ref": "EXT-30"},
    {"html": "<p>dimensions 10.50.20.30 cm</p>", "forbid": {"internal_ips": "*"}, "why": "dimensions", "ref": "EXT-30"},
    {"html": "<style>.a{margin:10.5.2.1px}</style>", "forbid": {"internal_ips": "*"}, "why": "CSS value", "ref": "EXT-30"},
    {"html": '<img src="/img/photo_192.168.1.1.jpg">', "forbid": {"internal_ips": "*"}, "why": "file name", "ref": "EXT-30"},
    {"html": "<p>Ouvrez http://127.0.0.1:8000 dans votre navigateur</p>", "no_leak": ["internal_ips"],
     "why": "tutorial loopback", "ref": "EXT-30"},
    {"html": "<p>Firmware version 10.0.0.1</p><p>Windows 10.0.19045.3803</p>", "forbid": {"internal_ips": "*"},
     "why": "versions", "ref": "internal_ips"},

    # ---- directory listings (EXT-83) ---------------------------------------
    {"html": "<html><head><title>Index of /my-favorite-movies - Blog de Jean</title></head><body><p>x</p></body></html>",
     "forbid": {"directory_listings": "*"}, "no_leak": ["directory_listings"], "why": "blog post title", "ref": "EXT-83"},
    {"html": '<p>Cliquez sur <a href="..">Parent Directory</a> pour revenir.</p>',
     "forbid": {"directory_listings": "*"}, "why": "article link", "ref": "EXT-83"},
    {"html": "<table><tr><th>Name</th><th>Last modified</th><th>Size</th></tr></table>",
     "forbid": {"directory_listings": "*"}, "why": "download table", "ref": "EXT-83"},

    # ---- PGP (EXT-45, EXT-46) ----------------------------------------------
    {"html": "<p>commit f7d4c8e1a3b9f2e5d6c8a0b1e3d5f7c9a1b3d5f7</p>", "forbid": {"pgp_keys": "*"},
     "why": "git commit sha", "ref": "pgp_keys"},

    # ---- phones (EXT-15 to EXT-17) -----------------------------------------
    {"html": "<p>Du 01 02 2020 au 03 04 2021</p>", "forbid": {"phones": "*"}, "why": "date after 'au'", "ref": "EXT-17"},
    {"html": "<p>Contact le 12-05-2021</p>", "forbid": {"phones": "*"}, "why": "date after a keyword", "ref": "EXT-17"},
    {"html": "<p>Contact: commande n° 2023-45-678901</p>", "forbid": {"phones": "*"}, "why": "order number", "ref": "EXT-17"},
    {"html": "<p>C+11 14 17 20 standards</p>", "forbid": {"phones": "*"}, "why": "C++ versions", "ref": "EXT-17"},
    {"html": "<p>Score +10 20 30 40 points</p>", "forbid": {"phones": "*"}, "why": "scores", "ref": "EXT-17"},
    {"html": "<p>Numéro de SIRET : 732 829 320 00074 RCS Nîmes B 732 829 320</p>", "forbid": {"phones": "*"},
     "why": "SIREN after its name", "ref": "EXT-17"},
    {"html": '<div data-mobile="1234567"></div>', "forbid": {"phones": "*"}, "why": "placeholder", "ref": "EXT-17"},
    {"html": '<script>var c={"tel":"9h00 - 18h00 lundi"}</script>', "forbid": {"phones": "*"}, "why": "opening hours", "ref": "EXT-17"},
    {"html": '<script>var c={"phone":"field_5f3c1a9b2e123"}</script>', "forbid": {"phones": "*"}, "why": "field id", "ref": "EXT-17"},
    {"html": "<p>Tél : +33 (0)1 42 68 53 00</p>", "forbid": {"phones": ["42685300", "+330142685300"]},
     "why": "the trunk zero form", "ref": "EXT-16"},
    {"html": "<p>Tel.: 030 / 123 45 67</p>", "forbid": {"phones": "*"}, "why": "slashed area code", "ref": "EXT-16"},
    {"html": "<p>Valid ports: 1024-65535, 256-2047</p>", "forbid": {"phones": "*"}, "why": "port ranges", "ref": "phones"},
    {"html": "<p>Version 2.10.5.3</p>", "forbid": {"phones": "*"}, "why": "version", "ref": "phones"},
    {"html": "<p>Tél : 01 23 45 67 89</p>", "forbid": {"phones": "*"}, "why": "template number", "ref": "phones"},

    # ---- business ids (EXT-75) ---------------------------------------------
    {"html": "<p>code FRAB123456789 ref FR12345678901</p>", "forbid": {"french_business_ids": "*"},
     "why": "product codes shaped like VAT numbers", "ref": "EXT-75"},
    {"html": "<p>TVA FR00732829320</p>", "forbid": {"french_business_ids": ["FR00732829320"]},
     "why": "VAT number with a wrong key", "ref": "EXT-75"},

    # ---- highlights (EXT-95 to EXT-97) -------------------------------------
    {"html": '<a href="/apiculture/miel">miel</a><a href="/administration-des-ventes">x</a><a href="/authors/jean">y</a>',
     "no_highlight": ["endpoints"], "why": "paths that start like a route", "ref": "EXT-96"},
    {"html": '<script>var u = "https://maps.googleapis.com/maps/api/js?key=x"; '
             'var p = "https://player.vimeo.com/api/player.js";</script>',
     "no_highlight": ["js_urls"], "why": "public library API paths", "ref": "EXT-97"},

    # ---- hosting (EXT-62) --------------------------------------------------
    {"html": "<html></html>", "headers": {"X-Cache": "Hit from cloudfront", "X-Amz-Cf-Id": "abc"},
     "forbid": {"hosting": ["Fastly"]}, "why": "X-Cache is not Fastly", "ref": "EXT-62"},

    # ---- social profiles (EXT-51) ------------------------------------------
    {"html": '<html xmlns:fb="http://www.facebook.com/2008/fbml"><body></body></html>',
     "forbid": {"social_profiles": "*"}, "why": "the fbml namespace", "ref": "EXT-51"},
    {"html": '<a href="https://www.facebook.com/policy.php">a</a><a href="https://www.facebook.com/hashtag/acme">b</a>'
             '<a href="https://l.facebook.com/l.php?u=x">c</a>',
     "forbid": {"social_profiles": "*"}, "why": "facebook routes", "ref": "EXT-51"},
    {"html": '<img src="/assets/twitter.com/icon.svg"><img src="/img/facebook.com/logo.png">',
     "forbid": {"social_profiles": "*"}, "why": "asset folders named after a platform", "ref": "EXT-51"},
    {"html": '<a href="https://twitch.tv/directory">d</a><a href="https://github.com/site/terms">e</a>',
     "forbid": {"social_profiles": "*"}, "why": "platform routes", "ref": "EXT-51"},

    # ---- third-party accounts (EXT-64, EXT-70) -----------------------------
    {"html": '<script>FB.init({app_id: "fbapp1234"});</script>', "forbid": {"support_chat": "*"},
     "why": "Facebook app id", "ref": "EXT-64"},
    {"html": '<a href="https://slack.zendesk.com/hc/en-us/articles/1">Slack help</a>', "forbid": {"support_chat": "*"},
     "why": "another company's help centre", "ref": "EXT-64"},
    {"html": '<a href="https://itunes.apple.com/fr/album/x/id1400000000">album</a>', "forbid": {"mobile_apps": "*"},
     "why": "an album", "ref": "EXT-70"},

    # ---- analytics (EXT-48) ------------------------------------------------
    {"html": "<script>ga('create','UA-1234567-123','auto')</script>",
     "forbid": {"analytics_trackers": ["UA-1234567-12"]}, "why": "property cut short", "ref": "EXT-48"},
    {"html": "<script>gtag('config', 'GTM-XXXXXX'); gtag('config', 'G-XXXXXXXXXX');</script>",
     "forbid": {"analytics_trackers": "*", "analytics_ids": "*"}, "why": "documentation ids", "ref": "analytics"},

    # ---- crypto ------------------------------------------------------------
    {"html": "<p>etag: 1c2aa3ac8a14cd42b8885b2341979faa</p><p>id=550e8400-e29b-41d4-a716-446655440000</p>",
     "forbid": {"crypto_addresses": "*"}, "why": "hashes and uuids", "ref": "crypto"},
    {"html": "<script>var h='0x52908400098527886e0f7030069857d2e4169ee7';</script>",
     "forbid": {"crypto_addresses": "*"}, "why": "40 hex with no checksum in a script", "ref": "EXT-42"},
    {"html": "<p>Bitcoin : 136dJgBD4Gj1PsY6mKkhYszBi95DaKAe36</p>", "forbid": {"crypto_addresses": "*"},
     "why": "wrong checksum", "ref": "crypto"},

    # ---- JWT ---------------------------------------------------------------
    {"html": "<p>eyJ" + token(20, BASE62, "jwt-a") + "</p>", "forbid": {"jwt_tokens": "*"},
     "why": "a base64 run starting eyJ", "ref": "jwt"},

    # ---- the categories added with the registry (audit 05, wave 1) -----------
    {"html": "<pre>&lt;?php echo $x; ?&gt;</pre><textarea><?php $a = 1; ?></textarea>"
             "<script>var t = '<?php echo $x ?>';</script><p>50 <% off today %></p>",
     "forbid": {"source_code_leaks": "*"}, "why": "PHP shown on purpose, and a percent sign", "ref": "CAT-03"},
    {"html": '<pre>https://user:password@example.com/ and https://USER:${PASS}@host.tld</pre>',
     "forbid": {"url_credentials": "*"}, "why": "URL login placeholders", "ref": "CAT-02"},
    {"html": "<p>Warning: this product contains nuts. Read the notice on line 3 of the label.</p>",
     "forbid": {"error_messages": "*"}, "why": "a warning that is no error", "ref": "CAT-04"},
    {"html": '<a href="/home/about/team">x</a><img src="/usr/local/img.png"><p>Visit /home or /opt</p>',
     "forbid": {"server_paths": "*"}, "why": "URL paths that look like filesystem paths", "ref": "CAT-05"},
    {"html": '<a href="https://other.org/backup.sql">x</a><a href="/slides/keynote-2019.key">k</a>',
     "forbid": {"sensitive_paths": "*"}, "why": "another site's dump, a presentation file", "ref": "CAT-06"},
    {"html": '<a href="/blog/best-wp-content-plugins/">x</a><script src="/modules/app.js"></script>',
     "forbid": {"cms_components": "*"}, "why": "a blog slug and a module path with no CMS", "ref": "CAT-46"},
    {"html": '<script src="/js/app.3.2.1.js"></script><a href="/docs/vue-2.0-migration">m</a>',
     "forbid": {"js_libraries": "*"}, "why": "a versioned app bundle and a docs page", "ref": "CAT-47"},
    {"html": '<link rel="canonical" href="https://other.org/"><a href="https://ext.io/">x</a><img src="/a.png">',
     "forbid": {"external_resources": "*"}, "why": "a canonical and a plain link load nothing", "ref": "CAT-48"},
    {"html": "<p>x</p>", "headers": {"content-security-policy": "script-src 'nonce-r4nd0m' 'sha256-AbCd='"},
     "forbid": {"csp_sources": "*"}, "why": "nonces and hashes change on every response", "ref": "CAT-49"},
    {"html": '<link rel="alternate" hreflang="en" href="https://en.example.fr/"><script>location="/home"</script>',
     "forbid": {"related_domains": "*"}, "why": "a subdomain of the target and a relative redirect", "ref": "CAT-50"},
    {"html": "<p>login.microsoftonline.com/common/oauth2 onmicrosoft.com sharepoint.com</p>",
     "forbid": {"microsoft365_tenants": "*"}, "why": "the common endpoint and bare suffixes", "ref": "CAT-16"},
    {"html": "<script>var cfg = {appId: 'my-app'};</script><p>see firebaseapp.com docs, region eu-west-1</p>",
     "forbid": {"baas_configs": "*"}, "why": "an app name and a region alone", "ref": "CAT-14"},
    {"html": "<p>docs at azurewebsites.net and herokuapp.com; cloudfront.net is a CDN</p>",
     "forbid": {"cloud_resource_ids": "*"}, "why": "provider suffixes in prose", "ref": "CAT-15"},
    {"html": '<a href="https://www.amazon.fr/dp/B08?ref=tag-21">x</a><p>hashtag=summer-21 booking.com/aid</p>',
     "forbid": {"affiliate_ids": "*"}, "why": "short parameters outside a network URL", "ref": "CAT-12"},
    {"html": '<img src="//www.gravatar.com/avatar/00000000000000000000000000000000?d=mp">',
     "forbid": {"gravatar_hashes": "*"}, "why": "the null avatar", "ref": "CAT-23"},
    {"html": '<a href="/user/login">l</a><a href="/users/sign_in">s</a><a href="https://other.com/author/bob/">b</a>',
     "forbid": {"usernames": "*"}, "why": "routes, and an author of another site", "ref": "CAT-41"},
    {"html": "<p>DOWNLOAD COMPUTER SOFTWARE FRANCAIS, ref AB12 3456 7890 1234, FR76 3000 6000 0112 3456 7890 188</p>",
     "forbid": {"bank_details": "*"}, "why": "capitals, a reference, an IBAN with a wrong key", "ref": "CAT-35"},
    {"html": '<a href="https://t.me/acme_official">c</a><a href="https://zoom.us/pricing">p</a><a href="https://t.me/+33612345678">n</a>',
     "forbid": {"invite_links": "*"}, "why": "a public channel, a pricing page, a phone number", "ref": "CAT-24"},
    {"html": "<p>skype: call us! wa.me/ is whatsapp; the gossip: nothing. mysip:foo</p>",
     "forbid": {"messaging_handles": "*"}, "why": "schemes in prose", "ref": "CAT-25"},
    {"html": '<a href="https://docs.google.com/">h</a><a href="https://www.notion.so/product">n</a><a href="https://trello.com/pricing">p</a>',
     "forbid": {"shared_documents": "*"}, "why": "service home and pricing pages", "ref": "CAT-26"},
    {"html": '<a href="https://pastebin.com/archive">a</a><a href="https://mega.nz/pro">m</a><a href="https://acme.fr/s/short">s</a>',
     "forbid": {"paste_and_file_hosting": "*"}, "why": "service pages and a short /s/ path", "ref": "CAT-27"},
    {"html": "<p>aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaad.onion french-onion-soup.onion.recipes</p>",
     "forbid": {"darknet_addresses": "*"}, "why": "an onion address with a wrong checksum, a recipe site", "ref": "CAT-33"},
    {"html": '<a href="http://contact/">mistyped</a><a href="http://localhost:8080/x">l</a><pre>http://your-server/ docker-compose.local</pre>'
             "<script>var a=window.app.local,b='user.settings.local',r=new RegExp('\\\\bword\\\\b');</script>"
             "<p>_ipp._tcp.local org.freedesktop.DBus.Local</p>",
     "forbid": {"internal_hosts": "*"}, "why": "a mistyped link, a template, properties and services", "ref": "bench"},
    {"html": '<script type="text/javascript">\n<!--\nxtnv = document;\nxtsd = "http://logc5";\nxtsite = "123456";\nxtn2 = "";\n'
             'xtpage = "";\n//-->\n</script><script type="text/javascript" src="/xtcore.js"></script>'
             '<noscript><img width="1" height="1" alt="" src="http://logc5.xiti.com/hit.xiti?s=123456&s2=&p=&di=&"></noscript>'
             "<script>xtsd = (document.location.protocol == 'https:') ? 'https://logs1279' : 'http://logc5'; xtsite = '512345';</script>",
     "forbid": {"internal_hosts": "*"}, "no_leak": ["internal_hosts"], "why": "the collector a Xiti tag names", "ref": "early-trackers"},
    {"html": "<p>USt-IdNr.: DE994120587. NIF 12345678Z. CIF B99412075. P. IVA 99941205893. Company number to be announced. HRB 12.</p>",
     "forbid": {"company_registrations": "*"}, "why": "wrong check digits, the identity number of a person", "ref": "bench"},
    {"html": "<h2>Nos Tarifs</h2><p>Directeur : voir page Contact</p><h3>Service Client</h3><p>Responsable</p>"
             "<p>Rendez-vous rue du Dr Jean Vasseur, Mme La Présidente. Contact: Grand Palais.</p>"
             "<table><tr><th>Name</th><th>Price</th></tr><tr><td>Blue Widget</td><td>12</td></tr></table>",
     "forbid": {"persons": "*"}, "why": "headings, a street, a product", "ref": "bench"},
    {"html": "<p>Look at the dot com boom. Meet us at acme.com or at some point in the future. LOOK AT WWW.ACME.COM. Click [at] the.below</p>",
     "forbid": {"emails": "*"}, "why": "prose that says at and dot", "ref": "bench"},
    {"html": "<p>Hébergeur : Hébergis SAS, 2 quai du Transit, 59100 Roubaix, RCS Lille</p>",
     "forbid": {"organizations": "*", "addresses": "*"}, "why": "the host's details in a legal notice", "ref": "bench"},
    {"html": "<p>Tel : du 12/03/2021 au 15/03/2021. Fax 2021. Mobile first since 2012. Phone case ref 1234</p>",
     "forbid": {"phones": "*"}, "why": "dates and years after a phone word", "ref": "bench"},
    {"html": "<script>ttq.load(pixelId); twq('track','PageView'); var ti = 5;</script>"
             "<p>facebook.com/tr is blocked; clarity.ms/tag/ is the path</p>",
     "forbid": {"analytics_trackers": "*"}, "why": "pixel calls without a literal id", "ref": "CAT-11"},
    {"html": "<p>Your key file starts with PuTTY-User-Key-File-2: ssh-rsa</p>",
     "forbid": {"api_keys": "*"}, "why": "a PuTTY header quoted by a tutorial", "ref": "CAT-01"},
    {"html": "<script>var i18n={password:'Mot de passe',pwd_error:'Invalide1!',passwordMinLength:'12',"
             "forgotPassword:'Oubli2!'};var pwdField='txtPassword1';"
             "var s={client_secret:'pi_3NxabcDEF12_secret_9zZxYw81KkQq'}</script>"
             "<pre>DB_PASSWORD=changeme\nAPP_SECRET=your-app-secret\nAuthorization: Basic dXNlcjpwYXNzd29yZA==</pre>",
     "forbid": {"assigned_secrets": "*"}, "no_leak": ["assigned_secrets"],
     "why": "labels, rules, field names, a Stripe payment and documentation examples", "ref": "assigned secrets"},
    {"html": "<pre>postgres://user:password@localhost:5432/mydb mongodb://reader:D1fficultP%40ss@mongodb0.example.com/x"
             "\npostgresql://postgres:postgres@db:5432/app</pre>",
     "no_leak": ["connection_strings"], "why": "connection strings of a documentation", "ref": "documentation examples"},
    {"html": "<p>Ouvrez http://192.168.1.1 pour joindre votre box ; Docker répond sur 172.17.0.1.</p>",
     "no_leak": ["internal_ips"], "why": "the default address of a router and of Docker", "ref": "documentation examples"},
    {"html": "<!-- Début formulaire mot de passe oublié --><!-- champ password: masqué en CSS -->"
             "<!-- token : généré côté serveur, voir doc -->",
     "no_leak": ["html_comments"], "why": "comments that name a password and give none", "ref": "documentation examples"},
    {"html": '<a href="/docs/plaquette-clients.pdf">p</a><a href="/docs/guide-mots-de-passe.pdf">g</a>'
             '<a href="/tag/backup/">t</a><a href="/presse/kit-presse.zip">k</a>',
     "no_leak": ["linked_documents", "endpoints", "assets", "sensitive_paths"],
     "why": "a brochure, a guide, a label of the blog, a press kit", "ref": "file names"},

    # ---- the counters and widgets of before 2015 ------------------------------
    {"html": '<pre>&lt;script src="//s7.addthis.com/js/300/addthis_widget.js#pubid=ra-xxxxxxxxxxxxxxxx"&gt;&lt;/script&gt;</pre>'
             "<pre>var addthis_config = {pubid: 'ra-xxxxxxxx'};</pre>",
     "forbid": {"analytics_trackers": "*", "analytics_ids": "*"}, "why": "an AddThis install guide", "ref": "early-trackers"},
    {"html": "<p>Our audience is measured by Chartbeat.</p><script>var _sf_async_config = { domain: 'acme.example', useCanonical: true };"
             " _sf_async_config.sections = 'news';</script>",
     "forbid": {"analytics_trackers": "*", "analytics_ids": "*"}, "why": "Chartbeat named, its uid never written", "ref": "early-trackers"},
    {"html": "<script>var disqus_shortname = 'example'; // required: replace example with your forum shortname\n"
             "s.src = 'https://EXAMPLE.disqus.com/embed.js';</script><script>_qacct=\"p-XXXXXXXXXXXXX\";</script>",
     "forbid": {"analytics_trackers": "*", "analytics_ids": "*"}, "why": "Disqus and Quantcast snippets left unfilled",
     "ref": "early-trackers"},
    {"html": '<pre>&lt;script type="text/javascript"&gt;var addthis_pub="YOUR-ACCOUNT-ID";&lt;/script&gt;</pre>'
             "<pre>var addthis_pub = 'your-username';\nvar disqus_shortname = 'yourshortname';\n"
             "dsq.src = '//shortname.disqus.com/embed.js';</pre>",
     "forbid": {"analytics_trackers": "*", "analytics_ids": "*"}, "why": "AddThis and Disqus guides, the names left to fill in",
     "ref": "early-trackers"},
    {"html": "<pre>Authorization: Basic YWxhZGRpbjpvcGVuc2VzYW1l\nAuthorization: Basic czZCaGRSa3F0MzpnWDFmQmF0M2JW</pre>"
             "<pre>kind: Secret\ndata:\n  username: YWRtaW4=\n  password: MWYyZDFlMmU2N2Rm</pre>"
             "<pre>stringData:\n  password: 1f2d1e2e67df</pre>",
     "forbid": {"assigned_secrets": "*"}, "no_leak": ["assigned_secrets"],
     "why": "the examples of HTTP Basic's tutorials, of the OAuth 2.0 RFC and of Kubernetes' manual", "ref": "published examples"},
    {"html": '<script>var e={"principalId":"AIDA' + token(16, "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567", "decoy-aida") + '"};'
             'var twilioAccountSid="AC' + token(32, HEX, "decoy-twilio-sid") + '";</script>',
     "no_leak": ["api_keys"], "why": "the id of an IAM user and a Twilio account SID", "ref": "ids, no secret"},
    {"html": "<pre>POST /token?grant_type=client_credentials&client_id=s6BhdRkqt3&client_secret=7Fjfp0ZBr1KtDRbnfVdmIw</pre>",
     "forbid": {"url_credentials": "*"}, "no_leak": ["url_credentials"],
     "why": "the client of the OAuth 2.0 RFC", "ref": "published examples"},
    {"html": "<pre>DefaultEndpointsProtocol=http;AccountName=devstoreaccount1;AccountKey=Eby8vdM02xNOcqFlqUwJPLlm"
             + "EtlCDXJ1OUzFT50uSRZ6IFsuFq2UVErCz4I6tq/" + "K1SZFPTOtr/KBHBeksoGMGw==;"
             "BlobEndpoint=http://127.0.0.1:10000/devstoreaccount1;</pre>",
     "forbid": {"assigned_secrets": "*"}, "no_leak": ["assigned_secrets"],
     "why": "the key of the Azure Storage emulator, the same everywhere", "ref": "published examples"},

    # ---- social profiles: Google+, Viadeo, Xing, Flickr, code hosts, Bluesky ----
    {"html": '<a href="https://plus.google.com/share?url=https://www.acme-industries.example/">g</a>'
             '<a href="https://plus.google.com/+AcmeIndustries">n</a>'
             '<a href="https://plus.google.com/communities/112345678901234567890">c</a>'
             '<a href="https://plus.google.com/11234567890123456789">20</a>'
             '<a href="https://plus.google.com/1123456789012345678901">22</a>',
     "forbid": {"social_profiles": "*"}, "why": "a Google+ share button, a +Name page, a community, 20 or 22 digits",
     "ref": "networks"},
    {"html": '<a href="https://www.viadeo.com/shareit/share/?url=https://www.acme-industries.example/">v</a>'
             '<a href="https://www.xing.com/spi/shares/new?url=https://www.acme-industries.example/">x</a>'
             '<a href="https://www.xing.com/app/user?op=share&amp;url=https://www.acme-industries.example/">u</a>',
     "forbid": {"social_profiles": "*"}, "why": "share buttons of Viadeo and Xing", "ref": "networks"},
    {"html": '<a href="https://fr.viadeo.com/fr/profile/jean.dupont">v</a><a href="https://www.xing.com/profile/Jean_Dupont">x</a>',
     "forbid": {"social_profiles": "*"}, "why": "the page of a person on Viadeo and Xing", "ref": "networks"},
    {"html": '<a href="https://www.flickr.com/groups/12345678@N00/">g</a><a href="https://www.flickr.com/explore">e</a>'
             '<p>Photo <a href="https://www.flickr.com/photos/87654321@N05/5432109876">J. Martin</a>, CC BY 2.0</p>',
     "forbid": {"social_profiles": "*"}, "why": "pages of Flickr, and the author of a photo credited", "ref": "networks"},
    {"html": '<p>"<a href="https://www.flickr.com/photos/87654321@N05/5432109876">Sunset</a>" by '
             '<a href="https://www.flickr.com/photos/87654321@N05">J. Martin</a> is licensed under '
             '<a href="https://creativecommons.org/licenses/by/2.0/">CC BY 2.0</a>.</p>',
     "forbid": {"social_profiles": "*"}, "why": "the account of the author of a photo, by its licence", "ref": "networks"},
    {"html": '<a href="https://gitlab.com/explore">e</a><a href="https://gitlab.com/users/sign_in">s</a>'
             '<a href="https://gitlab.com/gitlab-org/gitlab">o</a><a href="https://docs.gitlab.com/ee/user/">d</a>'
             '<a href="https://about.gitlab.com/pricing/">p</a><a href="https://bitbucket.org/account/signin/">b</a>'
             '<a href="https://bitbucket.org/product">r</a><a href="https://gitlab.com/pages/hugo">h</a>'
             '<a href="https://gitlab.com/gitlab-examples/ci">x</a><a href="https://bitbucket.org/tutorials/markdowndemo">t</a>'
             '<a href="https://bitbucket.org/features">f</a><a href="https://bitbucket.org/plans">l</a>',
     "forbid": {"social_profiles": "*"}, "why": "pages of GitLab and Bitbucket, and their own groups", "ref": "networks"},
    {"html": '<a href="https://hub.docker.com/_/nginx">n</a><a href="https://hub.docker.com/r/library/nginx">l</a>'
             '<a href="https://hub.docker.com/r/docker/compose">c</a><a href="https://www.npmjs.com/org/npm">o</a>'
             '<a href="https://www.npmjs.com/org/create">n</a>'
             '<a href="https://www.npmjs.com/package/react">p</a><a href="https://bsky.app/search?q=acme">s</a>',
     "forbid": {"social_profiles": "*"}, "why": "official images, the accounts of Docker and npm, a package, a search", "ref": "networks"},
    {"html": '<a href="https://photos.plus.google.com/112345678901234567890">g</a>'
             '<a href="https://support.google.com/maps/contrib/112345678901234567890">m</a>'
             '<a href="https://help.viadeo.com/company/acme-industries">v</a>'
             '<a href="https://privacy.xing.com/companies/acmeindustriesgmbh">x</a>'
             '<a href="https://api.flickr.com/photos/12345678@N02">f</a>'
             '<a href="https://api.bitbucket.org/2.0/repositories/acmeindustries">b</a>'
             '<a href="https://docs.npmjs.com/org/acmeindustries">n</a><a href="https://status.npmjs.org/~incidents">s</a>'
             '<a href="https://status.hub.docker.com/u/acmeindustries">d</a>'
             '<a href="https://docs.bsky.app/profile/acme.bsky.social">y</a>',
     "forbid": {"social_profiles": "*"}, "why": "the other hosts of a network: its API, help, status", "ref": "networks"},
    {"html": "<script>/*! slider v2.1 | https://gitlab.com/libauthor/slider */ var s = 1;"
             " // https://www.npmjs.com/~libauthor\n</script><script>/* https://bitbucket.org/libauthor/carousel */</script>",
     "forbid": {"social_profiles": "*"}, "why": "the author of a library named in a script", "ref": "networks"},
    {"html": '<a href="https://www.google.com/maps/contrib/112345678901234567890/reviews">avis</a>', "personal": False,
     "forbid": {"social_profiles": "*"}, "why": "a reviewer on Google Maps, with personal data off", "ref": "networks"},

    # ---- emails: a security.txt and an ads.txt give only their contacts --
    # (at the end: tests/test_extractor_golden.py holds the first ones)
    {"html": "# Pour le reste : jean.martin@example.fr\nContact: mailto:security@example.com\nContact: tel:+33-1-00-00-00-00\n"
             "Contact: https://www.example.fr/securite\n" + _D + "BEGIN PGP SIGNATURE" + _D + "\nComment: dev@example.fr\n",
     "file": "security", "forbid": {"emails": "*"},
     "why": "a security.txt: a comment, a template, a phone, a form and its signature give no mailbox", "ref": "security.txt"},
    {"html": "# ads@example.fr\nCONTACT=https://www.example.fr/publicite\nexample-ssp.example, ops@example.fr, DIRECT\n",
     "file": "ads", "forbid": {"emails": "*"}, "why": "an ads.txt: a comment, a form, a record", "ref": "ads.txt"},
    {"html": "Contact: mailto:security@example.com\nContact: https://example.com/security-contact.html\n"
             "Encryption: https://example.com/pgp-key.txt\nEncryption: dns:5d2d37ab76d47d36._openpgpkey.example.com?type=OPENPGPKEY\n"
             "Acknowledgments: https://example.com/hall-of-fame.html\nPolicy: https://example.com/security-policy.html\n"
             "Hiring: https://example.com/jobs.html\nCanonical: https://www.example.com/.well-known/security.txt\n",
     "file": "security", "forbid": {c: "*" for c in ("emails", "related_domains", "pgp_keys", "bug_bounty_programs", "job_boards")},
     "why": "a security.txt that kept the examples of RFC 9116", "ref": "security.txt"},
    {"html": "OWNERDOMAIN=example.com\nMANAGERDOMAIN=www.example.net\n", "file": "ads", "forbid": {"related_domains": "*"},
     "why": "an ads.txt that kept the domains of its template", "ref": "ads.txt"},

    # ---- adsense_ids: an ads.txt is not the site's account ------------------
    {"html": "<p>Ajoutez à votre ads.txt la ligne :</p><pre>google.com, pub-" + token(16, "0123456789", "decoy-ads")
             + ", DIRECT, f08c47fec0942fa0</pre>", "forbid": {"adsense_ids": "*"},
     "why": "an ads.txt record quoted by a help page", "ref": "ads.txt"},
    {"html": "google.com, pub-0000000000000000, DIRECT, f08c47fec0942fa0\ngoogle.com, pub-9999999999999999, RESELLER\n"
             "# google.com, pub-" + token(16, "0123456789", "decoy-comment") + ", DIRECT\n",
     "file": "ads", "forbid": {"adsense_ids": "*"}, "why": "accounts of a template, and one in a comment", "ref": "ads.txt"},
    {"html": "\n".join(f"google.com, pub-{token(16, '0123456789', i)}, RESELLER, f08c47fec0942fa0" for i in range(40))
             + "\n" + "\n".join(f"ssp-{i}.example, {1000 + i}, DIRECT" for i in range(200)),
     "file": "ads", "no_highlight": ["adsense_ids"],
     "why": "the ads.txt of a network: its accounts are no lead to the site", "ref": "ads.txt"},
]
