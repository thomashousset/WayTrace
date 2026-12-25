"""invite_links: workspace, group and meeting invitations."""
from __future__ import annotations

import pytest

from tests.category_cases import found, values


def test_slack_and_private_telegram():
    page = ('<a href="https://join.slack.com/t/acme-community/shared_invite/zt-1abcde-XyZ123abcDEF456ghiJKL">s</a>'
            '<a href="https://t.me/joinchat/AAAAAEabcdefGHIJKLmnop">t</a><a href="https://t.me/+AbCdEfGhIjKlMnOp">t2</a>')
    items = {i["value"]: i for i in found("invite_links", page)}
    assert set(items) == {"slack:acme-community/shared_invite/zt-1abcde-XyZ123abcDEF456ghiJKL",
                          "telegram_private:AAAAAEabcdefGHIJKLmnop", "telegram_private:AbCdEfGhIjKlMnOp"}
    assert items["slack:acme-community/shared_invite/zt-1abcde-XyZ123abcDEF456ghiJKL"]["workspace"] == "acme-community"


def test_whatsapp_zoom_with_its_password_never_kept_and_meet():
    page = ('<a href="https://chat.whatsapp.com/Abc123Def456Ghi789Jkl0">w</a>'
            '<a href="https://acme.zoom.us/j/91234567890?pwd=QWxhZGRpbjpPcGVuU2VzYW1l">z</a>'
            '<a href="https://meet.google.com/abc-defg-hij">m</a>')
    items = {i["value"]: i for i in found("invite_links", page)}
    assert set(items) == {"whatsapp_group:Abc123Def456Ghi789Jkl0", "zoom:acme.zoom.us/j/91234567890",
                          "google_meet:abc-defg-hij"}
    assert items["zoom:acme.zoom.us/j/91234567890"]["has_password"] is True
    assert "QWxhZGRpbjpPcGVuU2VzYW1l" not in str(items)


def test_teams_carries_its_tenant():
    guid = "72f988bf-86f1-41af-91ab-2d7cd011db47"
    item, = found("invite_links", '<a href="https://teams.microsoft.com/l/meetup-join/19%3ameeting_x%40thread.v2/0'
                                  f'?context=%7b%22Tid%22%3a%22{guid}%22%7d">t</a>')
    assert item["tenant_id"] == guid


@pytest.mark.parametrize("html", [
    '<a href="https://t.me/acme_official">channel</a>',
    '<a href="https://zoom.us/pricing">p</a>',
    '<a href="https://t.me/+33612345678">phone</a>',
    '<a href="https://join.slack.com/">slack</a>',
    '<a href="https://meet.google.com/">meet</a>',
])
def test_public_channels_service_pages_and_numbers_are_no_invitation(html):
    assert values("invite_links", html) == []
