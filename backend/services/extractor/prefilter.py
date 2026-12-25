"""Skip a regex when a literal it needs is not in the text.

A page goes through about 280 regexes, one after the other, and four out of
five find nothing: a vendor host, a key prefix, a file name that simply is not
there. Each of those still read the whole page. Most patterns cannot match
without some fixed piece of text ("cdn.shopify.com", ".zendesk.com", "AKIA"):
testing that the piece is present costs a fraction of running the regex.

Nothing is declared by hand. ``required_literals`` reads the literals off the
pattern's own parse tree, and ``install`` puts a ``GatedPattern`` in front of
every pattern of the package it can do that for. A new category is covered the
day it is written.

The rule that keeps this safe: a gate may only say "cannot match" when that is
certain. Whenever the derivation is unsure (a literal under a scoped flag, a
shape it does not know), the pattern is left without a gate; whenever a text
is unsure (characters that match a letter under IGNORECASE without lowering to
it), that text is not filtered. A gate never changes what is found, only how
long finding nothing takes.

The same reading of the pattern gives a second saving, for the patterns that
do have something to find: one that can only begin on a few known literals
(``start_literals``) is tried where those occur, not at every character.

``set_enabled(False)`` turns every gate off, to compare with and without.
"""
from __future__ import annotations

import importlib
import pkgutil
import re
import threading
from contextlib import contextmanager

try:
    import re._constants as _sre_c
    import re._parser as _sre_parse
except ImportError:  # pragma: no cover - Python < 3.11
    try:
        import sre_constants as _sre_c
        import sre_parse as _sre_parse
    except ImportError:
        _sre_c = _sre_parse = None  # no parse tree: no gate, nothing breaks

# A literal shorter than this is in most pages anyway.
MIN_LITERAL_CHARS = 3
# Below this size the regex is as cheap as the test.
MIN_TEXT_CHARS = 512
# A pattern that needs "one of these 40 words" is not worth 40 tests.
MAX_ALTERNATIVES = 24
# Texts remembered per thread: the page, its visible text, a few big scripts.
_CACHED_TEXTS = 8
# After this many substring tests on one text, index its words once instead.
_INDEX_AFTER_PROBES = 12
# A pattern that can only start on one of a few literals is tried at their
# occurrences alone (see GatedPattern). No more literals than this, and no
# more tries from Python than one per this many characters of text: past
# that the literal is everywhere and the regex engine scans faster itself.
MAX_START_LITERALS = 8
_CHARS_PER_START = 64
# Literals found in most pages: between two sound candidates, the one that
# holds none of these is the one that filters.
_UBIQUITOUS = ("https://www.", "http://www.", ".com/", ".html", ".css", ".js")

_enabled = True

# Characters that re.IGNORECASE matches against an ASCII letter although
# str.lower() does not turn them into it: dotted capital I (lowers to "i" plus
# a combining dot), dotless i and long s. A text holding one is not filtered
# for case-insensitive patterns. test_extractor_prefilter checks the list
# against the running interpreter.
FOLD_TRAPS = ("İ", "ı", "ſ")

_ALNUM = frozenset("abcdefghijklmnopqrstuvwxyz0123456789")
_WORD_BYTES = bytes(c if chr(c) in _ALNUM else 32 for c in range(256))


def set_enabled(enabled: bool) -> None:
    """Turn every gate on or off, for the whole process."""
    global _enabled
    _enabled = bool(enabled)


def is_enabled() -> bool:
    return _enabled


@contextmanager
def disabled():
    """Run a block with the gates off (tests, measurements)."""
    previous = _enabled
    set_enabled(False)
    try:
        yield
    finally:
        set_enabled(previous)


# ---------------------------------------------------------------------------
# Which literals a pattern cannot match without
# ---------------------------------------------------------------------------

def _score(alternatives: list[str]) -> tuple[bool, int, int]:
    # A set with a literal that is everywhere ("http://") filters nothing;
    # then the shortest literal decides how selective the test is; then
    # fewer alternatives is cheaper.
    rare = not any(a.lower() in common for a in alternatives for common in _UBIQUITOUS)
    return (rare, min(len(a) for a in alternatives), -len(alternatives))


