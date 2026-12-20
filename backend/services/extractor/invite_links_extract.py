"""invite_links: invitations to a workspace, a group or a meeting.

A link that opens a space: a Slack community (the workspace is in the URL),
a private Telegram or WhatsApp group, a Zoom meeting (and whether its
password was in the link), a Teams link carrying the tenant id, a Google
Meet, a Webex room, a Signal group, a Matrix room, a Facebook group, a
Discord server widget. "Permanent" Slack invitations often stay valid for
years. A public Telegram channel stays a social profile; ``t.me/+33612345678``
is a phone number (too short for an invitation code); ``zoom.us/pricing``
is no meeting. A meeting password is never kept, only that there was one.
"""
from __future__ import annotations

import re

from .helpers import first_group, update_entity
from .registry import KEY, CategorySpec, Rule

_GUID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
TABLE: dict[str, tuple[re.Pattern, ...]] = {
    "slack": (re.compile(r"join\.slack\.com/t/([a-z0-9][a-z0-9\-]{0,62}/shared_invite/(?:zt-[A-Za-z0-9~_\-]{10,120}"
                         r"|enQt[A-Za-z0-9\-]{20,200}))"),),
    "telegram_private": (re.compile(r"(?<![A-Za-z0-9.])(?:t|telegram)\.me/(?:joinchat/|\+)([A-Za-z0-9_\-]{16,24})"
                                    r"(?![A-Za-z0-9_\-])"),),
    "whatsapp_group": (re.compile(r"chat\.whatsapp\.com/(?:invite/)?([A-Za-z0-9]{20,24})(?![A-Za-z0-9])"),),
    "teams": (re.compile(r"teams\.microsoft\.com/l/(?:meetup-join|team|channel)/[^\s\"'<>]{10,600}?"
                         r"(?:tenantId=|Tid%22%3a%22|Tid%2522%253a%2522)(" + _GUID + r")", re.I),),
    "zoom": (re.compile(r"(?<![A-Za-z0-9.\-])((?:[a-z0-9\-]{2,40}\.)?zoom\.us/(?:j|s|w|my)/[A-Za-z0-9._\-]{5,60})"
                        r"(\?pwd=[A-Za-z0-9._\-]{6,64})?"),),
    "google_meet": (re.compile(r"meet\.google\.com/([a-z]{3}-[a-z]{4}-[a-z]{3})\b"),),
    "webex": (re.compile(r"(?<![A-Za-z0-9.\-])([a-z0-9\-]{2,40}\.webex\.com/(?:meet|join)/[A-Za-z0-9._\-]{2,60})"),),
    "signal_group": (re.compile(r"signal\.group/#([A-Za-z0-9_\-]{40,120})"),),
    "matrix": (re.compile(r"matrix\.to/#/([#!+][^\s\"'<>?/]{3,120}:[a-z0-9.\-]{3,120})"),),
    "facebook_group": (re.compile(r"(?<![A-Za-z0-9.])(?:www\.|m\.)?facebook\.com/groups/([A-Za-z0-9.\-_]{3,80})"),),
    "discord_server": (re.compile(r"discord(?:app)?\.com/(?:widget\?id=|api/guilds/)(\d{17,20})"),),
}


def extract_invite_links(ctx) -> None:
    store = ctx.accum["invite_links"]
    for platform, patterns in TABLE.items():
        for pattern in patterns:
            for m in pattern.finditer(ctx.raw_text):
                code = m.group(1)
                info = {"value": f"{platform}:{code}", "platform": platform, "code": code}
                if platform == "slack":
                    info["workspace"] = code.split("/", 1)[0]
                elif platform == "teams":
                    info["tenant_id"] = code.lower()
                elif platform == "zoom":
                    info["has_password"] = bool(m.group(2))
                update_entity(store, info["value"], ctx.month, info)


CATEGORY = CategorySpec(
    name="invite_links", level="PIVOT", group="content",
    label={"en": "Invitation links", "fr": "Liens d’invitation"},
    description={
        "en": "Invitations to a workspace, a group or a meeting: Slack, private Telegram and WhatsApp groups, Zoom "
              "(and whether its password was in the link), Teams (with its tenant), Meet, Webex, Signal, Matrix, "
              "Facebook groups, Discord servers.",
        "fr": "Invitations à un espace de travail, un groupe ou une réunion : Slack, groupes Telegram et WhatsApp "
              "privés, Zoom (et si son mot de passe était dans le lien), Teams (avec son locataire), Meet, Webex, "
              "Signal, Matrix, groupes Facebook, serveurs Discord.",
    },
    fields=(("value", KEY), ("platform", ""), ("code", "")),
    value=("value",),
    extract=extract_invite_links,
    rules=(
        Rule("PIVOT", "{count} invitation link(s) to a workspace, a group or a meeting",
             "A permanent invitation may still open the space: its members and history are the lead (an "
             "authorised check only)", key="pivot.invite_links"),
    ),
    other_fields="`workspace`, `tenant_id`, `has_password`",
)
