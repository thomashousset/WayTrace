"""The literal pre-filter must never change a result.

``services.extractor.prefilter`` skips a regex when a literal it cannot match
without is absent from the text. That is only worth having if it is invisible:
a gate that says "cannot match" once too often loses a finding, silently.

Three proofs, from the widest to the narrowest:

* the whole pipeline gives byte-identical results with the gates on and off,
  over a varied synthetic corpus;
* every gated pattern of the package (found automatically, so future ones are
  covered) is run against texts it matches, in several letter cases and with
  the Unicode characters that IGNORECASE folds onto ASCII letters: the gate
  must let each one through;
* the derivation of the literals is tried on the pattern shapes where a naive
  one would be wrong.
"""
from __future__ import annotations

import ast
import json
import os
import re
import sys
import threading

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import services.extractor as extractor_pkg  # noqa: E402
from services.extractor import extract, finalize, patterns, prefilter  # noqa: E402
from services.extractor.prefilter import GatedPattern, required_literals  # noqa: E402
from tests import extractor_corpus  # noqa: E402
from tests.extractor_patterns import _module_names, module_patterns  # noqa: E402
from tests.test_extractor_linearity import _variants  # noqa: E402

I = re.IGNORECASE  # noqa: E741
DOMAIN = extractor_corpus.DOMAIN
HEADERS = {
    "server": "nginx/1.18.0", "x-powered-by": "PHP/7.4.33", "x-served-by": "cache-fra19156-FRA",
    "content-security-policy": f"default-src 'self' https://cdn.{DOMAIN} https://api.{DOMAIN}",
}
# Long enough for the gates to be active, with nothing any pattern is after.
FILLER = "lorem ipsum dolor sit amet " * 30


def _pages() -> dict[str, str]:
    pages = extractor_corpus.build(scale=0.1)
    pages["hostile"] = extractor_corpus.hostile_page(scale=0.05)
    return pages


PAGES = _pages()


def _scan(names) -> str:
    """Extraction of the named pages as one scan, as canonical JSON: the
    accumulator page after page, then the finalized report."""
    accum = finalize.new_accum()
    steps = []
    for i, name in enumerate(names):
        page = {"html": PAGES[name], "url": f"https://www.{DOMAIN}/{name}",
                "timestamp": f"2023041{i % 10}101500", "response_headers": HEADERS}
        finalize.process_page(page, DOMAIN, accum, None, {})
        steps.append(json.dumps(accum, sort_keys=True, default=str))
    return json.dumps([steps, finalize.finalize_accum(accum)], sort_keys=True, default=str)


# ---------------------------------------------------------------------------
# 1. The pipeline, gates on and off
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("name", sorted(PAGES))
def test_a_page_gives_the_same_results_with_and_without_the_prefilter(name):
    assert prefilter.is_enabled()
    filtered = _scan([name])
    with prefilter.disabled():
        unfiltered = _scan([name])
    assert filtered == unfiltered


def test_a_scan_of_several_pages_gives_the_same_report_with_and_without():
    names = ["small", "vendors", "legacy", "unicode", "wayback", "small", "medium"]
    filtered = _scan(names)
    with prefilter.disabled():
        unfiltered = _scan(names)
    assert filtered == unfiltered


def test_the_corpus_does_exercise_the_gates():
    """Identical results prove little if the gates never fire, or if no gated
    pattern ever finds anything."""
    calls = {"skipped": 0, "run": 0}
    original = prefilter._TextFacts.may_hold

    def counting(self, needles):
        verdict = original(self, needles)
        calls["run" if verdict else "skipped"] += 1
        return verdict

    prefilter._TextFacts.may_hold = counting
    try:
        report = json.loads(_scan(["vendors", "medium"]))[1]
    finally:
        prefilter._TextFacts.may_hold = original
    assert calls["skipped"] > 200 and calls["run"] > 100
    for category in ("cloud_buckets", "payment_processors", "support_chat", "job_boards", "pgp_keys", "api_keys"):
        assert report[category], category


# ---------------------------------------------------------------------------
# 2. Every gate against texts its own pattern matches
# ---------------------------------------------------------------------------

