# backend/tests/test_internal_ips_extract.py
"""Tests for internal IP address extraction."""
from __future__ import annotations

import pytest

from services.extractor.internal_ips_extract import extract_internal_ips


# ---------------------------------------------------------------------------
# Positive tests
# ---------------------------------------------------------------------------

def test_class_a_ip_extracted():
    html = "<p>Server at 10.0.1.50 is down.</p>"
    results = extract_internal_ips(html)
    assert len(results) == 1
    assert results[0]["ip"] == "10.0.1.50"


def test_class_c_ip_extracted():
    html = "Connected to 192.168.1.100 successfully."
    results = extract_internal_ips(html)
    assert len(results) == 1
    assert results[0]["ip"] == "192.168.1.100"


def test_class_b_ip_extracted():
    html = "Gateway: 172.16.0.1"
    results = extract_internal_ips(html)
    assert len(results) == 1
    assert results[0]["ip"] == "172.16.0.1"


def test_localhost_extracted():
    html = "Listening on 127.0.0.1:8080"
    results = extract_internal_ips(html)
    assert len(results) == 1
    assert results[0]["ip"] == "127.0.0.1"


def test_multiple_ips_in_page():
    html = "Primary: 10.0.0.1, secondary: 192.168.0.254, loopback: 127.0.0.1"
    results = extract_internal_ips(html)
    ips = {r["ip"] for r in results}
    assert ips == {"10.0.0.1", "192.168.0.254", "127.0.0.1"}


def test_context_string_captured():
    html = "BEFORE_CONTEXT 10.20.30.40 AFTER_CONTEXT"
    results = extract_internal_ips(html)
    assert len(results) == 1
    assert "BEFORE_CONTEXT" in results[0]["context"]
    assert "AFTER_CONTEXT" in results[0]["context"]
    assert "10.20.30.40" in results[0]["context"]


def test_dedup_same_ip_twice():
    html = "host1=10.0.0.5 and also host2=10.0.0.5"
    results = extract_internal_ips(html)
    assert len(results) == 1
    assert results[0]["ip"] == "10.0.0.5"


# ---------------------------------------------------------------------------
# False-positive tests
# ---------------------------------------------------------------------------

def test_skip_rgba_css():
    html = "color: rgba(192, 168, 1, 0.5);"
    results = extract_internal_ips(html)
    assert results == []


def test_skip_rgb_css():
    html = "background: rgb(10, 20, 30);"
    results = extract_internal_ips(html)
    assert results == []


def test_skip_public_ip():
    html = "DNS server: 8.8.8.8"
    results = extract_internal_ips(html)
    assert results == []


def test_skip_172_15_below_rfc1918():
    html = "address 172.15.0.1 is not private"
    results = extract_internal_ips(html)
    assert results == []


def test_skip_172_32_above_rfc1918():
    html = "address 172.32.0.1 is not private"
    results = extract_internal_ips(html)
    assert results == []


def test_skip_invalid_octet():
    html = "bad IP: 10.0.0.999"
    results = extract_internal_ips(html)
    assert results == []


# ---------------------------------------------------------------------------
# Version strings in a private range must not read as internal IPs
# ---------------------------------------------------------------------------

def test_ignores_software_version_with_version_keyword():
    html = "<p>Requires version 10.0.0.1 or later to run.</p>"
    assert extract_internal_ips(html) == []


def test_ignores_v_prefixed_version():
    html = "<span>Upgraded to v10.2.0.1 today.</span>"
    assert extract_internal_ips(html) == []


def test_still_extracts_ip_without_version_marker():
    html = "<p>Bind the service to 10.0.0.1 on the LAN.</p>"
    results = extract_internal_ips(html)
    assert any(r["ip"] == "10.0.0.1" for r in results)


# ---------------------------------------------------------------------------
# Default addresses and examples
# ---------------------------------------------------------------------------

def _levels(html: str) -> dict[str, list]:
    from services.extractor import compute_highlights, extract_all
    results = extract_all([{"url": "https://www.acme-corp.fr/", "timestamp": "20200115000000", "html": html,
                            "response_headers": None}], "acme-corp.fr")
    return {h["severity"]: h["values"] for h in compute_highlights(results, "acme-corp.fr")
            if h["category"] == "internal_ips"}


@pytest.mark.parametrize("ip", ["192.168.0.1", "192.168.1.1", "192.168.1.254", "192.168.178.1", "10.0.0.138",
                                "172.17.0.1", "172.18.0.1", "10.96.0.1", "192.168.99.100"])
def test_the_default_address_of_a_device_is_context(ip):
    assert _levels(f"<p>Interface : http://{ip}/</p>") == {"CONTEXT": [ip]}


@pytest.mark.parametrize("ip", ["10.45.3.12", "192.168.4.22", "192.168.1.10", "172.31.4.9", "172.16.0.5", "169.254.169.254"])
def test_any_other_private_address_stays_a_leak(ip):
    assert _levels(f"<p>Partage : {ip}</p>") == {"LEAK": [ip]}


def test_an_address_given_as_an_example_is_context():
    html = ("<p>Par exemple, ouvrez http://192.168.1.1 pour joindre votre box, puis attribuez l'adresse 192.168.1.10 "
            "au serveur.</p>")
    assert _levels(html) == {"CONTEXT": ["192.168.1.1", "192.168.1.10"]}


def test_a_page_that_uses_the_address_outweighs_one_that_explains_it():
    from services.extractor import compute_highlights, extract_all
    pages = [{"url": f"https://www.acme-corp.fr/{i}", "timestamp": f"202{i}0115000000", "html": h, "response_headers": None}
             for i, h in enumerate(["<p>For example, open http://10.20.3.14/</p>", "<script>api='http://10.20.3.14/v1'</script>"])]
    results = extract_all(pages, "acme-corp.fr")
    assert [h["severity"] for h in compute_highlights(results, "acme-corp.fr") if h["category"] == "internal_ips"] == ["LEAK"]


def test_the_ends_of_the_private_ranges_are_no_address():
    html = ("<p>10.0.0.0 à 10.255.255.255, 172.16.0.0 à 172.31.255.255, 192.168.0.0 à 192.168.255.255, "
            "169.254.0.0 - 169.254.255.255</p>")
    assert extract_internal_ips(html) == []


def test_a_page_that_gives_both_ends_of_a_range_teaches_addressing():
    html = "<p>La plage va de 192.168.0.0 à 192.168.255.255 ; un poste reçoit ainsi 192.168.4.22.</p>"
    assert _levels(html) == {"CONTEXT": ["192.168.4.22"]}
    # one end alone teaches nothing
    assert _levels("<p>Réseau 10.0.0.0/8 : partage sur 10.45.3.12</p>") == {"LEAK": ["10.45.3.12"]}


def test_an_address_first_written_in_code_is_shown_how_to_type():
    assert _levels("<p>Lancez <code>ping 10.45.3.12</code> puis attendez.</p>") == {"CONTEXT": ["10.45.3.12"]}
    assert _levels("<p><code>ping</code> le partage 10.45.3.12</p>") == {"LEAK": ["10.45.3.12"]}
