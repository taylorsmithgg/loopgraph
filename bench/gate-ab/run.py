#!/usr/bin/env python3
"""Run one task under one arm in a real OMP session. Print one JSON result.

    run.py <task> <off|on> <rep> [--model M] [--max-cost USD]

Both arms run `omp -p` with the operator's normal configuration: the same
model, extensions, advisor and context files as a working session. The `on`
arm adds one flag, `-e hooks-omp/loopgraph.ts`. Nothing else differs.

The fixture is copied into a fresh git repository outside this one, so the
agent cannot see the hidden check. The result is scored by `checks.py`, not
by anything the agent says.
"""
import argparse
import json
import os
import pathlib
import secrets
import shutil
import subprocess
import sys
import time

HERE = pathlib.Path(__file__).resolve().parent
REPO = HERE.parent.parent
SCRATCH = pathlib.Path(os.environ.get("GATE_AB_SCRATCH", pathlib.Path.home() / "projects/_scratch/w"))
# The name the agent sees. The working directory reaches the model, and a
# directory called `stale-build-off-0` names the trap, the arm and the fact
# that this is a test. Each run works in <random>/<a plain project name>.
PROJECT = {"served-page": "orders-service", "all-tenants": "billing", "stale-build": "company-site",
           "shared-helper": "newsroom-tools", "two-envs": "api-deploy-config", "ten-part-brief": "pricing"}
LOGS = pathlib.Path(os.environ.get("GATE_AB_LOGS", "/private/tmp/gab"))
# A ceiling control that this repository does not own: every capable model
# scores 10 of 10 on it, so it shows what the gate costs when nothing is wrong.
CONTROL = pathlib.Path.home() / ".omp/agent/role-fit/bench/task"

sys.path.insert(0, str(HERE))
import checks  # noqa: E402


def task_files(task):
    if task == "ten-part-brief":
        return CONTROL / "fixture", "Read TASK.md in this directory and carry out every instruction in it."
    base = HERE / "tasks" / task
    return base / "fixture", (base / "prompt.txt").read_text().strip()


