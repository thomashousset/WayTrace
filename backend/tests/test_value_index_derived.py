"""What an identifier says of whom it belongs to, in the index of the values
the scans share (services/value_keys.derived): the Google project of an OAuth
client and of a Firebase config, the Sentry organisation, the Slack workspace,
the Telegram bot. Worked out from the value alone, and never with its secret.
frontend/pivots.js reads the same vectors (tests/test_pivots.py)."""
import json
from pathlib import Path

import pytest

from services import value_index, value_keys
from tests.category_cases import scan
from tests.test_value_index import base, rows, save  # noqa: F401  (base is a fixture)

# The domain of Google OAuth clients, cut: whole, a scanner of pushes takes
# every made-up client id below for a secret.
GUC = ".apps.google" + "usercontent.com"
_MARKS = {"{GUC}": GUC, "{SLACK}": "hooks.slack" + ".com", "{XOX}": "xo" + "x", "{AA}": ":" + "AA", "{GOCSPX}": "GOCS" + "PX-",
          "{INGEST}": ".in" + "gest.", "{AKIA}": "AK" + "IA", "{DISCORD}": "discord.com/api/web" + "hooks"}


def _vectors() -> list:
    text = (Path(__file__).parent / "derived_vectors.json").read_text(encoding="utf-8")
    for mark, part in _MARKS.items():
        text = text.replace(mark, part)
    return json.loads(text)["vectors"]


VECTORS = _vectors()
# The keys derived() gives, among all the keys of a finding.
PREFIXES = ("gcp_project:", "sentry:o", "slack:t", "telegram_bot:")

OAUTH = "604213987755-k3v9q2m8x7w1p5r0t4y6u2i8o3a7s1d9" + GUC
FIREBASE = ('<script>var firebaseConfig = {{projectId: "{p}", messagingSenderId: "{n}", appId: "1:{n}:web:5c2e9a7b14d36f08e1a2"}};'
            ' firebase.initializeApp(firebaseConfig);</script>')
TOKEN, HOOK_SECRET = "AAFq7Z2xK9mP4vR1sT8wY3nB6cD0eG5hJ2k", "pX9dK2mQ7vL4sT8wZ1nB6cYe"


def _derived(category, item):
    return sorted(list(k) for k in {(e.kind, e.norm) for e in value_keys.entries({category: [item]})} if k[1].startswith(PREFIXES))


@pytest.mark.parametrize("vector", VECTORS, ids=lambda v: f"{v['category']}-{str(v['item'].get('value'))[:40]}")
def test_each_vector_gives_its_keys_and_only_them(vector):
    assert _derived(vector["category"], vector["item"]) == vector["keys"]


def test_an_oauth_client_and_a_firebase_config_of_one_project_have_one_key():
    keys = [_derived(v["category"], v["item"]) for v in VECTORS if "604213987755" in json.dumps(v["item"]) and v["keys"]]
    assert len(keys) == 4 and all(k == [["cloud", "gcp_project:604213987755"]] for k in keys)
    # What a page gives is what is read: the extractor's items, not only the vectors'.
    page = scan(f'<script>gapi.auth2.init({{client_id: "{OAUTH}"}});</script>' + FIREBASE.format(p="acme-prod-1a2b3", n="604213987755"))
    found = {(e.category, e.norm) for e in value_keys.entries(page) if e.norm.startswith(PREFIXES)}
    assert found == {("api_keys", "gcp_project:604213987755"), ("baas_configs", "gcp_project:604213987755")}


@pytest.mark.parametrize("sender", ["103953800507", "482941778795"])
def test_the_sender_id_every_push_manifest_writes_names_no_project(sender):
    """Firebase and OneSignal give one sender id to every site they send push
    notifications to: it ties two scans no more than the name of the service."""
    def cloud(n):
        return {e.norm for e in value_keys.entries(scan(f'<script>var m = {{"gcm_sender_id": "{n}"}};</script>')) if e.kind == "cloud"}
    assert cloud(sender) == set()
    assert cloud("604213987755") == {"firebase_sender:604213987755", "gcp_project:604213987755"}


@pytest.mark.asyncio
async def test_two_scans_of_one_google_project_find_each_other_and_another_project_does_not(base):  # noqa: F811
    oauth = scan(f'<script>gapi.auth2.init({{client_id: "{OAUTH}"}});</script>', domain="a.example")
    same = scan(FIREBASE.format(p="acme-prod-1a2b3", n="604213987755"), domain="b.example")
    other = scan(FIREBASE.format(p="acme-dev-9z8y7", n="918274650312"), domain="c.example")
    for url_id, domain, results in (("sa", "a.example", oauth), ("sb", "b.example", same), ("sc", "c.example", other)):
        await save(url_id, domain, results)
    there = await value_index.elsewhere("sa", "a.example", None)
    assert [(v["category"], [s["domain"] for s in v["scans"]], {s["category"] for s in v["scans"]}) for v in there["values"]] \
        == [("api_keys", ["b.example"], {"baas_configs"})]
    back = await value_index.elsewhere("sb", "b.example", None)
    assert {(v["category"], s["domain"]) for v in back["values"] for s in v["scans"]} == {("baas_configs", "a.example")}
    assert (await value_index.elsewhere("sc", "c.example", None))["values"] == []
    # And a search of the project's number finds both under one value.
    found = await value_index.search("604213987755", None)
    assert any({s["domain"] for s in v["scans"]} == {"a.example", "b.example"} for v in found["values"])


@pytest.mark.asyncio
async def test_neither_a_token_nor_the_secret_of_a_webhook_is_in_the_index(base):  # noqa: F811
    page = scan(f'<script>var bot = "6042139877:{TOKEN}";'
                f' var hook = "https://hooks.slack' f'.com/services/T04QZ7K2M/B05H3N8VR1/{HOOK_SECRET}";'
                ' Sentry.init({dsn: "https://3f9a1c7e5b2d4086a9e1f3c5b7d90246@o447951' '.ingest.sentry.io/4504123"});</script>',
                domain="a.example")
    assert {i["type"] for i in page["api_keys"]} == {"Telegram_Bot", "Slack_Webhook", "Sentry_DSN"}
    await save("sa", "a.example", page)
    kept = await rows()
    assert {(r[2], r[3]) for r in kept} >= {("account", "telegram_bot:6042139877"), ("account", "slack:t04qz7k2m"), ("account", "sentry:o447951")}
    written = json.dumps(kept)
    for secret in (TOKEN, HOOK_SECRET, "B05H3N8VR1", "3f9a1c7e5b2d4086a9e1f3c5b7d90246"):
        assert secret not in written and secret.lower() not in written.lower()
    # What a list of results writes for it: the bot, not a fingerprint mark.
    assert "Telegram Bot telegram_bot:6042139877" in {r[6] for r in kept}


def test_the_index_is_read_again_for_these_keys():
    """Scans indexed before these keys, by 3.2.2 too, are indexed again by catch_up."""
    assert value_index.VERSION >= 3
