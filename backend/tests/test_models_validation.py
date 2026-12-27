"""Pydantic model validation. covers extra='forbid', SnapshotRef URL/timestamp,
date_from/date_to formats, and the selected_snapshots length cap."""
from __future__ import annotations

import pytest
from pydantic import ValidationError

from models import JobCreate, ScanConfig, SnapshotRef


# ------ SnapshotRef ------------------------------------------------------

def test_snapshot_ref_accepts_plain_http_url():
    SnapshotRef(timestamp="20200101120000", url="http://example.com/")


def test_snapshot_ref_rejects_javascript_scheme():
    with pytest.raises(ValidationError):
        SnapshotRef(timestamp="20200101120000", url="javascript:alert(1)")


def test_snapshot_ref_rejects_data_url():
    with pytest.raises(ValidationError):
        SnapshotRef(timestamp="20200101120000", url="data:text/html,<script>alert(1)</script>")


def test_snapshot_ref_rejects_file_scheme():
    with pytest.raises(ValidationError):
        SnapshotRef(timestamp="20200101120000", url="file:///etc/passwd")


def test_snapshot_ref_rejects_bad_timestamp():
    with pytest.raises(ValidationError):
        SnapshotRef(timestamp="2020-01-01", url="http://example.com/")
    with pytest.raises(ValidationError):
        SnapshotRef(timestamp="' OR 1=1 --", url="http://example.com/")


def test_snapshot_ref_rejects_extra_fields():
    with pytest.raises(ValidationError):
        SnapshotRef(
            timestamp="20200101120000",
            url="http://example.com/",
            malicious="payload",
        )


# ------ ScanConfig -------------------------------------------------------

def test_scan_config_rejects_unknown_field():
    with pytest.raises(ValidationError):
        ScanConfig(cap=10, categorie=["emails"])  # typo, not 'categories'


def test_scan_config_accepts_date_month():
    c = ScanConfig(date_from="2020-01", date_to="2024-12")
    assert c.date_from == "2020-01"


def test_scan_config_rejects_garbage_date():
    with pytest.raises(ValidationError):
        ScanConfig(date_from="' OR 1=1")
    with pytest.raises(ValidationError):
        ScanConfig(date_from="2020/01")
    with pytest.raises(ValidationError):
        ScanConfig(date_from="Jan 2020")


@pytest.mark.parametrize("month", ["2013-13", "2013-00", "2013-99"])
def test_scan_config_rejects_a_month_that_does_not_exist(month):
    # Accepted, it moved the period by up to a year without a word.
    with pytest.raises(ValidationError):
        ScanConfig(date_from=month)
    with pytest.raises(ValidationError):
        ScanConfig(date_to=month)


def test_scan_config_rejects_a_range_that_ends_before_it_starts():
    # Accepted, it kept no capture and the scan ended complete and empty.
    with pytest.raises(ValidationError, match="ends before it starts"):
        ScanConfig(date_from="2021-01", date_to="2019-01")
    assert ScanConfig(date_from="2021-01", date_to="2021-01").date_to == "2021-01"


def test_scan_config_cap_negative_rejected():
    with pytest.raises(ValidationError):
        ScanConfig(cap=-1)


# ------ JobCreate --------------------------------------------------------

def test_job_create_selected_snapshots_capped():
    many = [
        {"timestamp": f"202001{d:02d}120000", "url": "http://x.com/"}
        for d in range(1, 32)
    ] * 200  # 6 200 items
    with pytest.raises(ValidationError):
        JobCreate(domain="example.com", selected_snapshots=many)


def test_job_create_rejects_extra_field():
    with pytest.raises(ValidationError):
        JobCreate(domain="example.com", admin=True)




# ------ a trailing newline, digits that are not ASCII ---------------------
# The rules were written with "$", which also matches just before a trailing
# newline, and with "\d", which takes any Unicode digit.

FULL_WIDTH = "２０２００１０１００００００"          # fourteen full-width digits
ARABIC_INDIC = "٢٠٢٠٠١٠١٠٠٠٠٠٠"


