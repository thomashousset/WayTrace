"""baas_configs: the project of a backend-as-a-service config."""
from __future__ import annotations

import pytest

from tests.category_cases import found, values


def test_a_firebase_config_block():
    page = ('<script>var firebaseConfig = {apiKey: "AIzaSyA1234567890abcdefghijklmnopqrstuv", authDomain: '
            '"acme-prod-1a2b3.firebaseapp.com", databaseURL: "https://acme-prod-1a2b3-default-rtdb.firebaseio.com", '
            'storageBucket: "acme-prod-1a2b3.appspot.com", messagingSenderId: "123456789012", '
            'appId: "1:123456789012:web:abcdef1234567890abcdef"};</script>')
    assert set(values("baas_configs", page)) == {
        "firebase_project:acme-prod-1a2b3", "firebase_app_id:1:123456789012:web:abcdef1234567890abcdef",
        "firebase_sender:123456789012"}


def test_supabase_and_cognito_pools_with_their_region():
    page = ('<script>createClient("https://abcdefghijklmnopqrst.supabase.co", k); Amplify.configure({'
            'aws_cognito_identity_pool_id:"eu-west-1:12345678-aaaa-bbbb-cccc-1234567890ab", '
            'aws_user_pools_id:"eu-west-1_AbCdEfGhI"})</script>')
    items = {i["value"]: i for i in found("baas_configs", page)}
    assert set(items) == {"supabase:abcdefghijklmnopqrst",
                          "cognito_identity_pool:eu-west-1:12345678-aaaa-bbbb-cccc-1234567890ab",
                          "cognito_user_pool:eu-west-1_AbCdEfGhI"}
    assert items["cognito_user_pool:eu-west-1_AbCdEfGhI"]["region"] == "eu-west-1"


@pytest.mark.parametrize("html,expected", [
    ("<script>Parse.initialize('aBcDeFgHiJkLmNoPqRsT1234');</script>", "parse:aBcDeFgHiJkLmNoPqRsT1234"),
    ("<script>var p = new Pusher('0123456789abcdef0123', {});</script>", "pusher:0123456789abcdef0123"),
    ("<script>var c = algoliasearch('ABCD123456', '0123456789abcdef0123456789abcdef');</script>", "algolia:ABCD123456"),
    ("<script>OneSignal.init({appId: '12345678-aaaa-bbbb-cccc-1234567890ab'});</script>",
     "onesignal:12345678-aaaa-bbbb-cccc-1234567890ab"),
])
def test_other_services(html, expected):
    assert values("baas_configs", html) == [expected]


@pytest.mark.parametrize("html", [
    "<script>var cfg = {appId: 'my-app'};</script>",
    "<p>see firebaseapp.com docs, region eu-west-1 only</p>",
    "<p>Supabase and Firebase are backends.</p>",
    "<script>var p = new Pusher(key);</script>",
    "<script>algoliasearch(appId, apiKey);</script>",
])
def test_no_project(html):
    assert values("baas_configs", html) == []


def test_the_onesignal_app_of_the_wordpress_plugin():
    page = "<script>var oneSignal_options = {}; oneSignal_options['appId'] = '12345678-aaaa-bbbb-cccc-1234567890ab';</script>"
    assert values("baas_configs", page) == ["onesignal:12345678-aaaa-bbbb-cccc-1234567890ab"]
