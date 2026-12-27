"""Every entry of every vendor table has an example, found, and a near miss,
not found.

An audit removed the entries of the extractor's tables one at a time and ran
the tests: 839 entries out of 1 024 and 157 patterns out of 413 could go
without any test failing. Each table entry was a false positive or a vendor
someone fixed once, with nothing to keep it working.

Here each signal of each table carries an example. Three tests per signal:
- the signal matches its example (so removing or breaking it fails a test);
- the example, alone in a page, produces the entry in its category (the
  extractor really uses the table, end to end);
- the example with the literal the signal needs altered (a near miss of the
  vendor's host or prefix) does not produce the entry.
A last test fails when an entry is added to a table without an example:
nothing can be added to a table untested.

The secrets are made up (tests/fake_secrets.py) and assembled from pieces.
"""
from __future__ import annotations

import base64
import json
import os
import re
import string
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from services.extractor import extract_all, prefilter  # noqa: E402
from services.extractor import captcha_providers_extract as captcha  # noqa: E402
from services.extractor import cdn_accounts_extract as cdn  # noqa: E402
from services.extractor import cookie_consent_extract as cmp  # noqa: E402
from services.extractor import email_marketing_extract as email_marketing  # noqa: E402
from services.extractor import hosting_extract as hosting  # noqa: E402
from services.extractor import iframe_extract as iframe  # noqa: E402
from services.extractor import jwt_extract  # noqa: E402
from services.extractor import patterns  # noqa: E402
from services.extractor import payment_processors_extract as payment  # noqa: E402
from services.extractor import support_chat_extract as support_chat  # noqa: E402
from services.extractor import verification_extract as verification  # noqa: E402
from services.extractor import affiliate_ids_extract as affiliate  # noqa: E402
from services.extractor import baas_configs_extract as baas  # noqa: E402
from services.extractor import cloud_resource_ids_extract as cloud_ids  # noqa: E402
from services.extractor import invite_links_extract as invites  # noqa: E402
from services.extractor import messaging_handles_extract as messaging  # noqa: E402
from services.extractor import microsoft365_tenants_extract as m365  # noqa: E402
from services.extractor import paste_and_file_hosting_extract as pastes  # noqa: E402
from services.extractor import shared_documents_extract as shared  # noqa: E402
from tests.extractor_patterns import unwrap  # noqa: E402
from tests.fake_secrets import BASE62, BASE64URL, HEX, UPPER_ALNUM, token  # noqa: E402

DOMAIN = "example.fr"
DIGITS = "0123456789"
LOWER_ALNUM = string.ascii_lowercase + DIGITS


# ---------------------------------------------------------------------------
# The tables, read from the modules
# ---------------------------------------------------------------------------

def _dict_of_one(table: dict) -> dict[str, list]:
    return {name: [rx] for name, rx in table.items()}


def _dict_of_lists(table: dict) -> dict[str, list]:
    return {name: list(rxs) for name, rxs in table.items()}


def _grouped(rows, name_of, rx_of) -> dict[str, list]:
    out: dict[str, list] = {}
    for row in rows:
        out.setdefault(name_of(row), []).append(rx_of(row))
    return out


# table -> (category the extractor fills, how to read the entry name of a
# finding, how to wrap an example into a page) and its signals per entry.
TABLES = {
    "api_keys": _dict_of_one(patterns.API_KEY_PATTERNS),
    "trackers": _dict_of_one(patterns.TRACKER_PATTERNS),
    "social": _dict_of_one(patterns.SOCIAL_PATTERNS),
    "technologies": _dict_of_one(patterns.SCRIPT_TECH_PATTERNS),
    "job_boards": _dict_of_one(patterns.JOB_BOARD_PATTERNS),
    "auth_providers": _dict_of_one(patterns.AUTH_PROVIDER_PATTERNS),
    "bug_bounty": _dict_of_one(patterns.BUG_BOUNTY_PATTERNS),
    "status_pages": _dict_of_one(patterns.STATUS_PAGE_PATTERNS),
    "hosting": _grouped(hosting._HOSTING_SIGNALS, lambda r: r[1], lambda r: r[0]),
    "hosting_traces": _grouped(hosting._TRACE_SIGNALS, lambda r: r[1], lambda r: r[0]),
    "cmp": _dict_of_lists(cmp._CMP_PATTERNS),
    "support_chat": _dict_of_lists(support_chat._VENDOR_PATTERNS),
    "email_marketing": _dict_of_lists(email_marketing._VENDOR_PATTERNS),
    "payment": _dict_of_lists(payment._VENDOR_PATTERNS),
    "cdn_accounts": _dict_of_one(cdn._ACCOUNT_PATTERNS),
    "captcha": _grouped(captcha._PROVIDER_SCRIPT_PATTERNS, lambda r: r[1], lambda r: r[0]),
    # The vendor tables of the categories added with the registry.
    "m365": _dict_of_lists(m365.TABLE),
    "baas": _dict_of_lists(baas.TABLE),
    "cloud": _dict_of_lists(cloud_ids.TABLE),
    "affiliate": _dict_of_lists(affiliate.TABLE),
    "invite": _dict_of_lists(invites.TABLE),
    "messaging": _dict_of_lists(messaging.TABLE),
    "shared": _dict_of_lists(shared.TABLE),
    "paste": _dict_of_lists(pastes.TABLE),
}


def _script(src: str) -> str:
    return f'<script src="{src}"></script>'


def _link(href: str) -> str:
    return f'<a href="{href}">lien</a>'


def _in_script(text: str) -> str:
    return f"<script>var v = '{text}';</script>"


def _pre(text: str) -> str:
    return f"<pre>{text}</pre>"


# (category, field of a finding that names the entry, page builder)
HOW = {
    "api_keys": ("api_keys", "type", _in_script),
    "trackers": ("analytics_trackers", "type", lambda t: f"<script>{t}</script>"),
    "social": ("social_profiles", "platform", _link),
    "technologies": ("technologies", "technology", _script),
    "job_boards": ("job_boards", "platform", _link),
    "auth_providers": ("auth_providers", "platform", _link),
    "bug_bounty": ("bug_bounty_programs", "platform", _link),
    "status_pages": ("status_pages", "provider", _link),
    # A name counts where the page says who hosts it.
    "hosting": ("hosting", "provider", lambda t: _pre(f"Hébergeur : {t}")),
    "hosting_traces": ("hosting", "provider", _pre),
    "cmp": ("cookie_consent", "platform", lambda t: t),
    "support_chat": ("support_chat", "vendor", lambda t: t),
    "email_marketing": ("email_marketing", "platform", lambda t: t),
    "payment": ("payment_processors", "processor", lambda t: t),
    "cdn_accounts": ("cdn_accounts", "vendor", _pre),
    "captcha": ("captcha_providers", "provider", _script),
    "m365": ("microsoft365_tenants", "kind", _pre),
    "baas": ("baas_configs", "service", lambda t: f"<script>{t}</script>"),
    "cloud": ("cloud_resource_ids", "service", _pre),
    "affiliate": ("affiliate_ids", "network", _pre),
    "invite": ("invite_links", "platform", _pre),
    "messaging": ("messaging_handles", "platform", _link),
    "shared": ("shared_documents", "service", _pre),
    "paste": ("paste_and_file_hosting", "service", _pre),
}


# ---------------------------------------------------------------------------
# Examples: one per signal, in the order of the table
# ---------------------------------------------------------------------------

def _d(n: int, seed: str) -> str:
    return token(n, DIGITS, seed).replace("0", "7", 1)


