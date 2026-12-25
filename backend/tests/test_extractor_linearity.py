"""No extractor regex may take more than linear time on hostile text.

Archived HTML is written by third parties. One pattern that rescans a run from
each of its positions turns a 30 KB page into seconds of regex and a 200 KB
page into most of an hour, and ``re`` holds the interpreter lock the whole
time, so the API freezes with it. 39 patterns were in that case, one of them
cubic and run on every page before anything else.

This test covers every pattern of the package (found by
``tests.extractor_patterns``, not listed by hand), so a category added later
is checked without anyone thinking about it. For each pattern it builds hostile
texts from the pattern itself:

* its literal prefix repeated, the rest of the match never arriving;
* long runs of the characters its repeated classes accept;
* a prefix followed by such a run, once or over and over.

It then times ``finditer`` at size n and 2n. Linear time doubles, quadratic
time quadruples. Only the ratio is judged, never a duration, so a slow or busy
machine cannot fail it; a suspicious ratio is measured again, more carefully,
before the test fails.
"""
from __future__ import annotations

import math
import os
import re
import signal
import statistics
import sys
import threading
import time
from contextlib import contextmanager
from collections import deque

import pytest

try:
    import re._constants as sre_c
    import re._parser as sre_parse
except ImportError:  # Python < 3.11
    import sre_constants as sre_c
    import sre_parse

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from services.extractor import jwt_extract
from services.extractor.extract import _get_subdomain_re
from tests.extractor_patterns import all_patterns, dynamic_pattern_sites, name_uses, unwrap

# Patterns compiled at call time from a non-literal string: one sample each.
DYNAMIC_SAMPLES = {
    "extract._get_subdomain_re": lambda: _get_subdomain_re("acme-corp.fr"),
}

# Patterns that are quadratic under finditer and cannot be written otherwise
# without changing what they match. The package only applies them through a
# function that tries them once per run of characters; that function is what
# is measured here, and the last test of this file checks nothing else in the
# package touches the pattern. Keep this list short: a pattern that can be
# made linear on its own should be.
#   name -> (variable, module and function allowed to use it, the function)
DRIVEN = {
    "patterns.JWT_RE": ("JWT_RE", ("jwt_extract", "jwt_matches"), jwt_extract.jwt_matches),
}

# A run shorter than this is noise; the size grows until the run is this long.
_MEASURABLE = 150e-6
# Past this size a pattern still under _MEASURABLE is fast enough that even a
# quadratic one would stay under a second on a 2 MB page.
_MAX_SIZE = 32_000
# Time multiplied per doubling: 2 is linear, 4 quadratic. Between the two,
# 2.6 asks for a closer look and 2.83 (exponent 1.5) fails.
_SUSPECT_RATIO = 2.6
_FAIL_EXPONENT = 1.5
# The same suspicion over a step of four in size: 4 is linear, 16 quadratic.
_SUSPECT_STEP = 8.0
# Past this, a doubling is confirmed at the same size rather than one size up;
# and past _HOPELESS it is not confirmed at all: nothing linear takes two
# seconds over a few kilobytes.
_SLOW = 0.02
_HOPELESS = 2.0
# One pattern is probed in well under a second. An exponential one would not
# come back from its first text: past this many seconds the test gives up.
_WATCHDOG_SECONDS = 30
# A repeat allowed this many times or more behaves like an unbounded one at
# the sizes measured here.
_LONG_REPEAT = 32

_REPEATS = tuple(
    op for op in (
        sre_c.MAX_REPEAT, sre_c.MIN_REPEAT,
        getattr(sre_c, "POSSESSIVE_REPEAT", None),
    ) if op is not None
)
_ATOMIC = getattr(sre_c, "ATOMIC_GROUP", None)
_GENERIC_UNITS = ("a", "a-", " ", "1", "a.", "1.", "a ", "/a")
# A pattern with no long repeat has nothing to rescan: a few units are enough.
_FEW_GENERIC_UNITS = _GENERIC_UNITS[:3]
_CLASS_CANDIDATES = "a1 .-/_@:=\"'<>A\n"


