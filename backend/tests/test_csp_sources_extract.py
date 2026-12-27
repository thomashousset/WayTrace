"""csp_sources: each source of the policy, nonces and hashes left out."""
from __future__ import annotations

import pytest

from tests.category_cases import found

POLICY = ("default-src 'self'; script-src 'self' 'nonce-r4nd0mA' 'sha256-AbCd=' https://cdn.vendor.io 'unsafe-inline'; "
          "connect-src wss://rt.acme.io *.api.io; report-uri https://acme.report-uri.com/r/d/csp/enforce")


def test_each_directive_and_source_of_a_header():
    items = {i["value"]: i for i in found("csp_sources", "<p>x</p>", headers={"content-security-policy": POLICY})}
    assert set(items) == {"default-src 'self'", "script-src 'self'", "script-src https://cdn.vendor.io",
                          "script-src 'unsafe-inline'", "connect-src wss://rt.acme.io", "connect-src *.api.io",
                          "report-uri https://acme.report-uri.com/r/d/csp/enforce"}
    assert items["script-src https://cdn.vendor.io"]["kind"] == "host"
    assert items["script-src 'unsafe-inline'"]["kind"] == "keyword"
    report = items["report-uri https://acme.report-uri.com/r/d/csp/enforce"]
    assert report["kind"] == "report_endpoint" and report["report_vendor"] == "report-uri.com"
    assert report["report_account"] == "acme" and report["mode"] == "enforce" and report["origin"] == "header"


def test_a_policy_in_a_meta_tag_and_report_only():
    meta = '<meta http-equiv="Content-Security-Policy" content="frame-ancestors https://partner.example.org">'
    item, = found("csp_sources", meta)
    assert item["origin"] == "meta" and item["directive"] == "frame-ancestors"
    ro, = found("csp_sources", "<p>x</p>", headers={"content-security-policy-report-only": "img-src https://img.cdn.io"})
    assert ro["mode"] == "report-only"


def test_a_sentry_report_endpoint_names_the_project():
    item, = found("csp_sources", "<p>x</p>", headers={"content-security-policy":
                  "report-uri https://o123456.ingest.sentry.io/api/4501234/security/?sentry_key=0123456789abcdef0123456789abcdef"})
    assert item["report_vendor"] == "sentry" and item["report_account"] == "o123456/4501234"


@pytest.mark.parametrize("headers,html", [
    ({"content-security-policy": ""}, "<p>x</p>"),
    ({"content-security-policy": "script-src 'nonce-abc' 'sha256-xyz='"}, "<p>x</p>"),
    ({"server": "nginx"}, "<p>x</p>"),
    (None, '<meta name="description" content="script-src https://cdn.vendor.io">'),
    ({"x-frame-options": "DENY"}, "<p>Content-Security-Policy: default-src 'self'</p>"),
])
def test_no_policy_no_source(headers, html):
    assert found("csp_sources", html, headers=headers) == []


def test_the_values_of_a_flag_or_a_type_are_no_sources():
    policy = ("default-src 'self'; sandbox allow-forms allow-scripts; trusted-types dompurify; "
              "require-trusted-types-for 'script'; plugin-types application/pdf")
    found_ = found("csp_sources", "<p>x</p>", headers={"content-security-policy": policy})
    assert [i["value"] for i in found_] == ["default-src 'self'"]
