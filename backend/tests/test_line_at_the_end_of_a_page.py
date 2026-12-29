"""One line at the end of every page, in the same place on all of them.

Under a report and under My scans, three asks were stacked: "Did this report
help you? Tell us how", "Enjoying WayTrace? Star it on GitHub", then a
"Feedback" button further down, and the expired page had them too; the foot
of the home page said two of them in other words. They are kept, and said
once: one line after the page, the same everywhere.
"""
import re
from pathlib import Path

FRONTEND = Path(__file__).resolve().parents[2] / "frontend"
APP = (FRONTEND / "app.js").read_text(encoding="utf-8")
INDEX = (FRONTEND / "index.html").read_text(encoding="utf-8")
CSS = (FRONTEND / "styles.css").read_text(encoding="utf-8")


def _line() -> str:
    return INDEX[INDEX.index('<footer class="wt-ask" id="wt-ask">'):INDEX.index("</footer>")]


def test_one_line_ends_the_pages_after_their_content():
    assert INDEX.count('class="wt-ask"') == 1 and INDEX.index("</main>") < INDEX.index('id="wt-ask"')
    # Nothing of the three asks is left anywhere else.
    for gone in ("tst-ask", "gh-star", "star.ask", "tst.ask_report", "tst.ask_scans"):
        assert gone not in INDEX + CSS + APP, gone
    line = _line()
    assert 'href="https://github.com/thomashousset/WayTrace"' in line and 'data-i18n="ask.star"' in line




def test_the_line_is_not_where_a_launch_bar_ends_the_page_nor_in_a_file():
    assert re.search(r"body:has\(:is\(#view-scope, #view-setup\)\.active\) \.wt-ask, body\.wt-export \.wt-ask \{ display: none; \}", CSS)
    assert re.search(r"@media print \{ \.wt-ask \{ display: none !important; \} \}", CSS)


def test_the_home_page_has_the_line_too_above_its_foot_which_does_not_ask_again():
    # The foot of the home page said "Testimonials" and "Report a bug", which
    # the line says otherwise, and the home page had no line, nor its star.
    assert INDEX.index('id="wt-ask"') < INDEX.index('<p class="home-foot">')
    foot = INDEX[INDEX.index('<p class="home-foot">'):]
    foot = foot[:foot.index("</p>")]
    assert "onclick" not in foot and 'href="#/changelog"' in foot
    # The line and the foot close the first screen of the home page, and the
    # foot is on no other page.
    assert re.search(r"body:has\(#view-home\.active\) \{ display: flex; flex-direction: column; min-height: 100dvh; \}", CSS)
    assert re.search(r"body:has\(#view-home\.active\) > #wt-main \{ flex: 1; \}", CSS)
    assert re.search(r"body:not\(:has\(#view-home\.active\)\) \.home-foot \{ display: none; \}", CSS)
    assert "#view-home.active { min-height" not in CSS
