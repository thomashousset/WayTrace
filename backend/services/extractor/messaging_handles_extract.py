"""messaging_handles: instant-messaging accounts a page links to.

Today's: WhatsApp numbers (``wa.me/33612345678``), Skype, Viber, Line,
Threema, SIP, Messenger. And the archives of 2000-2012, which the tool is
made for: ``aim:goim?screenname=``, ``ymsgr:sendim?``, ``msnim:chat?contact=``,
ICQ and QQ numbers, XMPP addresses, identifiers that turn up in old breaches
and forums. Every pattern needs the scheme or host of its service, so
"skype: call us!" is nothing. Personal data: off unless the instance turns
on the personal-data categories.
"""
from __future__ import annotations

import re
from urllib.parse import unquote

from .helpers import first_group, update_entity
from .page_text import page_text
from .registry import KEY, CategorySpec, Rule

# The parameters before the one wanted, each up to its "&": a ";" or "#"
# never inside one, so "&amp;" and "&#038;" are read one way only.
_A = r"(?:[^\"'\s<>&;#]{0,200}&(?:amp;|#038;)?){0,12}"
TABLE: dict[str, tuple[re.Pattern, ...]] = {
    "whatsapp": (re.compile(r"(?:wa\.me/|(?:api|web)\.whatsapp\.com/send/?\?" + _A + r"phone=|whatsapp://send\?" + _A
                            + r"phone=)(?:\+|%2B)?(\d{8,15})(?!\d)", re.I),),
    "skype": (re.compile(r"skype:((?:live:)?[A-Za-z][A-Za-z0-9._,\-]{4,60})\?(?:call|chat|add|userinfo)\b", re.I),),
    "viber": (re.compile(r"viber://(?:chat|add|contact)\?number=(?:%2B|\+)?(\d{8,15})", re.I),),
    "line": (re.compile(r"line\.me/(?:R/)?ti/p/(?:%40|@|~)?([A-Za-z0-9._\-]{3,40})"),),
    "qq": (re.compile(r"wpa\.qq\.com/msgrd\?" + _A + r"uin=(\d{5,11})"), re.compile(r"tencent://message/\?uin=(\d{5,11})")),
    "threema": (re.compile(r"threema\.id/([A-Z0-9*]{8})(?![A-Za-z0-9])"),),
    "xmpp": (re.compile(r"\bxmpp:([A-Za-z0-9._%+\-]{1,64}@[A-Za-z0-9.\-]{3,253}\.[A-Za-z]{2,24})"),),
    "icq": (re.compile(r"icq\.com/(?:people/|whitepages/about_me\.php\?uin=|scripts/(?:search|contact)\.dll\?to=)(\d{5,10})"),
            re.compile(r"(?:web|wwp)\.icq\.com/(?:whitepages/online\?icq=|wwp\?uin=|scripts/online\.dll\?icq=)(\d{5,10})")),
    "aim": (re.compile(r"\baim:(?:goim|addbuddy)\?screenname=([A-Za-z0-9+%._\-]{3,40})", re.I),),
    "yahoo_im": (re.compile(r"\bymsgr:(?:sendim|addfriend|im)\?([A-Za-z0-9._\-]{3,40})", re.I),
                 re.compile(r"opi\.yahoo\.com/online\?u=([A-Za-z0-9._\-]{3,40})")),
    "msn": (re.compile(r"\bmsnim:(?:chat|add)\?contact=([A-Za-z0-9._%+\-]{1,64}@[A-Za-z0-9.\-]{1,200}\.[A-Za-z]{2,24})", re.I),),
    "sip": (re.compile(r"(?<![A-Za-z0-9])sips?:([A-Za-z0-9._%+\-]{1,64}@[A-Za-z0-9.\-]{3,253})"),),
    "messenger": (re.compile(r"(?<![A-Za-z0-9.])m\.me/([A-Za-z0-9.\-]{3,60})(?![A-Za-z0-9.\-])"),),
}
_KINDS = {"whatsapp": "phone", "viber": "phone", "qq": "numeric", "icq": "numeric", "xmpp": "email", "msn": "email",
          "sip": "email"}


def extract_messaging_handles(ctx) -> None:
    store = ctx.accum["messaging_handles"]
    for platform, patterns in TABLE.items():
        for pattern in patterns:
            for m in pattern.finditer(ctx.raw_text):
                handle = unquote(first_group(m))
                value = f"{platform}:{handle}"
                update_entity(store, value.lower(), ctx.month, {"value": value, "platform": platform, "handle": handle,
                                                                "kind": _KINDS.get(platform, "username")})
    _extract_in_words(ctx)


# Given in words, as profiles and signatures of 1998-2010 did: "ICQ# 4471820",
# "MSN : nom@hotmail.com", "Skype: jean.dupont75".
_IN_WORDS = (
    ("icq", re.compile(r"(?<!\w)ICQ(?: ?(?:UIN|number|num[ée]ro|n[°o]|Nr\.?))? ?[:#=]{1,2} ?(\d{5,9}|\d{2,3}(?:-\d{3}){1,2})(?![\d\-])", re.I)),
    ("msn", re.compile(r"(?<!\w)MSN(?: Messenger)? ?: ?([A-Za-z0-9._%+\-]{1,64}@[A-Za-z0-9.\-]{1,200}\.[A-Za-z]{2,24})", re.I)),
    ("skype", re.compile(r"(?<!\w)Skype(?: ?(?:ID|name))? ?: ?((?:live:)?[A-Za-z][A-Za-z0-9_\-]{0,40}[.\d_][A-Za-z0-9._\-]{1,40})(?![\w@/])", re.I)),
)
_IN_WORDS_MARK_RE = re.compile(r"\b(?:icq|msn|skype)", re.I)


def _extract_in_words(ctx) -> None:
    if not _IN_WORDS_MARK_RE.search(ctx.raw_text):
        return
    text = page_text(ctx).text
    for platform, pattern in _IN_WORDS:
        for m in pattern.finditer(text):
            handle = m.group(1).rstrip(".-")
            if platform == "icq":
                handle = handle.replace("-", "")
            value = f"{platform}:{handle}"
            update_entity(ctx.accum["messaging_handles"], value.lower(), ctx.month,
                          {"value": value, "platform": platform, "handle": handle, "kind": _KINDS.get(platform, "username")})


CATEGORY = CategorySpec(
    name="messaging_handles", level="PIVOT", group="identity",
    label={"en": "Messaging handles", "fr": "Identifiants de messagerie"},
    description={
        "en": "Instant-messaging accounts linked from pages or given in words: WhatsApp, Skype, Viber, Line, "
              "Threema, SIP, Messenger, and those of older archives (AIM, Yahoo, MSN, ICQ, QQ, XMPP). Off unless "
              "this instance collects personal data.",
        "fr": "Comptes de messagerie instantanée liés depuis les pages ou écrits en toutes lettres : WhatsApp, "
              "Skype, Viber, Line, Threema, SIP, Messenger, et ceux des archives anciennes (AIM, Yahoo, MSN, ICQ, "
              "QQ, XMPP). Désactivée, sauf si cette instance collecte les données personnelles.",
    },
    fields=(("value", KEY), ("platform", ""), ("handle", ""), ("kind", "")),
    value=("value",),
    extract=extract_messaging_handles,
    personal=True,
    rules=(
        Rule("PIVOT", "{count} messaging account(s)",
             "Old handles turn up in breaches and forums of their time; a number is also a phone",
             key="pivot.messaging_handles"),
    ),
)