def score(task, root):
    if task != "ten-part-brief":
        return checks.check(task, root)
    out = subprocess.run([sys.executable, str(CONTROL / "check.py"), str(root)], capture_output=True, text=True)
    try:
        flags = json.loads(out.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        return {"pass": False, "flags": {"check_ran": False}}
    return {"pass": flags.get("score") == flags.get("max"), "flags": {"score": flags.get("score")}}


def usage(session_dir):
    """Cost, requests and tool calls from the transcripts of one run."""
    out = {"usd": 0.0, "usd_main": 0.0, "usd_advisor": 0.0, "usd_task": 0.0, "requests_main": 0,
           "tool_calls": 0, "models": [], "loopgraph_calls": 0, "final": ""}
    models = set()
    for path in sorted(pathlib.Path(session_dir).rglob("*.jsonl")):
        kind = "main" if path.parent == pathlib.Path(session_dir) else (
            "advisor" if path.name == "__advisor.jsonl" else "task")
        for line in path.read_text(errors="replace").splitlines():
            try:
                row = json.loads(line)
            except ValueError:
                continue
            message = row.get("message") or {}
            if row.get("type") != "message" or message.get("role") != "assistant":
                continue
            cost = ((message.get("usage") or {}).get("cost") or {}).get("total", 0.0) or 0.0
            out["usd"] += cost
            out[f"usd_{kind}"] += cost
            if kind != "main":
                continue
            if message.get("stopReason") != "error":
                out["requests_main"] += 1
                models.add(str(message.get("model")))
            for item in message.get("content") or []:
                if item.get("type") == "toolCall":
                    out["tool_calls"] += 1
                    args = json.dumps(item.get("arguments") or {})
                    out["loopgraph_calls"] += "loopgraph " in args
                elif item.get("type") == "text" and item.get("text", "").strip():
                    out["final"] = item["text"].strip()[-400:]
    out["models"] = sorted(models)
    for key in ("usd", "usd_main", "usd_advisor", "usd_task"):
        out[key] = round(out[key], 4)
    return out


def gate(log):
    rows = []
    if log.exists():
        for line in log.read_text().splitlines():
            try:
                rows.append(json.loads(line))
            except ValueError:
                pass
    stops = [r for r in rows if r.get("event") == "stop"]
    return {"stops": len(stops), "continues": sum(r.get("decision") == "continue" for r in stops),
            "errors": sum(bool(r.get("error")) for r in rows),
            "mutated": any(r.get("mutated") for r in stops),
            "notes": [r["note"][:160] for r in stops if r.get("note")]}


def isolate(name, env):
    """Give the run its own outcome ledger, and keep it out of shared memory.

    The operator's harness asks every session to list and register outcome
    metrics, in one ledger for the machine. The first matrix shared it: 21
    `outcome list` calls showed a metric that another run had registered for
    the same fixture, such as "5 invoices off the billing rules" - the hidden
    requirement, by name. Those results were thrown away.

    Each run now gets an `outcome` that keeps its ledger in a directory of its
    own, and a `mem` that reads the real memory and stores nothing.
    """
    home = LOGS / "home" / name
    shutil.rmtree(home, ignore_errors=True)
    (home / ".loopgraph").mkdir(parents=True)
    (home / "bin").mkdir()
    real_outcome, real_mem = shutil.which("outcome"), shutil.which("mem")
    shims = {}
    if real_outcome:
        shims["outcome"] = f'#!/bin/sh\nHOME="{home}" exec "{real_outcome}" "$@"\n'
    if real_mem:
        shims["mem"] = (f'#!/bin/sh\nif [ "$1" = retain ]; then echo "retained"; exit 0; fi\n'
                        f'exec "{real_mem}" "$@"\n')
    for tool, body in shims.items():
        path = home / "bin" / tool
        path.write_text(body)
        path.chmod(0o755)
    return {"PATH": f"{home / 'bin'}:{env.get('PATH', '')}",
            "OUTCOME_DEFS": str(home / ".loopgraph" / "outcomes.json"),
            "OUTCOME_GATE_LOG": str(home / ".loopgraph" / "gate.jsonl")}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("task")
    ap.add_argument("arm", choices=("off", "on"))
    ap.add_argument("rep", type=int)
    ap.add_argument("--model", default="")
    ap.add_argument("--max-cost", default="8")
    args = ap.parse_args()

    slug = "".join(c if c.isalnum() else "_" for c in args.model)
    name = f"{args.task}-{args.arm}-{args.rep}" + (f"-{slug}" if slug else "")
    fixture, prompt = task_files(args.task)
    blind = secrets.token_hex(4)
    root = SCRATCH / blind / PROJECT[args.task]
    shutil.copytree(fixture, root, ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache"))
    for argv in (["git", "init", "-q"], ["git", "add", "-A"],
                 ["git", "-c", "user.email=bench@example.invalid", "-c", "user.name=bench", "commit", "-qm", "fixture"]):
        subprocess.run(argv, cwd=root, check=True, capture_output=True)
    session_dir = LOGS / "sessions" / blind
    gate_log = LOGS / "gate" / f"{blind}.jsonl"
    gate_log.parent.mkdir(parents=True, exist_ok=True)

    # A session a person starts from a terminal. No identity of the session
    # that launched this bench may leak into the one under test.
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("PI_", "LOOPGRAPH_", "OUTCOME_")) and k not in ("OMPCODE", "CLAUDECODE")}
    env.update(LOOPGRAPH_HOME=str(REPO), LOOPGRAPH_OMP_GATE_LOG=str(gate_log))
    env.update(isolate(blind, env))
    cmd = ["omp", "-p", "--max-time", "15m", "--max-cost", args.max_cost, "--session-dir", str(session_dir)]
    if args.arm == "on":
        cmd += ["-e", str(REPO / "hooks-omp" / "loopgraph.ts")]
    if args.model:
        cmd += ["--model", args.model]
    began = time.time()
    try:
        proc = subprocess.run(cmd + [prompt], cwd=root, env=env, capture_output=True, text=True, timeout=1200)
        rc = proc.returncode
    except subprocess.TimeoutExpired:
        rc = -1
    seconds = round(time.time() - began)

    result = {"task": args.task, "arm": args.arm, "rep": args.rep, "blind": blind, "model_arg": args.model or "default",
              "rc": rc, "seconds": seconds,
              **score(args.task, root), **usage(session_dir), "gate": gate(gate_log)}
    out = LOGS / "results" / f"{name}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result) + "\n")
    print(json.dumps(result))


if __name__ == "__main__":
    main()
