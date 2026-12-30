#!/usr/bin/env python3
"""Held-out recall eval. The honest number.

tools/recall_eval.py is contaminated: the alias table was written while
looking at its misses, so customer->tenant, desktop->avd, amazon->s3 and
bound->timeout each map onto one of its twelve cases. Reporting 12/12 from it
is training on the test set.

These twenty target memories that eval never touched, phrased before looking
at the alias table. Aliases that generalise will still fire; aliases that were
really just memorised answers will not.

The questions name real memories, so they are not published. They are the
[holdout] section of ~/.loopgraph/recall_eval.toml, with the readings that
tests/test_recall_regression.py holds the ranking to:

    [holdout]
    baseline_date = "2026-01-31"    # memories created after it do not count
    pinned_size = 200               # memories on or before that date
    floor_at1 = 10
    floor_at5 = 16
    cases = [
        # Two memories can answer one question equally well. A single-answer
        # label scores the better answer as a miss, so list both. Label
        # staleness is not a ranking regression, and treating it as one would
        # argue for lowering the floor.
        ["what does a green check that never ran look like", "dead-guard", "silent-check"],
    ]

Usage: uv run python tools/recall_eval_holdout.py [--verbose]
"""
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [_HERE, os.path.join(os.path.dirname(_HERE), "src")]

from loopgraph import memory  # noqa: E402
from recall_eval import load  # noqa: E402

CONF = load("holdout")
CASES = CONF["cases"]


def main() -> int:
    verbose = "--verbose" in sys.argv
    if not CASES:
        print("no questions in ~/.loopgraph/recall_eval.toml; nothing to measure")
        return 0
    conn = memory.open_memory()
    at1 = at5 = 0
    misses = []
    for question, needles in CASES:
        hits = memory.recall(conn, question, k=5, scope="full")
        ids = [h["id"] for h in hits]
        pos = next((i for i, x in enumerate(ids, 1)
                    if any(w in x.lower() for w in needles)), None)
        at1 += pos == 1
        at5 += bool(pos and pos <= 5)
        if not pos:
            misses.append((question, ids[0] if ids else "-"))
        if verbose:
            print(f"{('HIT@%d' % pos) if pos else 'MISS ':7} {question[:50]:52}"
                  f" -> {(ids[0][:40] if ids else '-')}")
    n = len(CASES)
    print(f"HELD-OUT recall@1 {at1}/{n} = {100*at1//n}%   "
          f"recall@5 {at5}/{n} = {100*at5//n}%")
    if misses and verbose:
        print("\nmisses:")
        for q, got in misses:
            print(f"  {q[:56]:58} -> {got[:44]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
