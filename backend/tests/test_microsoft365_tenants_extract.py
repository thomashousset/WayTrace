"""microsoft365_tenants: tenant names and ids, Power BI decoded."""
from __future__ import annotations

import base64
import json

import pytest

from tests.category_cases import values

GUID = "72f988bf-86f1-41af-91ab-2d7cd011db47"


def test_sign_in_url_onmicrosoft_and_sharepoint():
    page = (f'<a href="https://login.microsoftonline.com/{GUID}/oauth2/v2.0/authorize?client_id=x">s</a> '
            'contact: admin@acme.onmicrosoft.com <a href="https://acmecorp.sharepoint.com/sites/hr">sp</a>')
    assert set(values("microsoft365_tenants", page)) == {
        f"tenant_id:{GUID}", "onmicrosoft:acme", "sharepoint:acmecorp"}


def test_a_public_power_bi_report_gives_its_tenant():
    token = base64.b64encode(json.dumps({"k": "abcdef", "t": GUID, "c": 9}).encode()).decode().rstrip("=")
    assert values("microsoft365_tenants", f'<iframe src="https://app.powerbi.com/view?r={token}"></iframe>') == [
        f"tenant_id:{GUID}"]


@pytest.mark.parametrize("html,expected", [
    ('<a href="https://acme.b2clogin.com/acme.onmicrosoft.com/oauth2">b</a>', {"b2c:acme", "onmicrosoft:acme"}),
    ('<a href="https://outlook.office365.com/owa/calendar/RDV@acme.fr/bookings/">rdv</a>', {"bookings:rdv@acme.fr"}),
    (f"<script>var cfg = {{tenantId: '{GUID}'}};</script>", {f"tenant_id:{GUID}"}),
    ('<a href="https://login.microsoftonline.com/acme.fr/saml2">s</a>', {"tenant_domain:acme.fr"}),
    ('<a href="https://teams.microsoft.com/l/meetup-join/19%3ameeting_abc%40thread.v2/0?context=%7b%22Tid%22%3a%22'
     + GUID + '%22%7d">t</a>', {f"tenant_id:{GUID}"}),
])
def test_other_forms(html, expected):
    assert set(values("microsoft365_tenants", html)) == expected


@pytest.mark.parametrize("html", [
    "login.microsoftonline.com/common/oauth2 onmicrosoft.com sharepoint.com",
    '<a href="https://login.microsoftonline.com/organizations/oauth2/v2.0/authorize">x</a>',
    "<p>Microsoft 365 et SharePoint sont des services.</p>",
    '<iframe src="https://app.powerbi.com/view?r=eyJub3RhbnlvbmUiOiJ4eHh4eHh4eHh4In0"></iframe>',
    "<p>tenant_id: unknown</p>",
    # The tenants of Microsoft's documentation, and the null id.
    '<a href="https://contoso.sharepoint.com/sites/x">x</a> contoso.onmicrosoft.com yourtenant.onmicrosoft.com',
    '<a href="https://login.microsoftonline.com/contoso.onmicrosoft.com/oauth2">x</a>',
    "<script>var cfg = {tenantId: '00000000-0000-0000-0000-000000000000'};</script>",
])
def test_no_tenant(html):
    assert values("microsoft365_tenants", html) == []
