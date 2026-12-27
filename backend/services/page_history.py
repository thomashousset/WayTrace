"""What changed on a page from one capture to the next.

A scan reads several captures of the same address and keeps the visible text
of each for the page search (db.index_scan_pages: 600 pages at most, 40 000
characters of each, passwords masked). This compares those texts: the line, the
name or the address that one capture shows and the next one no longer does.
Nothing is asked of an archive, and no text is kept that was not already.

What is compared
----------------
The captures of one address, in the order of their dates, each with the last
one before it that can be compared. A capture cannot be when its text was not
kept, or when it is not the page (an anti-robot screen, an outage, the empty
shell of an application): it is passed over, and the change is dated by the two
captures around it. Nothing is ever said to have gone from a page on the ground
of a capture nobody read. A capture that was not downloaded because the archive
gives it the content of one that was has the text of that one, so it dates a
change more closely. The bare domain and www. are one address, unless the two
are captured in turn with nothing in common (_two_sites): each is then
compared with itself.

A text can be cut: at the 40 000 characters kept, at the 4 000 lines compared,
or because the page itself broke off. What one text has after the last line the
other shares with it is then not said to have gone, nor to be new
(``past_end``).

What is not a change
--------------------
Set aside, counted apart and always shown in the comparison, never dropped:

* ``elsewhere``  the words of the line are still on the page, in the same order,
                 somewhere else: a menu that moved, a paragraph cut otherwise.
                 White space, capitals and the shape of quotes do not count.
* ``dates``      the same line but for a date, or for the year of a copyright.
* ``counters``   the same line but for a number, when the line says that it
                 counts (visitors, comments, seconds) or when the number is
                 another one in each of at least three captures of the page.
                 Never an amount of money, nor a number long enough to be a
                 telephone or a registration.

Any other number is a change: "12 rue de la Paix" that becomes "14 rue de la
Paix" is what somebody may be looking for.

What it costs
-------------
The pages are hostile. Every step is linear in the text but two, which have a
budget: the alignment of the lines (_align) and the words that differ inside a
line. Two texts of 1 MB with no line in common are compared in well under a
second; difflib would take hours. The callers run all of it in a thread.
"""
from __future__ import annotations

import re
import time
import unicodedata
import zlib
from array import array
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from dataclasses import dataclass, field

from db import FTS_MAX_CHARS_PER_PAGE
from services.extractor.captures import spans_of, wayback_link
from services.extractor.not_the_page import said_not_the_page
from services.extractor.url_credentials_extract import mask_url_passwords
from services.url_inventory import address_of

# Lines of one text that are compared. An ordinary page has a few hundred; the
# text kept of one cannot hold more than this without lines of ten characters.
MAX_LINES = 4000
# Characters of one text, whatever the caller hands over.
MAX_CHARS = 400_000
# A line longer than this is read sentence by sentence.
LONG_LINE = 240
# Work one alignment may do: cells of the exact comparison of small blocks, and
# lines gone through again while looking for landmarks.
_MAX_CELLS = 1_500_000
_SMALL_BLOCK = 40_000
_MAX_PASSES = 40


# ---------------------------------------------------------------------------
# A text as lines
# ---------------------------------------------------------------------------

_SPACES = re.compile(r"\s+")
_SENTENCE_END = re.compile(r"(?<=\w\w[\w)»”\"'][.!?…])\s+")
_SAME_SIGN = str.maketrans({"’": "'", "‘": "'", "`": "'", "“": '"', "”": '"', "«": '"', "»": '"',
                            "–": "-", "—": "-", "‑": "-", "…": "."})


def _sentences(text: str) -> list[str]:
    """A long line, or a whole text kept without its lines, in pieces: at the
    end of its sentences, and what still runs on (a menu, a table) at words
    chosen by what they are, not by where they stand. A word added at the start
    then moves one cut and not all of them."""
    out = []
    for sentence in _SENTENCE_END.split(text):
        if len(sentence) <= LONG_LINE:
            out.append(sentence)
            continue
        piece: list[str] = []
        size = 0
        for word in sentence.split(" "):
            piece.append(word)
            size += len(word) + 1
            if size >= LONG_LINE or (size >= 40 and zlib.crc32(word.encode("utf-8", "replace")) & 7 == 0):
                out.append(" ".join(piece))
                piece, size = [], 0
        if piece:
            out.append(" ".join(piece))
    return out


def _key(line: str) -> str:
    """What two lines share when they say the same thing."""
    if not line.isascii():
        line = unicodedata.normalize("NFC", line).translate(_SAME_SIGN)
    return _SPACES.sub(" ", line).strip().casefold()


@dataclass(slots=True)
class Text:
    """The text of one capture, ready to be compared."""
    lines: list[str]
    keys: list[str]
    cut: bool = False             # it has an end nobody kept


def text_of(text: str, *, by_line: bool = True, cut: bool = False) -> Text:
    """``by_line``: the text was kept with its line breaks. An older scan kept
    it on one line; it is then read sentence by sentence."""
    if len(text) >= FTS_MAX_CHARS_PER_PAGE:
        cut = True
        # Its last line can be half of one.
        text = text[:MAX_CHARS]
        if by_line and "\n" in text:
            text = text[:text.rindex("\n")]
    lines: list[str] = []
    for line in text.split("\n") if by_line else (_SPACES.sub(" ", text).strip(),):
        if len(line) > LONG_LINE or not by_line:
            lines += _sentences(line)
        elif line:
            lines.append(line)
        if len(lines) > MAX_LINES:
            break
    if len(lines) > MAX_LINES:
        lines, cut = lines[:MAX_LINES], True
    keys = [_key(line) for line in lines]
    if not all(keys):
        lines = [line for line, key in zip(lines, keys) if key]
        keys = [key for key in keys if key]
    return Text(lines, keys, cut)