def _guid(seed: str) -> str:
    h = token(32, HEX, seed)
    return f"{h[:8]}-{h[8:12]}-{h[12:16]}-{h[16:20]}-{h[20:]}"


EXAMPLES: dict[tuple[str, str], list[str]] = {
    # --- api_keys ---------------------------------------------------------
    ("api_keys", "AWS"): ["AKIA" + token(16, UPPER_ALNUM, "aws")],
    ("api_keys", "Google_API"): ["AIza" + token(35, BASE62, "gapi")],
    ("api_keys", "Google_OAuth_Client"): [_d(12, "goc") + "-" + token(32, LOWER_ALNUM, "goc") + ".apps.googleusercontent.com"],
    ("api_keys", "Stripe"): ["sk_" + "live_" + token(24, BASE62, "stripe")],
    ("api_keys", "Mailgun"): ["mailgun_api_key=key-" + token(32, BASE62, "mailgun")],
    ("api_keys", "Twilio"): ["twilio_sid=AC" + token(32, HEX, "twilio")],
    ("api_keys", "SendGrid"): ["SG." + token(22, BASE62, "sg1") + "." + token(43, BASE62, "sg2")],
    ("api_keys", "Slack_Webhook"): ["https://hooks.slack" + ".com/services/T" + token(8, UPPER_ALNUM, "sw1")
                                    + "/B" + token(8, UPPER_ALNUM, "sw2") + "/" + token(24, BASE62, "sw3")],
    ("api_keys", "Slack_Token"): ["xox" + "b-" + _d(11, "st1") + "-" + _d(12, "st2") + "-" + token(24, BASE62, "st3")],
    ("api_keys", "GitHub"): ["gh" + "p_" + token(36, BASE62, "github")],
    ("api_keys", "OpenAI"): ["sk-" + "proj-" + token(48, BASE62, "openai")],
    ("api_keys", "Anthropic"): ["sk-" + "ant-" + "api03-" + token(95, BASE62, "ant-key")],
    ("api_keys", "GitLab"): ["glp" + "at-" + token(20, BASE62, "gitlab")],
    ("api_keys", "HuggingFace"): ["hf" + "_" + token(34, BASE62, "hf")],
    ("api_keys", "Notion"): ["secret" + "_" + token(43, BASE62, "notion")],
    ("api_keys", "Discord_Token"): ["M" + token(23, BASE62, "dt1") + "." + token(6, BASE62, "dt2") + "." + token(27, BASE62, "dt3")],
    ("api_keys", "Sentry_DSN"): ["https://" + token(32, HEX, "sentry") + "@o123456.ingest.sentry.io/4504123"],
    ("api_keys", "Mapbox"): ["pk.eyJ" + token(30, BASE62, "mb1") + "." + token(30, BASE62, "mb2")],
    ("api_keys", "Telegram_Bot"): [_d(10, "tg") + ":" + token(35, BASE62, "tg")],
    ("api_keys", "Discord_Webhook"): ["https://discord.com/api/webhooks/" + _d(18, "dw") + "/" + token(60, BASE62, "dw")],
    ("api_keys", "Supabase"): ["sb" + "p_" + token(40, HEX, "supabase")],
    ("api_keys", "DigitalOcean"): ["do" + "p_v1_" + token(64, HEX, "do")],
    ("api_keys", "Shopify"): ["shp" + "at_" + token(32, HEX, "shopify")],
    ("api_keys", "Linear"): ["lin" + "_api_" + token(40, BASE62, "linear")],
    ("api_keys", "npm"): ["np" + "m_" + token(36, BASE62, "npm")],
    ("api_keys", "Slack_App_Token"): ["xapp-1-A0" + token(9, UPPER_ALNUM, "xa") + "-" + _d(13, "xa") + "-" + token(64, HEX, "xa")],
    ("api_keys", "Mapbox_Secret"): ["sk.eyJ" + token(30, BASE62, "ms1") + "." + token(30, BASE62, "ms2")],
    ("api_keys", "Stripe_Webhook"): ["wh" + "sec_" + token(32, BASE62, "whsec")],
    ("api_keys", "PyPI"): ["pypi-" + "AgEIcHlwaS5vcmc" + token(60, BASE62, "pypi")],
    ("api_keys", "DockerHub"): ["dckr" + "_pat_" + token(27, BASE62, "docker")],
    ("api_keys", "Google_OAuth_Secret"): ["GOC" + "SPX-" + token(28, BASE62, "gocspx")],
    ("api_keys", "Google_OAuth_Token"): ["ya29." + token(60, BASE62, "ya29")],
    ("api_keys", "Mailchimp"): [token(32, HEX, "mailchimp") + "-us12"],
    ("api_keys", "Square"): ["sq0" + "atp-" + token(22, BASE62, "square")],
    ("api_keys", "age_Secret_Key"): ["AGE-SECRET-KEY-1" + token(58, "QPZRY9X8GF2TVDW0S3JN54KHCE6MUA7L", "age")],
    ("api_keys", "Postman"): ["PMAK-" + token(24, HEX, "pm1") + "-" + token(34, HEX, "pm2")],
    ("api_keys", "Vault"): ["hvs." + token(90, BASE62, "vault")],
    ("api_keys", "Grafana"): ["glsa_" + token(32, BASE62, "graf") + "_" + token(8, HEX, "graf")],
    ("api_keys", "Doppler"): ["dp.pt." + token(43, BASE62, "doppler")],
    ("api_keys", "NewRelic"): ["NRAK-" + token(27, UPPER_ALNUM, "newrelic")],
    ("api_keys", "Airtable"): ["pat" + token(14, BASE62, "air") + "." + token(64, HEX, "air")],
    ("api_keys", "Teams_Webhook"): ["https://contoso.webhook.office.com/webhookb2/" + _guid("tw1") + "@" + _guid("tw2")
                                    + "/IncomingWebhook/" + token(32, HEX, "tw3") + "/" + _guid("tw4")],
    ("api_keys", "Google_Chat_Webhook"): ["https://chat.googleapis.com/v1/spaces/AAAA" + token(7, BASE62, "gc1")
                                          + "/messages?key=AIza" + token(35, BASE62, "gc2") + "&token="
                                          + token(43, BASE64URL, "gc3") + "%3D"],
    ("api_keys", "Slack_Workflow"): ["https://hooks.slack" + ".com/workflows/T" + token(8, UPPER_ALNUM, "sl1") + "/A"
                                     + token(10, UPPER_ALNUM, "sl2") + "/" + _d(18, "sl3") + "/" + token(24, BASE62, "sl4")],
    ("api_keys", "Power_Automate"): ["https://prod-12.westeurope.logic.azure.com:443/workflows/" + token(32, HEX, "pa1")
                                     + "/triggers/manual/paths/invoke?api-version=2016-06-01&sp=%2Ftriggers%2Fmanual%2Frun"
                                     "&sv=1.0&sig=" + token(43, BASE64URL, "pa2")],
    ("api_keys", "Zapier_Webhook"): ["https://hooks.zapier.com/hooks/catch/" + _d(7, "zap") + "/" + token(6, LOWER_ALNUM, "zap") + "/"],
    ("api_keys", "Make_Webhook"): ["https://hook.eu1.make.com/" + token(32, LOWER_ALNUM, "make")],
    # --- the categories added with the registry ----------------------------
    ("m365", "onmicrosoft"): ["admin@acme.onmicrosoft.com"],
    ("m365", "sharepoint"): ["https://acmecorp.sharepoint.com/sites/hr"],
    ("m365", "tenant_id"): ["https://login.microsoftonline.com/72f988bf-86f1-41af-91ab-2d7cd011db47/oauth2/authorize",
                            "tenantId: '72f988bf-86f1-41af-91ab-2d7cd011db47'",
                            "https://teams.microsoft.com/l/meetup-join/19%3ameeting_x%40thread.v2/0?context=%7b%22Tid%22%3a%2272f988bf-86f1-41af-91ab-2d7cd011db47%22%7d"],
    ("m365", "tenant_domain"): ["https://login.microsoftonline.com/acme.fr/saml2"],
    ("m365", "b2c"): ["https://acme.b2clogin.com/x"],
    ("m365", "bookings"): ["https://outlook.office365.com/owa/calendar/RDV@acme.fr/bookings/"],
    ("baas", "firebase_project"): ['authDomain: "acme-prod-1a2b3.firebaseapp.com"', '"https://acme-prod-1a2b3.firebaseio.com"',
                                   "https://firebasestorage.googleapis.com/v0/b/acme-prod.appspot.com/o/x.png"],
    ("baas", "firebase_app_id"): ['appId: "1:123456789012:web:abcdef1234567890abcdef"'],
    ("baas", "firebase_sender"): ['messagingSenderId: "123456789012"', '"gcm_sender_id": "123456789012"'],
    ("baas", "supabase"): ["https://abcdefghijklmnopqrst.supabase.co"],
    ("baas", "parse"): ["Parse.initialize('aBcDeFgHiJkLmNoPqRsT1234')"],
    ("baas", "cognito_identity_pool"): ['"eu-west-1:12345678-aaaa-bbbb-cccc-1234567890ab"'],
    ("baas", "cognito_user_pool"): ['"eu-west-1_AbCdEfGhI"'],
    ("baas", "algolia"): ["algoliasearch('ABCD123456', '0123456789abcdef0123456789abcdef')"],
    ("baas", "pusher"): ["new Pusher('0123456789abcdef0123', {})"],
    ("baas", "pubnub"): ["pub-c-12345678-aaaa-bbbb-cccc-1234567890ab"],
    ("baas", "onesignal"): ["OneSignal.init({appId: '12345678-aaaa-bbbb-cccc-1234567890ab'})",
                            "oneSignal_options['appId'] = '12345678-aaaa-bbbb-cccc-1234567890ab';"],
    ("cloud", "aws_account"): ["arn:aws:sns:eu-west-1:123456789012:alerts", "123456789012.dkr.ecr.eu-west-1.amazonaws.com/app",
                               "https://sqs.eu-west-1.amazonaws.com/123456789012/queue"],
    ("cloud", "aws_apigateway"): ["https://a1b2c3d4e5.execute-api.eu-west-3.amazonaws.com/prod"],
    ("cloud", "aws_appsync"): ["https://abcdefghijklmnopqrstuvwxyz.appsync-api.eu-west-1.amazonaws.com/graphql"],
    ("cloud", "aws_lambda_url"): ["https://abcdefghijklmnopqrstuvwxyz012345.lambda-url.eu-west-1.on.aws/"],
    ("cloud", "aws_cloudfront"): ["https://d1a2b3c4d5e6f7.cloudfront.net/x.png"],
    ("cloud", "aws_elb"): ["acme-web-1234567890.eu-west-1.elb.amazonaws.com"],
    ("cloud", "azure_app"): ["https://acme-api-prod.azurewebsites.net/v1"],
    ("cloud", "azure_service"): ["acme-db.database.windows.net"],
    ("cloud", "gcp_function"): ["https://europe-west1-acme-prod-123.cloudfunctions.net/sendMail"],
    ("cloud", "gcp_run"): ["https://acme-api-abcdefghij-ew.a.run.app"],
    ("cloud", "gcp_appspot"): ["https://acme-prod.appspot.com/"],
    ("cloud", "heroku_app"): ["https://acme-staging.herokuapp.com/"],
    ("cloud", "cloudflare_worker"): ["https://edge-proxy.acme.workers.dev/"],
    ("cloud", "dev_tunnel"): ["https://f3a9-81-2-3-4.ngrok.io/hook"],
    ("affiliate", "amazon"): ["https://www.amazon.fr/dp/B08N5WRWNW?tag=monblog0c-21",
                              "https://ws-eu.amazon-adsystem.com/widgets/q?tracking_id=monblog0c-21",
                              "amazon_ad_tag = 'monblog0c-21'"],
    ("affiliate", "awin"): ["https://www.awin1.com/cread.php?awinmid=1234&awinaffid=567890"],
    ("affiliate", "cj"): ["http://www.anrdoezrs.net/click-7654321-10987654"],
    ("affiliate", "rakuten"): ["https://click.linksynergy.com/deeplink?id=AbCdEfGh1*2&mid=1"],
    ("affiliate", "shareasale"): ["https://www.shareasale.com/r.cfm?b=1&u=123456&m=2"],
    ("affiliate", "impact"): ["https://acme.pxf.io/c/123456/654321/7890"],
    ("affiliate", "clickbank"): ["https://affil1.vendor1.hop.clickbank.net"],
    ("affiliate", "tradedoubler"): ["https://clk.tradedoubler.com/click?p=1&a=1234567&g=2"],
    ("affiliate", "booking"): ["https://www.booking.com/hotel/fr/x.html?aid=1234567"],
    ("affiliate", "ebay"): ["https://www.ebay.fr/itm/1?campid=5337123456"],
    ("affiliate", "skimlinks"): ["https://s.skimresources.com/js/12345X1234567.skimlinks.js"],
    ("affiliate", "effiliation"): ["https://track.effiliation.com/servlet/effi.redir?id_compteur=12345678"],
    ("affiliate", "envato"): ["https://themeforest.net/item/x/123?ref=acmedesign"],
    ("invite", "slack"): ["https://join.slack.com/t/acme-community/shared_invite/zt-1abcde-XyZ123abcDEF456ghiJKL"],
    ("invite", "telegram_private"): ["https://t.me/joinchat/AAAAAEabcdefGHIJKLmnop"],
    ("invite", "whatsapp_group"): ["https://chat.whatsapp.com/Abc123Def456Ghi789Jkl0"],
    ("invite", "teams"): ["https://teams.microsoft.com/l/meetup-join/19%3ameeting_x%40thread.v2/0?context=%7b%22Tid%22%3a%2272f988bf-86f1-41af-91ab-2d7cd011db47%22%7d"],
    ("invite", "zoom"): ["https://acme.zoom.us/j/91234567890?pwd=QWxhZGRpbjpPcGVuU2VzYW1l"],
    ("invite", "google_meet"): ["https://meet.google.com/abc-defg-hij"],
    ("invite", "webex"): ["https://acme.webex.com/meet/jdupont"],
    ("invite", "signal_group"): ["https://signal.group/#" + token(44, BASE64URL, "signal")],
    ("invite", "matrix"): ["https://matrix.to/#/#acme:matrix.org"],
    ("invite", "facebook_group"): ["https://www.facebook.com/groups/acmeusers"],
    ("invite", "discord_server"): ["https://discord.com/widget?id=123456789012345678"],
    ("messaging", "whatsapp"): ["https://wa.me/33612345678"],
    ("messaging", "skype"): ["skype:jean.dupont75?call"],
    ("messaging", "viber"): ["viber://chat?number=%2B33612345678"],
    ("messaging", "line"): ["https://line.me/ti/p/@acmeshop"],
    ("messaging", "qq"): ["http://wpa.qq.com/msgrd?v=3&uin=123456789", "tencent://message/?uin=123456789"],
    ("messaging", "threema"): ["https://threema.id/ABCD1234"],
    ("messaging", "xmpp"): ["xmpp:admin@jabber.acme.fr"],
    ("messaging", "icq"): ["http://www.icq.com/people/123456789", "http://wwp.icq.com/scripts/online.dll?icq=123456789"],
    ("messaging", "aim"): ["aim:goim?screenname=acmesupport"],
    ("messaging", "yahoo_im"): ["ymsgr:sendim?acme_sales", "http://opi.yahoo.com/online?u=acme_sales"],
    ("messaging", "msn"): ["msnim:chat?contact=sales@acme.fr"],
    ("messaging", "sip"): ["sip:accueil@voip.acme.fr"],
    ("messaging", "messenger"): ["https://m.me/acmeshop"],
    ("shared", "google_docs"): ["https://docs.google.com/spreadsheets/d/1BxiMVs0XRA5nFMdKvBdBZjgmUUqptlbs74OgvE2upms/edit"],
    ("shared", "google_drive"): ["https://drive.google.com/drive/folders/1AbCdEfGhIjKlMnOpQrStUvWxYz012345"],
    ("shared", "google_sheets_legacy"): ["https://spreadsheets.google.com/ccc?key=0AbCdEfGhIjKlMnOpQrStUvWx"],
    ("shared", "sharepoint"): ["https://acme.sharepoint.com/sites/hr"],
    ("shared", "onedrive"): ["https://1drv.ms/x/s!AbCdEfGhIjKlMn", "https://onedrive.live.com/redir?resid=ABCDEF1234567890!123"],
    ("shared", "dropbox"): ["https://www.dropbox.com/s/abcdefghijklmno/plan.pdf", "http://dl.dropbox.com/u/1234567/file.pdf"],
    ("shared", "box"): ["https://app.box.com/s/abcdefghijklmnopqrst"],
    ("shared", "notion"): ["https://www.notion.so/acme/Roadmap-0123456789abcdef0123456789abcdef"],
    ("shared", "trello"): ["https://trello.com/b/AbCd1234/roadmap"],
    ("shared", "airtable"): ["https://airtable.com/shrAbCdEfGhIjKlMn"],
    ("shared", "miro"): ["https://miro.com/app/board/o9J_kAbCdEf=/"],
    ("shared", "figma"): ["https://www.figma.com/file/AbCdEfGhIjKlMnOpQrStUv/Design"],
    ("shared", "loom"): ["https://www.loom.com/share/0123456789abcdef0123456789abcdef"],
    ("shared", "powerbi"): ["https://app.powerbi.com/view?r=eyJrIjoiYWJjZGVmIiwidCI6IjEyMzQ1Njc4In0%3D"],
    ("paste", "pastebin"): ["https://pastebin.com/Ab12Cd34"],
    ("paste", "gist"): ["https://gist.github.com/jdoe/0123456789abcdef0123456789abcdef"],
    ("paste", "jsfiddle"): ["https://jsfiddle.net/jdoe/abc123de/", "https://jsfiddle.net/a1b2c3d4/embedded/result,js/"],
    ("paste", "codepen"): ["https://codepen.io/jdoe/pen/AbCdEf"],
    ("paste", "mega"): ["https://mega.nz/#!AbCdEfGh!ijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXY"],
    ("paste", "wetransfer"): ["https://we.tl/t-AbCdEf1234",
                              "https://wetransfer.com/downloads/0123456789abcdef0123456789abcdef01234567/abc"],
    ("paste", "mediafire"): ["https://www.mediafire.com/file/abcdefghijklm/doc.pdf"],
    ("paste", "free_fr"): ["http://dl.free.fr/abcDEF1234"],
    ("paste", "nextcloud"): ["https://cloud.acme.fr/s/AbCdEfGhIjKlMnO", "https://files.acme.fr/index.php/s/AbCdEfGhIjKlMnO"],
    # --- trackers ---------------------------------------------------------
    ("trackers", "GA_Universal"): ["ga('create','UA-7654321-2','auto');"],
    ("trackers", "GA4"): ["gtag('config','G-7KXQ2PLM3Z');"],
    ("trackers", "GTM"): ["dataLayer.push({id:'GTM-K7XJ2PQ'});"],
    ("trackers", "Google_Ads"): ["gtag('config','AW-934712658');"],
    ("trackers", "Meta_Pixel"): ["fbq('init', '604598213371625');"],
    ("trackers", "Hotjar"): ["window._hjSettings={hjid:3456781,hjsv:6};"],
    ("trackers", "Mixpanel"): ["mixpanel.init('" + token(32, HEX, "mixpanel") + "');"],
    ("trackers", "Yandex_Metrica"): ["ym(56123478, 'init', {});"],
    ("trackers", "TikTok_Pixel"): ["ttq.load('C4ABCDEFGHIJKLMNOPQR');"],
    ("trackers", "LinkedIn_Insight"): ['_linkedin_partner_id = "1234567";'],
    ("trackers", "Twitter_Pixel"): ["twq('init','o1abc');"],
    ("trackers", "Pinterest_Tag"): ["pintrk('load', '2612345678901');"],
    ("trackers", "Bing_UET"): ['(function(w,d,t,r,u){var o={ti:"5123456"};})(window,document,"script","//bat.bing.com/bat.js","uetq");'],
    ("trackers", "Criteo"): ["window.criteo_q.push({ event: 'setAccount', account: 54321 });"],
    ("trackers", "Snap_Pixel"): ["snaptr('init', '12345678-aaaa-bbbb-cccc-1234567890ab', {});"],
    ("trackers", "Reddit_Pixel"): ["rdt('init','t2_abcd1234');"],
    ("trackers", "Quora_Pixel"): ["qp('init', '0123456789abcdef0123456789abcdef');"],
    ("trackers", "Clarity"): ["var s = 'https://www.clarity.ms/tag/abcdefghij';"],
    ("trackers", "Floodlight"): ["var u = 'https://ad.doubleclick.net/x;https://1234567.fls.doubleclick.net/activityi;src=1234567;type=x';"],
    ("trackers", "Taboola_Pixel"): ["var u = '//cdn.taboola.com/libtrc/unip/1234567/tfa.js';"],
    ("trackers", "AdRoll"): ['adroll_adv_id = "ABCDEFGHIJKLMNOPQRSTUV";'],
    ("trackers", "TradeDesk"): ["var u = 'https://insight.adsrvr.org/track/pxl/?adv=abc1234&ct=0';"],
    ("trackers", "VK_Pixel"): ["VK.Retargeting.Init('VK-RTRG-123456-AbCdE');"],
    ("trackers", "Xiti"): ['xtnv = document; xtsite = "512345"; xtn2 = "3";'],
    ("trackers", "StatCounter"): ['var sc_project=7654321; var sc_invisible=1; var sc_security="a1b2c3d4";'],
    ("trackers", "Chartbeat"): ["var _sf_async_config = { uid: 65432, domain: 'acme.example' };"],
    ("trackers", "Quantcast"): ['_qevents.push({ qacct:"p-AbCdEf123456X" });'],
    ("trackers", "AddThis"): ["var u = '//s7.addthis.com/js/300/addthis_widget.js#pubid=ra-5a1b2c3d4e5f6a7b';"],
    ("trackers", "Disqus"): ["var disqus_shortname = 'acmeblog';"],
    # --- social -----------------------------------------------------------
    ("social", "twitter"): ["https://twitter.com/AcmeFR"],
    ("social", "x"): ["https://x.com/acmefr"],
    ("social", "linkedin"): ["https://www.linkedin.com/company/acme-corp"],
    ("social", "facebook"): ["https://www.facebook.com/AcmeFR"],
    ("social", "instagram"): ["https://instagram.com/acme.fr"],
    ("social", "telegram"): ["https://t.me/acmefr"],
    ("social", "youtube"): ["https://www.youtube.com/@AcmeFR"],
    ("social", "pinterest"): ["https://pinterest.com/acmefr"],
    ("social", "github"): ["https://github.com/acme-fr"],
    ("social", "tiktok"): ["https://www.tiktok.com/@acme.fr"],
    ("social", "snapchat"): ["https://snapchat.com/add/acmefr"],
    ("social", "discord"): ["https://discord.gg/acme42"],
    ("social", "google_plus"): ["https://plus.google.com/112345678901234567890/posts"],
    ("social", "google_maps"): ["https://www.google.com/maps/contrib/112345678901234567890/reviews"],
    ("social", "viadeo"): ["https://www.viadeo.com/fr/company/acme-corp"],
    ("social", "xing"): ["https://www.xing.com/companies/acmecorpgmbh"],
    ("social", "flickr"): ["https://www.flickr.com/photos/12345678@N02/"],
    ("social", "gitlab"): ["https://gitlab.com/acme-fr"],
    ("social", "bitbucket"): ["https://bitbucket.org/acmefr/"],
    ("social", "npm"): ["https://www.npmjs.com/~acmefr"],
    ("social", "docker"): ["https://hub.docker.com/u/acmefr"],
    ("social", "bluesky"): ["https://bsky.app/profile/acme.bsky.social"],
    # --- technologies (script and link URLs) -------------------------------
    ("technologies", "jQuery"): ["/js/jquery.min.js"],
    ("technologies", "React"): ["/js/react.min.js"],
    ("technologies", "Angular"): ["/js/angular.min.js"],
    ("technologies", "Vue.js"): ["/js/vue.min.js"],
    ("technologies", "Svelte"): ["/vendor/svelte/internal.mjs"],
    ("technologies", "Next.js"): ["/_next/static/chunks/main.js"],
    ("technologies", "Nuxt"): ["/_nuxt/app.js"],
    ("technologies", "Remix"): ["/build/_shared/chunk-ABC.js"],
    ("technologies", "Gatsby"): ["/page-data/index/page-data.json"],
    ("technologies", "Astro"): ["/_astro/hoisted.js"],
    ("technologies", "Bootstrap"): ["/css/bootstrap.min.css"],
    ("technologies", "Tailwind"): ["/css/tailwind.min.css"],
    ("technologies", "Font Awesome"): ["/css/font-awesome.min.css"],
    ("technologies", "Lodash"): ["/js/lodash.min.js"],
    ("technologies", "D3.js"): ["/js/d3.min.js"],
    ("technologies", "Moment.js"): ["/js/moment.min.js"],
    ("technologies", "Google Fonts"): ["https://fonts.googleapis.com/css?family=Roboto"],
    ("technologies", "Cloudflare cdnjs"): ["https://cdnjs.cloudflare.com/ajax/libs/x/1.0/x.js"],
    ("technologies", "Unpkg"): ["https://unpkg.com/x@1.0/x.js"],
    ("technologies", "jsDelivr"): ["https://cdn.jsdelivr.net/npm/x@1.0/x.js"],
    ("technologies", "Sentry"): ["https://browser.sentry-cdn.com/7.0.0/bundle.min.js"],
    ("technologies", "LogRocket"): ["https://cdn.lr-ingest.io/x.min.js"],
    ("technologies", "Datadog RUM"): ["https://www.datadoghq-browser-agent.com/datadog-rum.js"],
    ("technologies", "New Relic"): ["https://js-agent.newrelic.com/nr-1234.min.js"],
    ("technologies", "Segment"): ["https://cdn.segment.com/analytics.js/v1/abc/analytics.min.js"],
    ("technologies", "PostHog"): ["https://app.posthog.com/static/array.js"],
    ("technologies", "Amplitude"): ["https://cdn.amplitude.com/libs/x-8.min.js"],
    ("technologies", "FullStory"): ["https://edge.fullstory.com/s/fs.js"],
    ("technologies", "Plausible"): ["https://plausible.io/js/script.js"],
    ("technologies", "Matomo"): ["/stats/matomo.js"],
    ("technologies", "Stripe.js"): ["https://js.stripe.com/v3/"],
    ("technologies", "PayPal SDK"): ["https://www.paypal.com/sdk/js?client-id=x"],
    ("technologies", "Intercom"): ["https://widget.intercom.io/widget/abc12345"],
    ("technologies", "Zendesk Widget"): ["https://static.zdassets.com/ekr/snippet.js"],
    ("technologies", "Drift"): ["https://js.driftt.com/include/x.js"],
    ("technologies", "HubSpot"): ["https://js.hs-scripts.com/1234567.js"],
    ("technologies", "Auth0"): ["https://cdn.auth0.com/js/auth0/9.0/x.min.js"],
    ("technologies", "Okta"): ["https://acme.okta.com/js/x.js"],
    ("technologies", "Optimizely"): ["https://cdn.optimizely.com/js/123.js"],
    ("technologies", "LaunchDarkly"): ["/vendor/launchdarkly-js-client-sdk/ldclient.min.js"],
    ("technologies", "Algolia"): ["/vendor/algoliasearch/lite.umd.js"],
    ("technologies", "Tealium"): ["https://tags.tiqcdn.com/utag/acme/main/prod/utag.js"],
    ("technologies", "Contentful"): ["https://cdn.contentful.com/spaces/abc123/entries"],
    ("technologies", "Sanity"): ["https://cdn.sanity.io/images/abc123/production/x.png"],
    ("technologies", "Webflow"): ["https://assets.website-files.com/5f2b/css/acme.webflow.css"],
    ("technologies", "Framer"): ["https://framerusercontent.com/sites/x.js"],
    # --- job boards, auth, bug bounty, status pages ------------------------
    ("job_boards", "greenhouse"): ["https://boards.greenhouse.io/acmecorp"],
    ("job_boards", "lever"): ["https://jobs.lever.co/acmecorp"],
    ("job_boards", "workable"): ["https://apply.workable.com/acmecorp/"],
    ("job_boards", "ashby"): ["https://jobs.ashbyhq.com/acmecorp"],
    ("job_boards", "personio"): ["https://acmecorp.jobs.personio.de"],
    ("job_boards", "recruitee"): ["https://acmecorp.recruitee.com"],
    ("job_boards", "bamboohr"): ["https://acmecorp.bamboohr.com/jobs"],
    ("job_boards", "smartrecruiters"): ["https://careers.smartrecruiters.com/AcmeCorp"],
    ("auth_providers", "auth0"): ["https://acmecorp.eu.auth0.com/authorize"],
    ("auth_providers", "okta"): ["https://acmecorp.okta.com/oauth2"],
    ("auth_providers", "cognito"): ["https://acmecorp.auth.eu-west-1.amazoncognito.com/login"],
    ("auth_providers", "keycloak"): ["https://sso.example.fr/auth/realms/acmecorp/protocol/openid-connect/auth"],
    ("auth_providers", "workos"): ["https://api.workos.com/sso/authorize"],
    ("auth_providers", "clerk"): ["https://acmecorp.clerk.accounts.dev"],
    ("bug_bounty", "hackerone"): ["https://hackerone.com/acmecorp"],
    ("bug_bounty", "bugcrowd"): ["https://bugcrowd.com/acmecorp"],
    ("bug_bounty", "intigriti"): ["https://www.intigriti.com/programs/acmecorp/acmecorp"],
    ("bug_bounty", "yeswehack"): ["https://yeswehack.com/programs/acmecorp"],
    ("status_pages", "statuspage.io"): ["https://acmecorp.statuspage.io"],
    ("status_pages", "instatus.com"): ["https://acmecorp.instatus.com"],
    ("status_pages", "betterstack"): ["https://acmecorp.betteruptime.com"],
    ("status_pages", "freshstatus"): ["https://acmecorp.freshstatus.io"],
    ("status_pages", "statushub"): ["https://acmecorp.statushub.io"],
    # --- hosting (body) ----------------------------------------------------
    ("hosting", "Cloudflare"): ["https://acme.pages.dev/"],
    ("hosting", "Netlify"): ["https://acme.netlify.app/"],
    ("hosting", "Vercel"): ["https://acme.vercel.app/"],
    ("hosting", "GitHub Pages"): ["https://acme.github.io/"],
    ("hosting", "AWS S3"): ["Server: AmazonS3"],
    ("hosting", "AWS Lambda"): ["https://abc123.lambda-url.eu-west-1.on.aws/"],
    ("hosting", "WordPress.com"): ["https://s0.wp.com/x.js"],
    ("hosting", "Shopify"): ["https://cdn.shopify.com/s/files/1/x.css"],
    ("hosting", "Squarespace"): ["https://static1.squarespace.com/x.css"],
    ("hosting", "Wix"): ["https://static.wixstatic.com/x.png"],
    ("hosting", "WP Engine"): ["https://acme.wpengine.com/"],
    ("hosting", "WPServeur"): ["<!-- WPServeur cache -->"],
    ("hosting", "OVH"): ["https://www.ovhcloud.com/"],
    ("hosting", "Heroku"): ["https://acme.herokuapp.com/"],
    ("hosting", "Firebase"): ["https://acme.firebaseio.com/"],
    ("hosting", "Firebase Hosting"): ["https://acme.web.app/"],
    ("hosting", "Azure"): ["https://acme.azurewebsites.net/"],
    ("hosting", "Google Cloud"): ["https://acme.appspot.com/"],
    ("hosting", "Google Cloud Run"): ["https://acme-abc123-ew.a.run.app/"],
    ("hosting", "Render"): ["https://dashboard.render.com/"],
    ("hosting", "Fly.io"): ["https://acme.fly.dev/"],
    ("hosting", "DigitalOcean App Platform"): ["https://acme-abc.ondigitalocean.app/"],
    ("hosting", "Railway"): ["https://acme.up.railway.app/"],
    ("hosting", "Deno Deploy"): ["https://acme.deno.dev/"],
    ("hosting", "AWS CloudFront"): ["https://d1234abcd.cloudfront.net/x.js"],
    ("hosting", "AWS Amplify"): ["https://main.d1234.amplifyapp.com/"],
    ("hosting", "Akamai"): ["https://acme.akamaized.net/x"],
    ("hosting", "Fastly"): ["https://acme.global.ssl.fastly.net/x"],
    ("hosting", "bunny.net"): ["https://acme.b-cdn.net/x"],
    ("hosting", "KeyCDN"): ["https://acme-1a2b.kxcdn.com/x"],
    ("hosting", "Supabase"): ["https://abcd.supabase.co/rest/v1/"],
    ("hosting", "Ghost(Pro)"): ["https://acme.ghost.io/"],
    ("hosting", "Strapi Cloud"): ["https://acme.strapiapp.com/"],
    ("hosting_traces", "Cloudflare"): ['<img src="/cdn-cgi/image/w=200/logo.png">'],
    ("hosting_traces", "Vercel"): ['<script defer src="/_vercel/insights/script.js"></script>'],
    ("hosting_traces", "WordPress.com"): ['<link href="https://s0.wp.com/_static/??-eJx9.css">'],
    ("hosting_traces", "Shopify"): ['<link href="https://cdn.shopify.com/s/files/1/x.css">'],
    ("hosting_traces", "Squarespace"): ['<script src="https://static1.squarespace.com/static/x.js"></script>'],
    ("hosting_traces", "Wix"): ['<img src="https://static.wixstatic.com/media/x.png">'],
    ("hosting_traces", "WPServeur"): ["<!-- WPServeur cache -->"],
    # --- cookie consent ----------------------------------------------------
    ("cmp", "iubenda"): [_script("https://cdn.iubenda.com/cs/iubenda_cs.js"),
                         _link("https://www.iubenda.com/privacy-policy/12345678")],
    ("cmp", "tarteaucitron"): [_script("/js/tarteaucitron.min.js"), '<div class="x tarteaucitronAlertBig"></div>'],
    ("cmp", "onetrust"): [_script("https://cdn.cookielaw.org/consent/x.js"), _script("/js/otSDKStub.js"),
                          '<div id="otnotice-123"></div>'],
    ("cmp", "cookieyes"): [_script("https://cdn-cookieyes.com/client_data/x/script.js"),
                           '<div class="cky-consent-container"></div>'],
    ("cmp", "cookiebot"): [_script("https://consent.cookiebot.com/uc.js"),
                           '<div data-cbid="0123abcd-4567-89ab-cdef-0123456789ab"></div>'],
    ("cmp", "axeptio"): [_script("https://static.axept.io/sdk.js"), "<script>window.axeptioSettings={acNamespace:'x'}</script>"],
    ("cmp", "didomi"): [_script("https://sdk.privacy-center.org/loader.js"), '<div id="didomi-host"></div>'],
    ("cmp", "trustarc"): [_script("https://consent.trustarc.com/notice?domain=x"), '<div class="truste_overlay"></div>'],
    ("cmp", "usercentrics"): [_script("https://app.usercentrics.eu/browser-ui/latest/loader.js")],
    ("cmp", "termly"): [_script("https://app.termly.io/embed.min.js")],
    # --- support chat ------------------------------------------------------
    ("support_chat", "intercom"): [_script("https://widget.intercom.io/widget/abc12345"),
                                   _script("https://js.intercomcdn.com/shim.latest.js"),
                                   "<script>window.intercomSettings = {app_id: 'abc12345'};</script>"],
    ("support_chat", "crisp"): [_script("https://client.crisp.chat/l.js"),
                                "<script>window.CRISP_WEBSITE_ID='0123abcd-4567-89ab-cdef-0123456789ab';</script>"],
    ("support_chat", "tawk_to"): [_script("https://embed.tawk.to/" + token(24, HEX, "tawk") + "/default")],
    ("support_chat", "drift"): [_script("https://js.driftt.com/include/x.js"), _script("https://widget.drift.com/x.js")],
    ("support_chat", "zendesk"): [_script("https://static.zdassets.com/ekr/snippet.js"),
                                  _script("https://ekr.zdassets.com/compose/x"),
                                  _script("https://v2.zopim.com/?" + token(32, BASE62, "zopim")),
                                  "<script>zE('webWidget', 'setLocale', 'fr'); var h = 'acme.zendesk.com';</script>"],
    ("support_chat", "livechat"): [_script("https://cdn.livechatinc.com/tracking.js")],
    ("support_chat", "tidio"): [_script("https://code.tidio.co/abcdef123456.js")],
    ("support_chat", "olark"): [_script("https://static.olark.com/jsclient/loader.js"),
                                "<script>olark.identify('1234-567-89-0123');</script>"],
    ("support_chat", "helpscout"): [_script("https://beacon-v2.helpscout.net/x.js")],
    ("support_chat", "smartsupp"): [_script("https://www.smartsuppchat.com/loader.js"),
                                    "<script>var _smartsupp = _smartsupp || {};</script>"],
    ("support_chat", "freshchat"): [_script("https://wchat.freshchat.com/js/widget.js")],
    # --- email marketing ---------------------------------------------------
    ("email_marketing", "mailchimp"): ['<form action="https://acme.us5.list-manage.com/subscribe/post">',
                                       _script("https://chimpstatic.com/mcjs-connected/js/x.js"),
                                       '<img src="https://mc.us5.list-manage.com/track/open.php">'],
    ("email_marketing", "hubspot"): [_script("https://js.hs-scripts.com/1234567.js"),
                                     _script("https://js.hsforms.net/forms/v2.js"),
                                     _script("https://js.hubspot.com/x.js"),
                                     '<script>hbspt.forms.create({region: "eu1", portalId: "1234567"});</script>'],
    ("email_marketing", "marketo"): ["<script>Munchkin.init('123-ABC-456');</script>",
                                     _script("https://munchkin.marketo.net/x.js"),
                                     '<img src="https://123-abc-456.mktoresp.com/x">'],
    ("email_marketing", "klaviyo"): [_script("https://static.klaviyo.com/x.js"),
                                     _script("https://www.klaviyo.com/onsite/js/klaviyo.js"),
                                     "<script>var _learnq = []; _learnq.push(['account', 'AbC123']);</script>"],
    ("email_marketing", "pardot"): [_script("https://pi.pardot.com/pd.js"), "<script>piAId = '12345';</script>"],
    ("email_marketing", "convertkit"): [_link("https://acme.ck.page/abc123"), _script("https://f.convertkit.com/x.js"),
                                        '<form action="https://app.convertkit.com/forms/7575830/subscriptions"></form>'],
    ("email_marketing", "activecampaign"): ['<form action="https://acme.activehosted.com/proc.php">'],
    ("email_marketing", "brevo"): ['<iframe src="https://abc.sibforms.com/serve/x"></iframe>',
                                   _script("https://sibautomation.com/sa.js")],
    # --- payment -----------------------------------------------------------
    ("payment", "shopify"): [_script("https://cdn.shopify.com/s/files/1/0123/4567/t/1/x.js"),
                             _link("https://acme-store.myshopify.com/")],
    ("payment", "paypal"): ['<form action="https://www.paypal.com/cgi-bin/webscr" method="post">',
                            _link("https://www.paypal.com/donate?x=1"),
                            _script("https://www.paypal.com/sdk/js?client-id=" + token(60, BASE62, "paypal")),
                            '<input type="hidden" name="hosted_button_id" value="ABCDEF12345">'],
    ("payment", "paddle"): [_script("https://cdn.paddle.com/paddle/paddle.js"), "<script>Paddle.Setup({vendor: 12345});</script>"],
    ("payment", "gumroad"): [_link("https://acme.gumroad.com/l/x"), _link("https://gum.co/abc")],
    ("payment", "snipcart"): [_script("https://cdn.snipcart.com/themes/v3/default/snipcart.js")],
    ("payment", "lemonsqueezy"): [_link("https://acme.lemonsqueezy.com/checkout/buy/x")],
    ("payment", "chargebee"): [_script("https://acme.chargebee.com/v2/chargebee.js")],
    ("payment", "square"): ["<script>var appId = 'sq0idp-" + token(22, BASE62, "square") + "';</script>"],
    # --- cdn accounts ------------------------------------------------------
    ("cdn_accounts", "cloudinary"): ["https://res.cloudinary.com/acme-media/image/upload/x.jpg"],
    ("cdn_accounts", "imgix"): ["https://acmemedia.imgix.net/x.jpg"],
    ("cdn_accounts", "contentful"): ["https://images.ctfassets.net/abc123def/x.png"],
    ("cdn_accounts", "sanity"): ["https://cdn.sanity.io/images/abc123de/production/x.png"],
    ("cdn_accounts", "algolia"): ["https://ABCD1234EF-dsn.algolia.net/1/indexes"],
    ("cdn_accounts", "cloudflare_images"): ["https://imagedelivery.net/" + token(22, BASE62, "cfi") + "/x/public"],
    ("cdn_accounts", "wistia"): ["https://acmemedia.wistia.com/medias/x"],
    ("cdn_accounts", "bunny"): ["https://acmemedia.b-cdn.net/x"],
    # --- captcha -----------------------------------------------------------
    ("captcha", "recaptcha"): ["https://www.google.com/recaptcha/api.js"],
    ("captcha", "hcaptcha"): ["https://js.hcaptcha.com/1/api.js"],
    ("captcha", "turnstile"): ["https://challenges.cloudflare.com/turnstile/v0/api.js"],
    ("captcha", "recaptcha-enterprise"): ["https://www.google.com/recaptcha/enterprise/anchor?k=x"],
    ("captcha", "arkose"): ["https://client-api.arkoselabs.com/v2/api.js"],
    ("captcha", "geetest"): ["https://static.geetest.com/static/js/gt.js"],
    ("captcha", "aws_waf"): ["https://abc123.edge.captcha.awswaf.com/abc/jsapi.js"],
    ("captcha", "friendly_captcha"): ["/vendor/friendly-challenge/widget.min.js"],
}


