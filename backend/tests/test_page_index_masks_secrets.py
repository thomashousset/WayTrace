"""The page index gives no password back: what a finding masks, the text kept
for the search in the pages masks too."""
import json

import pytest

from routers.scan import _searchable_text
from services.extractor.finalize import extract_all

LARAVEL = """<html><body><h1>Whoops</h1><table>
<tr><td>APP_ENV</td><td>"local"</td></tr>
<tr><td>DB_PASSWORD</td><td>"Bois-2014!prod"</td></tr></table>
<p>Contact the intranet team</p></body></html>"""


def test_a_secret_in_the_cell_beside_its_name_is_masked():
    text = _searchable_text(LARAVEL)
    assert "Bois-2014!prod" not in text
    # What surrounds it is still found by a search.
    assert "DB_PASSWORD" in text and "intranet team" in text


def test_a_login_in_a_url_and_a_connection_string_are_masked():
    text = _searchable_text("<p>https://deploy:s3cr3t-Pw@staging.acme.fr/ and "
                            "mysql://app:H4rd.pass@10.0.0.4/prod</p>")
    assert "s3cr3t-Pw" not in text and "H4rd.pass" not in text
    assert "staging.acme.fr" in text and "10.0.0.4" in text


def test_ordinary_text_is_kept_as_it_is():
    page = "<p>Forgot your password? The secretariat opens at 9.</p>"
    assert _searchable_text(page) == "Forgot your password? The secretariat opens at 9."
    assert _searchable_text(None) == "" and _searchable_text("") == ""


@pytest.mark.parametrize("head,body", [
    ("<title>Debug DB_PASSWORD=Bois-2014!prod</title>", ""),
    ('<meta name="description" content="Env: DB_PASSWORD=Bois-2014!prod">', ""),
    ('<meta property="og:title" content="DB_PASSWORD=Bois-2014!prod">', ""),
    ("", "<form><input type='hidden' name='k' value='Bois-2014!prod'></form>"),
    ("", "<!-- ne marche plus depuis hier : Bois-2014!prod -->"),
], ids=["title", "description", "og-title", "hidden-field", "comment"])
def test_what_one_finding_masks_no_other_finding_shows(head, body):
    """assigned_secrets masks the password of the page, and the title, the
    tags of the head, a hidden field and a comment gave it back."""
    html = f"<html><head>{head}</head><body>{body}{LARAVEL}</body></html>"
    page = {"timestamp": "20140301000000", "url": "http://acme.fr/debug", "html": html}
    results = extract_all([page], "acme.fr")
    assert any(s["name"] == "DB_PASSWORD" for s in results["assigned_secrets"])
    assert "Bois-2014!prod" not in json.dumps(results, ensure_ascii=False)
    quoted = [i for c in ("html_titles", "meta_info", "hidden_fields", "html_comments") for i in results[c]]
    assert any("****" in str(i) for i in quoted)
