"""A category longer than one page must offer the rest of its rows.

The report listed the first 200 rows of a category and closed on a line of
text, "Showing first 200 of 520": no button, no link. Rows are sorted by
occurrences, so the values left out of reach were the rare ones, a path seen
once, which is often what the reader came for. The "copy column" button copied
all 520 while the screen showed 200.

The rows that follow are now appended to the list on request. Appended, not
rebuilt: rebuilding a list of several thousand rows on every click is what
freezes the page, so the function that adds rows must never call a render of
the whole panel, and it must hand control back to the browser between slices.

These read app.js as text, like the other frontend tests here. The behaviour
itself is driven in a browser by tests/e2e/test_report2.py.
"""
import re
from pathlib import Path

FRONTEND = Path(__file__).resolve().parents[2] / "frontend"
APP = (FRONTEND / "app.js").read_text(encoding="utf-8")
CSS = (FRONTEND / "styles.css").read_text(encoding="utf-8")


def _fn(name: str) -> str:
    start = APP.index(f"function {name}(")
    return APP[start:APP.index("\n}\n", start)]


def _dict(marker: str) -> str:
    start = APP.index(marker)
    return APP[start:APP.index("\n};", start)]


def test_a_category_block_ends_on_a_way_to_the_following_rows():
    block = _fn("report2CatBlock")
    assert "_r2MoreHTML('rows'" in block
    # The dead end this replaces.
    assert "Showing first" not in block


def test_the_bar_offers_the_next_page_and_everything():
    bar = _fn("_r2MoreHTML")
    assert "more.next" in bar and "more.all" in bar
    assert "report2ShowMore(this)" in bar
    assert '<button type="button"' in bar        # a real button, reachable by keyboard


def test_showing_more_appends_and_never_rebuilds_the_panel():
    body = _fn("report2ShowMore")
    assert "insertAdjacentHTML('beforebegin'" in body
    for rebuild in ("report2Render(", "report2RenderMain(", ".innerHTML ="):
        assert rebuild not in body, f"report2ShowMore rebuilds the panel through {rebuild}"


def test_a_long_list_is_added_in_slices_between_frames():
    body = _fn("report2ShowMore")
    assert "R2_CHUNK" in body and "requestAnimationFrame(tick)" in body
    chunk = int(re.search(r"^const R2_CHUNK = (\d+);", APP, re.M).group(1))
    assert 100 <= chunk <= 1000      # small enough for one frame, large enough to finish


def test_a_slice_left_running_stops_when_the_panel_is_rebuilt():
    # Typing in the filter or opening another category replaces the list the
    # slices were being added to.
    assert "_r2MoreJob++" in _fn("report2RenderMain")
    assert "job !== _r2MoreJob" in _fn("report2ShowMore")


def test_the_first_page_is_still_two_hundred_rows():
    assert re.search(r"^const R2_PAGE = 200;", APP, re.M)


def test_the_category_timeline_no_longer_stops_at_24_values_in_silence():
    body = _fn("report2CatActivity")
    assert "_r2MoreHTML('lanes'" in body
    assert "slice(0, 24)" not in body


def test_what_is_counted_copied_and_listed_is_the_same_list():
    # The count in the heading, the rows and "copy column" each filtered the
    # category on their own, and only one of them trimmed the filter: a
    # trailing space announced matches and then listed none.
    assert "_r2CatList(cat)" in _fn("report2CatBlock")
    assert "_r2CatList(cat)" in _fn("report2CopyCol")
    assert "_r2Query()" in _fn("_r2CatList")


def test_opening_a_co_occurrence_panel_does_not_rebuild_the_list():
    # It used to, which dropped every row shown beyond the first page.
    body = _fn("report2ToggleCooc")
    assert "report2RenderMain(" not in body and "insertAdjacentHTML" in body


def test_every_new_label_exists_in_both_languages():
    en, fr = _dict("const I18N_EN"), _dict("const I18N = {")
    for key in ("more.shown", "more.next", "more.all", "more.cooc", "more.fav"):
        assert f"'{key}':" in en, f"{key} has no English text"
        assert f"'{key}':" in fr, f"{key} has no French text"


def test_the_new_controls_are_styled():
    for cls in (".r2-morebtn", ".r2-more-lanes", ".r2-favmore", "button.r2-cooc-more"):
        assert cls in CSS, f"{cls} has no rule in styles.css"