def _spell(seq) -> set[str] | None:
    """Every string ``seq`` can match, when they are few and known exactly
    ("rediss?://" spells "redis://" and "rediss://"); None otherwise."""
    spelt = {""}
    for op, av in seq:
        part = _spell_one(op, av)
        if part is None:
            return None
        spelt = {a + b for a in spelt for b in part}
        if len(spelt) > MAX_ALTERNATIVES:
            return None
    return spelt


def _spell_one(op, av) -> set[str] | None:
    if op is _sre_c.LITERAL:
        return {chr(av)} if av < 128 else None
    if op is _sre_c.IN:
        # A short list of plain characters, [bpoasr]; no range, no negation.
        if len(av) > 8 or any(kind is not _sre_c.LITERAL or code >= 128 for kind, code in av):
            return None
        return {chr(code) for _kind, code in av}
    if op in _ZERO_WIDTH:
        # Anchors and lookarounds take no character: what stands on either
        # side of them is adjacent in the match.
        return {""}
    if op is _sre_c.SUBPATTERN:
        _group, add_flags, del_flags, sub = av
        # A group that switches flags, (?i:...), may change the case rule
        # for its literals: leave it out.
        return None if (add_flags or del_flags) else _spell(sub)
    if op is _ATOMIC_GROUP:
        return _spell(av)
    if op is _sre_c.BRANCH:
        spelt: set[str] = set()
        for branch in av[1]:
            part = _spell(branch)
            if part is None:
                return None
            spelt |= part
        return spelt if len(spelt) <= MAX_ALTERNATIVES else None
    if op in _REPEATS:
        low, high, sub = av
        if high is _sre_c.MAXREPEAT or high > 2:
            return None
        once = _spell(sub)
        if once is None:
            return None
        spelt, turns = set(), {""}
        for count in range(high + 1):
            if count >= low:
                spelt |= turns
            turns = {a + b for a in turns for b in once}
            if len(turns) > MAX_ALTERNATIVES:
                return None
        return spelt if len(spelt) <= MAX_ALTERNATIVES else None
    return None


def _required(seq) -> list[str] | None:
    """The best set of literals such that any match of ``seq`` holds at least
    one of them, or None when nothing is certain.

    Every candidate found here is in every match. Consecutive pieces that
    spell out known strings give their concatenations: "(?:sk|pk)_live_"
    gives "sk_live_" and "pk_live_". A piece that does not (a class, a long
    repeat) ends the run; it still passes on what its own content requires
    when it is a group, a repeat of at least one turn or, one requirement per
    branch, an alternation. Optional parts, back-references and node types
    unknown here add nothing.
    """
    seq = list(seq)
    spelt = [_spell_one(op, av) for op, av in seq]
    candidates: list[list[str]] = []
    for start in range(len(seq)):
        if spelt[start] is None or (start and spelt[start - 1] == {""}):
            continue
        run = {""}
        for i, part in enumerate(spelt[start:], start):
            if part is None:
                # What the first piece not spelt out is known to begin with
                # still follows the run: the parser factors the common start
                # out of an alternation ("glsa_x|glc_y" is "gl" then
                # "sa_x|c_y"), and "gl" alone is too short to filter.
                begun = _starts_one(*seq[i])
                if begun and len(run) * len(begun) <= MAX_ALTERNATIVES:
                    longer = {a + b for a in run for b in begun}
                    if "" not in longer:
                        candidates.append(sorted(longer))
                break
            run = {a + b for a in run for b in part}
            if len(run) > MAX_ALTERNATIVES:
                break
            if "" not in run:
                candidates.append(sorted(run))
    for (op, av), known in zip(seq, spelt):
        if known is not None:
            continue
        if op is _sre_c.SUBPATTERN:
            _group, add_flags, del_flags, sub = av
            found = None if (add_flags or del_flags) else _required(sub)
        elif op is _ATOMIC_GROUP:
            found = _required(av)
        elif op is _sre_c.BRANCH:
            found = []
            for branch in av[1]:
                part = _required(branch)
                if not part:
                    found = None
                    break
                found.extend(part)
        elif op in _REPEATS and av[0] >= 1:
            found = _required(av[2])
        else:
            found = None
        if found:
            candidates.append(found)
    return max(candidates, key=_score) if candidates else None