def _signals():
    for table, entries in TABLES.items():
        for name, rxs in entries.items():
            for i, rx in enumerate(rxs):
                yield table, name, i, rx


SIGNALS = list(_signals())
IDS = [f"{t}:{n}:{i}" for t, n, i, _ in SIGNALS]


def _example(table: str, name: str, i: int) -> str:
    return EXAMPLES[(table, name)][i]


@pytest.fixture(autouse=True)
def _personal_data_categories_on(monkeypatch):
    """messaging_handles is a personal-data category: its table is tested
    with it on."""
    from config import settings
    monkeypatch.setattr(settings, "personal_data_categories", True)


def _found(table: str, html: str) -> set[str]:
    category, field, wrap = HOW[table]
    page = {"url": f"https://www.{DOMAIN}/", "timestamp": "20220601120000",
            "html": f"<html><body>{wrap(html)}</body></html>", "response_headers": None}
    return {str(item.get(field)) for item in extract_all([page], DOMAIN)[category]}


def _near_miss(rx, text: str) -> str:
    """*text* with every literal the signal cannot match without altered:
    the first letter or digit of each is replaced."""
    literals = prefilter.required_literals(unwrap(rx)) or ()
    out = text
    for literal in sorted(literals, key=len, reverse=True):
        i = next((k for k, c in enumerate(literal) if c.isalnum()), None)
        if i is None:
            continue
        swapped = literal[:i] + ("q" if literal[i].lower() != "q" else "w") + literal[i + 1:]
        out = re.sub(re.escape(literal), swapped.replace("\\", "\\\\"), out, flags=re.IGNORECASE)
    return out