# ---------------------------------------------------------------------------
# Dates and counters
# ---------------------------------------------------------------------------

_MONTH = (r"(?:jan(?:uary|vier)?|feb(?:ruary)?|f[ée]v(?:rier|r)?|mar(?:ch|s)?|apr(?:il)?|avr(?:il)?|may|mai|june?|juin"
          r"|jul(?:y)?|juil(?:let)?|aug(?:ust)?|ao[uû]t|sep(?:t(?:ember|embre)?)?|oct(?:ober|obre)?"
          r"|nov(?:ember|embre)?|dec(?:ember)?|d[ée]c(?:embre)?)")
_WEEKDAY = (r"(?:mon|tues|wednes|thurs|fri|satur|sun)day|mon|tue|wed|thu|fri|sat|sun"
            r"|lundi|mardi|mercredi|jeudi|vendredi|samedi|dimanche")
_DAY, _IN_YEAR = r"(?:0?[1-9]|[12]\d|3[01])", r"(?:0?[1-9]|1[0-2])"
_DATE = re.compile(
    rf"(?:\b(?:{_WEEKDAY})\b\.?,?\s)?(?:"
    rf"(?<![\w.\-/])(?:19|20)\d\d([\-/.]){_IN_YEAR}\1{_DAY}(?![.\-/]?\d)"
    rf"|(?<![\w.\-/])(?:{_DAY}([\-/]){_IN_YEAR}|{_IN_YEAR}([\-/]){_DAY})[\-/](?:(?:19|20)\d\d|\d\d)(?![.\-/]?\d)"
    rf"|(?<![\w.\-/])(?:{_DAY}\.{_IN_YEAR}|{_IN_YEAR}\.{_DAY})\.(?:19|20)\d\d(?![.\-/]?\d)"
    rf"|\b{_DAY}(?:st|nd|rd|th|er)?\s(?:of\s)?{_MONTH}\b\.?,?(?:\s(?:19|20)\d\d\b)?"
    rf"|\b{_MONTH}\b\.?\s{_DAY}(?:st|nd|rd|th)?\b(?:,?\s(?:19|20)\d\d\b)?"
    rf"|\b{_MONTH}\b\.?,?\s(?:19|20)\d\d\b"
    r")")
_AGO = re.compile(r"\b\d{1,4}\s(?:second|minute|hour|day|week|month|year)s?\sago\b"
                  r"|\bil\sy\sa\s\d{1,4}\s(?:secondes?|minutes?|heures?|jours?|semaines?|mois|ans?)\b")
_CLOCK = re.compile(r"(?<![\w.:])\d{1,2}(?::|\s?h\s?)\d{2}(?::\d{2})?(?:\s?[ap]\.?m\b\.?)?(?![\w:])")
_COPYRIGHT = re.compile(r"©|\(c\)|\bcopyright\b")
_YEAR = re.compile(r"(?<![\w.\-/])(?:19|20)\d\d(?:\s?-\s?(?:(?:19|20)\d\d))?(?![\w/]|\.\d)")
_NUMBER = re.compile(r"\d{1,3}(?:[ .,']\d{3})+(?!\d)|\d+")
# Digits enough for a telephone, a registration or an account.
_LONG_NUMBER = re.compile(r"\d(?:[ .\-/()]{0,2}\d){7,}")
_THOUSANDS = re.compile(r"\d{1,3}(?:[ .,']\d{3})+")
_MONEY = re.compile(r"[€$£¥]|\b(?:eur|euros?|usd|gbp|chf|dollars?)\b")
_COUNTED = (r"\b(?:visit(?:or|eur)?s?|visites?|hits?|views?|vues?|lectures?|online|connect[ée]e?s?|comments?|commentaires?"
            r"|repl(?:y|ies)|r[ée]ponses?|messages?|members?|membres?|downloads?|t[ée]l[ée]chargements?|likes?|shares?"
            r"|partages?|followers?|abonn[ée]e?s?|subscribers?|votes?|seconds?|secondes?|sec|ms|queries|requ[êe]tes"
            r"|counter|compteur|results?|r[ée]sultats?)\b")
# Beside the number, three words away at most.
_COUNTS = re.compile(rf"#\W{{0,3}}(?:[\w@]+\W{{1,3}}){{0,3}}?{_COUNTED}|{_COUNTED}\W{{0,3}}(?:[\w@]+\W{{1,3}}){{0,3}}?#")


_DIGIT = re.compile(r"\d")


def _undated(key: str) -> str:
    """The line with its dates replaced, the same line when it has none."""
    if not _DIGIT.search(key):
        return key
    out = _AGO.sub("@", _DATE.sub("@", key))
    if _COPYRIGHT.search(out):
        out = _YEAR.sub("@", out)
    return _CLOCK.sub("@", out) if out != key else key


def _uncounted(key: str) -> str | None:
    """The line with its dates and numbers replaced; None when a number in it
    is not one that counts something (see the module docstring)."""
    if _MONEY.search(key):
        return None
    out = _undated(key)
    for m in _LONG_NUMBER.finditer(out):
        if not _THOUSANDS.fullmatch(m.group(0)):
            return None
    return _NUMBER.sub("#", out)


