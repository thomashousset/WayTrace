"""What changed between two captures of a page (services/page_history.py): what
is said to have gone, what is set aside and why, and that no text can hold the
server."""
import random
import time

import pytest

from services import page_history
from services.page_history import (
    ASIDE, CHANGED, COUNTERS, DATES, ELSEWHERE, GONE, PAST_END, SAME, Capture, change_of, counters_of, side_by_side, text_of,
)


def _change(one, other, counters=frozenset(), **options):
    a, b = text_of(one, **options), text_of(other, **options)
    return change_of(a, b, counters)


def _gone(one, other, **options):
    a, b = text_of(one, **options), text_of(other, **options)
    change = change_of(a, b)
    return ([line for line, said in zip(a.lines, change.before) if said == GONE],
            [line for line, said in zip(b.lines, change.after) if said == GONE])


TEAM = "Home\nContact\nOur team\nAlain Durand, technical director\nSofia Keller, engineering\nOpen at nine"


def test_the_line_that_went_and_the_one_that_came():
    after = TEAM.replace("Alain Durand, technical director", "Oliver Grant, press")
    assert _gone(TEAM, after) == (["Alain Durand, technical director"], ["Oliver Grant, press"])
    assert _change(TEAM, after).status == CHANGED


def test_the_same_lines_say_nothing_changed():
    change = _change(TEAM, TEAM.upper().replace("OPEN AT NINE", "Open  at nine"))
    assert (change.status, change.removed, change.added, change.set_aside()) == (SAME, 0, 0, {})


def test_an_order_that_varies_is_not_a_change():
    change = _change(TEAM, "\n".join(reversed(TEAM.split("\n"))))
    assert change.status == ASIDE and change.set_aside() == {"order": True}


@pytest.mark.parametrize("one,other", [
    ("Today is Monday 12 March 2012", "Today is Tuesday 9 January 2013"),
    ("Mis à jour le 3 février 2014", "Mis à jour le 21 août 2015"),
    ("Last update: 2014-03-12", "Last update: 2015-11-02"),
    ("Posted 12/03/2014 at 10:42", "Posted 14/03/2014 at 08:05"),
    ("Updated 3 hours ago", "Updated 12 minutes ago"),
    ("© 2004-2012 Acme Industries", "© 2004-2013 Acme Industries"),
    ("Copyright Acme 2012", "Copyright Acme 2013"),
])
def test_a_date_that_varies_is_set_aside(one, other):
    change = _change(f"Acme\n{one}", f"Acme\n{other}")
    assert (change.status, change.set_aside()) == (ASIDE, {DATES: 1})


@pytest.mark.parametrize("one,other", [
    ("Visitors: 12345", "Visitors: 12999"),
    ("12 345 visiteurs depuis janvier 2004", "13 001 visiteurs depuis janvier 2004"),
    ("35 comments", "36 comments"),
    ("Page generated in 0.123 seconds", "Page generated in 0.371 seconds"),
])
def test_a_line_that_says_it_counts_is_a_counter(one, other):
    change = _change(f"Acme\n{one}", f"Acme\n{other}")
    assert (change.status, change.set_aside()) == (ASIDE, {COUNTERS: 1})


@pytest.mark.parametrize("one,other", [
    ("12 rue de la Paix, 75002 Paris", "14 rue de la Paix, 75002 Paris"),
    ("Tel. 01 99 00 12 34", "Tel. 01 99 00 56 78"),
    ("Online support: 01 99 00 12 34", "Online support: 01 99 00 56 78"),
    ("Tel. 01.99.00.12.34", "Tel. 01.99.00.56.78"),
    ("SIREN 123456782", "SIREN 987654321"),
    ("Price 120 €", "Price 130 €"),
    ("Members pay 120 €", "Members pay 130 €"),
    ("Running WordPress 3.10.12", "Running WordPress 3.10.13"),
    ("Founded in 1987", "Founded in 1992"),
    ("Server 10.12.4.17", "Server 10.12.4.18"),
    ("Alain Durand, 12 March 2012", "Sofia Keller, 9 January 2013"),
])
def test_a_number_that_may_matter_is_a_change(one, other):
    assert _gone(f"Acme\n{one}", f"Acme\n{other}") == ([one], [other])


