"""A private key published in a page is the worst thing a page can hold.

A PEM private key was found by no category; a PGP PRIVATE KEY BLOCK was
listed with the fingerprints as "PGP material", one level below a leak; and
the identifier of a PGP block was the first characters of its armor, the same
for every key one tool exported. All key material here is random bytes.
"""
from __future__ import annotations

import json
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from services.extractor import compute_highlights, extract_all  # noqa: E402
from tests import fake_secrets  # noqa: E402

DOMAIN = "example.fr"


def _scan(html: str) -> dict:
    page = {"url": f"https://www.{DOMAIN}/page", "timestamp": "20200115000000",
            "html": html, "response_headers": None}
    return extract_all([page], DOMAIN)


def _levels(results: dict, category: str) -> list[tuple[str, list]]:
    return [(h["severity"], h.get("values")) for h in compute_highlights(results, DOMAIN)
            if h["category"] == category]


# ---------------------------------------------------------------------------
# PEM private keys
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("label", [
    "RSA PRIVATE KEY", "EC PRIVATE KEY", "DSA PRIVATE KEY",
    "OPENSSH PRIVATE KEY", "PRIVATE KEY", "ENCRYPTED PRIVATE KEY",
])
def test_pem_private_key_is_a_secret_key(label):
    block = fake_secrets.pem_block(label, seed=label)
    results = _scan(f"<pre>{block}</pre>")
    keys = results["api_keys"]
    assert [(k["type"], k["tier"]) for k in keys] == [("PEM_Private_Key", "secret")]
    assert keys[0]["value"].startswith(label + " (sha256:")
    assert keys[0]["encrypted"] is (label == "ENCRYPTED PRIVATE KEY")
    assert _levels(results, "api_keys") == [("LEAK", [keys[0]["value"]])]


def test_the_key_itself_is_never_stored():
    block = fake_secrets.pem_block("RSA PRIVATE KEY", seed="stored")
    body_lines = block.splitlines()[1:-1]
    dumped = json.dumps(_scan(f"<pre>{block}</pre>"))
    for line in body_lines:
        assert line not in dumped
        assert line[:24] not in dumped


@pytest.mark.parametrize("render", [
    # One block, written four ways: as text, with <br>, as a JSON string
    # (service-account file), and with Windows line ends.
    lambda b: f"<pre>{b}</pre>",
    lambda b: "<p>" + b.replace("\n", "<br />\n") + "</p>",
    lambda b: '<script>var sa = {"private_key": "' + b.replace("\n", "\\n") + '\\n"};</script>',
    lambda b: "<textarea>" + b.replace("\n", "\r\n") + "</textarea>",
])
def test_the_same_key_has_the_same_fingerprint_however_the_page_wraps_it(render):
    block = fake_secrets.pem_block("PRIVATE KEY", seed="wrapped")
    reference = _scan(f"<pre>{block}</pre>")["api_keys"][0]["fingerprint"]
    keys = _scan(render(block))["api_keys"]
    assert [k["fingerprint"] for k in keys] == [reference]


def test_an_encrypted_legacy_key_says_so():
    block = fake_secrets.pem_block(
        "RSA PRIVATE KEY", seed="enc",
        headers=("Proc-Type: 4,ENCRYPTED", "DEK-Info: AES-128-CBC,0123456789ABCDEF0123456789ABCDEF"))
    keys = _scan(f"<pre>{block}</pre>")["api_keys"]
    assert [(k["type"], k["encrypted"]) for k in keys] == [("PEM_Private_Key", True)]


def test_two_keys_are_two_findings_and_one_key_twice_is_one():
    one = fake_secrets.pem_block("RSA PRIVATE KEY", seed="one")
    two = fake_secrets.pem_block("RSA PRIVATE KEY", seed="two")
    keys = _scan(f"<pre>{one}</pre><pre>{two}</pre><pre>{one}</pre>")["api_keys"]
    assert len(keys) == 2
    assert [k["occurrences"] for k in keys] == [1, 1]          # captures, not blocks


_D = "-" * 5