def counters_of(texts) -> set[str]:
    """The lines, without their numbers, in which the number is another one in
    each capture of the page: three captures at least. Two are not enough to
    tell a counter from a house number."""
    last: dict[str, str] = {}
    seen: Counter = Counter()
    steady: set[str] = set()
    shapes: dict[str, str | None] = {}       # a line that stays is read once
    for text in texts:
        here: dict[str, str] = {}
        twice = set()
        for key in text.keys:
            if key not in shapes:
                shapes[key] = _uncounted(key) if len(key) <= LONG_LINE and _DIGIT.search(key) else None
            shape = shapes[key]
            if shape is None or "#" not in shape:
                continue
            if shape in here:
                twice.add(shape)       # a list: nothing tells which line became which
            here[shape] = key
        steady |= twice
        for shape, key in here.items():
            before = last.get(shape)
            if before is not None:
                if before == key:
                    steady.add(shape)
                seen[shape] += 1
            last[shape] = key
    return {shape for shape, n in seen.items() if n >= 2 and shape not in steady}


# ---------------------------------------------------------------------------
# What became of each line
# ---------------------------------------------------------------------------

ELSEWHERE, DATES, COUNTERS, PAST_END = "elsewhere", "dates", "counters", "past_end"
SET_ASIDE = (DATES, COUNTERS, ELSEWHERE, PAST_END)
GONE = "gone"             # of a line of the first text: a real removal; of the second: a real addition

SAME, ASIDE, CHANGED = "same", "set_aside", "changed"


@dataclass(slots=True)
class Change:
    """What the lines of two texts became. ``before`` and ``after`` say it of
    each line of either: None when the other has it, GONE when it does not, or
    why it is set aside."""
    before: list[str | None]
    after: list[str | None]
    pairs: dict[int, int] = field(default_factory=dict)    # a date or a counter: its line in both
    reordered: bool = False

    @property
    def removed(self) -> int:
        return self.before.count(GONE)

    @property
    def added(self) -> int:
        return self.after.count(GONE)

    @property
    def status(self) -> str:
        if GONE in self.before or GONE in self.after:
            return CHANGED
        return ASIDE if self.reordered or any(self.before) or any(self.after) else SAME

    def set_aside(self) -> dict:
        """How many lines for each reason, a line that has its other half in
        the second text counted once."""
        out = {DATES: self.before.count(DATES), COUNTERS: self.before.count(COUNTERS),
               ELSEWHERE: max(self.before.count(ELSEWHERE), self.after.count(ELSEWHERE)),
               PAST_END: self.before.count(PAST_END) + self.after.count(PAST_END)}
        return {**{k: n for k, n in out.items() if n}, **({"order": True} if self.reordered else {})}


class _Words:
    """The words of a text and which follow which, to tell whether a line of
    another is still in it, wherever its lines are cut."""

    def __init__(self, text: Text) -> None:
        self._words = " ".join(text.keys).split(" ")
        self._runs: dict[int, set] = {}

    def __contains__(self, key: str) -> bool:
        words = key.split(" ")
        # Three words in a row, all along the line: as good as the line itself,
        # and one look-up a word where looking for the line reads the text.
        n = min(3, len(words))
        runs = self._runs.get(n)
        if runs is None:
            mine = self._words
            runs = self._runs[n] = set(mine) if n == 1 else set(zip(*(mine[i:] for i in range(n))))
        if n == 1:
            return key in runs
        return all(run in runs for run in zip(*(words[i:] for i in range(n))))


def _last_shared(keys: list[str], other: set[str]) -> int:
    """Where the last line stands that the other text has too: one written
    once, since a word of the menu comes back at the foot of the page."""
    times = Counter(keys)
    return max((i for i, key in enumerate(keys) if key in other and times[key] == 1), default=-1)


def change_of(a: Text, b: Text, counters: set[str] = frozenset()) -> Change:
    """What became of each line from ``a`` to ``b``. Linear in both."""
    in_a, in_b = set(a.keys), set(b.keys)
    before: list[str | None] = [None if key in in_b else GONE for key in a.keys]
    after: list[str | None] = [None if key in in_a else GONE for key in b.keys]
    change = Change(before, after)
    gone = [i for i, said in enumerate(before) if said]
    new = [j for j, said in enumerate(after) if said]
    if not gone and not new:
        change.reordered = a.keys != b.keys
        return change
    _pair(a, b, gone, new, change, _undated, DATES, lambda shape: True)
    _pair(a, b, gone, new, change, _uncounted, COUNTERS,
          lambda shape: shape in counters or _COUNTS.search(shape) is not None)
    if b.cut:
        end = _last_shared(a.keys, in_b)
        for i in gone:
            if i > end and before[i] == GONE:
                before[i] = PAST_END
    if a.cut:
        end = _last_shared(b.keys, in_a)
        for j in new:
            if j > end and after[j] == GONE:
                after[j] = PAST_END
    if any(before[i] == GONE for i in gone):
        words = _Words(b)
        for i in gone:
            if before[i] == GONE and a.keys[i] in words:
                before[i] = ELSEWHERE
    if any(after[j] == GONE for j in new):
        words = _Words(a)
        for j in new:
            if after[j] == GONE and b.keys[j] in words:
                after[j] = ELSEWHERE
    return change


def _pair(a: Text, b: Text, gone: list[int], new: list[int], change: Change, shape_of, why: str, fits) -> None:
    """Marks the lines that are the same once ``shape_of`` took out what may
    differ, each with one of the other text."""
    waiting: dict[str, list[int]] = defaultdict(list)
    for j in reversed(new):
        if change.after[j] == GONE:
            shape = shape_of(b.keys[j])
            if shape is not None and shape != b.keys[j]:
                waiting[shape].append(j)
    if not waiting:
        return
    for i in gone:
        if change.before[i] != GONE:
            continue
        shape = shape_of(a.keys[i])
        if shape in waiting and waiting[shape] and fits(shape):
            j = waiting[shape].pop()
            change.before[i] = change.after[j] = why
            change.pairs[i] = j