def test_a_number_other_in_each_of_three_captures_is_a_counter_and_two_do_not_tell():
    said = [text_of(f"Acme\nRef {n}\nSuite 300") for n in (17, 52, 81)]
    assert counters_of(said) == {"ref #"}
    assert counters_of(said[:2]) == set()
    assert _change("Acme\nRef 17", "Acme\nRef 52", {"ref #"}).status == ASIDE
    # Steady once: an address that moved, not a counter.
    assert counters_of([text_of(f"Suite {n}") for n in (300, 500, 500, 700)]) == set()


def test_a_line_cut_otherwise_or_moved_into_another_is_still_there():
    one = "Welcome\nWe are Acme, in Lyon since 1987.\nWe make pumps.\nContact us"
    other = "Welcome\nWe are Acme, in Lyon\nsince 1987. We make pumps.\nContact us"
    change = _change(one, other)
    assert change.status == ASIDE and change.set_aside() == {ELSEWHERE: 2}


def test_a_name_that_only_shares_words_with_the_page_has_gone():
    one = "Alain Durand Technical director\nSofia Keller Sales"
    other = "Alain Petit Sales\nSofia Durand Technical director"
    assert _gone(one, other)[0] == ["Alain Durand Technical director", "Sofia Keller Sales"]


def test_nothing_is_said_to_have_gone_after_the_end_of_a_text_that_was_cut():
    one = "\n".join(f"Article {chr(97 + i)}" for i in range(20)) + "\nAlain Durand\nLegal notice"
    a = text_of(one)
    b = text_of("\n".join(["News"] + one.split("\n")[:10]), cut=True)
    change = change_of(a, b)
    assert change.removed == 0 and change.set_aside()[PAST_END] == 12 and change.added == 1
    # What went before that end did go.
    b = text_of("\n".join(line for line in one.split("\n")[:10] if line != "Article d"), cut=True)
    assert [a.lines[i] for i, said in enumerate(change_of(a, b).before) if said == GONE] == ["Article d"]


def test_a_text_kept_to_the_limit_is_a_text_that_was_cut():
    from db import FTS_MAX_CHARS_PER_PAGE
    whole = "\n".join(f"Article number {i:05d}x" for i in range(5000))
    assert text_of(whole[:FTS_MAX_CHARS_PER_PAGE]).cut and not text_of(whole[:FTS_MAX_CHARS_PER_PAGE - 1]).cut


def test_a_long_paragraph_is_compared_sentence_by_sentence():
    one = " ".join(f"This is sentence {w} of the page, long enough to be read." for w in "abcdefgh")
    other = one.replace("This is sentence d of the page, long enough to be read. ", "")
    assert _gone(one, other) == (["This is sentence d of the page, long enough to be read."], [])


def test_a_text_kept_on_one_line_by_an_older_version_still_gives_the_name_that_went():
    menu = " ".join(f"word{i}" for i in range(60))
    one, other = f"{menu} Alain Durand Technical director {menu[::-1]}", f"{menu} {menu[::-1]}"
    gone, _ = _gone(one, other, by_line=False)
    assert gone and "Alain Durand Technical director" in " ".join(gone)


# --- side by side --------------------------------------------------------------

def _written(blocks, op):
    """The text of one side, put back together from the blocks."""
    out = []
    for block in blocks:
        if block["op"] == "same":
            out += block["lines"]
        else:
            out += [row["text"] for row in block["rows"] if row["op"] == op]
    return out


def test_both_texts_can_be_read_back_from_the_comparison():
    rng = random.Random(3)
    pool = ["Home", "Contact", "Alain Durand", "Visitors: 1", "Visitors: 2", "12 March 2012", "13 March 2012", "a b c d", "a b x d", "Lyon"]
    for _ in range(500):
        one, other = ([rng.choice(pool) for _ in range(rng.randint(0, 14))] for _ in range(2))
        a, b = text_of("\n".join(one)), text_of("\n".join(other))
        change, blocks = side_by_side(a, b)
        assert _written(blocks, "removed") == one and _written(blocks, "added") == other
        rows = [row for block in blocks if block["op"] == "change" for row in block["rows"]]
        assert sum(r["op"] == "removed" and "set_aside" not in r for r in rows) == change.removed
        assert sum(r["op"] == "added" and "set_aside" not in r for r in rows) == change.added
        for row in rows:
            assert "parts" not in row or "".join(text for _, text in row["parts"]) == row["text"]