def _in_set(items, ch: str) -> bool:
    negate, hit = False, False
    for op, av in items:
        if op is sre_c.NEGATE:
            negate = True
        elif op is sre_c.LITERAL:
            hit = hit or ord(ch) == av
        elif op is sre_c.RANGE:
            hit = hit or av[0] <= ord(ch) <= av[1]
        elif op is sre_c.CATEGORY:
            word = ch.isalnum() or ch == "_"
            hit = hit or {
                sre_c.CATEGORY_DIGIT: ch.isdigit(),
                sre_c.CATEGORY_NOT_DIGIT: not ch.isdigit(),
                sre_c.CATEGORY_SPACE: ch.isspace(),
                sre_c.CATEGORY_NOT_SPACE: not ch.isspace(),
                sre_c.CATEGORY_WORD: word,
                sre_c.CATEGORY_NOT_WORD: not word,
            }.get(av, False)
    return hit != negate


def _class_chars(op, av) -> list[str]:
    """Up to three characters of different kinds that the atom accepts."""
    if op is sre_c.ANY:
        return ["a", "1", " "]
    if op is sre_c.NOT_LITERAL:
        return [c for c in "a1 " if ord(c) != av][:3]
    if op is sre_c.CATEGORY:
        op, av = sre_c.IN, [(sre_c.CATEGORY, av)]
    if op is not sre_c.IN:
        return []
    picked, kinds = [], set()
    for ch in _CLASS_CANDIDATES:
        kind = "d" if ch.isdigit() else "l" if ch.isalpha() else "s" if ch.isspace() else "p"
        if kind not in kinds and _in_set(av, ch):
            kinds.add(kind)
            picked.append(ch)
    return picked[:3]


def _pieces(seq) -> list[tuple[str, bool, list[str]]]:
    """One example of what ``seq`` matches, cut into ``(text, long, chars)``:
    ``long`` marks a piece that holds a long repeat, ``chars`` the characters
    that repeat accepts."""
    out = []
    for op, av in seq:
        if op is sre_c.LITERAL:
            out.append((chr(av), False, []))
        elif op in (sre_c.NOT_LITERAL, sre_c.ANY, sre_c.IN, sre_c.CATEGORY):
            chars = _class_chars(op, av)
            out.append((chars[0] if chars else "~", False, []))
        elif op in _REPEATS:
            lo, hi, sub = av
            inner = _pieces(sub)
            text = "".join(p[0] for p in inner)
            long = hi is sre_c.MAXREPEAT or hi >= _LONG_REPEAT or any(p[1] for p in inner)
            chars = [c for p in inner for c in p[2]]
            if len(sub) == 1:
                chars = _class_chars(*sub[0]) + chars
            out.append((text * max(lo, 1), long and bool(text), chars))
        elif op is sre_c.SUBPATTERN:
            out.extend(_pieces(av[3]))
        elif _ATOMIC is not None and op is _ATOMIC:
            out.extend(_pieces(av))
        elif op is sre_c.BRANCH:
            out.extend(_pieces(av[1][0]))
        # Anchors, lookarounds and back-references consume nothing.
    return out


def _variants(pattern: re.Pattern) -> list[list[tuple[str, bool, list[str]]]]:
    """The example pieces of the pattern, plus one per top-level alternative."""
    tree = sre_parse.parse(pattern.pattern, pattern.flags)
    variants = [_pieces(tree)]
    for op, av in tree:
        nested = av[3] if op is sre_c.SUBPATTERN else [(op, av)]
        for op2, av2 in nested:
            if op2 is sre_c.BRANCH:
                variants.extend(_pieces(alt) for alt in av2[1][1:])
    return variants


