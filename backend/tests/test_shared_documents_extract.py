"""shared_documents: one finding per document id."""
from __future__ import annotations

import pytest

from tests.category_cases import found, values


def test_google_sheet_personal_sharepoint_and_trello():
    page = ('<a href="https://docs.google.com/spreadsheets/d/1BxiMVs0XRA5nFMdKvBdBZjgmUUqptlbs74OgvE2upms/edit#gid=0">s</a>'
            '<a href="https://acme-my.sharepoint.com/:x:/g/personal/jean_dupont_acme_fr/EabcDEF123">sp</a>'
            '<a href="https://trello.com/b/AbCd1234/roadmap">t</a>')
    items = {i["value"]: i for i in found("shared_documents", page)}
    assert set(items) == {"google_docs:spreadsheets/d/1BxiMVs0XRA5nFMdKvBdBZjgmUUqptlbs74OgvE2upms",
                          "sharepoint:acme-my.sharepoint.com/:x:/g/personal/jean_dupont_acme_fr", "trello:b/AbCd1234"}
    assert items["sharepoint:acme-my.sharepoint.com/:x:/g/personal/jean_dupont_acme_fr"]["tenant"] == "acme"


def test_dropbox_drive_folder_and_power_bi():
    page = ('<a href="https://www.dropbox.com/s/abcdefghijklmno/plan.pdf?dl=0">d</a>'
            '<a href="https://drive.google.com/drive/folders/1AbCdEfGhIjKlMnOpQrStUvWxYz012345">f</a>'
            '<iframe src="https://app.powerbi.com/view?r=eyJrIjoiYWJjZGVmIiwidCI6IjEyMzQ1Njc4In0%3D"></iframe>')
    assert set(values("shared_documents", page)) == {
        "google_drive:1AbCdEfGhIjKlMnOpQrStUvWxYz012345", "dropbox:s/abcdefghijklmno",
        "powerbi:eyJrIjoiYWJjZGVmIiwidCI6IjEyMzQ1Njc4In0%3D"}


def test_the_same_document_under_two_urls_is_one_finding():
    doc = "1BxiMVs0XRA5nFMdKvBdBZjgmUUqptlbs74OgvE2upms"
    item, = found("shared_documents", f'<a href="https://docs.google.com/document/d/{doc}/edit">e</a>'
                                      f'<a href="https://docs.google.com/document/d/{doc}/view">v</a>')
    assert item["occurrences"] == 1          # captures, not links


def test_a_workspace_domain_is_kept():
    item, = found("shared_documents", '<a href="https://docs.google.com/a/acme.fr/document/d/1BxiMVs0XRA5nFMdKvBdBZjgm/edit">d</a>')
    assert item["workspace_domain"] == "acme.fr"


@pytest.mark.parametrize("html", [
    '<a href="https://docs.google.com/">home</a> <a href="https://www.notion.so/product">n</a>',
    '<a href="https://trello.com/pricing">p</a> <a href="https://www.dropbox.com/business">b</a>',
    '<a href="https://www.figma.com/">f</a>',
    '<a href="https://airtable.com/pricing">a</a>',
    "<p>Share it on Google Drive or Dropbox.</p>",
])
def test_service_pages_are_no_documents(html):
    assert values("shared_documents", html) == []