# ---------------------------------------------------------------------------
# The two texts side by side
# ---------------------------------------------------------------------------

class _Budget:
    __slots__ = ("cells",)

    def __init__(self, cells: int = _MAX_CELLS) -> None:
        self.cells = cells


def _align(a: list, b: list, budget: _Budget) -> list[tuple[int, int]]:
    """Which items of the two lists stand for one another, in order.

    The ends they share, then the items each has once, which are landmarks,
    then the same again between two landmarks; a small block left without any
    is compared exactly. A block too large for that is left as it is: whole on
    both sides. What is said to have gone does not rest on this
    (change_of), only the order the lines are shown in."""
    out: list[tuple[int, int]] = []
    todo = [(0, len(a), 0, len(b))]
    passes = _MAX_PASSES * (len(a) + len(b) + 1)
    while todo:
        a0, a1, b0, b1 = todo.pop()
        while a0 < a1 and b0 < b1 and a[a0] == b[b0]:
            out.append((a0, b0))
            a0, b0 = a0 + 1, b0 + 1
        while a0 < a1 and b0 < b1 and a[a1 - 1] == b[b1 - 1]:
            a1, b1 = a1 - 1, b1 - 1
            out.append((a1, b1))
        n, m = a1 - a0, b1 - b0
        if not n or not m:
            continue
        if n * m <= min(_SMALL_BLOCK, budget.cells):
            budget.cells -= n * m
            out += _exact(a, a0, a1, b, b0, b1)
            continue
        passes -= n + m
        if passes < 0:
            continue
        marks = _landmarks(a, a0, a1, b, b0, b1)
        if not marks:
            out += _in_passing(a, a0, a1, b, b0, b1)
            continue
        i0, j0 = a0, b0
        for i, j in marks:
            out.append((i, j))
            todo.append((i0, i, j0, j))
            i0, j0 = i + 1, j + 1
        todo.append((i0, a1, j0, b1))
    out.sort()
    return out


def _landmarks(a, a0, a1, b, b0, b1) -> list[tuple[int, int]]:
    """The items written once on each side, as many as keep their order."""
    times_a, times_b = Counter(a[a0:a1]), Counter(b[b0:b1])
    where = {b[j]: j for j in range(b0, b1) if times_b[b[j]] == 1}
    pairs = [(i, where[a[i]]) for i in range(a0, a1) if times_a[a[i]] == 1 and a[i] in where]
    # The longest run of increasing places.
    ends: list[int] = []
    at: list[int] = []
    back: list[int] = []
    for k, (_i, j) in enumerate(pairs):
        n = bisect_left(ends, j)
        back.append(at[n - 1] if n else -1)
        if n == len(ends):
            ends.append(j)
            at.append(k)
        else:
            ends[n], at[n] = j, k
    out, k = [], at[-1] if at else -1
    while k >= 0:
        out.append(pairs[k])
        k = back[k]
    return out[::-1]


def _in_passing(a, a0, a1, b, b0, b1) -> list[tuple[int, int]]:
    """Items that all come back several times: each takes the next of its kind,
    when it is near."""
    places: dict = defaultdict(list)
    for i in range(a0, a1):
        places[a[i]].append(i)
    out, i = [], a0
    for j in range(b0, b1):
        of = places.get(b[j])
        if of:
            k = bisect_left(of, i)
            if k < len(of) and of[k] - i <= 50:
                out.append((of[k], j))
                i = of[k] + 1
    return out


def _exact(a, a0, a1, b, b0, b1) -> list[tuple[int, int]]:
    """The longest common subsequence of a small block."""
    m = b1 - b0
    rows = [[0] * (m + 1)]
    right = b[b0:b1]
    for i in range(a1 - 1, a0 - 1, -1):
        item, under, row, last = a[i], rows[-1], [0] * (m + 1), 0
        for j in range(m - 1, -1, -1):
            if item == right[j]:
                last = under[j + 1] + 1
            elif under[j] > last:
                last = under[j]
            row[j] = last
        rows.append(row)
    rows.reverse()
    out, i, j = [], 0, 0
    while i < a1 - a0 and j < m:
        if a[a0 + i] == right[j]:
            out.append((a0 + i, b0 + j))
            i, j = i + 1, j + 1
        elif rows[i + 1][j] >= rows[i][j + 1]:
            i += 1
        else:
            j += 1
    return out


def _parts(line: str, kept: set[int], words: list[str]) -> list[list]:
    """The line in runs: [1, "text"] where it differs, [0, "text"] elsewhere,
    the space after a word that differs being no part of it."""
    out: list[list] = []
    for n, word in enumerate(words):
        differs = 0 if n in kept else 1
        if out and out[-1][0] == differs:
            out[-1][1] += word
            continue
        if not differs and out:
            said = out[-1][1].rstrip()
            word, out[-1][1] = out[-1][1][len(said):] + word, said
        out.append([differs, word])
    return out


_WORD = re.compile(r"\S+\s*")


def _word_by_word(one: str, other: str, budget: _Budget, sure: bool) -> tuple[list, list] | None:
    """The two lines, each with the words the other has not. None when they
    have too little in common to be two states of one line."""
    left, right = _WORD.findall(one), _WORD.findall(other)
    budget.cells -= 4 * (len(left) + len(right))
    if not left or not right or len(left) * len(right) > budget.cells:
        return None
    a, b = [_key(w) for w in left], [_key(w) for w in right]
    if not sure:
        shared = sum((Counter(a) & Counter(b)).values())
        if shared * 2 < max(len(a), len(b)):
            return None
    same = _align(a, b, budget)
    return _parts(one, {i for i, _ in same}, left), _parts(other, {j for _, j in same}, right)