def hostile_texts(pattern: re.Pattern) -> list[tuple[str, str]]:
    """``(head, unit)`` pairs: ``head`` once, then ``unit`` repeated, is the
    worst text this pattern is likely to meet."""
    variants = _variants(pattern)
    has_long_repeat = any(long for pieces in variants for _t, long, _c in pieces)
    families = [("", unit) for unit in (_GENERIC_UNITS if has_long_repeat else _FEW_GENERIC_UNITS)]
    for pieces in variants:
        prefix = ""
        for i, (text, long, chars) in enumerate(pieces):
            if long:
                # The prefix over and over, never followed by the rest.
                families.append(("", prefix))
                # The prefix once, then one endless run of what the repeat
                # accepts; and the same in short bursts.
                families += [(prefix, run) for run in chars + [text]]
                families.append(("", prefix + text * 40))
                # The run alone: every position of it is a possible start.
                families += [("", c) for c in chars]
                families += [("", a + b) for a in chars for b in chars if a != b]
            prefix += text
            if long or i == len(pieces) - 2:
                # After one turn of the repeat, and the whole example short
                # of its last piece (the terminator never comes).
                families.append(("", prefix))
    seen, out = set(), []
    for family in families:
        if family[1] and family not in seen:
            seen.add(family)
            out.append(family)
    return out


def _run(scan, text: str) -> float:
    start = time.process_time()
    deque(scan(text), maxlen=0)
    return time.process_time() - start