def _gated() -> list[tuple[str, GatedPattern]]:
    """Every gate installed in the package, by the name of its pattern."""
    by_source = {key: name for key, (name, _p) in module_patterns().items()}
    found: dict[int, tuple[str, GatedPattern]] = {}

    def walk(obj, depth=0):
        if isinstance(obj, GatedPattern):
            key = (obj.regex.pattern, obj.regex.flags)
            found[id(obj)] = (by_source.get(key, obj.regex.pattern[:40]), obj)
        elif depth < 4 and isinstance(obj, dict):
            for value in obj.values():
                walk(value, depth + 1)
        elif depth < 4 and isinstance(obj, (list, tuple)):
            for value in obj:
                walk(value, depth + 1)

    for module in _module_names():
        for attr, value in vars(sys.modules[f"{extractor_pkg.__name__}.{module}"]).items():
            if not attr.startswith("__"):
                walk(value)
    return sorted(found.values(), key=lambda item: item[0])


GATED = _gated()
# Each replaces an ASCII letter by a character re.IGNORECASE treats as that
# letter: kelvin sign, long s, dotless i, dotted capital I.
_FOLDED_SPELLINGS = (("k", "K"), ("s", "ſ"), ("i", "ı"), ("i", "İ"), ("K", "K"), ("S", "ſ"), ("I", "İ"))


def _own_matches(gate: GatedPattern) -> list[str]:
    """Texts the pattern matches, long enough for the gate to be active:
    examples built from its own parse tree or taken from the corpus, each in
    several letter cases and Unicode spellings, set in neutral filler: in
    the middle, at the start (a pattern held at ``^``) and at the end (one
    held at ``$``, as the name of a file is)."""
    regex = gate.regex
    seeds = ["".join(piece[0] for piece in pieces) for pieces in _variants(regex)]
    for page in ("vendors", "legacy", "small", "unicode"):
        seeds += [m.group(0) for m in regex.finditer(PAGES[page])][:3]
    texts = []
    for seed in seeds:
        spellings = {seed, seed.upper(), seed.lower(), seed.swapcase(), seed.title()}
        spellings |= {seed.replace(a, b) for a, b in _FOLDED_SPELLINGS}
        for spelling in spellings:
            for before, after in ((FILLER, " " + FILLER), (FILLER + '"', '" ' + FILLER), ("", "\n" + FILLER),
                                  (FILLER + "\n", "")):
                text = before + spelling + after
                if regex.search(text):
                    texts.append(text)
    return texts


def test_most_patterns_are_gated():
    assert len(GATED) > 300


@pytest.mark.parametrize("name,gate", GATED, ids=[name for name, _ in GATED])
def test_gate_lets_through_what_its_pattern_matches(name, gate):
    for text in _own_matches(gate) + [PAGES[page] for page in ("vendors", "legacy", "unicode")]:
        if gate.regex.search(text):
            assert not gate._cannot_match(text), (
                f"{name}: the gate on {gate.literals} hides a match in {text[-200:]!r}"
            )
        # And through the gate the matches are the same, one for one: this is
        # what checks the start literals (gate.starts) when it has some.
        expected = [m.span() for m in gate.regex.finditer(text)]
        assert [m.span() for m in gate.finditer(text)] == expected, (name, gate.starts, text[-200:])
        first = gate.search(text)
        assert (first.span() if first else None) == (expected[0] if expected else None), (name, gate.starts)
        prefilter.forget_texts()


def test_examples_are_found_for_nearly_every_gated_pattern():
    """The test above is empty for a pattern with no example."""
    without = [name for name, gate in GATED if not _own_matches(gate)]
    assert len(without) <= len(GATED) // 20, without


def test_fold_traps_cover_every_character_ignorecase_folds_onto_ascii():
    """The filter compares a lowercased literal with ``text.lower()``. That is
    only right for the characters ``lower()`` maps to the letter the regex
    engine also folds them to. The others are FOLD_TRAPS; this checks, over
    all of Unicode and with the running interpreter, that none is missing."""
    every = "".join(chr(c) for c in range(0x80, 0x110000) if not 0xD800 <= c <= 0xDFFF)
    for letter in "abcdefghijklmnopqrstuvwxyz0123456789":
        for ch in re.compile(letter, I).findall(every):
            assert ch.lower() == letter or ch in prefilter.FOLD_TRAPS, (letter, hex(ord(ch)))
    # And the three listed are real: each matches a letter it does not lower to.
    for trap in prefilter.FOLD_TRAPS:
        assert any(re.fullmatch(letter, trap, I) and trap.lower() != letter for letter in "is")