@pytest.mark.parametrize("html", [
    # The header quoted by a tutorial, with no key under it.
    f"<p>Your file must start with <code>{_D}BEGIN RSA PRIVATE KEY{_D}</code>.</p>",
    f"<pre>{_D}BEGIN RSA PRIVATE KEY{_D}\n...\n{_D}END RSA PRIVATE KEY{_D}</pre>",
    f"<pre>{_D}BEGIN PRIVATE KEY{_D}\n{'X' * 64}\n{'X' * 64}\n{_D}END PRIVATE KEY{_D}</pre>",
    f"<pre>{_D}BEGIN RSA PRIVATE KEY{_D}\n(paste your key here, 1600 characters or so, keep it secret, never commit it)\n"
    f"{_D}END RSA PRIVATE KEY{_D}</pre>",
    # A BEGIN line that is never closed.
    f"<pre>{_D}BEGIN RSA PRIVATE KEY{_D}\n" + fake_secrets.pem_block("X", seed="open").split("\n", 1)[1].rsplit("\n", 1)[0] + "</pre>",
    # Public material is not a secret.
    f"<pre>{fake_secrets.pem_block('PUBLIC KEY', seed='pub')}</pre>",
    f"<pre>{fake_secrets.pem_block('CERTIFICATE', seed='cert')}</pre>",
    f"<pre>{fake_secrets.pem_block('RSA PUBLIC KEY', seed='rsapub')}</pre>",
    f"<pre>{fake_secrets.pem_block('CERTIFICATE REQUEST', seed='csr')}</pre>",
])
def test_what_is_not_a_private_key(html):
    assert _scan(html)["api_keys"] == []


def test_a_real_block_after_an_unclosed_one_is_still_found():
    opened = f"<p>{_D}BEGIN RSA PRIVATE KEY{_D} is the first line.</p>"
    block = fake_secrets.pem_block("RSA PRIVATE KEY", seed="after")
    keys = _scan(opened + f"<pre>{block}</pre>")["api_keys"]
    assert len(keys) == 1


# ---------------------------------------------------------------------------
# PGP blocks
# ---------------------------------------------------------------------------

def test_pgp_private_block_is_a_leak_not_a_lead():
    block = fake_secrets.pgp_block("PRIVATE", seed="priv")
    results = _scan(f"<pre>{block}</pre>")
    keys = results["pgp_keys"]
    assert [(k["kind"], k["armor"]) for k in keys] == [("block", "private")]
    assert keys[0]["identifier"].startswith("sha256:")
    assert _levels(results, "pgp_keys") == [("LEAK", [keys[0]["identifier"]])]
    # A private block is a PGP finding only: not counted twice as a PEM key.
    assert results["api_keys"] == []


def test_pgp_public_block_stays_a_lead():
    block = fake_secrets.pgp_block("PUBLIC", seed="pub")
    results = _scan(f"<pre>{block}</pre>")
    assert [level for level, _ in _levels(results, "pgp_keys")] == ["PIVOT"]


def test_private_and_public_material_get_their_own_level():
    results = _scan(f"<pre>{fake_secrets.pgp_block('PRIVATE', seed='a')}</pre>"
                    f"<pre>{fake_secrets.pgp_block('PUBLIC', seed='b')}</pre>")
    levels = dict(_levels(results, "pgp_keys"))
    assert set(levels) == {"LEAK", "PIVOT"}
    assert len(levels["LEAK"]) == len(levels["PIVOT"]) == 1
    assert levels["LEAK"] != levels["PIVOT"]


@pytest.mark.parametrize("new_format", [False, True])
def test_public_block_is_named_by_its_real_fingerprint(new_format):
    block = fake_secrets.pgp_block("PUBLIC", seed="fp", new_format=new_format)
    expected = fake_secrets.pgp_v4_fingerprint(fake_secrets.pgp_public_packet("fp"))
    key = _scan(f"<pre>{block}</pre>")["pgp_keys"][0]
    assert key["identifier"] == expected
    assert key["key_id"] == expected[-16:]
    assert key["pivot_url"] == f"https://keys.openpgp.org/search?q={expected}"


def test_two_keys_exported_by_the_same_tool_are_two_keys():
    """Both open on "Version: GnuPG v2": that header used to be their id."""
    a = fake_secrets.pgp_block("PUBLIC", seed="first")
    b = fake_secrets.pgp_block("PUBLIC", seed="second")
    keys = _scan(f"<pre>{a}</pre><pre>{b}</pre>")["pgp_keys"]
    assert len({k["identifier"] for k in keys}) == 2
    assert not any("Version" in k["identifier"] for k in keys)


