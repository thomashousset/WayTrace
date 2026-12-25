"""The scripts, robots.txt and sitemaps of the fictitious company: what a scan
reads when it is asked for the files of the site too.

Four generations of a script, a configuration that names internal hosts, a
robots.txt that lists its folders until 2019, a sitemap; and a jQuery, for the
line that says what is left out. Written as a build writes them. Every secret
spells FAKE.
"""
from __future__ import annotations

import hashlib

_FAKE = "FAKEfake0000" * 4
_KEY = f"SG.{_FAKE[:22]}.{_FAKE[:43]}"


def _menu(year: int, domain: str) -> str:
    return ("// $Id: menu.js 214 2008-03-02 09:14:00Z pmartin $\n"
            "var menus=['/produits.php','/contact.php','/extranet/devis.php'];\n"
            "function ouvrir(n){window.location=menus[n];}\n" + ("" if year < 2009 else "var version=2;\n"))


def _bundle(year: int, domain: str) -> str:
    api = "v1" if year < 2021 else "v2"
    out = ("/*! For license information please see main.js.LICENSE.txt */"
           '"use strict";(self.webpackChunk=self.webpackChunk||[]).push([[179],{4021:function(e,t,n){var r=n(7294),'
           f'o="https://api-int.{domain}/{api}";function i(e){{return fetch(o+"/orders/"+e)}}'
           f't.routes=[{{path:"/espace-client/:id/factures"}},{{path:"/atelier/planning"}}];'
           f'fetch("/api/{api}/customers?limit=50"),fetch(`/api/{api}/quotes/${{e}}/pdf`);')
    if year < 2022:
        out += (f't.s3={{bucket:"https://acme-orion-exports.s3.eu-west-3.amazonaws.com/",mail:"{_KEY}"}};'
                f't.report="erreurs-orion@{domain}";')
    if year >= 2023:
        out += f't.sentry="https://0f0f0f0f0f0f0f0f0f0f0f0f0f0f0f0f@o123456.ingest.sentry.io/1234567";t.flags="https://flags.{domain}/orion.json";'
    return out + "}}]);"


def _config(year: int, domain: str) -> str:
    return ('window.__ENV__={"stage":"production","gateway":"http://10.20.4.17:8080","crm":"http://crm.corp.acme.local/orion/rest",'
            f'"sso":"https://sso-preprod.{domain}/realms/orion"' + (',"build":"C:\\\\jenkins\\\\workspace\\\\orion-front"' if year < 2020 else "") + "};")


def _robots(year: int, domain: str) -> str:
    folders = ["/backoffice/", "/admin/", "/exports/", "/projet-orion/"] if year < 2019 else ["/api/", "/*?preview="]
    return ("User-agent: *\n" + "".join(f"Disallow: {f}\n" for f in folders)
            + ("" if year < 2012 else f"\nSitemap: http://www.{domain}/sitemap.xml\n"))


def _sitemap(year: int, domain: str) -> str:
    paths = ["/", "/products", "/contact", "/projets/orion-phase-2", "/docs/tarifs-revendeurs.pdf"]
    return ('<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
            + "".join(f"<url><loc>https://www.{domain}{p}</loc></url>" for p in paths[:5 if year >= 2016 else 4]) + "</urlset>")


_BODIES = {"/js/menu.js": _menu, "/_next/static/chunks/main.js": _bundle, "/assets/config.js": _config,
           "/robots.txt": _robots, "/sitemap.xml": _sitemap,
           "/js/jquery-1.7.2.min.js": lambda year, domain: "/*! jQuery v1.7.2 jquery.com | jquery.org/license */(function(a,b){})(window);"}
_MIMES = {"/robots.txt": "text/plain", "/sitemap.xml": "text/xml"}


def body(path: str, timestamp: str, domain: str) -> str | None:
    """What the site served at that address that day, None for no such file."""
    make = _BODIES.get(path)
    return make(int(timestamp[:4]), domain) if make else None


def digest(text: str) -> str:
    return hashlib.sha1(text.encode()).hexdigest()[:32].upper()


def rows(domain: str) -> list[dict]:
    """Those the index did not list yet (the others are in synthetic.py)."""
    out = []
    for path, scheme, stamps in (
            ("/assets/config.js", "https", ("20181103101500", "20190704101500", "20210912101500", "20240310101500")),
            ("/js/jquery-1.7.2.min.js", "http", ("20120611101500", "20140611101500"))):
        for ts in stamps:
            out.append({"timestamp": ts, "url": f"{scheme}://www.{domain}{path}", "status": "200",
                        "mimetype": _MIMES.get(path, "application/javascript"), "digest": digest(body(path, ts, domain))})
    return out