# Signals with no literal long enough to alter (a two-letter prefix, a
# shape): their near miss is written by hand.
_HAND_MISSES = {
    # A Twilio SID with no Twilio word around it is an md5 with a prefix.
    ("api_keys", "Twilio", 0): "sid=AC" + token(32, HEX, "twilio"),
    # A middle segment one character short.
    ("api_keys", "Discord_Token", 0): "M" + token(23, BASE62, "dt1") + "." + token(5, BASE62, "dt2") + "." + token(27, BASE62, "dt3"),
    # A bot id two digits short.
    ("api_keys", "Telegram_Bot", 0): _d(7, "tg") + ":" + token(35, BASE62, "tg"),
    # Nine characters, not ten.
    ("trackers", "GA4", 0): "gtag('config','G-7KXQ2PLM3');",
    # A body one character short.
    ("api_keys", "Grafana", 0): "glsa_" + token(31, BASE62, "graf") + "_" + token(8, HEX, "graf"),
}


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

def test_every_table_signal_has_an_example():
    missing = [f"{t}:{n}" for t, entries in TABLES.items() for n, rxs in entries.items()
               if len(EXAMPLES.get((t, n), [])) != len(rxs)]
    extra = [f"{t}:{n}" for (t, n) in EXAMPLES if n not in TABLES.get(t, {})]
    assert not missing, f"entries added without one example per signal: {missing}"
    assert not extra, f"examples for entries that no longer exist: {extra}"


