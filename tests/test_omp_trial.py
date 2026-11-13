"""The trial reader: which turns count, which message is the follow-up."""

import importlib.util
import json
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
spec = importlib.util.spec_from_file_location("omp_trial", os.path.join(ROOT, "tools", "omp_trial.py"))
trial = importlib.util.module_from_spec(spec)
spec.loader.exec_module(trial)


def _write(tmp_path, log_rows, messages, session="s1"):
    log = tmp_path / "gate.jsonl"
    with open(log, "a") as fh:
        for row in log_rows:
            fh.write(json.dumps({"session": session, **row}) + "\n")
    d = tmp_path / "sessions" / "-proj-"
    d.mkdir(parents=True, exist_ok=True)
    with open(d / f"2026-11-13T00-00-00-000Z_{session}.jsonl", "w") as fh:
        for ts, role, text in messages:
            fh.write(json.dumps({"type": "message", "timestamp": ts,
                                 "message": {"role": role, "content": [{"type": "text", "text": text}]}}) + "\n")
    return str(log), str(tmp_path / "sessions")


def stop(ts, turn, arm, mutated=True, decision="pass"):
    return {"event": "stop", "ts": ts, "turn": turn, "arm": arm, "mutated": mutated, "decision": decision}


def test_a_turn_is_joined_to_its_request_reply_and_follow_up(tmp_path):
    log, root = _write(tmp_path, [stop("T05", "t1", "gate", decision="continue"), stop("T07", "t1", "gate")], [
        ("T01", "user", "fix the page"),
        ("T04", "assistant", "fixed it"),
        ("T06", "user", "[gate continuation] loopgraph: specification not met"),
        ("T06b", "assistant", "now it is really fixed"),
        ("T09", "user", "the page is still broken"),
    ])
    (rec,) = trial.records(log, root)
    assert rec["arm"] == "gate" and rec["continues"] == 1
    assert rec["request"] == "fix the page"                 # not the gate's own text
    assert rec["agent_reply"] == "now it is really fixed"   # the reply the user answered
    assert rec["followup"] == "the page is still broken"


def test_a_quiet_turn_and_a_turn_with_no_follow_up(tmp_path):
    log, root = _write(tmp_path, [stop("T05", "t1", "control", mutated=False), stop("T15", "t2", "control")], [
        ("T01", "user", "what does this do"), ("T04", "assistant", "it does x"),
        ("T11", "user", "change it"), ("T14", "assistant", "changed"),
    ])
    recs = trial.records(log, root)
    assert [r["key"] for r in recs] == ["s1:t2"]            # the quiet turn is not counted
    assert recs[0]["followup"] is None                      # counted as a turn, never as a hit


def _trial(tmp_path, sessions):
    """sessions: {name: (arm, [hit, hit, ...], turns still waiting for a follow-up)}"""
    recs, labels, log, root = [], {}, None, None
    for name, (arm, hits, waiting) in sessions.items():
        rows, messages = [], []
        for n, hit in enumerate(hits):
            rows.append(stop(f"T{n:02}5", f"t{n}", arm))
            messages += [(f"T{n:02}1", "user", f"request {n}"), (f"T{n:02}4", "assistant", f"reply {n}")]
            labels[f"{name}:t{n}"] = {"correction": hit, "checkable": True}
        if waiting:
            n = len(hits)
            rows.append(stop(f"T{n:02}5", f"t{n}", arm))
            messages += [(f"T{n:02}1", "user", f"request {n}"), (f"T{n:02}4", "assistant", f"reply {n}")]
        else:
            messages.append(("T995", "user", "thanks"))
        log, root = _write(tmp_path, rows, messages, session=name)
    return trial.records(log, root), labels


def test_a_turn_with_no_follow_up_yet_is_not_a_turn_that_went_well(tmp_path):
    """The baseline, 52 of 436, counted turns that got a follow-up. Counting
    this morning's unanswered turn as a success would flatter both arms, and
    the newer arm more."""
    recs, labels = _trial(tmp_path, {"a": ("control", [True, False], True), "b": ("gate", [False, False], True)})
    text = trial.report(recs, labels)
    control = next(line for line in text.splitlines() if line.startswith("control")).split()
    gate = next(line for line in text.splitlines() if line.startswith("gate")).split()
    assert control[1:6] == ["2", "1", "50.0%", "1", "1"]      # turns, hits, rate, sessions, waiting
    assert gate[1:6] == ["2", "0", "0.0%", "1", "1"]


def test_one_bad_session_is_not_a_result(tmp_path):
    """Thirty corrections in one control session against none anywhere else.
    Turn by turn that is overwhelming. Session by session it is one session,
    and with three sessions per arm it happens by chance half the time."""
    sessions = {"c1": ("control", [True] * 30, False), "c2": ("control", [False] * 5, False),
                "c3": ("control", [False] * 5, False), "g1": ("gate", [False] * 5, False),
                "g2": ("gate", [False] * 5, False), "g3": ("gate", [False] * 5, False)}
    recs, labels = _trial(tmp_path, sessions)
    line = next(l for l in trial.report(recs, labels).splitlines() if l.startswith("one-sided p"))
    assert float(line.rsplit(" ", 1)[1]) > 0.3


def test_a_difference_in_every_session_is_a_result(tmp_path):
    sessions = {f"c{n}": ("control", [True, True, False, False], False) for n in range(8)}
    sessions.update({f"g{n}": ("gate", [False, False, False, False], False) for n in range(8)})
    recs, labels = _trial(tmp_path, sessions)
    line = next(l for l in trial.report(recs, labels).splitlines() if l.startswith("one-sided p"))
    assert float(line.rsplit(" ", 1)[1]) < 0.01