def test_a_text_with_a_fold_trap_is_not_filtered_for_case_insensitive_patterns():
    gate = prefilter.gate(re.compile(r"cdn\.shopify\.com", I))
    assert isinstance(gate, GatedPattern)
    plain, trapped = FILLER + "CDN.SHOPIFY.COM", FILLER + "CDN.ſHOPIFY.COM and CDN.SHOPİFY.COM"
    assert gate.search(plain) and len(gate.findall(trapped)) == 2
    # Nothing to find, but a trap elsewhere in the text: the regex still runs.
    assert not gate._cannot_match(FILLER + "ı")
    assert gate._cannot_match(FILLER + "é")
    # A case-sensitive pattern needs no such care.
    exact = prefilter.gate(re.compile(r"AKIA[0-9A-Z]{16}"))
    assert exact._cannot_match(FILLER + "ı akia")


# ---------------------------------------------------------------------------
# 3. The derivation
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("source,flags,expected", [
    (r"cdn\.shopify\.com", I, ("cdn.shopify.com",)),
    (r"hooks\.slack\.com/services/T[A-Z0-9]+/B[A-Z0-9]+/[a-zA-Z0-9]+", 0, ("hooks.slack.com/services/T",)),
    # One literal per branch of an alternation...
    (r"\bboards\.greenhouse\.io/([a-z0-9_\-]{2,60})\b|\bjobs\.lever\.co/([a-z0-9_\-]{2,60})\b", I,
     ("boards.greenhouse.io/", "jobs.lever.co/")),
    # ...less those another one already answers for: no "apply.workable.com/"
    # without ".workable.com".
    (r"\bapply\.workable\.com/([a-z0-9_\-]{2,60})\b|\b([a-z0-9_\-]{2,60})\.workable\.com\b", I,
     (".workable.com",)),
    # Pieces that follow one another are joined, whatever way the parser cut
    # them (it factors the common "A" out of these branches).
    (r"\b(?:AKIA|ASIA|AROA)[0-9A-Z]{16}\b", 0, ("AKIA", "AROA", "ASIA")),
    (r"\b(?:sk|pk)_(?:test|live)_[0-9a-zA-Z]{24,}\b", 0, ("pk_live_", "pk_test_", "sk_live_", "sk_test_")),
    # An optional piece and a short list of characters are spelt out.
    (r"(?<![a-z])(mongodb(?:\+srv)?|rediss?)://[^\s]{5,300}", I,
     ("mongodb+srv://", "mongodb://", "redis://", "rediss://")),
    (r"\bxox[bp]-\d+", 0, ("xoxb-", "xoxp-")),
    # An anchor or a lookaround between two literals does not part them.
    (r"foo\b(?!x)-bar", 0, ("foo-bar",)),
    # The longest run wins over the short one before it.
    (r"[a-z0-9]+\.blob\.core\.windows\.net[^\s]*", I, (".blob.core.windows.net",)),
    # A repeat of at least one turn requires its content; a group too.
    (r"(?:foo-bar)+x", 0, ("foo-bar",)),
    (r"[a-z](?P<n>needle)\d", 0, ("needle",)),
    (r"a(?P<n>needle)b", 0, ("aneedleb",)),
    # A repeat begins with what its content begins with: the literal before
    # it runs on into it.
    (r"x(?>atomic)++y", 0, ("xatomic",)),
    # The parser factors "gl" out of these two branches; each branch's start
    # is joined back to it (it used to give "gl", too short to filter).
    (r"\bglsa_[A-Za-z0-9]{32}_[a-f0-9]{8}\b|\bglc_[A-Za-z0-9+/]{32,}={0,2}", 0, ("glc_", "glsa_")),
    # A lookaround is not part of the match.
    (r"(?<=before)after(?=ahead)", 0, ("after",)),
    # Verbose mode: the whitespace of the source is not a literal.
    (r"(?x) cdn \. vendor \. io  # comment", 0, ("cdn.vendor.io",)),
    # What comes after an optional part is still required.
    (r"(?:vendor\.com)?/path", 0, ("/path",)),
    # A non-ASCII letter ends the run: only plain ASCII is compared.
    (r"téléphone", I, ("phone",)),
    # A group with its own flags is skipped; what follows it still counts.
    (r"(?i:vendor)\.io", 0, (".io",)),
])
def test_required_literals(source, flags, expected):
    assert required_literals(re.compile(source, flags)) == expected