@pytest.mark.parametrize("timestamp", [
    "20200101000000\n", "\n20200101000000", FULL_WIDTH, ARABIC_INDIC,
    "2020010100000０", "20200101 00000",
])
def test_snapshot_ref_rejects_a_timestamp_that_is_not_fourteen_ascii_digits(timestamp):
    with pytest.raises(ValidationError):
        SnapshotRef(timestamp=timestamp, url="http://example.com/")


def test_snapshot_ref_rejects_a_url_ending_in_a_newline():
    with pytest.raises(ValidationError):
        SnapshotRef(timestamp="20200101120000", url="http://example.com/\n")


@pytest.mark.parametrize("month", ["2020-01\n", "２０２０-０１", "2020-0١", "2020-01 "])
def test_scan_config_rejects_a_month_that_is_not_ascii_digits(month):
    with pytest.raises(ValidationError):
        ScanConfig(date_from=month)
    with pytest.raises(ValidationError):
        ScanConfig(date_to=month)


def test_a_domain_keeps_no_newline():
    from models import _normalize_domain
    # The path is dropped first, which left "example.com\n" in front of "$".
    for bad in ["example.com\n/path", "example.com\n?q=1", "example.com\r\n#frag",
                "exa\nmple.com", "example.com\n:8080"]:
        with pytest.raises(ValueError):
            _normalize_domain(bad)
        with pytest.raises(ValidationError):
            JobCreate(domain=bad)


def test_what_surrounds_a_domain_is_still_trimmed():
    from models import _normalize_domain
    assert _normalize_domain(" example.com \n") == "example.com"
    assert _normalize_domain("\texample.com\r\n") == "example.com"
    assert JobCreate(domain="Example.COM\n").domain == "example.com"


def test_internationalised_domains_still_pass():
    # The rule of v2.4.1, unchanged: these are archived under their punycode.
    from models import _normalize_domain
    assert _normalize_domain("café.fr") == "xn--caf-dma.fr"
    assert _normalize_domain("https://www.пример.рф/page") == "xn--e1afmkfd.xn--p1ai"
    assert _normalize_domain("xn--e1afmkfd.xn--p1ai") == "xn--e1afmkfd.xn--p1ai"
    assert _normalize_domain("Bücher.DE") == "xn--bcher-kva.de"
    assert JobCreate(domain="日本語.jp").domain == "xn--wgv71a119e.jp"


@pytest.mark.parametrize("address", ["1.2.3.4", "１.２.３.４", "١.٢.٣.٤", "192.168.1.1\n"])
def test_an_ip_address_is_refused_whatever_its_digits(address):
    from models import _normalize_domain
    with pytest.raises(ValueError):
        _normalize_domain(address)


# ------ ".." in a snapshot URL ----------------------------------------------
# The URL is appended to https://web.archive.org/web/<timestamp>/ and the HTTP
# client resolves dot segments over the whole path before sending.

@pytest.mark.parametrize("url", [
    "http://example.com/../../../save/x",
    "http://example.com/a/../b",
    "http://example.com/..",
    "http://example.com/a/..",
    "https://example.com/a/%2e%2e/b",
    "https://example.com/a/%2E%2e/b",
    "https://example.com/a/.%2e/b",
    "https://example.com/a/%252e%252e/b",
    "https://example.com/a/..%2f..%2fsave",
    "https://example.com/a\\..\\b",
    "https://example.com/a/%25252525252e%25252525252e/b",   # encoded past four rounds
])
def test_snapshot_ref_rejects_a_dot_dot_segment(url):
    with pytest.raises(ValidationError) as exc:
        SnapshotRef(timestamp="20200101120000", url=url)
    assert "'..'" in str(exc.value)


@pytest.mark.parametrize("url", [
    "http://example.com/",
    "http://example.com/a..b/c",
    "http://example.com/file..txt",
    "http://example.com/.../x",
    "http://example.com/..hidden",
    "http://example.com/.well-known/security.txt",
    "http://example.com/a/./b",
    "http://example.com/page?next=../../x",          # the query is not resolved
    "http://example.com/page#../x",
    "http://example.com/caf%C3%A9/100%25",
    "http://sub..example.com/",                      # not a path segment; refused by the route
])
def test_snapshot_ref_still_accepts_dots_that_are_not_a_segment(url):
    assert SnapshotRef(timestamp="20200101120000", url=url).url == url
