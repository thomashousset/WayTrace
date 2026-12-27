"""microsoft365_tenants: the Microsoft 365 / Entra ID tenant of an organisation.

The tenant name (``acme.onmicrosoft.com``) and its id are where an audit of an
organisation's Microsoft 365 starts. They show in SharePoint links, sign-in
URLs, Teams invitations, Bookings pages and public Power BI reports, frequent
on public bodies' sites: the ``r=`` parameter of ``app.powerbi.com/view`` is
base64 JSON whose ``t`` is the tenant id. ``common``, ``organizations`` and
``consumers`` name no tenant and do not match. A link to a partner's
SharePoint is the partner's: the page it came from is kept with it.
"""
from __future__ import annotations

import base64
import binascii
import json
import re
from urllib.parse import unquote

from .helpers import first_group, update_entity
from .registry import KEY, CategorySpec, Rule

_GUID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
TABLE: dict[str, tuple[re.Pattern, ...]] = {
    "onmicrosoft": (re.compile(r"(?<![A-Za-z0-9.\-])([a-z0-9][a-z0-9\-]{1,26})\.(?:mail\.)?onmicrosoft\.com\b", re.I),),
    "sharepoint": (re.compile(r"(?<![A-Za-z0-9.\-])([a-z0-9]{2,41})(?:-my|-admin)?\.sharepoint\.com\b", re.I),),
    "tenant_id": (
        re.compile(r"(?:login\.(?:microsoftonline|windows)\.(?:com|net)|sts\.windows\.net)/(" + _GUID + r")/", re.I),
        re.compile(r"(?:tenantId|tenant_id|[\"']tenant[\"'])\s{0,3}[=:]\s{0,3}[\"']?(" + _GUID + r")", re.I),
        re.compile(r"teams\.microsoft\.com/l/(?:meetup-join|team|channel)/[^\s\"'<>]{10,600}?"
                   r"(?:tenantId=|Tid%22%3a%22|Tid%2522%253a%2522)(" + _GUID + r")", re.I),
    ),
    "tenant_domain": (re.compile(
        r"login\.(?:microsoftonline|windows)\.(?:com|net)/((?!common/|organizations/|consumers/)[a-z0-9\-]{1,63}"
        r"(?:\.[a-z0-9\-]{1,63}){1,5})/", re.I),),
    "b2c": (re.compile(r"(?<![A-Za-z0-9.\-])([a-z0-9]{2,40})\.b2clogin\.com/", re.I),),
    "bookings": (re.compile(r"outlook\.office365\.com/owa/calendar/([^@/\s\"'<>]{1,80}@[a-z0-9.\-]{1,200}\.[a-z]{2,24})"
                            r"/bookings", re.I),),
}
# The tenants of Microsoft's documentation and of tutorials, nobody's.
_EXAMPLES = frozenset("""
    contoso fabrikam northwind woodgrove adatum litware tailspintoys wingtiptoys adventureworks
    tenant tenantname yourtenant your-tenant mytenant yourcompany yourdomain
""".split())
_POWERBI_RE = re.compile(r"app\.powerbi\.com/view\?r=(eyJ[A-Za-z0-9_\-=%]{20,600})")
_GUID_RE = re.compile(_GUID)


def _powerbi_tenant(token: str) -> str:
    raw = unquote(token)
    try:
        data = json.loads(base64.b64decode(raw + "=" * (-len(raw) % 4), altchars=b"-_"))
    except (ValueError, binascii.Error, UnicodeDecodeError):
        return ""
    tenant = data.get("t") if isinstance(data, dict) else None
    return tenant.lower() if isinstance(tenant, str) and _GUID_RE.fullmatch(tenant.lower()) else ""


def _record(ctx, kind: str, ident: str) -> None:
    ident = ident.lower()
    # A name of an example, or the null id 00000000-0000-...
    if (len(set(ident.replace("-", ""))) <= 2 if kind == "tenant_id"
            else ident.rpartition("@")[2].split(".")[0] in _EXAMPLES):
        return
    info = {"value": f"{kind}:{ident}", "kind": kind}
    info["tenant_id" if kind == "tenant_id" else "tenant_name"] = ident
    update_entity(ctx.accum["microsoft365_tenants"], info["value"], ctx.month, info)


def extract_microsoft365_tenants(ctx) -> None:
    text = ctx.raw_text
    for kind, patterns in TABLE.items():
        for pattern in patterns:
            for m in pattern.finditer(text):
                _record(ctx, kind, first_group(m))
    for m in _POWERBI_RE.finditer(text):
        tenant = _powerbi_tenant(m.group(1))
        if tenant:
            _record(ctx, "tenant_id", tenant)


CATEGORY = CategorySpec(
    name="microsoft365_tenants", level="PIVOT", group="identity",
    label={"en": "Microsoft 365 tenants", "fr": "Comptes Microsoft 365"},
    description={
        "en": "Microsoft 365 / Entra ID tenants: the onmicrosoft.com name, the tenant ID (sign-in URLs, Teams "
              "invitations, public Power BI reports), SharePoint, B2C and Bookings names.",
        "fr": "Locataires Microsoft 365 / Entra ID : le nom onmicrosoft.com, l'identifiant de locataire (URL de "
              "connexion, invitations Teams, rapports Power BI publics), les noms SharePoint, B2C et Bookings.",
    },
    fields=(("value", KEY), ("kind", "")),
    value=("value",),
    extract=extract_microsoft365_tenants,
    rules=(
        Rule("PIVOT", "{count} tenant identifier(s) of Microsoft 365",
             "The tenant name and id open the organisation's Microsoft 365: sign-in realm, SharePoint, Teams",
             key="pivot.microsoft365_tenants"),
    ),
    other_fields="`tenant_name`, `tenant_id`",
)