@pytest.mark.parametrize("source,flags", [
    (r"[A-Za-z0-9._%+\-]{1,64}@[A-Za-z0-9.\-]{1,253}\.[A-Za-z]{2,63}", 0),   # no literal run
    (r"(?:vendor\.com)?", 0),                      # optional
    (r"(?:vendor\.com)*", 0),                      # may match nothing at all
    (r"vendor\.com|[a-z]+", 0),                    # one branch needs nothing
    (r"(?i:vendor-name)x", 0),                     # scoped flag
    (r"(?-i:Vendor-Name)x", I),
    (r"ab|cd", 0),                                 # literals too short
    (r"t[ée]l", I),                                # class in the middle
    (r"(a)\1\1", 0),                               # back-reference
    (r"ab[c-z]de", 0),                             # a range is not spelt out
    (r"ab[^c]de", 0),
    (r"ab\d{2}cd", 0),
    (r"(?:ab){0,3}c", 0),                          # too many turns to spell
    (r"(?:" + "|".join(f"{i:02d}drow" for i in range(30)) + ")", 0),   # too many alternatives
])
def test_required_literals_gives_up_when_unsure(source, flags):
    assert required_literals(re.compile(source, flags)) is None


def test_a_literal_is_never_taken_from_an_optional_part():
    """Whatever is derived must be in every match: checked the blunt way, on
    patterns that mix required and optional literals."""
    cases = {
        r"(?:static\.)?vendor\.io/(?:v\d/)?widget(?:\.min)?\.js": ["vendor.io/widget.js", "static.vendor.io/v2/widget.min.js"],
        r"(?:alpha|beta(?:gamma)?)-suffix": ["alpha-suffix", "beta-suffix", "betagamma-suffix"],
        r"(?:prefix-)*core(?:-tail)+": ["core-tail", "prefix-prefix-core-tail-tail"],
        r"(needle)?haystack|other(?:wise)?": ["haystack", "needlehaystack", "other", "otherwise"],
    }
    for source, matches in cases.items():
        literals = required_literals(re.compile(source))
        assert literals
        for text in matches:
            assert re.fullmatch(source, text)
            assert any(literal in text for literal in literals), (source, literals, text)


def _random_regex(rng, depth: int = 0) -> str:
    """A random pattern mixing everything the derivation has rules for.

    Unbounded repeats go on single atoms only, bounded ones on groups: a
    random nest of stars would spend the test backtracking."""
    literals = ["abc", "vendor", ".com", "/", "-", "x", "foo.bar", "A1", "://", "_k", "é", "ß"]
    classes = ["[a-c]", "[xyz]", r"\d", "[^/]", ".", "[-_]", r"\w"]
    edges = [r"\b", "^", "$", "(?=x)", "(?<!y)", "(?!z)", r"\B"]
    atom_repeats = ["", "", "", "?", "*", "+", "{2}", "{0,2}", "{1,3}", "??", "*?", "+?", "?+", "++"]
    group_repeats = ["", "", "", "?", "{2}", "{0,2}", "{1,2}", "??", "?+"]
    parts = []
    for _ in range(rng.randint(1, 5)):
        kind = rng.random()
        if kind < 0.7 or depth >= 2:
            if kind < 0.45 or kind >= 0.7:
                atom = re.escape(rng.choice(literals))
                if len(atom) > 1:
                    atom = f"(?:{atom})"
            elif kind < 0.6:
                atom = rng.choice(classes)
            else:
                parts.append(rng.choice(edges))
                continue
            parts.append(atom + rng.choice(atom_repeats))
            continue
        if kind < 0.85:
            atom = "(?:" + "|".join(_random_regex(rng, depth + 1) for _ in range(rng.randint(2, 3))) + ")"
        else:
            opening = rng.choice(["(", "(?:", "(?>", "(?i:", "(?P<n%d>" % rng.randrange(10**6)])
            atom = opening + _random_regex(rng, depth + 1) + ")"
        parts.append(atom + rng.choice(group_repeats))
    return "".join(parts)


