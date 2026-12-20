"""shared_documents: documents and workspaces shared by link.

A Google sheet shared with "anyone with the link", a Trello roadmap board,
an Airtable base, a personal SharePoint folder (which gives the tenant and
the employee's id), a Notion page, a Figma file. The page that carried the
link is gone; the document often is not. One finding per document id, not
per URL: ``/edit``, ``/view`` and ``#gid=0`` are the same document. Every
pattern needs an id of a realistic length, so the home and pricing pages of
the services give nothing.
"""
from __future__ import annotations

import re

from .helpers import update_entity
from .registry import KEY, CategorySpec, Rule

# The parameters before the one wanted, each up to its "&": a ";" or "#"
# never inside one, so "&amp;" and "&#038;" are read one way only.
_A = r"(?:[^\"'\s<>&;#]{0,200}&(?:amp;|#038;)?){0,12}"
_WORKSPACE = r"(?:a/(?P<ws>[a-z0-9.\-]{1,120}\.[a-z]{2,24})/)?"
TABLE: dict[str, tuple[re.Pattern, ...]] = {
    "google_docs": (re.compile(r"docs\.google\.com/" + _WORKSPACE + r"(?P<id>(?:document|spreadsheets?|presentation|forms"
                               r"|drawings)/d/(?:e/)?[A-Za-z0-9_\-]{20,90})"),),
    "google_drive": (re.compile(r"drive\.google\.com/" + _WORKSPACE + r"(?:file/d/|drive/(?:u/\d/)?folders/|open\?id="
                                r"|uc\?" + _A + r"id=|folderview\?id=)(?P<id>[A-Za-z0-9_\-]{20,90})"),),
    "google_sheets_legacy": (re.compile(r"spreadsheets\d?\.google\.com/(?:pub|ccc|viewform|embeddedform)\?" + _A
                                        + r"(?:key|formkey)=(?P<id>[A-Za-z0-9_\-]{20,60})"),),
    "sharepoint": (re.compile(r"(?<![A-Za-z0-9.\-])(?P<id>(?P<tenant>[a-z0-9]{2,40})(?:-my)?\.sharepoint\.com/"
                              r"(?::[a-z]:/[a-z]/)?(?:personal|sites|teams)/[A-Za-z0-9_\-]{2,120})", re.I),),
    "onedrive": (re.compile(r"1drv\.ms/[a-z]/(?P<id>s![A-Za-z0-9_\-]{10,60})"),
                 re.compile(r"onedrive\.live\.com/[^\s\"'<>]{0,200}?[?&](?:amp;)?(?:resid|cid)=(?P<id>[A-Za-z0-9!%]{10,60})")),
    "dropbox": (re.compile(r"dropbox\.com/(?P<id>(?:s|sh|scl/f[io])/[A-Za-z0-9]{8,40})"),
                re.compile(r"dl\.dropbox(?:usercontent)?\.com/u/(?P<id>\d{4,12})/")),
    "box": (re.compile(r"(?<![A-Za-z0-9.\-])(?:[a-z0-9\-]{2,40}\.)?(?:app\.)?box\.com/s/(?P<id>[a-z0-9]{12,40})"),),
    "notion": (re.compile(r"(?<![A-Za-z0-9.\-])(?P<id>(?:[a-z0-9\-]{2,40}\.notion\.site|(?:www\.)?notion\.so)/"
                          r"(?:[A-Za-z0-9\-]{2,60}/)?(?:[A-Za-z0-9\-]{0,120}-)?[0-9a-f]{32})\b"),),
    "trello": (re.compile(r"trello\.com/(?P<id>(?:b|c|invite/b)/[A-Za-z0-9]{8,24})"),),
    "airtable": (re.compile(r"airtable\.com/(?:embed/)?(?P<id>(?:shr|app)[A-Za-z0-9]{14})"),),
    "miro": (re.compile(r"miro\.com/app/(?:board|live-embed|embed)/(?P<id>[A-Za-z0-9_\-]{8,16}=?)"),),
    "figma": (re.compile(r"figma\.com/(?:file|proto|design|board)/(?P<id>[A-Za-z0-9]{20,24})"),),
    "loom": (re.compile(r"loom\.com/(?:share|embed)/(?P<id>[0-9a-f]{32})"),),
    "powerbi": (re.compile(r"app\.powerbi\.com/view\?r=(?P<id>eyJ[A-Za-z0-9_\-=%]{20,600})"),),
}


def extract_shared_documents(ctx) -> None:
    store = ctx.accum["shared_documents"]
    for service, patterns in TABLE.items():
        for pattern in patterns:
            for m in pattern.finditer(ctx.raw_text):
                groups = m.groupdict()
                doc_id = groups["id"]
                info = {"value": f"{service}:{doc_id}", "service": service, "doc_id": doc_id}
                if service.startswith("google"):
                    info["doc_type"] = doc_id.split("/", 1)[0] if "/" in doc_id else "file"
                if groups.get("ws"):
                    info["workspace_domain"] = groups["ws"]
                if groups.get("tenant"):
                    info["tenant"] = groups["tenant"].lower()
                update_entity(store, info["value"], ctx.month, info)


CATEGORY = CategorySpec(
    name="shared_documents", level="PIVOT", group="content",
    label={"en": "Shared documents", "fr": "Documents partagés"},
    description={
        "en": "Documents and workspaces shared by link: Google Docs, Sheets and Drive, SharePoint and OneDrive, "
              "Dropbox, Box, Notion, Trello, Airtable, Miro, Figma, Loom, public Power BI reports.",
        "fr": "Documents et espaces partagés par lien : Google Docs, Sheets et Drive, SharePoint et OneDrive, "
              "Dropbox, Box, Notion, Trello, Airtable, Miro, Figma, Loom, rapports Power BI publics.",
    },
    fields=(("value", KEY), ("service", ""), ("doc_id", "")),
    value=("value",),
    extract=extract_shared_documents,
    rules=(
        Rule("PIVOT", "{count} document(s) or workspace(s) shared by link",
             "The page is gone, the document often is not: check whether the link still opens it (an authorised "
             "check only)", key="pivot.shared_documents"),
    ),
    other_fields="`doc_type`, `workspace_domain`, `tenant`",
)