def _starts(seq) -> set[str] | None:
    """Literals one of which every match of ``seq`` begins with, or None.

    What the leading pieces spell, followed by what the first piece that is
    not spelt out is itself known to begin with."""
    begun = {""}
    for op, av in seq:
        part = _spell_one(op, av)
        spelt_out = part is not None
        if not spelt_out:
            part = _starts_one(op, av)
            if part is None:
                break
        longer = {a + b for a in begun for b in part}
        if len(longer) > MAX_START_LITERALS:
            break
        begun = longer
        if not spelt_out:
            break   # what follows such a piece is not next to its start
    return None if "" in begun else begun


def _starts_one(op, av) -> set[str] | None:
    if op is _sre_c.SUBPATTERN:
        _group, add_flags, del_flags, sub = av
        return None if (add_flags or del_flags) else _starts(sub)
    if op is _ATOMIC_GROUP:
        return _starts(av)
    if op is _sre_c.BRANCH:
        begun: set[str] = set()
        for branch in av[1]:
            part = _starts(branch)
            if part is None:
                return None
            begun |= part
        return begun
    if op in _REPEATS and av[0] >= 1:
        return _starts(av[2])
    return None


if _sre_c is not None:
    _REPEATS = tuple(
        op for op in (
            _sre_c.MAX_REPEAT, _sre_c.MIN_REPEAT,
            getattr(_sre_c, "POSSESSIVE_REPEAT", None),
        ) if op is not None
    )
    # A sentinel no opcode is identical to, where atomic groups do not exist.
    _ATOMIC_GROUP = getattr(_sre_c, "ATOMIC_GROUP", object())
    _ZERO_WIDTH = (_sre_c.AT, _sre_c.ASSERT, _sre_c.ASSERT_NOT)


def required_literals(pattern: re.Pattern) -> tuple[str, ...] | None:
    """Literals one of which is in every match of ``pattern``; None when no
    useful set can be derived. Lowercase for an IGNORECASE pattern."""
    if _sre_parse is None or not isinstance(pattern.pattern, str):
        return None
    try:
        tree = _sre_parse.parse(pattern.pattern, pattern.flags)
        alternatives = _required(tree)
    except Exception:
        # The parser is a private module: if it ever disagrees with us, the
        # pattern runs unfiltered.
        return None
    if not alternatives:
        return None
    if pattern.flags & re.IGNORECASE:
        alternatives = [a.lower() for a in alternatives]
    unique = _minimal(set(alternatives), lambda short, long: short in long)
    if len(unique) > MAX_ALTERNATIVES or min(len(a) for a in unique) < MIN_LITERAL_CHARS:
        return None
    return tuple(unique)


def _minimal(literals: set[str], implies) -> list[str]:
    """``literals`` without those another one makes redundant: "cloudflare"
    is in every text "cloudflare.com" is in, so testing the short one tests
    both."""
    return sorted(
        long for long in literals
        if not any(short != long and implies(short, long) for short in literals)
    )


def start_literals(pattern: re.Pattern) -> tuple[str, ...] | None:
    """Literals one of which every match of ``pattern`` begins with, when
    trying the pattern at their occurrences beats letting the regex engine
    scan; None otherwise. Lowercase for an IGNORECASE pattern."""
    if _sre_parse is None or not isinstance(pattern.pattern, str):
        return None
    try:
        tree = _sre_parse.parse(pattern.pattern, pattern.flags)
        begun = _starts(tree)
        first = tree[0][0] if len(tree) else None
    except Exception:
        return None
    if not begun or min(len(b) for b in begun) < MIN_LITERAL_CHARS:
        return None
    ignorecase = bool(pattern.flags & re.IGNORECASE)
    if first is _sre_c.LITERAL and not ignorecase:
        # The engine already jumps from one occurrence of a case-sensitive
        # leading literal to the next. It does not when the case is ignored,
        # or when a lookbehind or an alternation comes first.
        return None
    if ignorecase:
        begun = {b.lower() for b in begun}
    return tuple(_minimal(begun, lambda short, long: long.startswith(short)))