def test_the_words_that_differ_are_marked_and_the_two_states_of_a_line_stand_together():
    _, blocks = side_by_side(text_of("Team\nOffice at 12 rue de la Paix, Paris\nVisitors: 12"),
                             text_of("Team\nOffice at 14 rue de la Paix, Paris\nVisitors: 15"))
    assert blocks[0] == {"op": "same", "lines": ["Team"]}
    assert blocks[1]["real"] is True
    assert blocks[1]["rows"] == [
        {"op": "removed", "text": "Office at 12 rue de la Paix, Paris", "parts": [[0, "Office at "], [1, "12"], [0, " rue de la Paix, Paris"]]},
        {"op": "added", "text": "Office at 14 rue de la Paix, Paris", "parts": [[0, "Office at "], [1, "14"], [0, " rue de la Paix, Paris"]]},
        {"op": "removed", "text": "Visitors: 12", "parts": [[0, "Visitors: "], [1, "12"]], "set_aside": COUNTERS},
        {"op": "added", "text": "Visitors: 15", "parts": [[0, "Visitors: "], [1, "15"]], "set_aside": COUNTERS},
    ]


def test_a_block_where_all_is_set_aside_is_not_a_real_change():
    change, blocks = side_by_side(text_of("Home\n12 March 2012\nLyon"), text_of("Home\n13 March 2012\nLyon"))
    assert change.status == ASIDE and [b.get("real") for b in blocks] == [None, False, None]


# --- hostile texts ----------------------------------------------------------------

def _random_lines(seed, size=1_000_000):
    rng = random.Random(seed)
    words = ["".join(rng.choices("abcdefghijklmnop", k=rng.randint(2, 9))) for _ in range(20_000)]
    out, length = [], 0
    while length < size:
        out.append(" ".join(rng.choices(words, k=6)) + f" {seed}{len(out)}")
        length += len(out[-1]) + 1
    return "\n".join(out)


SHAPES = {
    "nothing-in-common": lambda k: _random_lines(k),
    "nothing-in-common-on-one-line": lambda k: _random_lines(k).replace("\n", " "),
    "two-lines-in-any-order": lambda k: "\n".join(random.Random(k).choices(["a", "b"], k=500_000)),
    "every-line-moved": lambda k: "\n".join(random.Random(k).sample([str(i) for i in range(4000)], 4000)),
    "each-line-twice-backwards": lambda k: "\n".join(f"x{i // 2} y z" for i in (range(4000) if k == 1 else range(3999, -1, -1))),
    "lines-alike": lambda k: "\n".join(f"{k}{i} the common part of it all {i}" for i in range(4000)),
    "one-word": lambda k: "a" * (999_999 + k),
    "dates-in-a-row": lambda k: ("1/1/" * 60 + "\n") * 4000 + str(k),
    "months-in-a-row": lambda k: ("12 march " * (24 + k) + "\n") * 4000,
    "numbers-in-a-row": lambda k: ("1 " * (100 + k) + "\n") * 4000,
    "counts-in-a-row": lambda k: ("visits a a a " * (15 + k) + "\n") * 4000,
    "digits-in-a-row": lambda k: "1" * (999_999 + k),
}


@pytest.mark.parametrize("shape", SHAPES.values(), ids=SHAPES.keys())
@pytest.mark.parametrize("by_line", [True, False], ids=["lines", "one-line"])
def test_no_pair_of_texts_holds_the_server(shape, by_line):
    """1 MB each, some twenty-five times what is kept of a page. difflib reads
    two texts without a common line in the square of their length."""
    one, other = shape(1), shape(2)
    started = time.thread_time()
    a, b = text_of(one, by_line=by_line), text_of(other, by_line=by_line)
    side_by_side(a, b, counters_of([a, b, a]))
    assert time.thread_time() - started < 4
    assert len(a.lines) <= page_history.MAX_LINES


