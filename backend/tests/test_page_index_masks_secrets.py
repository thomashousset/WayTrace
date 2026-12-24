"""The page index gives no password back: what a finding masks, the text kept
for the search in the pages masks too."""
from routers.scan import _searchable_text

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
