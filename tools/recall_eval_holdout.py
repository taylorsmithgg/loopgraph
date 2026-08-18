#!/usr/bin/env python3
"""Held-out recall eval. The honest number.

tools/recall_eval.py is contaminated: the alias table was written while
looking at its misses, so customer->tenant, desktop->avd, amazon->s3 and
bound->timeout each map onto one of its twelve cases. Reporting 12/12 from it
is training on the test set.

These twenty target memories that eval never touched, phrased before looking
at the alias table. Aliases that generalise will still fire; aliases that were
really just memorised answers will not.

Usage: uv run python tools/recall_eval_holdout.py [--verbose]
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))), "src"))

from loopgraph import memory  # noqa: E402

CASES = []  # The questions name private memories. They are not published.


def main() -> int:
    verbose = "--verbose" in sys.argv
    conn = memory.open_memory()
    at1 = at5 = 0
    misses = []
    for question, needle in CASES:
        hits = memory.recall(conn, question, k=5, scope="full")
        ids = [h["id"] for h in hits]
        wanted = needle if isinstance(needle, tuple) else (needle,)
        pos = next((i for i, x in enumerate(ids, 1)
                    if any(w in x.lower() for w in wanted)), None)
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
