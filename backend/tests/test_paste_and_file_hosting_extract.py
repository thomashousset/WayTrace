"""paste_and_file_hosting: pastes and drops, the Mega key never kept."""
from __future__ import annotations

import pytest

from tests.category_cases import found, values


def test_pastebin_gist_and_mega_with_its_key():
    page = ('<a href="https://pastebin.com/Ab12Cd34">p</a><a href="https://gist.github.com/jdoe/0123456789abcdef0123456789abcdef">g</a>'
            '<a href="https://mega.nz/#!AbCdEfGh!ijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXY">m</a>')
    items = {i["value"]: i for i in found("paste_and_file_hosting", page)}
    assert set(items) == {"pastebin:Ab12Cd34", "gist:jdoe/0123456789abcdef0123456789abcdef", "mega:#!AbCdEfGh"}
    assert items["mega:#!AbCdEfGh"]["has_key"] is True
    assert "ijklmnopqrstuvwxyz" not in str(items)


@pytest.mark.parametrize("html,expected", [
    ('<a href="http://dl.free.fr/abcDEF1234">f</a>', "free_fr:abcDEF1234"),
    ('<a href="https://we.tl/t-AbCdEf1234">w</a>', "wetransfer:t-AbCdEf1234"),
    ('<a href="https://cloud.acme.fr/index.php/s/AbCdEfGhIjKlMnO">n</a>', "nextcloud:cloud.acme.fr/index.php/s/AbCdEfGhIjKlMnO"),
    ('<a href="https://jsfiddle.net/jdoe/abc123de/">j</a>', "jsfiddle:jdoe/abc123de"),
])
def test_other_services(html, expected):
    assert values("paste_and_file_hosting", html) == [expected]


@pytest.mark.parametrize("html", [
    '<a href="https://pastebin.com/archive">a</a> <a href="https://mega.nz/pro">m</a>',
    '<a href="https://acme.fr/s/short">x</a>',
    '<a href="https://www.acme.fr/s/AbCdEfGhIjKlMnO">not a cloud host</a>',
    '<a href="https://wetransfer.com/">w</a>',
    "<p>Use Pastebin or Mega to share.</p>",
])
def test_service_pages_and_generic_paths_are_nothing(html):
    assert values("paste_and_file_hosting", html) == []


@pytest.mark.parametrize("html,expected", [
    # An embedded pen and the same pen linked: one value, its id kept.
    ('<iframe src="//codepen.io/chriscoyier/embed/preview/gfdDu?height=300"></iframe>'
     '<a href="https://codepen.io/chriscoyier/pen/gfdDu">p</a>', ["codepen:chriscoyier/pen/gfdDu"]),
    # An anonymous fiddle embedded: its id, not "embedded".
    ('<iframe src="//jsfiddle.net/a1b2c3d4/embedded/result,js/"></iframe>', ["jsfiddle:a1b2c3d4"]),
    ('<iframe src="//jsfiddle.net/jdoe/abc123de/embedded/"></iframe>', ["jsfiddle:jdoe/abc123de"]),
    # Pages of Pastebin with eight letters.
    ('<a href="https://pastebin.com/trending">t</a><a href="https://pastebin.com/settings">s</a>', []),
])
def test_an_embedded_pen_or_fiddle_and_the_pages_of_pastebin(html, expected):
    assert values("paste_and_file_hosting", html) == expected