def _random_text(rng) -> str:
    pieces = ["abc", "ABC", "vendor", "Vendor", ".com", "/", "-", "x", "X", "foo.bar", "FOO.BAR", "A1", "a1",
              "://", "_k", "_K", "é", "É", "ß", " ", "y", "z", "1", "b", "_", "ſ", "K", "ı"]
    return "".join(rng.choice(pieces) for _ in range(rng.randint(1, 14)))


def test_derived_literals_are_in_every_match_of_random_patterns():
    """The soundness of the derivation, tried rather than argued: for random
    patterns and random texts, each match found by the regex itself must hold
    one of the literals derived for the pattern."""
    import random
    import warnings

    rng = random.Random(20261220)
    patterns_with_literals = matches_checked = 0
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")   # duplicate group names and the like
        while patterns_with_literals < 1500:
            source, flags = _random_regex(rng), rng.choice((0, 0, I))
            try:
                regex = re.compile(source, flags)
            except re.error:
                continue
            literals = required_literals(regex)
            if not literals:
                continue
            patterns_with_literals += 1
            for _ in range(40):
                text = _random_text(rng)
                # Texts with a fold trap are never filtered: leave them out.
                if flags & I and any(trap in text for trap in prefilter.FOLD_TRAPS):
                    continue
                for match in regex.finditer(text):
                    matches_checked += 1
                    found = match.group(0).lower() if flags & I else match.group(0)
                    assert any(literal in found for literal in literals), (source, flags, literals, match.group(0))
    assert matches_checked > 3000


@pytest.mark.parametrize("source,flags,expected", [
    # A lookbehind first: the engine cannot jump to the literal by itself.
    (r"(?<![A-Za-z0-9])twitter\.com/(?!share|intent)([A-Za-z0-9_]{1,50})", 0, ("twitter.com/",)),
    (r"(?<![A-Za-z0-9])(?:facebook|fb)\.com/([A-Za-z0-9_.]{1,100})", 0, ("facebook.com/", "fb.com/")),
    # Case ignored: same.
    (r"cdn\.shopify\.com", I, ("cdn.shopify.com",)),
    (r"\bboards(?:-api)?\.greenhouse\.io/(?:v1/boards/)?([a-z0-9_\-]{2,60})\b", I,
     ("boards-api.greenhouse.io/", "boards.greenhouse.io/")),
    (r"\bcloudflare(?:\.com)?\b|\bworkers\.dev\b|cdn-cgi/", I, ("cdn-cgi/", "cloudflare", "workers.dev")),
    # A group, then a repeat of at least one turn, pass their own start on.
    (r"\b((?:static|cdn)\.vendor)+\d", I, ("cdn.vendor", "static.vendor")),
    # An optional first piece: with it or without it.
    (r"(?:www\.)?vendor\.com", I, ("vendor.com", "www.vendor.com")),
])
def test_start_literals(source, flags, expected):
    assert prefilter.start_literals(re.compile(source, flags)) == expected


@pytest.mark.parametrize("source,flags", [
    (r"cdn\.shopify\.com/[a-z]+", 0),             # the engine already jumps to a plain leading literal
    (r"\b([a-z0-9_\-]{2,60})\.workable\.com\b", I),   # starts on a class
    (r"\b(?:apply\.workable\.com|[a-z]+\.workable\.com)\b", I),   # one branch starts on a class
    (r"(?:www\.)?[a-z]+\.com", I),                # may start on the class
    (r"\bG-[A-Z0-9]{10}\b", 0),                    # too short
    (r"(?i:vendor)\.com", 0),
    (r"(?:" + "|".join(f"{c}-vendor" for c in "abcdefghij") + ")", I),   # too many
])
def test_start_literals_gives_up_when_unsure(source, flags):
    assert prefilter.start_literals(re.compile(source, flags)) is None


def test_matches_begin_with_a_start_literal_for_random_patterns():
    """Same blunt check as for the required literals: every match of a random
    pattern must begin with one of its start literals."""
    import random
    import warnings

    rng = random.Random(20261221)
    patterns_with_starts = matches_checked = 0
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        while patterns_with_starts < 800:
            source, flags = _random_regex(rng), rng.choice((0, 0, I))
            try:
                regex = re.compile(source, flags)
            except re.error:
                continue
            starts = prefilter.start_literals(regex)
            if not starts:
                continue
            patterns_with_starts += 1
            for _ in range(40):
                text = _random_text(rng)
                if flags & I and any(trap in text for trap in prefilter.FOLD_TRAPS):
                    continue
                for match in regex.finditer(text):
                    matches_checked += 1
                    found = match.group(0).lower() if flags & I else match.group(0)
                    assert found.startswith(starts), (source, flags, starts, match.group(0))
    assert matches_checked > 1500


