"""The two tracker extractors read the same identifiers with the same bounds.

Their results are merged by value. One of them had no right bound: it cut
UA-1234567-123 to UA-1234567-12, another property, and the report listed
both; GTM-ABCDEFGHI and a nine-digit Hotjar id were cut the same way.
"""
from __future__ import annotations

import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from services.extractor import extract_all  # noqa: E402
from services.extractor.finalize import merge_analytics_ids  # noqa: E402


def _ids(html: str) -> list[str]:
    page = {"url": "https://www.example.fr/", "timestamp": "20200101000000", "html": html, "response_headers": None}
    results = extract_all([page], "example.fr")
    merge_analytics_ids(results)
    return sorted(t["id"] for t in results["analytics_trackers"])


@pytest.mark.parametrize("html,expected", [
    ("<script>ga('create','UA-1234567-123','auto')</script>", ["UA-1234567-123"]),
    ("<script>ga('create','UA-7654321-2','auto')</script>", ["UA-7654321-2"]),
    ("<script>x='GTM-K7XJ2PQ9'</script>", ["GTM-K7XJ2PQ9"]),
    ("<script>x='GTM-AB12'</script>", ["GTM-AB12"]),
    ("<script>window._hjSettings={hjid:123456789,hjsv:6}</script>", ["123456789"]),
    ("<script>window._hjSettings={hjid:3456781,hjsv:6}</script>", ["3456781"]),
])
def test_one_identifier_is_one_finding_and_whole(html, expected):
    assert _ids(html) == expected


@pytest.mark.parametrize("html", [
    "<p>ref UA-1234567-12345</p>",        # five digits after the dash: not a property
    "<p>code GTM-ABCDEFGHIJK</p>",         # longer than a container id
    "<script>hjid:1234567890</script>",   # ten digits: not a Hotjar site
])
def test_a_longer_run_is_not_cut_into_an_identifier(html):
    assert _ids(html) == []
