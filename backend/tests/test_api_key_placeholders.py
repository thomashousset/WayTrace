"""A key written as a template is not a leaked key.

Documentation shows the format of a key and fills it with nothing:
sk_live_xxxxxxxx..., AKIA0000000000000000, YOUR_API_KEY_HERE. Pages that
copied a tutorial carried them, and each one ranked as "secret API key(s)
exposed". Every guard here has its negative case and the positive case next
to it that must still pass: random keys of the same shape. All keys are
made up (tests/fake_secrets.py).
"""
from __future__ import annotations

import os
import random
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from services.extractor import compute_highlights, extract_all  # noqa: E402
from services.extractor.extract import plausible_secret  # noqa: E402
from tests.fake_secrets import BASE62, BASE64URL, HEX, UPPER_ALNUM, token  # noqa: E402

DOMAIN = "example.fr"


def _keys(html: str) -> list[dict]:
    page = {"url": f"https://www.{DOMAIN}/doc", "timestamp": "20220115000000",
            "html": html, "response_headers": None}
    return extract_all([page], DOMAIN)["api_keys"]


# (type, a real-looking key) for each type of the table, built at run time.
REAL_SHAPED = [
    ("AWS", "AKIA" + token(16, UPPER_ALNUM, "aws")),
    ("Google_API", "AIza" + token(35, BASE64URL, "google")),
    ("Stripe", "sk_" + "live_" + token(24, BASE62, "stripe")),
    ("Mailgun", "mailgun_api_key=key-" + token(32, BASE62, "mailgun")),
    ("SendGrid", "SG." + token(22, BASE64URL, "sg1") + "." + token(43, BASE64URL, "sg2")),
    ("Slack_Token", "xox" + "b-" + token(11, "0123456789", "s1") + "-" + token(12, "0123456789", "s2")
     + "-" + token(24, BASE62, "slack")),
    ("GitHub", "gh" + "p_" + token(36, BASE62, "github")),
    ("OpenAI", "sk-" + "proj-" + token(48, BASE62, "openai")),
    ("GitLab", "glp" + "at-" + token(20, BASE62, "gitlab")),
    ("HuggingFace", "hf" + "_" + token(34, BASE62, "hf")),
    ("Supabase", "sb" + "p_" + token(40, HEX, "supabase")),
    ("DigitalOcean", "do" + "p_v1_" + token(64, HEX, "do")),
    ("Shopify", "shp" + "at_" + token(32, HEX, "shopify")),
    ("npm", "np" + "m_" + token(36, BASE62, "npm")),
]


@pytest.mark.parametrize("key_type,key", REAL_SHAPED, ids=[t for t, _ in REAL_SHAPED])
def test_a_random_key_of_each_shape_is_still_found(key_type, key):
    assert [k["type"] for k in _keys(f"<script>var k = '{key}';</script>")] == [key_type]


_X = "x"
PLACEHOLDERS = [
    "STRIPE_KEY=sk_" + "live_" + _X * 24,
    "AKIA" + "X" * 16,
    "AKIA" + "0" * 16,
    "gh" + "p_" + _X * 36,
    "sk-" + "proj-YOUR_API_KEY_HERE_REPLACE_ME",
    "SG." + _X * 22 + "." + _X * 43,
    "sk_" + "live_" + "1234567890abcdefghijklmn",
    "AIza" + "SyYOUR_API_KEY_" + "b" * 20,
    "sk_" + "live_" + "<your-secret-key-goes-here>",
    "np" + "m_" + "REPLACEME" + "a1b2c3d4e5f6a7b8c9d0e1f2a3b4c5d6e",
    "gh" + "p_" + "A" * 36,
    "sk_" + "live_" + "a" * 30,
    "hooks.slack.com/services/T" + "X" * 8 + "/B" + "X" * 8 + "/" + "X" * 24,
    "hf" + "_" + "abcdefghijklmnopqrstuvwxyz0123456789",
    "key-" + "0" * 32,
    "do" + "p_v1_" + "ab" * 32,
]


@pytest.mark.parametrize("text", PLACEHOLDERS)
def test_a_template_key_is_not_reported(text):
    assert _keys(f"<pre>{text}</pre>") == []


def test_a_vendor_documentation_key_is_not_reported():
    """Stripe's own published test key, quoted by countless tutorials. Held
    in the extractor as a digest, so it is assembled here from pieces."""
    docs_key = "sk_" + "test_" + "4eC39HqLyjWD" + "arjtT1zdp7dc"
    assert _keys(f"<code>{docs_key}</code>") == []


@pytest.mark.parametrize("alphabet,length", [
    (HEX, 32), (HEX, 40), (HEX, 64), (UPPER_ALNUM, 16), (BASE62, 24),
    (BASE62, 32), (BASE62, 36), (BASE62, 40), (BASE62, 48), (BASE64URL, 35),
])
def test_random_keys_pass_the_guard(alphabet, length):
    """The floors must sit under what generated keys reach: 4000 draws per
    shape, none may be refused."""
    rng = random.Random(f"plausible-{length}-{len(alphabet)}")
    refused = [body for body in ("".join(rng.choice(alphabet) for _ in range(length)) for _ in range(4000))
               if not plausible_secret("tok_" + body)]
    assert refused == []


def test_stripe_test_mode_key_is_a_lead_not_a_leak():
    key = "sk_" + "test_" + token(24, BASE62, "stripe-test")
    page = {"url": f"https://www.{DOMAIN}/", "timestamp": "20220115000000",
            "html": f"<script>var k='{key}';</script>", "response_headers": None}
    results = extract_all([page], DOMAIN)
    assert [(k["type"], k["tier"]) for k in results["api_keys"]] == [("Stripe", "test")]
    levels = [(h["severity"], h.get("values")) for h in compute_highlights(results, DOMAIN)
              if h["category"].startswith("api_keys")]
    assert levels == [("PIVOT", [key])]


def test_a_live_secret_next_to_a_test_one_keeps_its_leak():
    live = "sk_" + "live_" + token(24, BASE62, "live")
    test = "rk_" + "test_" + token(24, BASE62, "rtest")
    page = {"url": f"https://www.{DOMAIN}/", "timestamp": "20220115000000",
            "html": f"<script>var a='{live}', b='{test}';</script>", "response_headers": None}
    results = extract_all([page], DOMAIN)
    levels = {h["severity"]: h.get("values") for h in compute_highlights(results, DOMAIN)
              if h["category"] == "api_keys"}
    assert levels == {"LEAK": [live], "PIVOT": [test]}
