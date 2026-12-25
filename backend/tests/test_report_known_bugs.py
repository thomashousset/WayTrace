"""Two defects of the report, read in the code since they only show in a browser.

- The favicon thumbnails were built on the address of the PAGE the icon was
  found on, which archive.org answers with HTML: every tile showed its
  fallback, and the header icon never appeared. The image is the icon's own
  address, read at the date of the capture that carried it, the way the
  server builds it (favicon_hash._wayback_raw_url).
- An empty report labelled its presence tab "Seen in 0-01": the month of the
  scan's last value, when there is no value. The tabs name the states.
"""
from pathlib import Path

APP = (Path(__file__).resolve().parents[2] / "frontend" / "app.js").read_text(encoding="utf-8")


def _fn(name: str) -> str:
    start = APP.index(f"function {name}(")
    return APP[start:APP.index("\n}\n", start)]


def test_a_favicon_is_asked_for_at_the_address_of_the_icon():
    # The page no longer loads the archived icon (the instance serves the copy
    # its scan kept, _r2FavSrc); the link a reader may open still names the
    # icon, not the page that carried it.
    src = _fn("_r2FavArchived")
    assert "m.url" in src and "im_/" in src
    assert "new URL(" in src                       # a relative icon address, resolved on its page
    assert "_r2FavSrc(" in _fn("_r2SetHeaderFavicon") and "_r2FavTile(" in _fn("report2Favicons")
    assert "_r2FavSrc(" in _fn("_r2FavTile") and "_r2FavArchived(" in _fn("_r2FavTile")
    for user in ("report2Favicons", "_r2SetHeaderFavicon", "_r2FavTile"):
        assert "source_url.replace(" not in _fn(user)


def test_favicons_are_shown_oldest_first():
    # They came in the order of their occurrences, not of their dates.
    assert "String(a.first_seen || '').localeCompare(String(b.first_seen || ''))" in _fn("report2Favicons")


def test_the_presence_tabs_never_name_a_month():
    body = _fn("report2RenderSummary")
    assert "firstMonthStr(" not in body
    assert "Seen in {m}" not in body and "Not seen in {m}" not in body