def test_the_history_of_a_page_stops_when_its_time_is_up(monkeypatch):
    monkeypatch.setattr(page_history, "SECONDS", 0.0)
    captures = [Capture(f"20{y}0101000000", "http://e.com/", y, "l", y, content=(y,), id=str(y)) for y in range(10, 20)]
    out = page_history.history(captures, {c.page: f"text of {c.page}" for c in captures}, by_line=True)
    assert out["partial"] is True and len(out["captures"]) == 10
    assert not any((c["change"] or {}).get("status") == CHANGED for c in out["captures"])


# --- the captures of an address -----------------------------------------------------

def _captures(notes, *texts, partial=False, table=None):
    """Captures of http://e.com/ in 2010, 2011...: each a text, or None when
    none was kept."""
    rows = [[f"{2010 + i}0101000000", "http://e.com/", None] for i in range(len(texts))]
    stored = [(i, row[0], row[1]) for i, (row, text) in enumerate(zip(rows, texts)) if text is not None]
    found = page_history.captures_by_address(rows if table is None else table, stored, notes, partial=partial)
    return found["e.com/"], {i: text for i, text in enumerate(texts) if text is not None}


def _history(*args, **options):
    captures, texts = _captures(*args, **options)
    return page_history.history(captures, texts, by_line=True)["captures"]


def test_nothing_is_said_of_a_capture_whose_text_was_not_kept():
    out = _history({}, "Alain\nLyon", None, "Alain\nLyon", partial=True)
    assert [(c["why"], (c["change"] or {}).get("status")) for c in out] == [(None, "first"), ("limit", None), (None, SAME)]
    assert out[2]["change"]["from"] == out[0]["id"] and out[2]["change"]["passed_over"] == 1


@pytest.mark.parametrize("kind", ["challenge", "outage", "shell"])
def test_an_anti_robot_screen_takes_nothing_off_the_page(kind):
    out = _history({"e.com/": [["20110101000000", kind]]}, "Alain\nLyon", "One moment", "Sofia\nLyon")
    assert out[1]["change"] is None and out[1]["why"] == kind
    assert (out[2]["change"]["gone"], out[2]["change"]["new"]) == (["Alain"], ["Sofia"])


@pytest.mark.parametrize("kind", ["challenge", "outage", "shell"])
def test_a_screen_captured_twice_takes_nothing_off_the_page_the_second_time(kind):
    notes = {"e.com/": [["20110101000000", kind], ["20120101000000", "same", "20110101000000", None]]}
    out = _history(notes, "Alain\nLyon\nSofia", "One moment", None, "Alain\nLyon\nSofia")
    assert [c["why"] for c in out[1:3]] == [kind, kind] and not (out[2]["change"] or {}).get("removed")
    assert (out[3]["change"]["status"], out[3]["change"]["from"]) == (SAME, out[0]["id"])


def test_the_twin_of_a_screen_at_another_address_is_a_screen_too():
    """Its history opened alone, /equipe has a twin at /equipe/: its notes
    were left out with the other addresses."""
    table = [["20100101000000", "http://e.com/equipe", None], ["20110101000000", "http://e.com/equipe/", None],
             ["20120101000000", "http://e.com/equipe", None]]
    stored = [(0, *table[0][:2]), (1, *table[1][:2])]
    notes = {"e.com/equipe/": [["20110101000000", "shell"], ["20110101000000", "truncated"]],
             "e.com/equipe": [["20120101000000", "same", "20110101000000", "http://e.com/equipe/"]]}
    twin = page_history.captures_by_address(table, stored, notes, partial=False, only="e.com/equipe")["e.com/equipe"][1]
    assert (twin.why, twin.cut, twin.page) == ("shell", True, 1)