def side_by_side(a: Text, b: Text, counters: set[str] = frozenset()) -> tuple[Change, list[dict]]:
    """The change, and both texts in one list of blocks, in reading order:

      {"op": "same", "lines": [...]}
      {"op": "change", "real": bool, "rows": [{"op": "removed" | "added",
        "text": str, "parts"?: [[0 | 1, str], ...], "set_aside"?: str}, ...]}

    ``real`` is false when every line of the block is set aside. ``parts``
    marks with 1 the words the other state of the line has not."""
    change = change_of(a, b, counters)
    budget = _Budget()
    matched = _align(a.keys, b.keys, budget)
    blocks: list[dict] = []
    i = j = 0
    for i1, j1 in [*matched, (len(a.keys), len(b.keys))]:
        if i < i1 or j < j1:
            blocks.append(_block(a, b, range(i, i1), range(j, j1), change, budget))
        if i1 < len(a.keys):
            if not blocks or blocks[-1]["op"] != "same":
                blocks.append({"op": "same", "lines": []})
            blocks[-1]["lines"].append(b.lines[j1])
        i, j = i1 + 1, j1 + 1
    return change, blocks


def _block(a: Text, b: Text, left: range, right: range, change: Change, budget: _Budget) -> dict:
    parts_a: dict[int, list] = {}
    parts_b: dict[int, list] = {}
    other: dict[int, int] = {}        # the other state of a line, shown under it
    low = -1
    free = [j for j in right if change.after[j] == GONE]
    k = 0
    for i in left:
        j = change.pairs.get(i)
        if j is not None and j in right:
            both = _word_by_word(a.lines[i], b.lines[j], budget, True)
        elif change.before[i] == GONE:
            # Its other state is not far down the same block.
            both = None
            for j in free[k:k + 6]:
                both = _word_by_word(a.lines[i], b.lines[j], budget, False)
                if both:
                    k = free.index(j, k) + 1
                    break
        else:
            continue
        if both:
            parts_a[i], parts_b[j] = both
            if j > low:
                other[i] = low = j
    rows, j = [], right.start
    waiting = []                      # lines that went, before one that only changed
    for i in left:
        waiting.append(_row("removed", a.lines[i], change.before[i], parts_a.get(i)))
        if i in other:
            rows += waiting[:-1]
            rows += (_row("added", b.lines[k], change.after[k], parts_b.get(k)) for k in range(j, other[i]))
            rows += (waiting[-1], _row("added", b.lines[other[i]], change.after[other[i]], parts_b.get(other[i])))
            waiting, j = [], other[i] + 1
    rows += waiting
    rows += (_row("added", b.lines[k], change.after[k], parts_b.get(k)) for k in range(j, right.stop))
    return {"op": "change", "real": any("set_aside" not in row for row in rows), "rows": rows}


def _row(op: str, line: str, said: str | None, parts: list | None) -> dict:
    row: dict = {"op": op, "text": line}
    if parts:
        row["parts"] = parts
    if said != GONE:
        row["set_aside"] = said or ELSEWHERE       # the other text has the line, in another place
    return row


# ---------------------------------------------------------------------------
# The captures of an address
# ---------------------------------------------------------------------------

# Why a capture says nothing: its text was not kept, or is not the page's.
NO_TEXT = ("file", "empty", "limit", "other_archive", "not_recorded")
NOT_THE_PAGE = ("challenge", "outage", "shell")


def notes_of(pages: list[dict], same: list[tuple] = ()) -> dict:
    """What a later reading of the kept texts could not know, by address:
    [timestamp, what] for a capture that is not the page, broke off before its
    end or has no visible text, and [timestamp, "same", timestamp, url] for
    one that was not downloaded, with the capture whose content it has (its url
    None when the address is the same). Only those: nothing is written of an
    ordinary page. Stored with the URL inventory, which already says which
    pages the scan read (url_inventory.attach_pages)."""
    out: dict[str, list] = defaultdict(list)
    for page in pages or ():
        address = address_of(page.get("url") or "")
        if page.get("html") is None or address is None or not page.get("timestamp"):
            continue
        said = [page["not_the_page"]] if page.get("not_the_page") else []
        # The text can lose a few characters to a mask after it was cut, and no
        # longer look like one that was.
        cut = page.get("truncated") or len(page.get("text") or "") >= FTS_MAX_CHARS_PER_PAGE
        said += ["truncated"] if cut else []
        # A script has no visible text, and its own was not kept (routers/scan.py).
        if not page.get("text") and not page.get("unextracted") and "empty" not in said:
            said += ["file" if page.get("file") else "empty"]
        out[address] += [[page["timestamp"], what] for what in said]
    for url, timestamp, from_url, from_timestamp in same:
        address = address_of(url)
        if address is not None:
            out[address].append([timestamp, "same", from_timestamp,
                                 None if from_url == url else mask_url_passwords(from_url)])
    return dict(out)


@dataclass(slots=True)
class Capture:
    """A capture the scan read, as this module needs it."""
    timestamp: str
    url: str
    number: int | None = None      # in the scan's table of captures
    link: str = ""
    page: int | None = None        # where its text is kept (db.list_scan_pages)
    why: str | None = None         # why it cannot be compared, one of NO_TEXT or NOT_THE_PAGE
    cut: bool = False              # the page broke off before its end
    content: tuple | None = None   # what it shares with a capture of the same bytes
    id: str = ""

    @property
    def date(self) -> str:
        t = self.timestamp
        return f"{t[:4]}-{t[4:6]}-{t[6:8]}"


def address_asked(text: str) -> str | None:
    """The address a reader gives, with or without its scheme, as the URL
    inventory writes it."""
    text = (text or "").strip()
    return address_of(text if "://" in text[:20] else "http://" + text)


