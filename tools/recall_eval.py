#!/usr/bin/env python3
"""Does recall find things when you do NOT already know their wording?

CONTAMINATED -- do not quote this number as a measure of quality. The query
alias table in memory.py was written while looking at this eval's misses
(customer->tenant, desktop->avd, amazon->s3, bound->timeout each map onto a
case below), which is training on the test set. It briefly read 12/12 and
that meant nothing. Kept because it is still a useful regression signal on
the tuned vocabulary; for a number you can believe, use
tools/recall_eval_holdout.py, whose cases the tuning never saw.

Querying a memory with its own description scores 100% and proves nothing --
the description shares the body's vocabulary. These queries deliberately avoid
it, the way a person actually asks: "customer" for a corpus that says
"tenant", "remote desktop" for one that says "AVD", "amazon" for "S3".

Baseline when written (BM25 only, no link expansion, memories only):
    recall@1 5/12, recall@5 8/12.

The questions name real memories, so they are not published. Write your own in
~/.loopgraph/recall_eval.toml. Without it there is nothing to measure.

    [tuned]
    threshold = 1       # recall@5 needed for exit 0
    cases = [
        # a question, then each text that can appear in the id of a right answer
        ["where do the old invoices live", "invoice-archive"],
    ]

Usage: uv run python tools/recall_eval.py [--verbose]
Exit 0 if recall@5 meets the threshold.
"""
import os
import sys
import tomllib

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))), "src"))

from loopgraph import memory  # noqa: E402


def load(section: str) -> dict:
    """One section of the private question file. No file means no cases."""
    path = os.environ.get("LOOPGRAPH_RECALL_EVAL_CONFIG") or os.path.expanduser(
        "~/.loopgraph/recall_eval.toml")
    if not os.path.exists(path):
        return {"cases": []}
    with open(path, "rb") as fh:
        conf = tomllib.load(fh)[section]
    conf["cases"] = [(question, tuple(needles)) for question, *needles in conf["cases"]]
    return conf


def main() -> int:
    verbose = "--verbose" in sys.argv
    conf = load("tuned")
    if not conf["cases"]:
        print("no questions in ~/.loopgraph/recall_eval.toml; nothing to measure")
        return 0
    conn = memory.open_memory()
    at1 = at5 = 0
    for question, needles in conf["cases"]:
        hits = memory.recall(conn, question, k=5, scope="full")
        ids = [h["id"] for h in hits]
        pos = next((i for i, x in enumerate(ids, 1)
                    if any(w in x.lower() for w in needles)), None)
        at1 += pos == 1
        at5 += bool(pos and pos <= 5)
        if verbose:
            mark = f"HIT@{pos}" if pos else "MISS "
            print(f"{mark:7} {question[:46]:48} -> {(ids[0][:44] if ids else '-')}")
    n, threshold = len(conf["cases"]), conf["threshold"]
    print(f"paraphrase recall@1 {at1}/{n}  recall@5 {at5}/{n}  (threshold @5 >= {threshold})")
    return 0 if at5 >= threshold else 1


if __name__ == "__main__":
    raise SystemExit(main())