# ---------------------------------------------------------------------------
# What is known about a text
# ---------------------------------------------------------------------------

# Words (runs of a-z0-9) that sit strictly inside some literal: when such a
# literal is in a text, its inner word is one of the text's words, whole. One
# pass that lists the words of a page then answers for hundreds of literals,
# where a substring test each would read the page hundreds of times.
_inner_words: dict[bytes, int] = {}
_inner_words_lock = threading.Lock()


def _inner_word(literal: str) -> bytes | None:
    """The longest run of a-z0-9 of ``literal`` (lowercased) with another
    character on both sides, registered in ``_inner_words``."""
    best = ""
    low = literal.lower()
    start = None
    for i, ch in enumerate(low + "\0"):
        if ch in _ALNUM:
            if start is None:
                start = i
        elif start is not None:
            if start > 0 and i < len(low) and i - start > len(best):
                best = low[start:i]
            start = None
    if len(best) < MIN_LITERAL_CHARS:
        return None
    word = best.encode("ascii")
    with _inner_words_lock:
        _inner_words.setdefault(word, len(_inner_words))
    return word


class _Needle:
    __slots__ = ("text", "folded", "word", "word_rank")

    def __init__(self, literal: str, ignorecase: bool) -> None:
        self.text = literal
        # Compared against the lowercased text when the pattern ignores case.
        self.folded = ignorecase
        self.word = _inner_word(literal)
        self.word_rank = _inner_words[self.word] if self.word is not None else -1


class _TextFacts:
    """One text and what has been learnt about it so far."""

    __slots__ = ("text", "_lower", "_foldable", "_words", "_words_known", "_known", "_probes")

    def __init__(self, text: str) -> None:
        self.text = text
        self._lower: str | None = None
        self._foldable = True
        self._words: frozenset[bytes] | None = None
        self._words_known = 0
        self._known: dict[tuple[str, bool], bool] = {}
        self._probes = 0

    def _fold(self) -> str:
        if self._lower is None:
            text = self.text
            self._lower = text.lower()
            self._foldable = text.isascii() or not any(c in text for c in FOLD_TRAPS)
        return self._lower

    def _index_words(self) -> None:
        # Only the inner words of literals are kept, not every word of the
        # page. A literal registered after this point is not covered: its
        # rank is beyond _words_known and it falls back to a substring test.
        with _inner_words_lock:
            wanted = frozenset(_inner_words)
        data = self._fold().encode("utf-8", "replace").translate(_WORD_BYTES)
        self._words = wanted.intersection(data.split())
        self._words_known = len(wanted)

    def haystack(self, folded: bool) -> str | None:
        """The text a literal is searched in, position for position the same
        as the original: the text itself, or its lowercase form; None when
        the lowercase form cannot stand in (see FOLD_TRAPS)."""
        if not folded:
            return self.text
        lower = self._fold()
        return lower if self._foldable and len(lower) == len(self.text) else None

    def may_hold(self, needles: tuple[_Needle, ...]) -> bool:
        """False only when none of the literals is in the text."""
        known = self._known
        for needle in needles:
            key = (needle.text, needle.folded)
            present = known.get(key)
            if present is None:
                present = known[key] = self._probe(needle)
            if present:
                return True
        return False

    def _probe(self, needle: _Needle) -> bool:
        if needle.folded:
            haystack = self._fold()
            if not self._foldable:
                return True
        else:
            haystack = self.text
        if needle.word is not None:
            if self._words is None and self._probes >= _INDEX_AFTER_PROBES:
                self._index_words()
            if (self._words is not None and needle.word_rank < self._words_known
                    and needle.word not in self._words):
                return False
        self._probes += 1
        return needle.text in haystack


