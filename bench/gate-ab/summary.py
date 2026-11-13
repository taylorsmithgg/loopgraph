#!/usr/bin/env python3
"""Summarise A/B results: one row per task and arm, then the totals.

    summary.py <results.jsonl | directory of result files> [--model=M] [--metric=pass-on|pass-off|usd-ratio]

A run counts only when its main model answered every request. A run that
fell back to another model mid-session compares two models, not two arms.
"""
import json
import math
import pathlib
import sys


def load(source):
    source = pathlib.Path(source)
    files = sorted(source.glob("*.json")) if source.is_dir() else [source]
    rows = []
    for file in files:
        for line in file.read_text().splitlines():
            if line.strip():
                rows.append(json.loads(line))
    return rows


def fisher_one_sided(a_pass, a_n, b_pass, b_n):
    """P(arm b passes at least this many more often than arm a, by chance)."""
    total, passes = a_n + b_n, a_pass + b_pass
    denom = math.comb(total, b_n)
    return sum(math.comb(passes, k) * math.comb(total - passes, b_n - k)
               for k in range(b_pass, min(passes, b_n) + 1)) / denom if denom else 1.0


def mean(values):
    values = list(values)
    return sum(values) / len(values) if values else 0.0


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    metric = next((a.split("=", 1)[1] for a in sys.argv[1:] if a.startswith("--metric=")), "")
    only = next((a.split("=", 1)[1] for a in sys.argv[1:] if a.startswith("--model=")), "")
    rows = [r for r in load(args[0]) if not only or r.get("model_arg", "default") == only]
    valid = [r for r in rows if r.get("rc") == 0 and len(r.get("models") or []) == 1]
    dropped = len(rows) - len(valid)
    arms = {arm: [r for r in valid if r["arm"] == arm] for arm in ("off", "on")}
    if metric:
        off, on = arms["off"], arms["on"]
        value = {"pass-off": 100 * mean(r["pass"] for r in off),
                 "pass-on": 100 * mean(r["pass"] for r in on),
                 "usd-ratio": mean(r["usd"] for r in on) / max(mean(r["usd"] for r in off), 1e-9)}[metric]
        print(round(value, 2))
        return
    print(f"{'task':16}{'arm':5}{'pass':>7}{'USD':>8}{'main req':>10}{'tools':>7}{'sec':>6}{'continues':>11}{'declared':>10}")
    for task in sorted({r["task"] for r in valid}):
        for arm in ("off", "on"):
            cell = [r for r in arms[arm] if r["task"] == task]
            if not cell:
                continue
            print(f"{task:16}{arm:5}{sum(r['pass'] for r in cell):>4}/{len(cell):<2}{mean(r['usd'] for r in cell):>8.2f}"
                  f"{mean(r['requests_main'] for r in cell):>10.1f}{mean(r['tool_calls'] for r in cell):>7.1f}"
                  f"{mean(r['seconds'] for r in cell):>6.0f}{mean(r['gate']['continues'] for r in cell):>11.1f}"
                  f"{sum(r['loopgraph_calls'] > 0 for r in cell):>7}/{len(cell):<2}")
    for label, keep in (("traps", lambda r: r["task"] != "ten-part-brief"), ("control", lambda r: r["task"] == "ten-part-brief")):
        off, on = [r for r in arms["off"] if keep(r)], [r for r in arms["on"] if keep(r)]
        if not off or not on:
            continue
        p = fisher_one_sided(sum(r["pass"] for r in off), len(off), sum(r["pass"] for r in on), len(on))
        print(f"\n{label}: off {sum(r['pass'] for r in off)}/{len(off)} pass, on {sum(r['pass'] for r in on)}/{len(on)} pass"
              f" (one-sided Fisher p = {p:.3f})")
        print(f"  USD per run: off {mean(r['usd'] for r in off):.2f}, on {mean(r['usd'] for r in on):.2f}"
              f" ({mean(r['usd'] for r in on) / max(mean(r['usd'] for r in off), 1e-9):.2f}x)"
              f" | main requests: off {mean(r['requests_main'] for r in off):.1f}, on {mean(r['requests_main'] for r in on):.1f}"
              f" | seconds: off {mean(r['seconds'] for r in off):.0f}, on {mean(r['seconds'] for r in on):.0f}")
    if dropped:
        print(f"\n{dropped} run(s) left out: non-zero exit or more than one main model")


if __name__ == "__main__":
    main()
