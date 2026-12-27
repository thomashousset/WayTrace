"""The visible text of a page, with the lines a reader sees.

The page index keeps the text of the pages for the search. It used to be one
long line: every tag was replaced by a space, and nothing told the end of a
heading from the start of the paragraph under it. A search does not need to
know; comparing two captures of a page does (services/page_history.py), since
"the third line of the team list went" can only be said of a text that has
lines. A line break now stands where the page breaks one, in the place of that
space: not one character more is kept.

The passwords are masked on the text as it was, on one line: a name and its
value can stand on two lines ("Password" over "hunter2"), and what tells them
apart from ordinary words reads across the space between them. The breaks are
put back afterwards (``put_back``), so what is masked does not depend on them.
"""
from __future__ import annotations

import re

from services.extractor.helpers import remove_nodes
from services.extractor.page_text import frameless

# Stands for a line break while the text is being read and masked: white space
# to every pattern, and nothing a page writes (it is dropped from its text).
BREAK = "\x1e"

# The elements a browser puts on lines of their own. The cells of a table are
# not here: a row reads as one line, "Alain Durand  Technical director".
_BLOCKS = frozenset("""
    address article aside blockquote body br caption center dd details dialog dir div dl dt fieldset
    figcaption figure footer form frameset h1 h2 h3 h4 h5 h6 header hr legend li main menu nav ol
    optgroup option p pre section select summary table tbody textarea tfoot thead tr ul
""".split())
# Characters of text read from a page, to the end of the piece that goes past
# it: ten times what is kept of one (db.FTS_MAX_CHARS_PER_PAGE).
MAX_READ = 400_000
# Where the line breaks of the source are line breaks on screen.
_AS_WRITTEN = frozenset(("pre", "textarea", "xmp", "listing", "plaintext"))

_BLANKS = re.compile(r"[^\S\x1e]+")
_AROUND_A_BREAK = re.compile(r" ?\x1e[ \x1e]*")


def with_breaks(html: str | None) -> str:
    """The visible text of a page: its pieces separated by a space, or by
    BREAK where the page starts a new line. Scripts, styles and templates are
    left out. Best effort: a page that cannot be parsed has no text."""
    if not html:
        return ""
    try:
        # A page of frames is read as its <noframes>, not as the markup the
        # parser takes it for.
        tree = frameless(html)
        # Not node.decompose() in a loop: on a tag left open the engine frees
        # tens of thousands of attributes one at a time and rescans the list
        # each time (28 s for a 2 MB page). remove_nodes bounds that case.
        remove_nodes(tree.css("script, style, noscript, template"))
        root = tree.body or tree.root
        return _read(root) if root is not None else ""
    except Exception:
        return ""


def _read(root) -> str:
    """The text nodes under ``root``, in order. Walked by hand rather than
    recursively, and only once: 0.01 to 0.05 s a megabyte of page."""
    out: list[str] = []
    above: list[tuple] = []       # (node, starts a line, keeps its own breaks)
    node, broken, as_written, held = root.child, False, False, 0
    while node is not None:
        tag = node.tag
        child, block = None, False
        if tag == "-text":
            text = (node.text_content or "").strip()
            if text:
                if held > MAX_READ:
                    break
                held += len(text)
                if BREAK in text:
                    text = text.replace(BREAK, " ")
                if out:
                    out.append(BREAK if broken else " ")
                out.append(re.sub(r"\r\n?|\n", BREAK, text) if as_written else text)
                broken = False
        else:
            block = tag in _BLOCKS
            broken = broken or block
            child = node.child
        if child is not None:
            above.append((node, block, as_written))
            as_written = as_written or tag in _AS_WRITTEN
            node = child
            continue
        following = node.next
        while following is None and above:
            node, block, as_written = above.pop()
            broken = broken or block
            following = node.next
        node = following
    return "".join(out)


def put_back(masked: str, broken: str) -> str:
    """``masked`` with the line breaks of ``broken``.

    ``broken`` is what with_breaks gave, ``masked`` the same text on one line
    (each BREAK a space) once its passwords were replaced. The lines of the
    first are looked for in the second, in order. One that is not there word
    for word holds something masked: it starts where the one before it ended,
    and the next line found word for word tells where it stops. By
    construction the result is ``masked`` with some of its spaces turned into
    breaks, and blanks run together: nothing masked can come back."""
    breaks: list[int] = []
    at = behind = 0               # where the next line should be, and how far past it that can be
    left = _MAX_LOOKED_THROUGH
    for line in broken.split(BREAK):
        whole = not behind and masked.startswith(line, at)
        if behind:
            window = behind + len(line) + 1
            left -= window
            if left < 0:
                break
            start = masked.find(f" {line}", at, at + window) + 1 if len(line) >= _TELLING else 0
            whole = start > 0
            if not whole and len(line) > _BEGINNING:
                # Something is masked in this one too: how it begins.
                start = masked.find(f" {line[:_BEGINNING]}", at, at + window) + 1
            if not start:
                behind += len(line) + 1
                continue
            at = start
        breaks.append(at - 1)
        behind = 0 if whole else len(line) + _SLACK
        at += len(line) + 1 if whole else 1
    pieces, last = [], 0
    for cut in breaks:
        if last <= cut < len(masked) and masked[cut] == " ":
            pieces.append(masked[last:cut])
            last = cut + 1
    pieces.append(masked[last:])
    text = _BLANKS.sub(" ", BREAK.join(pieces)).strip(" " + BREAK)
    return _AROUND_A_BREAK.sub("\n", text)


# A mask is four characters where the password was up to 400: how much further
# than its own length a line that holds some can end.
_SLACK = 400
# A shorter line says nothing of where it is once the count of them is lost.
_TELLING = 3
# Characters by which a line that masks something is known.
_BEGINNING = 8
# Characters looked through for lines, whatever the page: one that masks
# something on each of its lines ends on one line rather than cost more.
_MAX_LOOKED_THROUGH = 20_000_000