def captures_by_address(table: list | None, stored: list[tuple], notes: dict | None,
                        *, partial: bool, only: str | None = None) -> dict[str, list[Capture]]:
    """The captures the scan read, by address and in the order of their dates.

    ``table`` is the scan's table of captures (None on a scan made before it
    was kept: only the captures with a text are then known), ``stored`` the
    texts kept, (where, timestamp, url), ``notes`` what notes_of wrote (None
    when nothing did), ``partial`` whether the limit on the pages indexed left
    some out."""
    texts = {(timestamp, url): where for where, timestamp, url in stored}
    rows = table if table is not None else [(timestamp, url, None) for _, timestamp, url in sorted(stored, key=lambda r: r[1:])]
    said: dict[tuple, list] = defaultdict(list)
    for address, of in (notes or {}).items():
        if only is None or address == only:
            for note in of:
                said[address, note[0]].append(note)
    out: dict[str, list[Capture]] = defaultdict(list)
    for number, (timestamp, url, link) in enumerate(rows, 1):
        address = address_of(url)
        if address is None or (only is not None and address != only):
            continue
        capture = Capture(timestamp, url, number if table is not None else None, link or wayback_link(timestamp, url),
                          texts.get((timestamp, url)), content=(timestamp, url))
        same = None
        for note in said.get((address, timestamp), ()):
            if note[1] == "same":
                same = (note[2], note[3] or url)
            elif note[1] == "truncated":
                capture.cut = True
            elif capture.why is None:
                capture.why = note[1]
        if capture.page is not None:
            capture.why = capture.why if capture.why in NOT_THE_PAGE else None
        elif same is not None:
            capture.content, capture.page = same, texts.get(same)
            # What is said of its twin is said of it: a screen twice is not
            # the page twice. Read from all the notes: the twin can be at
            # another form of the address, left out of ``said``.
            noted = {n[1] for n in (notes or {}).get(address_of(same[1]) or "", ()) if n[0] == same[0]}
            capture.cut = capture.cut or "truncated" in noted
            capture.why = next((w for w in (*NOT_THE_PAGE, "file", "empty") if w in noted), None)
        if capture.page is None and capture.why is None:
            capture.why = ("not_recorded" if notes is None else "other_archive" if link else
                           "limit" if partial else "not_recorded")
        out[address].append(capture)
    for captures in out.values():
        captures.sort(key=lambda c: (c.timestamp, c.url))
        taken: Counter = Counter()
        for capture in captures:
            taken[capture.timestamp] += 1
            n = taken[capture.timestamp]
            capture.id = capture.timestamp if n == 1 else f"{capture.timestamp}-{n}"
    return dict(out)


def doubt(capture: Capture, text: str) -> str | None:
    """Why this text is not the page's, for a scan that wrote no note of it."""
    return said_not_the_page(text) if capture.why is None else None


# ---------------------------------------------------------------------------
# The history of one address
# ---------------------------------------------------------------------------

# Seconds one reading may take: past them it stops where it is and says so.
SECONDS = 6.0
# Lines quoted beside a change, and characters of each.
QUOTED, QUOTED_CHARS = 3, 160


def _said(change: Change, a: Text, b: Text) -> dict:
    sizes = [sum(len(line) for line, said in zip(text.lines, marks) if said == GONE)
             for text, marks in ((a, change.before), (b, change.after))]
    whole = sum(map(len, a.lines)) + sum(map(len, b.lines))
    return {"status": change.status, "removed": change.removed, "added": change.added,
            "share": round(100 * sum(sizes) / whole) if whole else 0, "set_aside": change.set_aside()}


def _quote(text: Text, marks: list[str | None]) -> list[str]:
    """The longest of the lines that changed, in the order of the page: what
    comes first on a page is its menu."""
    lines = [i for i, said in enumerate(marks) if said == GONE]
    lines = sorted(sorted(lines, key=lambda i: -len(text.lines[i]))[:QUOTED])
    return [line if len(line) <= QUOTED_CHARS else line[:QUOTED_CHARS - 1].rstrip() + "…"
            for line in (text.lines[i] for i in lines)]


class _Reader:
    """The texts of the captures, cut into lines when they are asked for. The
    last few stay: a capture is compared with the one before it."""

    _KEPT = 4

    def __init__(self, texts: dict[int, str], by_line: bool) -> None:
        self._texts, self._by_line = texts, by_line
        self._read: dict[int, Text] = {}

    def __call__(self, capture: Capture) -> Text | None:
        """None when there is nothing to compare; ``capture.why`` says why."""
        if capture.why is not None or capture.page is None:
            return None
        kept = self._read.get(capture.page)
        if kept is None:
            raw = self._texts.get(capture.page)
            if raw is None:
                capture.why = "not_recorded"
                return None
            capture.why = doubt(capture, raw)
            if capture.why is not None:
                return None
            kept = text_of(raw, by_line=self._by_line, cut=capture.cut)
            while len(self._read) >= self._KEPT:
                del self._read[next(iter(self._read))]
            self._read[capture.page] = kept
        return kept


_WWW = re.compile(r"[a-z][a-z0-9+.-]{0,15}://(?:[^/?#@]{0,200}@)?www\.", re.I)


def _on_www(capture: Capture) -> bool:
    return _WWW.match(capture.url) is not None