_local = threading.local()


def _facts(text: str) -> _TextFacts:
    try:
        cache = _local.cache
    except AttributeError:
        cache = _local.cache = []
    for i, facts in enumerate(cache):
        # Identity, not equality: comparing two pages would cost a read.
        # The entry holds the text, so its id cannot be reused meanwhile.
        if facts.text is text:
            if i:
                cache.insert(0, cache.pop(i))
            return facts
    facts = _TextFacts(text)
    cache.insert(0, facts)
    if len(cache) > _CACHED_TEXTS:
        # Drop the text that is cheapest to learn again, not the oldest: the
        # page itself, with hundreds of answers, must outlive the inline
        # scripts that are each asked two questions.
        victim = min(range(1, len(cache)), key=lambda i: len(cache[i]._known))
        del cache[victim]
    return facts


def needles(literals) -> tuple[_Needle, ...]:
    """The needles of a category's ``triggers`` (registry.py): literals in
    lowercase, compared with the lowercased text."""
    return tuple(_Needle(literal.lower(), True) for literal in literals)


def may_hold(text: str, found: tuple[_Needle, ...]) -> bool:
    """False only when none of the literals is in ``text``. True when the
    gates are off, or the text too short to be worth the test, so switching
    the pre-filter off runs every category as before."""
    if not _enabled or len(text) < MIN_TEXT_CHARS:
        return True
    return _facts(text).may_hold(found)


def lowered(text: str) -> str:
    """``text`` in lowercase, computed once per page and shared with the
    gates that already needed it."""
    return _facts(text)._fold()


def forget_texts() -> None:
    """Drop the texts this thread remembers. Called when a page is done, so a
    large page is not kept alive until the next one."""
    try:
        _local.cache.clear()
    except AttributeError:
        pass


# ---------------------------------------------------------------------------
# The gate
# ---------------------------------------------------------------------------

