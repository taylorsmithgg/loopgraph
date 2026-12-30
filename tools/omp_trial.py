#!/usr/bin/env python3
"""Read a live OMP trial of the loop gate: gated turns against control turns.

With LOOPGRAPH_OMP_CONTROL_PCT=50 the adapter leaves half of the sessions
alone and logs every stop of both halves to ~/.loopgraph/omp-gate.jsonl. This tool
joins that log to the session transcripts and answers one question: after a
turn that changed something, how often is the next user message a correction
that a command could have checked?

    omp_trial.py records > records.json      one record per turn that changed something
    omp_trial.py report labels.json           the two arms, side by side

Whether a follow-up is a correction is a judgment, and it needs the request,
the reply and the follow-up together. `QUESTIONS` fixes the wording. Label the
records in an OMP eval cell, with the same judge that made the baseline:

    recs = json.load(open("records.json"))
    b = judge_batch({r["key"]: r for r in recs if r["followup"]}, QUESTIONS)
    ...  json.dump({k: {q: a[q]["bool"] >= 0.6 for q in a} for k, a in b.results().items()},
                   open("labels.json", "w"))

The baseline, from 30 days with no gate: 52 of 436 such turns, 11.9%.
"""
import glob
import json
import os
import sys

RESUME_MARKER = "[gate continuation]"
QUESTIONS = {
    "correction": {"type": "bool", "instructions":
                   "The record holds a user request, the agent reply, and the user follow-up. Does the "
                   "follow-up say that the agent result is wrong, broken, incomplete, off-target, not "
                   "done, or still failing?"},
    "checkable": {"type": "bool", "instructions":
                  "Does the follow-up describe a condition that a shell command, an HTTP request, a "
                  "database query, or a browser test can check as true or false?"},
}


def _text(message):
    content = message.get("content")
    if isinstance(content, str):
        return content
    return " ".join(c.get("text", "") for c in content or [] if isinstance(c, dict) and c.get("type") == "text")


def transcript(sessions_root, session):
    """(timestamp, role, text) for each user and assistant text of one session."""
    out = []
    for path in glob.glob(os.path.join(sessions_root, "*", f"*_{session}.jsonl")):
        for line in open(path, errors="replace"):
            try:
                row = json.loads(line)
            except ValueError:
                continue
            message = row.get("message") or {}
            if row.get("type") != "message" or message.get("role") not in ("user", "assistant"):
                continue
            text = _text(message).strip()
            if text:
                out.append((row.get("timestamp", ""), message["role"], text))
    return sorted(out)


def records(log_path, sessions_root):
    turns = {}
    for line in open(log_path, errors="replace"):
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if row.get("event") != "stop":
            continue
        turn = turns.setdefault((row["session"], row["turn"]), {"stops": []})
        turn["stops"].append(row)
    out, scripts = [], {}
    for (session, turn_id), turn in sorted(turns.items()):
        stops = sorted(turn["stops"], key=lambda r: r["ts"])
        if not stops[-1].get("mutated"):
            continue                                   # the gate asks nothing of a quiet turn
        script = scripts.setdefault(session, transcript(sessions_root, session))
        first, last = stops[0]["ts"], stops[-1]["ts"]
        real = [(ts, role, text) for ts, role, text in script
                if not (role == "user" and (RESUME_MARKER in text or text.startswith("<")))]
        request = next((text for ts, role, text in reversed(real) if role == "user" and ts <= first), "")
        followup = next((text for ts, role, text in real if role == "user" and ts > last), None)
        reply = next((text for ts, role, text in reversed(real) if role == "assistant" and ts <= last), "")
        out.append({"key": f"{session}:{turn_id}", "arm": stops[-1].get("arm", "gate"),
                    "continues": sum(r.get("decision") == "continue" for r in stops),
                    "request": request[:1500], "agent_reply": reply[-3500:],
                    "followup": followup[:4000] if followup else None})
    return out


def permutation_p(sessions, rounds=20000, seed=20261112):
    """P(the gate half is this much lower when the arm labels mean nothing).

    The arm is drawn per session, so the session is the unit. Turns in one
    session share a task, a person and a mood, and three sessions held 37% of
    the turns in the baseline month: a test that treats turns as independent
    would call noise a result. This shuffles the arm labels over whole
    sessions and recomputes the difference of the two pooled rates.

    `sessions` is a list of (arm, turns, hits).
    """
    import random

    def gap(labels):
        tally = {"gate": [0, 0], "control": [0, 0]}
        for arm, (_, turns, hits) in zip(labels, sessions):
            tally[arm][0] += turns
            tally[arm][1] += hits
        if not tally["gate"][0] or not tally["control"][0]:
            return None
        return tally["gate"][1] / tally["gate"][0] - tally["control"][1] / tally["control"][0]

    labels = [arm for arm, _, _ in sessions]
    seen = gap(labels)
    if seen is None:
        return None
    rng, low, done = random.Random(seed), 0, 0
    for _ in range(rounds):
        rng.shuffle(labels)
        value = gap(labels)
        if value is None:
            continue
        done += 1
        low += value <= seen + 1e-12
    return low / done if done else None


def report(recs, labels):
    arms, per_session = {}, {}
    for rec in recs:
        arm = arms.setdefault(rec["arm"], {"turns": 0, "waiting": 0, "hits": 0, "continues": 0, "sessions": set()})
        arm["continues"] += rec["continues"]
        if not rec["followup"]:
            # No later message yet. The baseline counted only turns that got a
            # follow-up, and a turn from this morning is not a turn that went
            # well. It is counted when its follow-up arrives.
            arm["waiting"] += 1
            continue
        session = rec["key"].split(":")[0]
        label = labels.get(rec["key"]) or {}
        hit = bool(label.get("correction") and label.get("checkable"))
        arm["turns"] += 1
        arm["hits"] += hit
        arm["sessions"].add(session)
        row = per_session.setdefault(session, [rec["arm"], 0, 0])
        row[1] += 1
        row[2] += hit
    lines = [f"{'arm':9}{'turns':>7}{'checkable corrections':>23}{'rate':>8}{'sessions':>10}{'no follow-up yet':>18}{'continues':>11}"]
    for name in ("control", "gate"):
        arm = arms.get(name)
        if arm:
            lines.append(f"{name:9}{arm['turns']:>7}{arm['hits']:>23}{arm['hits'] / max(arm['turns'], 1):>8.1%}"
                         f"{len(arm['sessions']):>10}{arm['waiting']:>18}{arm['continues']:>11}")
    if "gate" in arms and "control" in arms:
        p = permutation_p([tuple(row) for row in per_session.values()])
        lines.append("one-sided p, arm labels shuffled over whole sessions: "
                     + ("not enough sessions" if p is None else f"{p:.3f}"))
    lines.append("turns: turns that changed a file and got a follow-up message, as in the baseline")
    lines.append("baseline with no gate, 30 days to 2026-11-12: 52 of 436 turns, 11.9%")
    return "\n".join(lines)


def main(argv):
    log = os.environ.get("LOOPGRAPH_OMP_GATE_LOG", os.path.expanduser("~/.loopgraph/omp-gate.jsonl"))
    root = os.environ.get("OMP_SESSIONS", os.path.expanduser("~/.omp/agent/sessions"))
    if argv[:1] == ["records"]:
        print(json.dumps(records(log, root), indent=1))
        return 0
    if argv[:1] == ["report"] and len(argv) == 2:
        print(report(records(log, root), json.load(open(argv[1]))))
        return 0
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
