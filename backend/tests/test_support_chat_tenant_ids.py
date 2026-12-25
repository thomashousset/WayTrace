"""A chat widget's tenant id is the one of that widget.

The id was the first match of a generic pattern anywhere in the page:
FB.init({app_id}) gave Intercom a Facebook id, a "license" key of any
config gave LiveChat its id, a CSRF "token" gave Freshchat its, a link to
Slack's Zendesk help centre gave the target the tenant "slack". And only
the first id was kept.
"""
from __future__ import annotations

import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from services.extractor import extract_all  # noqa: E402


def _chat(html: str, domain: str = "acme.fr") -> list[tuple[str, str]]:
    page = {"url": f"https://www.{domain}/", "timestamp": "20220601120000", "html": html, "response_headers": None}
    return sorted((c["vendor"], c["tenant_id"]) for c in extract_all([page], domain)["support_chat"])


@pytest.mark.parametrize("html,expected", [
    ('<script>FB.init({app_id: "fbapp1234"}); window.intercomSettings = {app_id: "abc12345"};</script>',
     [("intercom", "abc12345")]),
    ('<script>window.intercomSettings = {api_base: "x", app_id: "aaaa1111"}; '
     'Intercom("boot", {app_id: "bbbb2222"});</script>',
     [("intercom", "aaaa1111"), ("intercom", "bbbb2222")]),
    ('<script src="https://widget.intercom.io/widget/xyz98765"></script>', [("intercom", "xyz98765")]),
    ('<script>var cfg = {license: "12345678"}; window.__lc = {license: 87654321};</script>'
     '<script src="https://cdn.livechatinc.com/tracking.js"></script>', [("livechat", "87654321")]),
    ('<script>window.__lc = window.__lc || {}; window.__lc.license = 11223344;</script>'
     '<script src="https://cdn.livechatinc.com/tracking.js"></script>', [("livechat", "11223344")]),
    ('<script src="https://wchat.freshchat.com/js/widget.js"></script><script>csrf = {token: '
     '"01234567-89ab-cdef-0123-456789abcdef"}; window.fcWidget.init({token: '
     '"fedcba98-7654-3210-fedc-ba9876543210", host: "https://wchat.freshchat.com"});</script>',
     [("freshchat", "fedcba98-7654-3210-fedc-ba9876543210")]),
    ('<script src="https://static.zdassets.com/ekr/snippet.js?key=0123abcd-0000-4000-8000-0123456789ab"></script>',
     [("zendesk", "0123abcd-0000-4000-8000-0123456789ab")]),
    ('<a href="https://acme.zendesk.com/hc/fr">Aide</a>', [("zendesk", "acme")]),
])
def test_the_tenant_id_is_the_widgets(html, expected):
    assert _chat(html) == expected


@pytest.mark.parametrize("html", [
    '<a href="https://slack.zendesk.com/hc/en-us/articles/1">Slack help</a>',
    '<a href="https://support.zendesk.com/hc/en-us">Zendesk help</a>',
    '<script>var cfg = {license: "12345678"};</script>',
    '<script>FB.init({app_id: "fbapp1234"});</script>',
])
def test_no_widget_no_tenant(html):
    assert _chat(html) == []