@pytest.mark.parametrize("partial", [False, True])
def test_the_twin_of_an_empty_capture_is_empty_too(partial):
    table = [[f"20{y}0101000000", "http://e.com/a", None] for y in (10, 11, 12)]
    notes = {"e.com/a": [["20110101000000", "empty"], ["20120101000000", "same", "20110101000000", None]]}
    twin = page_history.captures_by_address(table, [(0, *table[0][:2])], notes, partial=partial)["e.com/a"][2]
    assert (twin.why, twin.page) == ("empty", None)


def test_an_older_scan_wrote_no_note_and_its_screens_are_known_by_what_they_say():
    out = _history(None, "Alain\nLyon", "Checking your browser before accessing e.com", "Alain\nLyon")
    assert out[1]["why"] == "challenge" and out[2]["change"]["status"] == SAME


def test_a_capture_with_the_content_of_another_has_its_text():
    """It was not downloaded: the archive says it is the same bytes."""
    notes = {"e.com/": [["20110101000000", "same", "20100101000000", None]]}
    out = _history(notes, "Alain\nLyon", None, "Sofia\nLyon")
    assert out[1]["text"] == "same_content" and out[1]["change"]["identical"] is True
    # And so the change is dated from it, not from the one downloaded.
    assert out[2]["change"]["from"] == out[1]["id"] and out[2]["change"]["gone"] == ["Alain"]


def test_two_captures_of_the_same_content_are_the_same_even_without_a_text():
    notes = {"e.com/": [["20110101000000", "same", "20100101000000", None]]}
    out = _history(notes, None, None, partial=True)
    assert out[0]["change"] is None and out[1]["text"] is None
    assert out[1]["change"]["status"] == SAME


def _hosts(*rows):
    """Captures of the page, (host, text), one a year from 2010."""
    table = [[f"{2010 + i}0101000000", f"http://{host}/", None] for i, (host, _) in enumerate(rows)]
    stored = [(i, row[0], row[1]) for i, row in enumerate(table)]
    captures = page_history.captures_by_address(table, stored, {}, partial=False)["e.com/"]
    return [(c["change"]["status"], (c["change"].get("from") or "")[:4]) for c in
            page_history.history(captures, dict(enumerate(text for _, text in rows)), by_line=True)["captures"]]


SITE, PARKED = "Home\nAlain Durand\nLyon", "This domain is parked\nBuy it"


def test_a_parking_page_on_the_other_host_does_not_empty_the_site():
    said = _hosts(("www.e.com", SITE), ("e.com", PARKED), ("www.e.com", SITE), ("e.com", PARKED), ("www.e.com", SITE.replace("Lyon", "Paris")))
    assert said == [("first", ""), ("first", ""), (SAME, "2010"), (SAME, "2011"), (CHANGED, "2012")]


def test_one_site_on_two_hosts_is_one_history():
    said = _hosts(("www.e.com", SITE), ("e.com", SITE + "\nNews"), ("www.e.com", SITE))
    assert said == [("first", ""), (CHANGED, "2010"), (CHANGED, "2011")]


def test_a_site_that_moved_for_good_is_compared_across_the_move():
    said = _hosts(("e.com", SITE), ("e.com", SITE), ("www.e.com", "All new\nSofia Keller"), ("www.e.com", "All new\nSofia Keller"))
    assert said == [("first", ""), (SAME, "2010"), (CHANGED, "2011"), (SAME, "2012")]


def test_a_page_that_broke_off_does_not_prove_what_it_lacks():
    out = _history({"e.com/": [["20110101000000", "truncated"]]}, "Home\nNews\nAlain", "Home\nNews")
    assert out[1]["cut"] is True and out[1]["change"]["removed"] == 0
    assert out[1]["change"]["set_aside"] == {PAST_END: 1}


