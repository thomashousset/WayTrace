"""The text kept of a page has the lines a reader sees (services/page_lines.py),
and what is masked in it does not depend on them."""
import random
import time

import pytest

from routers.scan import _hide_from_every_page, _searchable_text
from services.page_lines import BREAK, put_back, with_breaks


def _lines(html):
    return _searchable_text(html).split("\n")


def test_what_starts_a_line_on_screen_starts_one_in_the_text():
    html = """<body><h1>Our team</h1><p>Alain <b>Durand</b>, technical
        director</p>Reception<br>Second floor<ul><li>Lyon<li>Paris</ul></body>"""
    assert _lines(html) == ["Our team", "Alain Durand , technical director", "Reception", "Second floor", "Lyon", "Paris"]


def test_a_row_of_a_table_is_one_line():
    html = "<table><tr><td>Alain Durand</td><td>Technical director</td></tr><tr><td>Sofia</td><td>Sales</td></tr></table>"
    assert _lines(html) == ["Alain Durand Technical director", "Sofia Sales"]


def test_the_lines_of_a_block_of_code_are_its_own_and_those_of_the_source_are_not():
    assert _lines("<pre>one\ntwo\r\n  three</pre><p>four\n five</p>") == ["one", "two", "three", "four five"]


def test_a_page_of_frames_is_read_as_its_noframes_not_as_markup():
    body = ('<H1>Menuiserie Lefèvre</H1><P>Votre navigateur ne gère pas les cadres. Écrivez à '
            '<A HREF="mailto:gerard@menuiserie.example">Gérard</A>.</P>')
    framed = (f'<HTML><HEAD><TITLE>M</TITLE></HEAD><FRAMESET COLS="200,*"><FRAME SRC="/menu.html">'
              f'<NOFRAMES><BODY BGCOLOR="#FFFFFF">{body}</BODY></NOFRAMES></FRAMESET></HTML>')
    assert _lines(framed) == _lines(f"<html><body>{body}</body></html>") == [
        "Menuiserie Lefèvre", "Votre navigateur ne gère pas les cadres. Écrivez à Gérard ."]


def test_the_words_are_those_the_search_had():
    """Only the kind of space between two pieces changed."""
    html = "<div>a <i>b</i><script>no</script><p>c<br>d<style>no</style></p><noscript>no</noscript></div>e"
    assert _searchable_text(html).split() == ["a", "b", "c", "d", "e"]


def test_a_break_character_written_in_the_page_breaks_nothing():
    assert _searchable_text(f"<p>one{BREAK}two</p>") == "one two"


@pytest.mark.parametrize("html", [
    "<div>Password:</div><div>Hunter2xyz!</div><p>After it</p>",
    "<dl><dt>DB_PASSWORD</dt><dd>Hunter2xyz!</dd></dl><p>After it</p>",
    "<p>Password: Hunter2xyz!</p><p>After it</p>",
    "<p>https://deploy:Hunter2xyz!@staging.example.com/ is up</p><p>After it</p>",
])
def test_a_password_is_masked_whatever_the_line_it_stands_on(html):
    text = _searchable_text(html)
    assert "Hunter2" not in text and "****" in text
    assert text.split("\n")[-1] == "After it"


def test_the_lines_come_back_around_what_is_masked():
    html = "".join(f"<p>https://user{i}:Zq8vLm2pXw@host{i}.example.com/</p><p>line {i}</p>" for i in range(40))
    lines = _lines(html)
    assert len(lines) == 80 and lines[1] == "line 0" and lines[79] == "line 39"
    assert lines[2] == "https://user1:****@host1.example.com/"


def test_putting_the_lines_back_only_ever_turns_spaces_into_breaks():
    rng = random.Random(5)
    words = ["a", "bb", "password: Zq8vLm2pXw", "ccc ccc", "https://u:pw12345@h.com/x", "", " d ", "Zq8vLm2pXw", "bb a"]
    for _ in range(2000):
        broken = BREAK.join(" ".join(rng.choice(words) for _ in range(rng.randint(0, 4))) for _ in range(rng.randint(1, 9)))
        masked = broken.replace(BREAK, " ").replace("Zq8vLm2pXw", "****").replace("pw12345", "****")
        out = put_back(masked, broken)
        assert out.split() == masked.split()
        assert "Zq8" not in out and "pw1" not in out


@pytest.mark.parametrize("unit", ["<p>a</p>", "<br>", "<p>Password: Hunter2xyz!</p>", "<p>https://a:bcdefgh@c.de/</p>",
                                  "<table><tr><td>", "<p>" + "a b " * 50 + "</p>"])
def test_a_long_page_is_read_in_a_time_its_size_allows(unit):
    html = "<body>" + unit * (1_000_000 // len(unit))
    started = time.thread_time()
    broken = with_breaks(html)
    put_back(broken.replace(BREAK, " ").replace("bcdefgh", "****").replace("Hunter2xyz!", "****"), broken)
    assert time.thread_time() - started < 4


def test_a_secret_one_page_names_is_hidden_from_the_others():
    """A later capture that dropped the word "Password" would show, beside
    the capture that masks it, what it masks."""
    met: set = set()
    rows = [(str(year), "http://e.com/", _searchable_text(html, met)) for year, html in (
        (2014, "<p>Password: Bois2014prod!</p><p>Open at nine</p>"), (2015, "<p>Use Bois2014prod! to enter</p><p>Open at ten</p>"))]
    assert "Bois2014prod" in rows[1][2]
    hidden = _hide_from_every_page(rows, met)
    assert "Bois2014prod" not in str(hidden)
    assert hidden[1][2] == "Use **** to enter\nOpen at ten"


def test_an_ordinary_word_given_as_a_password_is_not_taken_out_of_the_site():
    met: set = set()
    _searchable_text("<p>Password: acmeindustries</p>", met)
    assert _hide_from_every_page([("2014", "u", "acmeindustries, since 1987")], met)[0][2] == "acmeindustries, since 1987"