def _text(head: str, unit: str, size: int) -> str:
    return head + (unit * (size // len(unit) + 1))[:size]


def growth_exponent(scan, head: str, unit: str) -> tuple[float, int, float]:
    """``(exponent, size, seconds)`` of ``scan`` (a pattern's ``finditer``, or
    any function that walks a text) on ``head`` + ``unit`` repeated.

    1.0 means linear, or too fast at every size for a worse growth to matter.
    """
    size, previous = 500, None
    while True:
        elapsed = _run(scan, _text(head, unit, size))
        if elapsed >= _MEASURABLE:
            break
        if size >= _MAX_SIZE:
            return 1.0, size, elapsed
        size, previous = size * 4, elapsed
    t1 = elapsed
    if size >= _MAX_SIZE and t1 / previous < _SUSPECT_STEP:
        # Only now measurable, so fast, and the last step of four cost about
        # four times more: no need for a larger text.
        return math.log2(t1 / previous) / 2, size, t1
    t2 = _run(scan, _text(head, unit, 2 * size))
    if t2 >= _HOPELESS:
        return math.log2(t2 / t1), size, t1
    # Two readings of the growth: this doubling, and the step of four that
    # led here. One change of speed of the machine between two runs can hide
    # a quadratic pattern from one of them, not from both.
    if t2 / t1 < _SUSPECT_RATIO and (previous is None or t1 / previous < _SUSPECT_STEP):
        return math.log2(t2 / t1), size, t1
    # Looks super-linear, or the machine changed speed between the two runs
    # (another process on the core, a move to a slower core). Measure the
    # doubling again, several times, each time the two sizes back to back, and
    # keep the median ratio: a change of speed can spoil the one pair it falls
    # into, not most of them.
    #
    # And a pattern fails only if the growth holds one size up, then one more.
    # Real quadratic time is quadratic at every size. What is not: a repeat
    # with a large bound, which looks unbounded below it, and a backtracking
    # stack outgrowing a processor cache, which costs one bad doubling,
    # mostly on a busy machine.
    if t2 < _SLOW:
        size *= 2
    worst = math.inf
    for _ in range(3):
        small, big = _text(head, unit, size), _text(head, unit, 2 * size)
        ratios, t_small, t_big = [], math.inf, 0.0
        for _ in range(3 if t2 >= _SLOW else 7 if t2 < 0.005 else 5):
            a, b = _run(scan, small), _run(scan, big)
            ratios.append(b / a)
            t_small, t_big = min(t_small, a), max(t_big, b)
        worst = min(worst, statistics.median(ratios))
        if worst < 2 ** _FAIL_EXPONENT or t_big >= _SLOW:
            break
        size, t2 = 2 * size, t_big
    return math.log2(worst), size, t_small


@contextmanager
def _watchdog(name: str):
    """Fail instead of hanging. The regex engine polls for signals while it
    matches, so an alarm does interrupt it (main thread, Unix; elsewhere the
    block simply runs unguarded)."""
    if not hasattr(signal, "setitimer") or threading.current_thread() is not threading.main_thread():
        yield
        return

    def give_up(_signum, _frame):
        raise AssertionError(f"{name} did not finish in {_WATCHDOG_SECONDS} s: exponential time?")

    previous = signal.signal(signal.SIGALRM, give_up)
    signal.setitimer(signal.ITIMER_REAL, _WATCHDOG_SECONDS)
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)


# unwrap: the regex itself is measured, not the literal pre-filter that may
# stand in front of it and would skip most hostile texts.
_PATTERNS = all_patterns() + [(name, unwrap(make())) for name, make in sorted(DYNAMIC_SAMPLES.items())]


@pytest.mark.parametrize("name,pattern", _PATTERNS, ids=[name for name, _ in _PATTERNS])
def test_pattern_is_linear_on_hostile_text(name, pattern):
    scan = DRIVEN[name][2] if name in DRIVEN else pattern.finditer
    with _watchdog(name):
        for head, unit in hostile_texts(pattern):
            exponent, size, seconds = growth_exponent(scan, head, unit)
            # Stop at the first offender: the next texts would be as slow.
            assert exponent < _FAIL_EXPONENT, (
                f"{name} grows as n^{exponent:.2f} on {head[:40]!r} + {unit[:40]!r} repeated "
                f"({seconds * 1000:.1f} ms at {size} characters): {pattern.pattern[:120]!r}"
            )


def test_every_pattern_built_at_call_time_has_a_sample():
    """A pattern compiled inside a function from a computed string is invisible
    to the discovery above: it needs an entry in DYNAMIC_SAMPLES."""
    assert dynamic_pattern_sites() == set(DYNAMIC_SAMPLES)


def test_the_discovery_sees_the_package():
    names = {name for name, _ in _PATTERNS}
    assert len(_PATTERNS) > 300
    assert "patterns.EMAIL_RE" in names
    assert any(name.startswith("hosting_extract._HOSTING_SIGNALS") for name in names)


def test_the_probe_catches_a_quadratic_pattern():
    """The measurement itself: a known quadratic shape must be reported, a
    linear one must not."""
    def flagged(pattern):
        return any(growth_exponent(pattern.finditer, *text)[0] >= _FAIL_EXPONENT
                   for text in hostile_texts(pattern))

    # A class run rescanned from each of its positions.
    assert flagged(re.compile(r"[a-z0-9]+\.blob\.core\.windows\.net"))
    assert not flagged(re.compile(r"(?<![a-z0-9])[a-z0-9]+\.blob\.core\.windows\.net"))
    # A prefix that opens a scan to a terminator that never comes.
    assert flagged(re.compile(r"<!--(.*?)-->", re.DOTALL))
    # One anchored attempt that splits a single run every possible way.
    assert flagged(re.compile(r"^a[a ]*?(?:\s+\d+)?$"))


def test_the_watchdog_stops_an_exponential_pattern(monkeypatch):
    """Separator and body both accept the hyphen: 2^n ways to read a run."""
    monkeypatch.setattr(sys.modules[__name__], "_WATCHDOG_SECONDS", 0.5)
    exponential = re.compile(r"^s3(?:[.\-][a-z0-9\-]+)*\.amazonaws\.com/")
    if not hasattr(signal, "setitimer"):
        pytest.skip("no interval timer on this platform")
    with pytest.raises(AssertionError, match="exponential"):
        with _watchdog("sample"):
            exponential.match("s3" + "-" * 80)


def test_driven_patterns_are_only_used_by_their_driver():
    """A DRIVEN pattern is safe only inside the function listed for it."""
    for name, (variable, allowed, _scan) in DRIVEN.items():
        uses = name_uses(variable)
        assert allowed in uses, f"{name}: {allowed} no longer uses {variable}"
        assert uses == {allowed}, (
            f"{variable} is quadratic when run over a whole text; besides "
            f"{allowed} it is used in {sorted(uses - {allowed})}"
        )
    assert set(DRIVEN) <= {name for name, _ in _PATTERNS}