def _two_sites(captures: list[Capture], read: _Reader) -> bool:
    """Whether the bare domain and www. are two sites here: a parking page on
    one, the site on the other, captured in turn. Their texts then have next
    to nothing in common, and comparing one with the other would say that all
    of the page went, then came back, at each capture. One that replaced the
    other for good is the same site moved."""
    of = {www: [c for c in captures if _on_www(c) is www] for www in (True, False)}
    if not of[True] or not of[False] or of[True][-1].timestamp < of[False][0].timestamp or of[False][-1].timestamp < of[True][0].timestamp:
        return False
    met, last = False, None
    for capture in captures:
        if last is not None and _on_www(capture) is not _on_www(last):
            if capture.content == last.content:
                return False
            a, b = read(last), read(capture)
            if a is not None and b is not None:
                one, other = set(a.keys), set(b.keys)
                if 3 * len(one & other) >= min(len(one), len(other)):
                    return False
                met = True
        if capture.why is None:
            last = capture
    return met


def _steps(captures: list[Capture], read: _Reader):
    """(capture, the one it is compared with or None, captures passed over in
    between), for each capture that can be compared."""
    apart = _two_sites(captures, read)
    lasts: dict[bool, Capture] = {}
    passed: Counter = Counter()
    for capture in captures:
        site = apart and _on_www(capture)
        last = lasts.get(site)
        # Two captures of the same bytes need no text to be known the same.
        twin = last is not None and capture.content == last.content and capture.why not in NOT_THE_PAGE
        if not twin and read(capture) is None:
            passed[site] += 1
            continue
        yield capture, last, passed[site]
        lasts[site], passed[site] = capture, 0


def _sample(captures: list[Capture], most: int = 40) -> list[Capture]:
    if len(captures) <= most:
        return captures
    return [captures[round(k * (len(captures) - 1) / (most - 1))] for k in range(most)]


def _counters(captures: list[Capture], read: _Reader) -> set[str]:
    distinct = {capture.content: capture for capture in reversed(captures)}
    ordered = sorted(distinct.values(), key=lambda c: c.timestamp)
    return counters_of(text for capture in _sample(ordered) if (text := read(capture)) is not None)


def _view(capture: Capture, text: Text | None) -> dict:
    view = {"id": capture.id, "n": capture.number, "date": capture.date, "url": capture.url,
            "capture_url": capture.link, "text": "kept" if text is not None else None, "why": capture.why}
    if text is not None:
        view.update(lines=len(text.lines), cut=text.cut)
        if capture.content != (capture.timestamp, capture.url):
            view["text"] = "same_content"
    return view


def history(captures: list[Capture], texts: dict[int, str], *, by_line: bool, values=None) -> dict:
    """Every capture of an address, the oldest first, each with what changed
    since the one before it that can be compared. ``values`` counts the
    findings that came and went between two captures (values_between)."""
    until = time.monotonic() + SECONDS
    read = _Reader(texts, by_line)
    counters = _counters(captures, read)
    views: dict[str, dict] = {}
    partial = False
    for capture, before, passed in _steps(captures, read):
        if time.monotonic() > until:
            partial = True
            break
        view = views[capture.id] = _view(capture, read(capture))
        if before is None:
            view["change"] = {"status": "first"}
            continue
        said = view["change"] = {"from": before.id, "passed_over": passed}
        if capture.content == before.content:
            said.update(_IDENTICAL)
            continue
        a, b = read(before), read(capture)
        if a is None or b is None:
            view["change"] = None
            continue
        change = change_of(a, b, counters)
        said.update(_said(change, a, b))
        if said["status"] == CHANGED:
            said.update(gone=_quote(a, change.before), new=_quote(b, change.after))
        if values is not None:
            said["values"] = values(before, capture)
    out = []
    for n, capture in enumerate(captures):
        view = views.get(capture.id)
        if view is None:
            # No text to compare; the archive may still say it is that of the
            # capture just before.
            twin = n > 0 and capture.content == captures[n - 1].content
            view = {**_view(capture, None),
                    "change": {"from": captures[n - 1].id, "passed_over": 0, **_IDENTICAL} if twin else None}
        out.append(view)
    return {"captures": out, "partial": partial}


_IDENTICAL = {"status": SAME, "removed": 0, "added": 0, "share": 0, "set_aside": {}, "identical": True}


def difference(captures: list[Capture], texts: dict[int, str], first: Capture, second: Capture,
               *, by_line: bool) -> dict:
    """Two captures side by side (side_by_side). ``available`` is false when
    one of them has no text to compare: nothing is then said of the other's."""
    read = _Reader(texts, by_line)
    counters = _counters(captures, read)
    a, b = read(first), read(second)
    out = {"from": _view(first, a), "to": _view(second, b), "available": a is not None and b is not None}
    if a is not None and b is not None:
        change, blocks = side_by_side(a, b, counters)
        out.update(change=_said(change, a, b), blocks=blocks)
    return out


# ---------------------------------------------------------------------------
# What the scan found, across a change
# ---------------------------------------------------------------------------

def _on(pages: str, numbers: list[int]) -> set[int]:
    """Which of these captures, in order, are among the runs of "1-4,9"."""
    out: set[int] = set()
    for first, last in spans_of(pages):
        out.update(numbers[bisect_left(numbers, first):bisect_right(numbers, last)])
    return out


def _findings(results: dict):
    for category, items in (results or {}).items():
        if category != "highlights" and isinstance(items, list):
            for index, item in enumerate(items):
                if isinstance(item, dict) and isinstance(item.get("pages"), str):
                    yield category, index, item