@pytest.mark.parametrize("table,name,i,rx", SIGNALS, ids=IDS)
def test_the_signal_matches_its_example(table, name, i, rx):
    assert rx.search(_example(table, name, i)), _example(table, name, i)


@pytest.mark.parametrize("table,name,i,rx", SIGNALS, ids=IDS)
def test_the_example_alone_gives_the_entry(table, name, i, rx):
    assert name in _found(table, _example(table, name, i))


@pytest.mark.parametrize("table,name,i,rx", SIGNALS, ids=IDS)
def test_a_near_miss_gives_nothing(table, name, i, rx):
    example = _example(table, name, i)
    miss = _HAND_MISSES.get((table, name, i)) or _near_miss(rx, example)
    if miss == example:
        pytest.fail(f"no literal to alter in {example!r}: add a hand-made near miss to _HAND_MISSES")
    if (table, name, i) not in _HAND_MISSES:
        assert not rx.search(miss), miss
    assert name not in _found(table, miss), miss


# ---------------------------------------------------------------------------
# Tables that are not regexes
# ---------------------------------------------------------------------------

HEADER_EXAMPLES = {
    ("x-served-by", "Fastly"): "cache-fra19156-FRA",
    ("x-amz-cf-id", "AWS CloudFront"): "abcDEF123==",
    ("x-cache", "AWS CloudFront"): "Hit from cloudfront",
    ("via", "AWS CloudFront"): "1.1 abc.cloudfront.net (CloudFront)",
    ("x-fastly-request-id", "Fastly"): "abc123",
    ("server", "OpenResty"): "openresty/1.19.3.1",
    ("via", "Varnish"): "1.1 varnish (Varnish/6.0)",
    ("x-nf-request-id", "Netlify"): "01HABCDEF0123456789",
    ("server", "AWS S3"): "AmazonS3",
    ("server", "GitHub Pages"): "GitHub.com",
    ("x-github-request-id", "GitHub Pages"): "A1B2:3C4D:5E6F:7A8B",
    ("x-akamai-transformed", "Akamai"): "9 - 0 pmb=mRUM,1",
    ("server", "Akamai"): "AkamaiGHost",
    ("server", "Cloudflare"): "cloudflare",
    ("cf-ray", "Cloudflare"): "7d1a2b3c4d5e6f70-CDG",
    ("server", "Vercel"): "Vercel",
    ("x-vercel-id", "Vercel"): "cdg1::abcde-1234",
    ("server", "Netlify"): "Netlify",
}


