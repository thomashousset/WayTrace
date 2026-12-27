"""The text of a page as a reader sees it: its lines, its table cells.

``ctx.visible_text`` joins the text nodes with spaces, which loses two things.
An address cut by a tag ("info<b>@</b>acme.fr") reads as three words; and
nothing tells the name in one cell of a table from the function in the next,
or a heading from the paragraph under it. A person, a labelled number or a
postal address is recognised by what stands beside it, so the categories that
read them share this text: "\\n" where the page starts a line, "\\t" between the
cells of a row, and nothing where a tag does not separate two letters on
screen. Computed once a page, on the tree the phone numbers already need.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from selectolax.parser import HTMLParser

from .helpers import limit_nesting, remove_nodes

# Tags whose content is never visible prose: SVG coordinates, CSS decimals,
# the literals of a script.
NOISE_TAGS = ("script", "style", "svg", "noscript", "template")

_BLOCKS = frozenset("""
    address article aside blockquote body br caption center dd details dialog dir div dl dt fieldset
    figcaption figure footer form frameset h1 h2 h3 h4 h5 h6 header hr legend li main menu nav ol
    optgroup option p pre section select summary table tbody textarea tfoot thead tr ul title
""".split())
_CELLS = frozenset(("td", "th"))
_HEADINGS = frozenset(("h2", "h3", "h4", "h5", "h6"))
# Characters of text read, to the end of the piece that goes past it.
MAX_READ = 1_000_000

_FRAMES_RE = re.compile(r"</?(?:frameset|noframes)\b[^<>]{0,1000}>", re.IGNORECASE)
_BLANKS_RE = re.compile(r"\s+")
# Zero-width characters and soft hyphens: on screen they are not there.
_UNSEEN = {0x200B: None, 0xFEFF: None, 0x00AD: None}


@dataclass
class PageText:
    text: str = ""
    # The same in lower case, to ask whether a word is there at all before
    # running what needs it.
    low: str = ""
    # (start, end) of each heading in ``text``.
    headings: list[tuple[int, int]] = field(default_factory=list)
    # The rows of each table, a row being the text of its cells.
    tables: list[list[list[str]]] = field(default_factory=list)


def frameless(html: str, tree: HTMLParser | None = None) -> HTMLParser:
    """The tree of ``html`` (``tree``, when it is parsed already), a page of
    frames read without its <frameset> and <noframes> tags: the parser takes
    the content of <noframes> for text, and what the page says to a reader,
    with its links and its forms, is there. The <frame>s themselves are in
    ``tree`` only."""
    if tree is None:
        tree = HTMLParser(limit_nesting(html))
    if tree.body is None or tree.body.tag == "frameset":
        tree = HTMLParser(limit_nesting(_FRAMES_RE.sub("", html)))
    return tree


def without_noise(html: str) -> HTMLParser:
    """The page without its NOISE_TAGS: a parse of its own, so the shared
    ``ctx.tree`` keeps the scripts other categories read."""
    tree = frameless(html)
    for tag in NOISE_TAGS:
        remove_nodes(tree.css(tag))
    return tree


def quiet_tree(ctx) -> HTMLParser:
    tree = ctx.cache.get("quiet_tree")
    if tree is None:
        tree = ctx.cache["quiet_tree"] = without_noise(ctx.html)
    return tree


def page_text(ctx) -> PageText:
    page = ctx.cache.get("page_text")
    if page is None:
        root = quiet_tree(ctx).body
        page = ctx.cache["page_text"] = _read(root) if root is not None else PageText()
    return page


def holds(low: str, words) -> bool:
    """One of ``words`` is in the lower-case text ``low``."""
    return any(word in low for word in words)


def _read(root) -> PageText:
    """One walk over the nodes, by hand rather than recursively."""
    page = PageText()
    out: list[str] = []
    size = 0
    spaced = True                           # the text so far ends with a blank
    gap = ""                                # what separates the next text from the last
    above: list[tuple] = []                 # the elements being read
    tables: list[list[list[str]]] = []      # the tables being read, the innermost last
    node = root.child
    while node is not None:
        tag = node.tag
        child = None
        if tag == "-text":
            piece = node.text_content or ""
            if piece:
                if not piece.isspace():
                    if gap:
                        out.append(gap)
                        size += 1
                        gap = ""
                        spaced = True
                    piece = _BLANKS_RE.sub(" ", piece)
                    if not piece.isascii():
                        piece = piece.translate(_UNSEEN)
                    if spaced:
                        piece = piece.lstrip(" ")
                    spaced = piece.endswith(" ")
                    out.append(piece)
                    size += len(piece)
                    if size > MAX_READ:
                        break
                elif not (gap or spaced):
                    out.append(" ")
                    size += 1
                    spaced = True
        else:
            if tag in _BLOCKS:
                gap = "\n"
                if tag == "table":
                    tables.append([])
                elif tag == "tr" and tables:
                    tables[-1].append([])
            elif tag in _CELLS:
                gap = "\n" if gap == "\n" else "\t"
            child = node.child
            if child is None and tag == "table":
                tables.pop()
        if child is not None:
            above.append((node, tag, len(out)))
            node = child
            continue
        following = node.next
        while following is None and above:
            node, tag, start = above.pop()
            if tag in _BLOCKS:
                gap = "\n"
                if tag in _HEADINGS and len(out) > start:
                    page.headings.append((start, len(out)))
                elif tag == "table" and tables:
                    rows = tables.pop()
                    if len(rows) > 1:
                        page.tables.append(rows)
            elif tag in _CELLS:
                gap = "\t"
                # A cell that holds a whole layout is not one of a list.
                if tables and tables[-1] and len(out) - start <= 40:
                    tables[-1][-1].append("".join(out[start:]).strip()[:200])
                elif tables and tables[-1]:
                    tables[-1][-1].append("")
            following = node.next
        node = following
    # Offsets counted in pieces become offsets in the text.
    ends = {i for span in page.headings for i in span}
    if ends:
        at, position = 0, {}
        for i, piece in enumerate(out):
            if i in ends:
                position[i] = at
            at += len(piece)
        position[len(out)] = at
        page.headings = [(position[a], position[b]) for a, b in page.headings]
    page.text = "".join(out)
    page.low = page.text.lower()
    return page