def test_a_start_literal_that_is_everywhere_hands_over_to_the_regex():
    """Trying the pattern from Python at each occurrence is a loss when the
    literal fills the text: after a bounded number of tries the engine takes
    over, with the same matches."""
    gate = prefilter.gate(re.compile(r"(?<![a-z])www\.(\d+)", I))
    assert gate.starts == ("www.",)
    text = "www." * 40_000 + " www.42 " + "www.x " * 10 + "WWW.7"
    spans = [m.span() for m in gate.regex.finditer(text)]
    assert len(spans) == 2
    assert [m.span() for m in gate.finditer(text)] == spans
    assert gate.search(text).span() == spans[0]
    tries = []
    real = gate.regex

    class Counting:
        flags, pattern = real.flags, real.pattern

        def match(self, *a):
            tries.append(a[1])
            return real.match(*a)

        def finditer(self, *a):
            return real.finditer(*a)

    counting = prefilter.GatedPattern(real, gate.literals, gate.starts)
    counting.regex = Counting()
    assert [m.span() for m in counting.finditer(text)] == spans
    assert len(tries) <= len(text) // prefilter._CHARS_PER_START + 1000
    prefilter.forget_texts()


def test_a_broken_parser_means_no_gate_not_a_crash(monkeypatch):
    def explode(*_a, **_k):
        raise RuntimeError("private API changed")

    pattern = re.compile(r"cdn\.shopify\.com")
    assert required_literals(pattern) == ("cdn.shopify.com",)
    monkeypatch.setattr(prefilter._sre_parse, "parse", explode)
    assert required_literals(pattern) is None
    assert prefilter.gate(pattern) is pattern


# ---------------------------------------------------------------------------
# The gate as a stand-in for re.Pattern
# ---------------------------------------------------------------------------

def test_gate_answers_like_the_pattern_it_wraps():
    regex = re.compile(r"(\w+)\.zendesk\.com", I)
    gate = prefilter.gate(regex)
    with_match = FILLER + "see ACME.Zendesk.com and b.zendesk.com " + FILLER
    for text in (with_match, FILLER, "acme.zendesk.com", ""):
        assert [m.span() for m in gate.finditer(text)] == [m.span() for m in regex.finditer(text)]
        assert gate.findall(text) == regex.findall(text)
        assert bool(gate.search(text)) == bool(regex.search(text))
        assert gate.sub("-", text) == regex.sub("-", text)
        assert gate.sub("-", text, 1) == regex.sub("-", text, 1)
        assert gate.subn("-", text) == regex.subn("-", text)
        assert gate.split(text) == regex.split(text)
        assert bool(gate.match(text)) == bool(regex.match(text))
        assert bool(gate.fullmatch(text)) == bool(regex.fullmatch(text))
    # With a position the call goes straight to the pattern.
    at = with_match.index("ACME")
    assert gate.search(with_match, at).span() == regex.search(with_match, at).span()
    assert gate.search(with_match, 0, 10) is None
    assert gate.findall(with_match, at + 20) == regex.findall(with_match, at + 20)
    assert (gate.pattern, gate.flags, gate.groups) == (regex.pattern, regex.flags, regex.groups)


def test_the_gate_is_what_answers_and_can_be_switched_off():
    """A gate given a literal its pattern does not need shows who answers."""
    lying = GatedPattern(re.compile("abc"), ("zzz-not-there",))
    text = "abc " * 300
    assert lying.search(text) is None and lying.findall(text) == []
    with prefilter.disabled():
        assert lying.search(text) and len(lying.findall(text)) == 300
        assert not prefilter.is_enabled()
    assert prefilter.is_enabled()
    # A short text is never filtered: the regex is as cheap as the test.
    assert lying.search("abc") is not None


