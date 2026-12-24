"""The extractor on the annotated pages: what it misses and what it invents
may go down, never up.

One line a category and a set of pages: values missed at most, values invented
at most. A change that improves a category lowers its line in the same commit; one that
makes it worse either is a mistake or says in its commit why the page asked for
too much. ``python -m tests.extraction_bench --details`` lists the values.
"""
from __future__ import annotations

import pytest

from tests.extraction_bench import KINDS, SETS, pages, score, total

# (missed, invented) at most; a category without a line: none.
CEILINGS = {
    "tuning": {
        "emails": (2, 0),
        "phones": (2, 0),
        "persons": (1, 0),
        "usernames": (0, 1),
        "internal_ips": (0, 2),
        "server_paths": (0, 1),
    },
    "held_out": {
        "phones": (4, 0),
        "persons": (8, 0),
        "addresses": (1, 0),
        "social_profiles": (1, 0),
        "messaging_handles": (1, 0),
        "company_ids": (1, 0),
    },
}


@pytest.fixture(scope="module", params=SETS)
def result(request):
    return request.param, score(request.param)


def test_no_category_gets_worse(result):
    which, scores = result
    worse = {}
    for name, s in scores.items():
        missed, invented = CEILINGS[which].get(name, (0, 0))
        if len(s.missed) > missed or len(s.invented) > invented:
            worse[name] = {"missed": s.missed, "invented": s.invented, "ceiling": (missed, invented)}
    assert not worse


def test_overall(result):
    which, scores = result
    everything = total(scores)
    recall, precision = {"tuning": (0.97, 0.97), "held_out": (0.80, 0.98)}[which]
    assert everything.recall >= recall and everything.precision >= precision


def test_no_trap_of_a_page_is_a_finding():
    from tests.extraction_bench import extract
    allowed = {("internal_ips", "127.0.0.1"), ("internal_ips", "10.15.7.1")}
    for which in SETS:
        for page in pages(which):
            report = extract(page)
            for name, traps in page.never.items():
                kind = KINDS[name]
                found = {kind.found(i) for i in report.get(kind.source, [])}
                hit = {t for t in traps if kind.written(t) in found and (name, t) not in allowed}
                assert not hit, (page.name, name, hit)


def test_the_pages_are_annotated_and_enough_are_held_out():
    sizes = {which: len(pages(which)) for which in SETS}
    assert sizes["held_out"] * 4 >= sum(sizes.values())
    for which in SETS:
        for page in pages(which):
            for name, values in page.expect.items():
                keys = [KINDS[name].written(v) for v in values]
                assert all(keys) and len(set(keys)) == len(keys), (page.name, name)
