"""Key families added to api_keys, each with its guard.

Every family is anchored on a fixed vendor prefix and an exact or minimum
length, and goes through plausible_secret (templates refused). The table
test (test_extractor_tables) gives each one a positive and a near miss;
this file holds the cases that need more than a prefix: tiers, context,
and the shape false positives the audit found (EXT-06, EXT-08).
"""
from __future__ import annotations

import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from services.extractor import extract_all  # noqa: E402
from tests.fake_secrets import BASE62, HEX, token  # noqa: E402


def _keys(html: str) -> list[tuple[str, str]]:
    page = {"url": "https://www.example.fr/", "timestamp": "20220101000000", "html": html, "response_headers": None}
    return [(k["type"], k["tier"]) for k in extract_all([page], "example.fr")["api_keys"]]


@pytest.mark.parametrize("html,expected", [
    # Sentry: the DSN of a self-hosted server, the legacy one with its secret.
    (f'<script>Sentry.init({{dsn:"https://{token(32, HEX, "s1")}@sentry.acme-corp.fr/42"}})</script>',
     [("Sentry_DSN", "public")]),
    (f'<script>Raven.config("https://{token(32, HEX, "s2")}:{token(32, HEX, "s3")}@app.getsentry.com/1234")</script>',
     [("Sentry_DSN", "secret")]),
    # New Relic: the browser key is public, the user key secret.
    ("<script>NREUM.info={licenseKey:'NRJS-" + token(19, HEX, "nrjs") + "'}</script>", [("NewRelic", "public")]),
    ("<pre>NEW_RELIC_API_KEY=NRAK-" + token(27, "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789", "nrak") + "</pre>",
     [("NewRelic", "secret")]),
    # Mapbox: pk. is public, sk. is a secret.
    ("<script>mapboxgl.accessToken='sk.eyJ" + token(30, BASE62, "m1") + "." + token(30, BASE62, "m2") + "'</script>",
     [("Mapbox_Secret", "secret")]),
    # Notion's 2024 format.
    ("<pre>NOTION_TOKEN=ntn_" + token(46, BASE62, "ntn") + "</pre>", [("Notion", "secret")]),
    # Slack refresh token.
    ("<pre>xox" + "e.xoxp-1-" + token(140, BASE62, "xoxe") + "</pre>", [("Slack_Token", "secret")]),
    # Mailgun with its vendor word.
    ("<pre>MAILGUN_API_KEY=key-" + token(32, BASE62, "mg") + "</pre>", [("Mailgun", "secret")]),
])
def test_the_family_and_its_tier(html, expected):
    assert _keys(html) == expected


@pytest.mark.parametrize("html", [
    # Shapes the audit found in pages (EXT-08).
    '<li id="key-' + '5d41402abc4b2a76b9719d911017c592">x</li>',
    '<div class="glrt-container-wrapper-primary-layout">x</div>',
    "<script>var secret_" + "santaParticipantsRegistrationFormHandlerV2x = 1;</script>",
    "<p>Tokens start with xoxb-1234-5678-abcd</p>",
    # A Square-shaped Facebook token is longer than 64 characters.
    "<pre>EAAA" + token(120, BASE62, "fb") + "</pre>",
    # Mailchimp needs its data centre.
    "<pre>" + token(32, HEX, "mc") + "-eu1</pre>",
    # PyPI tokens carry the pypi.org macaroon header.
    "<pre>pypi-" + token(80, BASE62, "nopypi") + "</pre>",
    # A Vault token is longer than this.
    "<p>hvs.short-token</p>",
])
def test_shapes_that_are_not_keys(html):
    assert _keys(html) == []
