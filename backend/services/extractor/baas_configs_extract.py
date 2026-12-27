"""baas_configs: the project a site's backend-as-a-service config names.

A ``firebaseConfig`` block gives a public API key (api_keys has it), a URL
(js_urls) and the word Firebase (hosting). It also gives what identifies the
project: its id (``acme-prod-1a2b3`` often names the product and the
environment), the app id, the sender id, the storage bucket. Same for a
Supabase reference, Cognito pools, an Algolia application, Parse, Pusher,
PubNub, OneSignal. An authorised auditor checks the access rules of the
project's database or storage; the same project on another site is the same
owner. An Algolia search key has the shape of an admin key: only the
application id is kept.
"""
from __future__ import annotations

import re

from .helpers import first_group, is_cited, update_account
from .registry import KEY, CategorySpec, Rule

_UUID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
_REGION = r"(?:us|eu|ap|sa|ca|me|af|il)-[a-z]{4,12}-\d"
TABLE: dict[str, tuple[re.Pattern, ...]] = {
    "firebase_project": (
        re.compile(r"(?<![A-Za-z0-9.\-])([a-z0-9][a-z0-9\-]{4,40})\.firebaseapp\.com\b"),
        re.compile(r"(?<![A-Za-z0-9.\-])([a-z0-9][a-z0-9\-]{4,60})(?:\.[a-z0-9\-]{2,30})?\.firebaseio\.com\b"),
        re.compile(r"firebasestorage\.googleapis\.com/v0/b/([a-z0-9][a-z0-9.\-]{4,80})/o"),
    ),
    "firebase_app_id": (re.compile(r"[\"']?appId[\"']?\s{0,3}:\s{0,3}[\"'](1:\d{8,14}:(?:web|android|ios):[0-9a-f]{10,40})[\"']"),),
    "firebase_sender": (
        re.compile(r"messagingSenderId[\"']?\s{0,3}:\s{0,3}[\"'](\d{8,14})[\"']"),
        re.compile(r"[\"']gcm_sender_id[\"']\s{0,3}:\s{0,3}[\"'](\d{8,14})[\"']"),
    ),
    "supabase": (re.compile(r"(?<![A-Za-z0-9.\-])([a-z]{20})\.supabase\.(?:co|in)\b"),),
    "parse": (re.compile(r"Parse\.initialize\(\s{0,3}['\"]([A-Za-z0-9]{10,60})['\"]"),),
    "cognito_identity_pool": (re.compile(r"(?<![A-Za-z0-9\-])(" + _REGION + r":" + _UUID + r")\b"),),
    "cognito_user_pool": (re.compile(r"(?<![A-Za-z0-9\-])(" + _REGION + r"_[A-Za-z0-9]{9})(?![A-Za-z0-9])"),),
    "algolia": (re.compile(r"algoliasearch\(\s{0,3}['\"]([A-Z0-9]{10})['\"]\s{0,3},\s{0,3}['\"][0-9a-f]{32}['\"]"),),
    "pusher": (re.compile(r"new Pusher\(\s{0,3}['\"]([0-9a-f]{20})['\"]"),),
    "pubnub": (re.compile(r"\b((?:pub|sub)-c-" + _UUID + r")\b"),),
    "onesignal": (re.compile(r"OneSignal[^;]{0,400}?appId\s{0,3}:\s{0,3}['\"](" + _UUID + r")['\"]"),
                  re.compile(r"oneSignal_options\[['\"]appId['\"]\]\s{0,3}=\s{0,3}['\"](" + _UUID + r")['\"]")),
}
_STRIP = ("-default-rtdb",)


def extract_baas_configs(ctx) -> None:
    store = ctx.accum["baas_configs"]
    for service, patterns in TABLE.items():
        for pattern in patterns:
            for m in pattern.finditer(ctx.raw_text):
                ident = first_group(m)
                if service == "firebase_project":
                    for suffix in _STRIP:
                        ident = ident.removesuffix(suffix)
                    ident = ident.removesuffix(".appspot.com")
                info = {"value": f"{service}:{ident}", "service": service, "resource_id": ident}
                if service.startswith("cognito"):
                    info["region"] = ident.split(":" if ":" in ident else "_", 1)[0]
                update_account(store, info["value"], ctx.month, info,
                               is_cited(ctx.raw_text, m.start(), ident, None if ctx.file else ctx.domain))


CATEGORY = CategorySpec(
    name="baas_configs", level="PIVOT", group="tech",
    label={"en": "Backend-as-a-service projects", "fr": "Projets Firebase, Supabase et équivalents"},
    description={
        "en": "The project a backend-as-a-service config names (Firebase project, app and sender IDs, Supabase "
              "reference, Cognito pools, Algolia, Parse, Pusher, PubNub, OneSignal): the same project elsewhere "
              "points to the same operator.",
        "fr": "Le projet que nomme une configuration de backend en service (projet, application et expéditeur "
              "Firebase, référence Supabase, pools Cognito, Algolia, Parse, Pusher, PubNub, OneSignal) : le même "
              "projet ailleurs désigne le même opérateur.",
    },
    fields=(("value", KEY), ("service", ""), ("resource_id", "")),
    value=("value",),
    extract=extract_baas_configs,
    rules=(
        Rule("PIVOT", "{count} backend-as-a-service project identifier(s)",
             "An authorised audit checks the access rules of the project's database and storage; the same id on "
             "another site is the same owner", where=lambda item: not item.get("cited"), key="pivot.baas_configs"),
    ),
    other_fields="`region`, `cited` (the pages only link to it or name it in their text)",
)