def test_every_header_signature_has_an_example():
    table = {(h, p) for h, _rx, p, _s in hosting._HEADER_HOSTING_SIGNATURES}
    assert table == set(HEADER_EXAMPLES)


@pytest.mark.parametrize("header,provider", sorted(HEADER_EXAMPLES), ids=lambda v: str(v))
def test_a_header_signature_names_its_provider(header, provider):
    found = [h["provider"] for h in hosting.detect_hosting("<html></html>", headers={header: HEADER_EXAMPLES[(header, provider)]})]
    assert provider in found
    # The same header with a value that names no one.
    if header not in ("x-amz-cf-id", "x-fastly-request-id", "x-akamai-transformed", "cf-ray", "x-vercel-id",
                      "x-nf-request-id", "x-github-request-id"):
        assert provider not in [h["provider"] for h in hosting.detect_hosting("<html></html>", headers={header: "Apache"})]


@pytest.mark.parametrize("meta,service", sorted(verification._VERIFICATION_TAGS.items()))
def test_every_verification_tag_is_read(meta, service):
    value = token(24, BASE62, meta)
    found = verification.extract_verification_tags(f'<meta name="{meta}" content="{value}">')
    assert [(t["service"], t["verification_id"]) for t in found] == [(service, value)]
    # A neighbouring meta name is not that service's tag.
    assert verification.extract_verification_tags(f'<meta name="{meta}-x" content="{value}">') == []