def test_a_block_wrapped_in_br_is_the_same_key():
    block = fake_secrets.pgp_block("PUBLIC", seed="br")
    plain = _scan(f"<pre>{block}</pre>")["pgp_keys"][0]["identifier"]
    wrapped = _scan("<p>" + block.replace("\n", "<br>\n") + "</p>")["pgp_keys"][0]["identifier"]
    assert wrapped == plain


def test_a_block_that_is_not_a_v4_key_falls_back_to_a_digest():
    dashes = "-" * 5
    body = fake_secrets.token(320, fake_secrets.BASE62, "notakey")
    block = f"{dashes}BEGIN PGP PUBLIC KEY BLOCK{dashes}\n\n{body}\n{dashes}END PGP PUBLIC KEY BLOCK{dashes}"
    key = _scan(f"<pre>{block}</pre>")["pgp_keys"][0]
    assert key["identifier"].startswith("sha256:")
    assert key["pivot_url"] == ""


def test_printed_fingerprint_keeps_its_forty_digits():
    """The identifier was cut to the first 16 digits, and the keyserver link
    searched for them as a key ID; the key ID is the last 16."""
    fp = "ABCD 1234 EF56 7890 ABCD 1234 EF56 7890 ABCD 1234"
    key = next(k for k in _scan(f"<p>PGP fingerprint: {fp}</p>")["pgp_keys"] if k["kind"] == "fingerprint")
    whole = fp.replace(" ", "")
    assert key["identifier"] == whole
    assert key["key_id"] == whole[-16:]
    assert key["pivot_url"] == f"https://keys.openpgp.org/search?q={whole}"


# ---------------------------------------------------------------------------
# The private-key family of api_keys (audit 05, CAT-01: no category of its own)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("label,kind", [
    ("RSA PRIVATE KEY", "rsa"), ("EC PRIVATE KEY", "ec"), ("OPENSSH PRIVATE KEY", "openssh"),
    ("PRIVATE KEY", "pkcs8"), ("ENCRYPTED PRIVATE KEY", "pkcs8_encrypted"),
])
def test_a_pem_key_says_its_kind(label, kind):
    key, = _scan(f"<pre>{fake_secrets.pem_block(label, seed='kind-' + label)}</pre>")["api_keys"]
    assert key["kind"] == kind


def test_a_service_account_file_names_its_account():
    block = fake_secrets.pem_block("PRIVATE KEY", seed="sa").replace("\n", "\\n")
    page = ('<pre>{"type": "service_account", "project_id": "acme-prod", "private_key": "' + block + '", '
            '"client_email": "deploy@acme-prod.iam.gserviceaccount.com"}</pre>')
    key, = _scan(page)["api_keys"]
    assert key["service_account"] == "deploy@acme-prod.iam.gserviceaccount.com"


def _putty(seed: str) -> str:
    body = fake_secrets.pem_block("RSA PRIVATE KEY", seed=seed).splitlines()[1:-1]
    return ("PuTTY-User-Key-File-2: ssh-rsa\nEncryption: none\nComment: rsa-key-20190101\nPublic-Lines: 1\nAAAAB3NzaC1yc2EAAAABJQ\n"
            f"Private-Lines: {len(body)}\n" + "\n".join(body) + "\nPrivate-MAC: 0123456789abcdef")


def test_a_putty_key_file_is_a_secret_key_never_kept():
    page = f"<pre>{_putty('putty')}</pre>"
    results = _scan(page)
    key, = results["api_keys"]
    assert key["type"] == "PuTTY_Private_Key" and key["tier"] == "secret" and key["kind"] == "putty"
    assert key["value"].startswith("PuTTY ssh-rsa private key (sha256:")
    dumped = json.dumps(results)
    for line in _putty("putty").splitlines()[6:-1]:
        assert line[:24] not in dumped


@pytest.mark.parametrize("html", [
    "<p>Save it as PuTTY-User-Key-File-2: ssh-rsa then load it.</p>",
    "<pre>PuTTY-User-Key-File-2: ssh-rsa\nPrivate-Lines: 4\n...\n...\n...\n...</pre>",
    "<pre>PuTTY-User-Key-File-2: ssh-rsa\nPrivate-Lines: 2\n" + "X" * 64 + "\n" + "X" * 64 + "</pre>",
])
def test_a_putty_header_or_a_dummy_body_is_no_key(html):
    assert _scan(html)["api_keys"] == []
