"""python -m tests.extraction_bench [--set tuning|held_out] [--details] [--json]"""
from __future__ import annotations

import argparse
import json
import sys

from . import KINDS, SETS, score, total


def _percent(ratio: float | None) -> str:
    return "-" if ratio is None else f"{100 * ratio:.0f} %"


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m tests.extraction_bench", description="Precision and recall of the extractor on annotated pages.")
    parser.add_argument("--set", choices=SETS, help="one set of pages only")
    parser.add_argument("--details", action="store_true", help="list each value missed or invented")
    parser.add_argument("--json", action="store_true", help="write the figures as JSON")
    args = parser.parse_args()
    from loguru import logger
    logger.remove()

    sets = (args.set,) if args.set else SETS
    results = {which: score(which) for which in sets}
    if args.json:
        json.dump({w: {c: {"expected": s.expected, "right": s.right, "missed": s.missed, "invented": s.invented,
                           "recall": s.recall, "precision": s.precision} for c, s in scores.items()}
                   for w, scores in results.items()}, sys.stdout, ensure_ascii=False, indent=1)
        print()
        return 0
    for which, scores in results.items():
        print(f"\n{which}\n{'category':22}{'expected':>9}{'right':>7}{'missed':>8}{'invented':>10}{'recall':>9}{'precision':>11}")
        for name, s in [*scores.items(), ("all", total(scores))]:
            note = "" if name == "all" or KINDS[name].source else "   (no category)"
            print(f"{name:22}{s.expected:9}{s.right:7}{len(s.missed):8}{len(s.invented):10}"
                  f"{_percent(s.recall):>9}{_percent(s.precision):>11}{note}")
        if args.details:
            for name, s in scores.items():
                for word, values in (("missed", s.missed), ("invented", s.invented)):
                    for page, value in values:
                        print(f"  {name:20} {word:9} {value}   [{page}]")
    return 0


if __name__ == "__main__":
    sys.exit(main())
