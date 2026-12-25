"""Tests for the spoof-resistant get_client_ip helper.

The address is what the per-IP scan cap counts against, so the question in
every case is the same: could the client have chosen this value itself?
"""
from types import SimpleNamespace

import pytest

from config import settings
from services import ip_utils
from services.ip_utils import get_client_ip


def _req(headers=None, client_host="1.2.3.4"):
    return SimpleNamespace(
        headers=headers or {},
        client=SimpleNamespace(host=client_host) if client_host else None,
    )


@pytest.fixture
def direct(monkeypatch):
    """The shipped default: no proxy declared."""
    monkeypatch.setattr(settings, "trust_cloudflare", False)
    monkeypatch.setattr(settings, "trust_proxy_headers", False)


@pytest.fixture
def behind_proxy(monkeypatch):
    monkeypatch.setattr(settings, "trust_cloudflare", False)
    monkeypatch.setattr(settings, "trust_proxy_headers", True)


@pytest.fixture
def with_cloudflare(monkeypatch):
    monkeypatch.setattr(settings, "trust_cloudflare", True)
    monkeypatch.setattr(settings, "trust_proxy_headers", False)


def test_the_default_is_to_trust_nothing():
    from config import Settings
    assert Settings(_env_file=None).trust_proxy_headers is False


# --- no proxy declared: only the connection counts ---------------------------

@pytest.mark.parametrize("headers", [
    {"X-Real-IP": "20.0.0.1"},
    {"X-Forwarded-For": "30.0.0.1, 40.0.0.1"},
    {"CF-Connecting-IP": "10.0.0.1"},
    {"CF-Connecting-IP": "10.0.0.1", "X-Real-IP": "20.0.0.1", "X-Forwarded-For": "30.0.0.1"},
])
def test_a_direct_client_cannot_pick_its_address(direct, headers):
    # X-Real-IP used to be believed unconditionally: eight scans from one
    # connection, each with a different value, all went under a cap of two.
    assert get_client_ip(_req(headers)) == "1.2.3.4"


def test_falls_back_to_client_host(direct):
    assert get_client_ip(_req()) == "1.2.3.4"


def test_returns_zero_when_no_info(direct):
    r = SimpleNamespace(headers={}, client=None)
    assert get_client_ip(r) == "0.0.0.0"


def test_an_ignored_header_is_mentioned_once_in_the_log(direct, monkeypatch):
    # An instance upgraded behind a proxy keeps running, but everyone now
    # shares the proxy's address. The log has to say so, and say it once.
    from loguru import logger
    monkeypatch.setattr(ip_utils, "_untrusted_header_noted", False)
    lines = []
    sink = logger.add(lambda m: lines.append(str(m)), level="WARNING")
    try:
        get_client_ip(_req())                                   # nothing to say
        assert lines == []
        for _ in range(3):
            get_client_ip(_req({"X-Real-IP": "20.0.0.1"}))
    finally:
        logger.remove(sink)
    assert len(lines) == 1 and "TRUST_PROXY_HEADERS=1" in lines[0]
    assert "20.0.0.1" not in lines[0]


# --- TRUST_PROXY_HEADERS=1: a reverse proxy the operator controls ------------

def test_uses_x_real_ip(behind_proxy):
    r = _req({"X-Real-IP": "20.0.0.1"})
    assert get_client_ip(r) == "20.0.0.1"


def test_ignores_cf_header_without_cloudflare(behind_proxy):
    # A generic proxy does not set or strip CF-Connecting-IP, so a client
    # could still send it through.
    r = _req({"CF-Connecting-IP": "10.0.0.1", "X-Real-IP": "20.0.0.1"})
    assert get_client_ip(r) == "20.0.0.1"
    assert get_client_ip(_req({"CF-Connecting-IP": "10.0.0.1"})) == "1.2.3.4"


def test_forwarded_for_reads_the_entry_the_proxy_wrote(behind_proxy):
    # A proxy appends the peer it saw. The first entry is whatever the client
    # sent in its own X-Forwarded-For; the last one is the proxy's.
    r = _req({"X-Forwarded-For": "6.6.6.6, 30.0.0.1"})
    assert get_client_ip(r) == "30.0.0.1"
    assert get_client_ip(_req({"X-Forwarded-For": "30.0.0.1"})) == "30.0.0.1"


def test_forwarded_for_wins_over_x_real_ip(behind_proxy):
    # Behind a proxy that appends to X-Forwarded-For and leaves X-Real-IP
    # alone (Caddy's default), the client writes X-Real-IP itself: it used
    # to be believed first.
    r = _req({"X-Real-IP": "6.6.6.6", "X-Forwarded-For": "30.0.0.1"})
    assert get_client_ip(r) == "30.0.0.1"
    # A proxy that sets X-Real-IP alone is still read.
    assert get_client_ip(_req({"X-Real-IP": "20.0.0.1"})) == "20.0.0.1"


@pytest.mark.parametrize("value", ["<img src=x onerror=1>", "not-an-ip", "20.0.0.1; drop",
                                   "", "   ", "999.1.1.1"])
def test_a_value_that_is_not_an_address_is_discarded(behind_proxy, value):
    # The value is stored with the scan and used as a counter key.
    assert get_client_ip(_req({"X-Real-IP": value})) == "1.2.3.4"


def test_ipv6_is_accepted_and_normalised(behind_proxy):
    r = _req({"X-Real-IP": "2001:DB8::0001"})
    assert get_client_ip(r) == "2001:db8::1"


# --- TRUST_CLOUDFLARE=1 ---------------------------------------------------------

def test_prefers_cf_when_cloudflare_trusted(with_cloudflare):
    r = _req({"CF-Connecting-IP": "10.0.0.1", "X-Real-IP": "20.0.0.1"})
    assert get_client_ip(r) == "10.0.0.1"


def test_cloudflare_mode_still_reads_the_proxy_headers(with_cloudflare):
    # An install that already set TRUST_CLOUDFLARE=1 must not need a second
    # setting after upgrading.
    assert get_client_ip(_req({"X-Real-IP": "20.0.0.1"})) == "20.0.0.1"
    assert get_client_ip(_req({"X-Forwarded-For": "6.6.6.6, 30.0.0.1"})) == "30.0.0.1"