def test_word_index_agrees_with_substring_tests():
    """After a few probes a text is indexed by words; the answer must be the
    one a substring test gives, for literals known before and after."""
    text = FILLER + " https://cdn.shopify.com/x a_b-c.blob.core.windows.net " + FILLER
    literals = ["cdn.shopify.com", ".shopify.", "x.shopify.com", ".blob.core.windows.net",
                ".blob.core.linux.net", "a_b-c.", "b-c.blob", "-absent-.", ".zendesk.com"]
    literals += [f".vendor{i}.com" for i in range(prefilter._INDEX_AFTER_PROBES + 5)]
    facts = prefilter._facts(text)
    for folded in (True, False):
        for literal in literals:
            needle = prefilter._Needle(literal, folded)
            assert facts.may_hold((needle,)) == (literal in text), literal
    assert facts._words is not None, "the index was never built"
    # A literal whose inner word was not known when the text was indexed is
    # not judged on the index.
    late = prefilter._Needle("zz.neverseenbefore.qq", True)
    assert late.word == b"neverseenbefore" and late.word_rank >= facts._words_known
    assert facts.may_hold((late,)) is False
    assert prefilter._facts(text + "ZZ.NeverSeenBefore.QQ").may_hold((late,)) is True
    prefilter.forget_texts()


def test_texts_are_remembered_per_thread_and_forgotten_on_request():
    text = FILLER + "x"
    first = prefilter._facts(text)
    assert prefilter._facts(text) is first
    seen = []
    thread = threading.Thread(target=lambda: seen.append(prefilter._facts(text)))
    thread.start()
    thread.join()
    assert seen[0] is not first
    # Many other texts go by (the inline scripts of a page): the cache stays
    # bounded, and the text with answers to lose is not the one dropped.
    first.may_hold((prefilter._Needle("cdn.shopify.com", True),))
    for i in range(prefilter._CACHED_TEXTS * 3):
        prefilter._facts(FILLER + str(i))
    assert len(prefilter._local.cache) == prefilter._CACHED_TEXTS
    assert prefilter._facts(text) is first
    prefilter.forget_texts()
    assert prefilter._local.cache == []
    assert prefilter._facts(text) is not first
    prefilter.forget_texts()


def test_process_page_does_not_keep_the_page_alive():
    finalize.process_page(
        {"html": PAGES["small"], "url": f"https://www.{DOMAIN}/", "timestamp": "20230412101500"},
        DOMAIN, finalize.new_accum(), None, {},
    )
    assert prefilter._local.cache == []


# ---------------------------------------------------------------------------
# Installation in the package
# ---------------------------------------------------------------------------

def test_one_pattern_keeps_one_identity_across_modules():
    assert extractor_pkg.AZURE_RE is patterns.AZURE_RE is extract.CLOUD_BUCKET_PATTERNS[2]
    assert isinstance(patterns.AZURE_RE, GatedPattern)
    assert extractor_pkg.SOCIAL_PATTERNS is patterns.SOCIAL_PATTERNS
    # No literal to derive: left as it was.
    assert isinstance(patterns.EMAIL_RE, re.Pattern)
    before = dict(vars(patterns))
    assert prefilter.install(extractor_pkg) == 0, "a second install must find nothing left to gate"
    assert all(vars(patterns)[k] is v for k, v in before.items())


def test_the_subdomain_pattern_is_gated_on_the_domain():
    gate = extract._get_subdomain_re("acme-corp.fr")
    assert isinstance(gate, GatedPattern) and gate.literals == ("acme-corp.fr",)
    assert gate.findall(FILLER + " https://api.acme-corp.fr/v2 ") == ["api.acme-corp.fr"]


def test_no_gated_pattern_is_handed_to_a_re_function():
    """``re.sub(SOME_RE, ...)`` raises on a gate (it is not a ``re.Pattern``),
    and the per-category isolation would turn that into a category silently
    empty on every page. Patterns are used through their own methods."""
    offenders = []
    for module in _module_names():
        path = os.path.join(extractor_pkg.__path__[0], f"{module}.py")
        with open(path, encoding="utf-8") as fh:
            tree = ast.parse(fh.read(), filename=path)
        for node in ast.walk(tree):
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                    and isinstance(node.func.value, ast.Name) and node.func.value.id == "re"
                    and node.func.attr in {"search", "match", "fullmatch", "split", "findall", "finditer", "sub", "subn"}
                    and node.args and isinstance(node.args[0], (ast.Name, ast.Attribute, ast.Subscript))):
                offenders.append(f"{module}:{node.lineno}")
    assert offenders == []