IFRAME_EXAMPLES = {
    "youtube.com": "https://www.youtube.com/embed/abc",
    "youtube-nocookie.com": "https://www.youtube-nocookie.com/embed/abc",
    "youtu.be": "https://youtu.be/abc",
    "vimeo.com": "https://player.vimeo.com/video/123",
    "google.com": "https://www.google.com/maps/embed?pb=x",
    "maps.google.com": "https://maps.google.com/maps?q=x",
    "docs.google.com": "https://docs.google.com/document/d/x/pub",
    "calendly.com": "https://calendly.com/acme/30min",
    "typeform.com": "https://acme.typeform.com/to/x",
    "hubspot.com": "https://meetings.hubspot.com/acme",
    "intercom.io": "https://app.intercom.io/x",
    "spotify.com": "https://open.spotify.com/embed/x",
    "soundcloud.com": "https://w.soundcloud.com/player/?url=x",
    "twitter.com": "https://twitter.com/acme/status/1",
    "platform.twitter.com": "https://platform.twitter.com/embed/x",
}


def test_every_iframe_service_has_an_example():
    assert {d for d, _s in iframe._SERVICE_MAP} == set(IFRAME_EXAMPLES)


@pytest.mark.parametrize("suffix,service", iframe._SERVICE_MAP)
def test_every_iframe_service_is_named(suffix, service):
    url = IFRAME_EXAMPLES[suffix]
    [found] = iframe.extract_iframe_sources(f'<iframe src="{url}"></iframe>')
    assert found["service"] == service
    host = url.split("/")[2]
    lookalike = url.replace(host, "not" + host.replace(".", "-") + ".example.net", 1)
    assert [f["service"] for f in iframe.extract_iframe_sources(f'<iframe src="{lookalike}"></iframe>')] != [service]


def _jwt(alg: str) -> str:
    def part(obj) -> str:
        return base64.urlsafe_b64encode(json.dumps(obj).encode()).decode().rstrip("=")
    return f"{part({'alg': alg, 'typ': 'JWT'})}.{part({'sub': 'user-42', 'iat': 1600000000})}.{token(43, BASE64URL, alg)}"


@pytest.mark.parametrize("alg", sorted(jwt_extract._JWT_VALID_ALG))
def test_every_jwt_algorithm_is_read(alg):
    found = jwt_extract.extract_jwts(f"<script>var t='{_jwt(alg)}';</script>", "https://www.example.fr/", "20220101000000")
    assert [j["alg"] for j in found] == [alg]


def test_an_unknown_jwt_algorithm_is_not_a_jwt():
    found = jwt_extract.extract_jwts(f"<script>var t='{_jwt('XX999')}';</script>", "https://www.example.fr/", "20220101000000")
    assert found == []
