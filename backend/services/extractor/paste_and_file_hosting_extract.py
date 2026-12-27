"""paste_and_file_hosting: pastes and file drops linked from a site.

Pastebin, Gist, JSFiddle, CodePen; Mega, WeTransfer, MediaFire, dl.free.fr
(everywhere in French archives), self-hosted Nextcloud or ownCloud shares:
where people put what they did not want on the site. A Mega link carries its
decryption key in the fragment: the key is never kept, only that it was there.
The generic Nextcloud form (``/s/`` and 15 characters) counts only on a host
named for it (cloud, nextcloud, owncloud, drive) or under ``/index.php/s/``.
"""
from __future__ import annotations

import re

from .helpers import update_entity
from .registry import KEY, CategorySpec, Rule

TABLE: dict[str, tuple[re.Pattern, ...]] = {
    # trending, settings, messages: pages of the site, eight letters too.
    "pastebin": (re.compile(r"pastebin\.com/(?:raw/|embed_js/|embed_iframe/)?(?!(?:trending|settings|messages)\b)"
                            r"([A-Za-z0-9]{8})(?![A-Za-z0-9])"),),
    "gist": (re.compile(r"gist\.github(?:usercontent)?\.com/([A-Za-z0-9\-]{1,39}/[0-9a-f]{20,32})"),),
    # A fiddle of an account, or an anonymous one embedded (<id>/embedded/).
    "jsfiddle": (re.compile(r"jsfiddle\.net/([A-Za-z0-9_\-]{2,40}/(?!embedded\b)[A-Za-z0-9]{6,10})"),
                 re.compile(r"jsfiddle\.net/([A-Za-z0-9]{8})/(?:\d{1,4}/)?embedded\b")),
    # The pen, embedded (embed/preview/<id>), shown or linked: one value.
    "codepen": (re.compile(r"codepen\.io/([A-Za-z0-9_\-]{2,40})/(?:pen|full|embed(?:/preview)?)/(?!preview\b)([A-Za-z]{5,10})"),),
    "mega": (re.compile(r"mega(?:\.co)?\.nz/((?:#!|#F!|file/|folder/)[A-Za-z0-9_\-]{8})([!#][A-Za-z0-9_\-]{22,43})?"),),
    "wetransfer": (re.compile(r"we\.tl/((?:t-)?[A-Za-z0-9]{6,12})(?![A-Za-z0-9])"),
                   re.compile(r"wetransfer\.com/downloads/([0-9a-f]{40,60})/")),
    "mediafire": (re.compile(r"mediafire\.com/(?:file|folder|\?)/?([a-z0-9]{11,15})(?![a-z0-9])"),),
    "free_fr": (re.compile(r"dl\.free\.fr/(?:getfile\.pl\?file=/)?([A-Za-z0-9]{8,12})(?![A-Za-z0-9])"),),
    "nextcloud": (re.compile(r"https?://([A-Za-z0-9.\-]{0,60}(?:cloud|nextcloud|owncloud|drive)[A-Za-z0-9.\-]{0,60}"
                             r"/(?:index\.php/)?s/[A-Za-z0-9]{15})(?![A-Za-z0-9])", re.I),
                  re.compile(r"https?://([A-Za-z0-9.\-]{4,80}/index\.php/s/[A-Za-z0-9]{15})(?![A-Za-z0-9])")),
}


def extract_paste_and_file_hosting(ctx) -> None:
    store = ctx.accum["paste_and_file_hosting"]
    for service, patterns in TABLE.items():
        for pattern in patterns:
            for m in pattern.finditer(ctx.raw_text):
                ident = f"{m.group(1)}/pen/{m.group(2)}" if service == "codepen" else m.group(1)
                info = {"value": f"{service}:{ident}", "service": service, "id": ident}
                if service == "mega":
                    info["has_key"] = bool(m.group(2))
                update_entity(store, info["value"], ctx.month, info)


CATEGORY = CategorySpec(
    name="paste_and_file_hosting", level="PIVOT", group="content",
    label={"en": "Pastes and file drops", "fr": "Partage de texte et de fichiers"},
    description={
        "en": "Pastes and file drops linked from pages: Pastebin, Gist, JSFiddle, CodePen, Mega (whether its key was "
              "in the link, never the key), WeTransfer, MediaFire, dl.free.fr, Nextcloud and ownCloud shares.",
        "fr": "Collages de texte et dépôts de fichiers liés depuis les pages : Pastebin, Gist, JSFiddle, CodePen, Mega "
              "(si sa clé était dans le lien, jamais la clé), WeTransfer, MediaFire, dl.free.fr, partages Nextcloud "
              "et ownCloud.",
    },
    fields=(("value", KEY), ("service", ""), ("id", "")),
    value=("value",),
    extract=extract_paste_and_file_hosting,
    rules=(
        Rule("PIVOT", "{count} paste(s) or file drop(s) linked",
             "What did not go on the site went there: the archive may hold the paste or the drop page",
             key="pivot.paste_and_file_hosting"),
    ),
    other_fields="`has_key`",
)
