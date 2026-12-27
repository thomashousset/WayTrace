"""affiliate_ids: who earns the commission on a site's links.

``?tag=monblog0c-21`` (Amazon), ``awinaffid=567890``, ``aid=1234567``
(Booking), ``click-7654321-...`` (CJ): the classic pivot that ties content
sites, blog networks or fraudulent shops to one beneficiary. A short
parameter (``tag=``, ``aid=``, ``ref=``) counts only inside a URL of its
network, so ``hashtag=summer-21`` and a bare ``booking.com/aid`` give
nothing. An Envato ``ref=`` is a user name: a lead, never a person.
"""
from __future__ import annotations

import re

from .helpers import first_group, update_entity
from .registry import KEY, CategorySpec, Rule

_Q = r"[^\s\"'<>]{0,400}?[?&;](?:amp;)?"
# The parameters before the one wanted, each up to its "&": a ";" or "#"
# never inside one, so "&amp;" and "&#038;" are read one way only.
_A = r"(?:[^\"'\s<>&;#]{0,200}&(?:amp;|#038;)?){0,12}"
TABLE: dict[str, tuple[re.Pattern, ...]] = {
    "amazon": (
        re.compile(r"amazon\.(?:com|co\.uk|de|fr|it|es|ca|co\.jp|in|com\.br|com\.mx|com\.au|nl|se|pl)/" + _Q
                   + r"tag=([a-z0-9][a-z0-9\-]{1,60}-2[0-3])\b"),
        re.compile(r"amazon-adsystem\.com/" + _Q + r"(?:t|tracking_id)=([a-z0-9][a-z0-9\-]{1,60}-2[0-3])\b"),
        re.compile(r"amazon_ad_tag\s{0,3}=\s{0,3}['\"]([a-z0-9][a-z0-9\-]{1,60}-2[0-3])['\"]"),
    ),
    "awin": (re.compile(r"awin1\.com/(?:cread|awclick|pclick)\.php\?" + _A + r"(?:awinaffid|id)=(\d{3,8})\b"),),
    "cj": (re.compile(r"(?:anrdoezrs\.net|dpbolvw\.net|jdoqocy\.com|kqzyfj\.com|tkqlhce\.com|qksrv\.net|tqlkg\.com"
                      r"|ftjcfx\.com|lduhtrp\.net|awltovhc\.com)/(?:click|image)-(\d{6,9})-\d{6,9}"),),
    "rakuten": (re.compile(r"click\.linksynergy\.com/(?:fs-bin/click|deeplink|link)\?" + _A
                           + r"id=([A-Za-z0-9*/.]{11})(?=[&\"'\s]|$)"),),
    "shareasale": (re.compile(r"shareasale\.com/(?:r|u|m-pr)\.cfm\?" + _A + r"u=(\d{3,8})\b"),),
    "impact": (re.compile(r"\b[a-z0-9\-]{2,40}\.(?:pxf\.io|sjv\.io|evyy\.net|ojrq\.net|pntra\.com|7eer\.net)/c/(\d{4,8})/\d{4,8}/\d{3,6}"),),
    "clickbank": (re.compile(r"\b([a-z0-9]{3,10})\.[a-z0-9]{3,10}\.hop\.clickbank\.net\b"),),
    "tradedoubler": (re.compile(r"\.tradedoubler\.com/click\?" + _A + r"a(?:\(|=)(\d{4,9})"),),
    "booking": (re.compile(r"booking\.com/" + _Q + r"aid=(\d{5,8})\b"),),
    "ebay": (re.compile(r"ebay\.[a-z.]{2,6}/" + _Q + r"campid=(\d{10})\b"),),
    "skimlinks": (re.compile(r"s\.skimresources\.com/js/(\d{3,7}X\d{5,8})\.skimlinks\.js"),),
    "effiliation": (re.compile(r"track\.effiliation\.com/servlet/effi\.(?:redir|click|show)\?id_compteur=(\d{5,9})"),),
    "envato": (re.compile(r"(?:themeforest|codecanyon|videohive|audiojungle|graphicriver)\.net/" + _Q
                          + r"ref=([A-Za-z0-9_\-]{3,30})\b"),),
}


# What Booking writes in a link copied from its site, and the id its WordPress
# plugin uses when the site has none: nobody's commission.
_NO_PARTNER = frozenset({("booking", "304142"), ("booking", "382821")})


def extract_affiliate_ids(ctx) -> None:
    store = ctx.accum["affiliate_ids"]
    for network, patterns in TABLE.items():
        for pattern in patterns:
            for m in pattern.finditer(ctx.raw_text):
                ident = first_group(m)
                if (network, ident) in _NO_PARTNER:
                    continue
                value = f"{network}:{ident}"
                update_entity(store, value, ctx.month, {"value": value, "network": network, "affiliate_id": ident,
                                                        "sample_url": m.group(0)[:300]})


CATEGORY = CategorySpec(
    name="affiliate_ids", level="PIVOT", group="analytics",
    label={"en": "Affiliate IDs", "fr": "Identifiants d'affiliation"},
    description={
        "en": "Affiliate IDs in links (Amazon tag, AWIN, CJ, Rakuten, ShareASale, Impact, ClickBank, Booking, eBay, "
              "Skimlinks…): who earns the commission. The same ID on another domain points to the same beneficiary.",
        "fr": "ID d'affiliation dans les liens (tag Amazon, AWIN, CJ, Rakuten, ShareASale, Impact, ClickBank, "
              "Booking, eBay, Skimlinks…) : qui touche la commission. Le même ID sur un autre domaine désigne le "
              "même bénéficiaire.",
    },
    fields=(("value", KEY), ("network", ""), ("affiliate_id", "")),
    value=("value",),
    extract=extract_affiliate_ids,
    rules=(
        Rule("PIVOT", "{count} affiliate id(s)",
             "Search the id on other sites (PublicWWW, archives): the sites that share it share a beneficiary",
             key="pivot.affiliate_ids"),
    ),
    other_fields="`sample_url`",
)
