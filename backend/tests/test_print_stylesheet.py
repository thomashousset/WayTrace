"""The print rules must name elements the app still renders.

Printing a report, or saving it as a PDF to hand over, is how an OSINT
finding leaves the tool. The print block used to target .pub-cat and
.pub-actions, the classes of the scan view that came before the current one,
so every dark-theme token survived onto the paper and the domain, the counts
and the extracted values all came out white on white.

Nothing catches that by reading the screen, so this reads the selectors.
"""
import re
from pathlib import Path

_FRONTEND = Path(__file__).resolve().parents[2] / "frontend"


def _print_blocks(css: str) -> list[str]:
    out, i = [], 0
    while (i := css.find("@media print", i)) != -1:
        j = css.index("{", i)
        depth, k = 1, j + 1
        while depth:
            if css[k] == "{":
                depth += 1
            elif css[k] == "}":
                depth -= 1
            k += 1
        out.append(css[j + 1:k - 1])
        i = k
    return out


def test_there_is_a_print_block_for_the_report():
    css = (_FRONTEND / "styles.css").read_text(encoding="utf-8")
    blocks = _print_blocks(css)
    # The legal page no longer needs one: it has nothing to hide in print.
    assert len(blocks) >= 1
    joined = "\n".join(blocks)
    assert "--text-bright" in joined, "print must repaint the tokens, not one element at a time"


def test_every_class_the_print_rules_hide_still_exists():
    css = (_FRONTEND / "styles.css").read_text(encoding="utf-8")
    markup = (_FRONTEND / "index.html").read_text(encoding="utf-8")
    js = "\n".join((_FRONTEND / n).read_text(encoding="utf-8") for n in ("app.js", "strata.js", "pagehistory.js", "cardview.js", "watch.js", "crossscan.js"))
    live = markup + js
    dead = []
    for block in _print_blocks(css):
        for cls in set(re.findall(r"\.([a-z][a-z0-9-]{3,})", block)):
            # A class is emitted as class="x", class="x y" or class="x${...}".
            if not re.search(r"[\"'\s]%s[\"'\s$`]" % re.escape(cls), live):
                dead.append(cls)
    assert dead == [], f"print rules target classes nothing renders: {sorted(set(dead))}"


def _rules(block: str) -> list[tuple[list[str], str]]:
    """The rules of a print block: their selectors, one by one, and their body."""
    block = re.sub(r"/\*.*?\*/", "", block, flags=re.S)
    # A comma inside :is(...) does not part two selectors.
    return [([x.strip() for x in re.split(r",(?![^()]*\))", sel)], body) for sel, body in re.findall(r"([^{}]+)\{([^{}]*)\}", block)]


def _print_rules() -> list[tuple[list[str], str]]:
    css = (_FRONTEND / "styles.css").read_text(encoding="utf-8")
    return [r for block in _print_blocks(css) for r in _rules(block)]


def _hidden_on_paper(selector: str) -> bool:
    return any(selector in sels and re.search(r"display:\s*none", body) for sels, body in _print_rules())


def test_the_other_scans_of_the_reader_are_not_on_paper():
    # Beside a value, "also on <domain>", and in the rail, the list of the
    # other domains: what the reader investigates, on a sheet given to others.
    js = (_FRONTEND / "crossscan.js").read_text(encoding="utf-8")
    for cls in ("r2-across", "r2-rscan"):
        assert re.search(r'class="[^"]*\b%s\b' % cls, js), cls
        assert _hidden_on_paper("." + cls), f".{cls} is printed"


def test_paper_holds_the_list_not_the_controls_around_it():
    for sel in (".r2-rail", ".u-more", ".r2-feedmore", ".r2-favmore", ".ph-back"):
        assert _hidden_on_paper(sel), f"{sel} is printed"
    # The two captures compared are said in words, not dropped.
    assert not _hidden_on_paper(".ph-pick select")
    assert any(".ph-pick select" in sels and "appearance: none" in body for sels, body in _print_rules())
    # No line of any table is cut between two pages.
    assert any(".dt tr" in sels and "break-inside: avoid" in body for sels, body in _print_rules())


def test_no_heading_of_the_sheet_ends_a_page_alone():
    # Firefox takes break-after: avoid without doing it: a heading holds on
    # to room of its own under it instead.
    rules = _print_rules()
    assert any("#print-sheet :is(h1, h2, h3, h4)" in sels and "break-inside: avoid" in body for sels, body in rules)
    after = [body for sels, body in rules if "#print-sheet :is(h1, h2, h3, h4)::after" in sels]
    assert after and re.search(r"height: (\d+)em; margin-bottom: -\1em", after[0])


def test_a_long_word_of_a_note_stays_on_the_paper():
    rules = _print_rules()
    assert any(sels == ["#print-sheet"] and "overflow-wrap: anywhere" in body for sels, body in rules)
    # The domain the sheet is about is not smaller than its title.
    assert any("#print-sheet h1 code" in sels and "font-size: inherit" in body for sels, body in rules)


def test_a_list_of_urls_on_paper_says_the_filters_it_is_cut_to():
    # Under "Every address of the domain", a list cut to one answer or to some
    # years would pass for the whole inventory: the filters in force stay, as
    # words, and the fields left empty, the order and the buttons go.
    assert not _hidden_on_paper(".u-row2")
    # The words and the years are those of the bar, whose field and tokens print.
    for sel in ('.u-row2:not(:has([data-fk="uclear"]))',
                '.u-row2 .u-sel:has(option[value=""]:checked)', ".u-row2 .u-sort", '.u-row2 [data-fk="uclear"]'):
        assert _hidden_on_paper(sel), f"{sel} is printed"
    assert any(".u-row2 .input" in sels and "appearance: none" in body for sels, body in _print_rules())
    # The button that clears them is there only when a filter is in force.
    js = (_FRONTEND / "app.js").read_text(encoding="utf-8")
    assert 'data-fk="uclear"' in js


def test_the_mark_of_the_bar_heads_the_paper():
    # The page printed and the report of the drawer printed carry the mark of
    # the tool that made them, and nothing else of the bar.
    assert not _hidden_on_paper(".navbar")
    assert _hidden_on_paper(".navbar > :not(.nav-brand)")
    assert _hidden_on_paper("body.is-sheet > :not(#print-sheet, .navbar)")
