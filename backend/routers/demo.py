"""The captures of the sample report (services/demo.py).

    GET /s/demo/web/{timestamp}/{url}

In a report, a capture opens on web.archive.org. Those of the sample were never
taken: this page stands where the archive would, says so, and shows the text
the sample keeps of the page asked for.
"""
from __future__ import annotations

import re
from html import escape
from urllib.parse import quote, urlsplit

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse

from services import demo
from services.page_history import address_asked

router = APIRouter(tags=["public"])

# The archive writes "im_" or "id_" after the date of a file asked for as it
# was; a proxy may have made one slash of the two of "http://".
_CAPTURE = re.compile(r"(\d{14})(?:[a-z]{2}_)?/(https?):/{1,2}([^/?#\s]+)(.*)\Z", re.DOTALL)

_WORDS = {
    "en": {
        "title": "Invented capture",
        "say": "This page never existed. {d} is a fictitious company, made for the sample report, and no archive holds this "
               "capture. In the report of a real site, the same link opens the page on web.archive.org.",
        "text": "Text kept of the page",
        "none": "The sample keeps no text of this capture: like a real scan, it knows some captures by their address and their date only.",
        "back": "Sample report", "history": "What changed on this page",
    },
    "fr": {
        "title": "Capture inventée",
        "say": "Cette page n'a jamais existé. {d} est une entreprise fictive, créée pour le rapport d'exemple, et aucune archive "
               "ne contient cette capture. Dans le rapport d'un vrai site, le même lien ouvre la page sur web.archive.org.",
        "text": "Texte gardé de la page",
        "none": "L'exemple ne garde pas le texte de cette capture : comme un vrai scan, il ne connaît certaines captures que par leur adresse et leur date.",
        "back": "Rapport d'exemple", "history": "Ce qui a changé sur cette page",
    },
}

# The reader's theme and language, as the application stores them. Without
# script the page is in the language the browser asks for.
_SCRIPT = """
try {
  if (localStorage.getItem('wt_theme') === 'light') document.documentElement.setAttribute('data-theme', 'light');
  var l = localStorage.getItem('wt_lang');
  if (l === 'fr' || l === 'en') {
    document.documentElement.lang = l;
    document.querySelectorAll('[data-l]').forEach(function (e) { e.hidden = e.getAttribute('data-l') !== l; });
  }
} catch (_) {}
"""


def _part(lang: str, shown: bool, url: str, date: str, text: str | None, address: str | None) -> str:
    w = {k: escape(v) for k, v in _WORDS[lang].items()}
    history = f"/#/s/{demo.URL_ID}?view=changes&page={quote(address, safe='')}" if address else ""
    return (
        f'<div data-l="{lang}" lang="{lang}"{"" if shown else " hidden"}>'
        f'<h1 class="page-title">{w["title"]}</h1>'
        f'<p class="dc-at"><code>{escape(url)}</code> {escape(date)}</p>'
        f'<p>{w["say"].format(d=demo.DOMAIN)}</p>'
        f'<p class="dc-links"><a href="/#/s/{demo.URL_ID}">{w["back"]}</a>'
        + (f' <a href="{escape(history)}">{w["history"]}</a>' if history and text is not None else "") + "</p>"
        + (f'<h2>{w["text"]}</h2><pre class="dc-text">{escape(text)}</pre>' if text is not None else f'<p>{w["none"]}</p>')
        + "</div>")


@router.get(demo.WEB + "{capture:path}", include_in_schema=False)
async def invented_capture(capture: str, request: Request):
    found = _CAPTURE.match(capture)
    host = (urlsplit("//" + found.group(3)).hostname or "") if found else ""
    if not found or not (host == demo.DOMAIN or host.endswith("." + demo.DOMAIN)):
        raise HTTPException(status_code=404, detail="Not a capture of the sample report")
    ts, scheme, netloc, rest = found.groups()
    url = f"{scheme}://{netloc}{rest}" + (f"?{request.url.query}" if request.url.query else "")
    text = await demo.page_text(ts, url)
    date = f"{ts[:4]}-{ts[4:6]}-{ts[6:8]}"
    lang = "fr" if request.headers.get("accept-language", "").strip().lower().startswith("fr") else "en"
    parts = "".join(_part(k, k == lang, url, date, text, address_asked(url)) for k in ("en", "fr"))
    return HTMLResponse(
        f'<!DOCTYPE html><html lang="{lang}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">'
        f'<title>{escape(_WORDS[lang]["title"])} · WayTrace</title><link rel="stylesheet" href="/styles.css"></head>'
        f'<body><main class="dc-page">{parts}</main><script>{_SCRIPT}</script></body></html>')