def values_between(results: dict, steps: list[tuple[int, int]]) -> dict[tuple[int, int], dict]:
    """For each (number of a capture, number of a later one): how many findings
    the first shows and the second does not (``gone``), and the reverse."""
    out = {step: {"gone": 0, "new": 0} for step in steps}
    numbers = sorted({n for step in steps for n in step})
    leaving, coming = defaultdict(list), defaultdict(list)
    for step in out:
        leaving[step[0]].append(step)
        coming[step[1]].append(step)
    # The links of a template are all on the same captures: read once.
    for pages, times in Counter(item["pages"] for _, _, item in _findings(results)).items():
        on = _on(pages, numbers)
        for n in on:
            for step in leaving.get(n, ()):
                if step[1] not in on:
                    out[step]["gone"] += times
            for step in coming.get(n, ()):
                if step[0] not in on:
                    out[step]["new"] += times
    return out


def values_across(results: dict, first: int, second: int, most: int = 1000) -> dict:
    """The findings one capture shows and the other does not: ``gone`` and
    ``new``, each with its category, its place in it, its value, and whether a
    capture of another page still shows it later (or did before)."""
    from services.extractor.item_values import written_value
    gone, new = [], []
    for category, index, item in _findings(results):
        on = _on(item["pages"], [first, second] if first < second else [second, first])
        if len(on) != 1 or (value := written_value(category, item)) is None:
            continue
        spans = spans_of(item["pages"])
        row = {"category": category, "index": index, "value": str(value)}
        if first in on:
            gone.append({**row, "seen_later": spans[-1][1] > second})
        else:
            new.append({**row, "seen_before": spans[0][0] < first})
    return {"gone": gone[:most], "new": new[:most], "gone_total": len(gone), "new_total": len(new)}


# ---------------------------------------------------------------------------
# The whole scan
# ---------------------------------------------------------------------------

# A line many pages carry (a menu, a footer): on three addresses at least, and
# on a tenth of those that have a text. It is counted apart, or a new menu
# would put every page of the site at the top of the list.
_SHARED_AT_LEAST, _SHARED_TENTH = 3, 10
# Different lines counted for that, over the whole scan.
_LINES_COUNTED = 400_000


class Overview:
    """The changes of every page of a scan, one address at a time (``add``),
    then the list (``result``): the texts of one address are held together, not
    those of the scan."""

    def __init__(self, by_line: bool) -> None:
        self._by_line = by_line
        self._until = time.monotonic() + 2 * SECONDS
        self._carried: Counter = Counter()      # hash of a line -> addresses that carry it
        self._pages: list[dict] = []
        self._with_text = 0
        self.partial = False
        self.counts = Counter()

    def add(self, address: str, captures: list[Capture], texts: dict[int, str]) -> None:
        self.counts["pages"] += 1
        self.counts["captures"] += len(captures)
        read = _Reader(texts, self._by_line)
        if time.monotonic() > self._until:
            self.partial = True
            self.counts["not_compared"] += 1
            return
        lines: set[int] = set()
        counters = _counters(captures, read) if len(captures) > 2 else set()
        steps, compared = [], 0
        for capture, before, passed in _steps(captures, read):
            if time.monotonic() > self._until:
                self.partial = True
                break
            compared += 1
            b = read(capture)
            if b is not None and capture.page is not None:
                lines.update(map(hash, b.keys))
            if before is None or capture.content == before.content:
                continue
            a = read(before)
            if a is None or b is None:
                continue
            change = change_of(a, b, counters)
            if change.status == SAME:
                continue
            steps.append({"before": before, "after": capture, "said": _said(change, a, b), "passed_over": passed,
                          "gone": array("q", (hash(k) for k, said in zip(a.keys, change.before) if said == GONE)),
                          "new": array("q", (hash(k) for k, said in zip(b.keys, change.after) if said == GONE))})
        self.counts["without_text"] += len(captures) - compared
        if lines:
            self._with_text += 1
            if len(self._carried) < _LINES_COUNTED:
                self._carried.update(lines)
        self.counts["once" if compared == 1 else "never" if not compared else "compared"] += 1
        if compared < 2:
            return
        if not steps:
            self.counts["same"] += 1
            return
        real = any(step["said"]["status"] == CHANGED for step in steps)
        self.counts["changed" if real else "set_aside"] += 1
        self._pages.append({"address": address, "captures": compared, "read": len(captures), "steps": steps})

    def result(self, results: dict | None) -> dict:
        """The pages that changed, those whose text changed most first."""
        least = max(_SHARED_AT_LEAST, self._with_text / _SHARED_TENTH)
        shared = {line for line, n in self._carried.items() if n >= least}
        numbered = [(s["before"].number, s["after"].number) for page in self._pages for s in page["steps"]
                    if s["before"].number and s["after"].number]
        values = values_between(results, numbered) if results and numbered else {}
        pages = []
        for page in self._pages:
            steps = [self._step(step, shared, values) for step in page["steps"]]
            pages.append({**page, "steps": steps})
        pages.sort(key=lambda p: (-max(s["removed"] + s["added"] for s in p["steps"]),
                                  -max(s["shared"]["removed"] + s["shared"]["added"] for s in p["steps"]), p["address"]))
        counts = {name: self.counts[name] for name in ("pages", "captures", "compared", "changed", "set_aside", "same",
                                                       "once", "never", "without_text", "not_compared")}
        return {"counts": counts, "pages": pages, "partial": self.partial}

    @staticmethod
    def _step(step: dict, shared: set[int], values: dict) -> dict:
        before, after, said = step["before"], step["after"], step["said"]
        gone = sum(1 for line in step["gone"] if line in shared)
        new = sum(1 for line in step["new"] if line in shared)
        out = {"from": before.id, "to": after.id, "from_date": before.date, "to_date": after.date,
               "status": said["status"], "removed": said["removed"] - gone, "added": said["added"] - new,
               "shared": {"removed": gone, "added": new}, "share": said["share"], "set_aside": said["set_aside"]}
        found = values.get((before.number, after.number))
        return {**out, "values": found} if found is not None else out