def test_the_notes_say_only_what_is_out_of_the_ordinary():
    page = {"html": "", "text": "x", "timestamp": "20110101000000"}
    notes = page_history.notes_of([
        {**page, "url": "http://e.com/a"}, {**page, "url": "http://e.com/b", "truncated": True},
        {**page, "url": "http://e.com/c", "text": ""}, {**page, "url": "http://e.com/d", "not_the_page": "outage"},
        {**page, "url": "http://e.com/e", "html": None}, {**page, "url": "http://e.com/f", "text": "x" * 40_000},
        {**page, "url": "http://e.com/g", "text": "", "not_the_page": "empty"}],
        [("http://e.com/a", "20120101000000", "http://e.com/a", "20110101000000"),
         ("http://www.e.com/a", "20130101000000", "http://u:secret12@e.com/a", "20110101000000")])
    assert notes == {"e.com/b": [["20110101000000", "truncated"]], "e.com/c": [["20110101000000", "empty"]],
                     "e.com/d": [["20110101000000", "outage"]], "e.com/f": [["20110101000000", "truncated"]],
                     "e.com/g": [["20110101000000", "empty"]],
                     "e.com/a": [["20120101000000", "same", "20110101000000", None],
                                 ["20130101000000", "same", "20110101000000", "http://u:****@e.com/a"]]}


# --- the values and the whole scan ----------------------------------------------------

RESULTS = {"emails": [{"value": "a@e.com", "pages": "1-2,5"}, {"value": "b@e.com", "pages": "3"}, {"value": "c@e.com", "pages": "1-9"},
                      {"value": "old@e.com"}],
           "highlights": [{"title": "x", "pages": "1"}]}


def test_the_findings_that_went_and_came_with_a_change():
    assert page_history.values_between(RESULTS, [(2, 3), (1, 2)]) == {(2, 3): {"gone": 1, "new": 1}, (1, 2): {"gone": 0, "new": 0}}
    across = page_history.values_across(RESULTS, 2, 3)
    assert across["gone"] == [{"category": "emails", "index": 0, "value": "a@e.com", "seen_later": True}]
    assert across["new"] == [{"category": "emails", "index": 1, "value": "b@e.com", "seen_before": False}]


def _overview(pages, results=None):
    """pages: address -> its texts, one a year from 2010."""
    table, stored, texts = [], [], {}
    for address, of in pages.items():
        for i, text in enumerate(of):
            table.append([f"{2010 + i}0101000000", "http://" + address, None])
            stored.append((len(texts), table[-1][0], table[-1][1]))
            texts[len(texts)] = text
    overview = page_history.Overview(True)
    for address, captures in page_history.captures_by_address(table, stored, {}, partial=False).items():
        overview.add(address, captures, texts)
    return overview.result(results)


def test_a_menu_that_changed_everywhere_does_not_hide_the_page_that_lost_a_name():
    old, new = "Home\nShop\nBlog\nJobs", "Start\nStore\nNews\nCareers"
    pages = {f"e.com/{i}": [f"{old}\nPage {'abcdefghijkl'[i]}", f"{new}\nPage {'abcdefghijkl'[i]}"] for i in range(12)}
    pages["e.com/team"] = [f"{old}\nAlain Durand\nSofia Keller", f"{new}\nSofia Keller"]
    out = _overview(pages)
    assert out["pages"][0]["address"] == "e.com/team"
    step = out["pages"][0]["steps"][0]
    assert (step["removed"], step["added"], step["shared"]) == (1, 0, {"removed": 4, "added": 4})
    # The others are in the list, after it: their menu did change.
    assert out["counts"]["changed"] == 13 and len(out["pages"]) == 13


def test_every_page_read_is_counted_once_in_the_list():
    out = _overview({"e.com/a": ["Alain", "Sofia"], "e.com/b": ["x y", "x y"], "e.com/c": ["z"], "e.com/d": ["On 12 March 2012", "On 13 March 2012"]})
    counts = out["counts"]
    assert (counts["pages"], counts["changed"], counts["same"], counts["once"], counts["set_aside"]) == (4, 1, 1, 1, 1)
    assert [p["address"] for p in out["pages"]] == ["e.com/a", "e.com/d"]


def test_the_list_stops_when_its_time_is_up_and_says_so(monkeypatch):
    monkeypatch.setattr(page_history, "SECONDS", 0.0)
    out = _overview({"e.com/a": ["Alain", "Sofia"], "e.com/b": ["Alain", "Sofia"]})
    assert out["partial"] is True and out["counts"]["not_compared"] == 2