class GatedPattern:
    """A compiled pattern with the literal test in front.

    Stands in for the ``re.Pattern`` it wraps (``regex``): same methods, same
    results. A call on a whole text returns "no match" at once when none of
    the required literals is there. When the pattern can only begin on one of
    a few literals (``starts``), ``finditer`` and ``search`` try it at their
    occurrences, found with ``str.find``, instead of at every character: the
    regex engine is 15 to 40 times slower at finding where "twitter.com/"
    starts once a lookbehind precedes it or the case is ignored.

    Calls with a position (``search(text, pos, endpos)``), ``match`` and
    ``fullmatch`` go straight to the pattern: they look at one place, not at
    the page.

    It is not a ``re.Pattern`` for ``re.sub(pattern, ...)`` and the like: call
    its methods instead.
    """

    __slots__ = ("regex", "literals", "starts", "_needles", "_folded", "match", "fullmatch")

    def __init__(self, regex: re.Pattern, literals: tuple[str, ...],
                 starts: tuple[str, ...] | None = None) -> None:
        self.regex = regex
        self.literals = literals
        self.starts = starts
        self._folded = bool(regex.flags & re.IGNORECASE)
        self._needles = tuple(_Needle(literal, self._folded) for literal in literals)
        self.match = regex.match
        self.fullmatch = regex.fullmatch

    def _cannot_match(self, text) -> bool:
        return (len(text) >= MIN_TEXT_CHARS and _enabled
                and not _facts(text).may_hold(self._needles))

    def _from_starts(self, text: str, haystack: str):
        """The matches ``regex.finditer(text)`` yields, trying the pattern
        only where one of its start literals occurs in ``haystack``."""
        match, starts = self.regex.match, self.starts
        tries_left = len(text) // _CHARS_PER_START + 1000
        nexts = [haystack.find(start) for start in starts]
        while True:
            pos = min((n for n in nexts if n != -1), default=-1)
            if pos == -1:
                return
            if tries_left == 0:
                # The literal is all over this text: let the engine finish.
                yield from self.regex.finditer(text, pos)
                return
            tries_left -= 1
            found = match(text, pos)
            resume = pos + 1
            if found is not None:
                yield found
                resume = max(resume, found.end())
            for i, n in enumerate(nexts):
                if n != -1 and n < resume:
                    nexts[i] = haystack.find(starts[i], resume)

    def finditer(self, text, *args, **kwargs):
        if args or kwargs or len(text) < MIN_TEXT_CHARS or not _enabled:
            return self.regex.finditer(text, *args, **kwargs)
        facts = _facts(text)
        if not facts.may_hold(self._needles):
            return iter(())
        if self.starts is not None:
            haystack = facts.haystack(self._folded)
            if haystack is not None:
                return self._from_starts(text, haystack)
        return self.regex.finditer(text)

    def search(self, text, *args, **kwargs):
        if args or kwargs or len(text) < MIN_TEXT_CHARS or not _enabled:
            return self.regex.search(text, *args, **kwargs)
        facts = _facts(text)
        if not facts.may_hold(self._needles):
            return None
        if self.starts is not None:
            haystack = facts.haystack(self._folded)
            if haystack is not None:
                return next(self._from_starts(text, haystack), None)
        return self.regex.search(text)

    def findall(self, text, *args, **kwargs):
        if not args and not kwargs and self._cannot_match(text):
            return []
        return self.regex.findall(text, *args, **kwargs)

    def sub(self, repl, text, count=0):
        if self._cannot_match(text):
            return text
        return self.regex.sub(repl, text, count)

    def subn(self, repl, text, count=0):
        if self._cannot_match(text):
            return text, 0
        return self.regex.subn(repl, text, count)

    def split(self, text, maxsplit=0):
        if self._cannot_match(text):
            return [text]
        return self.regex.split(text, maxsplit)

    def __getattr__(self, name):
        # pattern, flags, groups, groupindex...
        return getattr(self.regex, name)

    def __repr__(self) -> str:
        return f"GatedPattern({self.regex!r}, literals={self.literals!r}, starts={self.starts!r})"


def gate(pattern):
    """``pattern`` behind a gate when literals can be derived for it, else
    ``pattern`` itself. Safe to call on anything."""
    if not isinstance(pattern, re.Pattern):
        return pattern
    literals = required_literals(pattern)
    return GatedPattern(pattern, literals, start_literals(pattern)) if literals else pattern


def install(package) -> int:
    """Gate every pattern held in a module global of ``package``, directly or
    inside a dict, list or tuple. Returns how many patterns got a gate.

    One pattern object gets one gate, so two names for the same pattern still
    name the same object afterwards (``rx is _FP_CONTIGUOUS_RE`` keeps
    working).
    """
    gates: dict[int, object] = {}

    def convert(obj, depth: int):
        if isinstance(obj, re.Pattern):
            if id(obj) not in gates:
                gates[id(obj)] = gate(obj)
            return gates[id(obj)]
        if depth >= 4:
            return obj
        if isinstance(obj, dict):
            for key in list(obj):
                obj[key] = convert(obj[key], depth + 1)
        elif isinstance(obj, list):
            for i, item in enumerate(obj):
                obj[i] = convert(item, depth + 1)
        elif type(obj) is tuple:
            items = tuple(convert(item, depth + 1) for item in obj)
            if any(new is not old for new, old in zip(items, obj)):
                return items
        return obj

    for info in pkgutil.iter_modules(package.__path__):
        if info.name == "__main__":
            continue   # the command line of the package: no pattern, and runs once
        module = importlib.import_module(f"{package.__name__}.{info.name}")
        if module.__name__ == __name__:
            continue
        for name, value in list(vars(module).items()):
            if name.startswith("__"):
                continue
            new = convert(value, 0)
            if new is not value:
                setattr(module, name, new)
    return sum(1 for g in gates.values() if isinstance(g, GatedPattern))
