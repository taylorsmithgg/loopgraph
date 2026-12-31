#!/usr/bin/env python3
"""Find out if a memory setup helps your coding agent, and if one is better.

    memory_bench.py questions NOTES --count 100     write questions from your notes
    memory_bench.py run NOTES --arms arms.json      answer each question in each setup
    memory_bench.py grade                           grade blind, with two models
    memory_bench.py report files none --look 1      compare two setups

NOTES is a folder of Markdown files, one fact in each file. Each answer comes
from a new `omp -p` session in a macOS sandbox. That session has a home folder
of its own. It reads the notes only when its setup allows it, and its only
network access is one model. All files go to `--work` (default `bench-work`).
They hold your private text, so do not commit them.
"""
import argparse
import concurrent.futures as futures
import contextlib
import http.server
import json
import os
import pathlib
import random
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
from math import comb, sqrt
from statistics import NormalDist, mean

HOME = pathlib.Path.home()
OMP = pathlib.Path(shutil.which("omp") or "omp").resolve()
# Another copy of a note, an earlier answer or a live setting can be anywhere here.
DENY = [HOME, "/private/tmp", "/private/var/folders", "/Volumes", "/Users/Shared"]
# Programs and models that OMP needs. They hold no text of yours.
RUNTIME = [".omp/natives", ".omp/cache/fastembed", ".omp/cache/fastembed-runtime"]
# An answer must come from memory, never from a live system.
BLOCK = "aws az curl gcloud gh glab helm kubectl psql ssh terraform wget".split()
RULES = ("Answer in at most 90 words. This session has no access to my repositories "
         "or to live systems. If you do not know, say so.")
ASK = """Below is one stored note. Write ONE question that its author could ask months later, when this fact would change the answer, and a short answer key.

- The author does not remember the note. Describe the situation or symptom, the way a person asks a colleague. Never say "note" or "memory".
- Name the system or project, so that the question has one clear subject. Do not copy other distinctive words, identifiers, dates or numbers, and do not hint at the answer.
- The key states the one or two facts that a correct answer must contain.
- Ask for a lasting fact, cause, rule or decision. Set usable=false if the note is only a status report or a diary entry.
- Set local=true if a skilled engineer could not know the answer without the author's own systems.

NOTE:
"""
GRADE = """Grade one answer against an answer key. Set correct=true only if the answer states the main fact or cause in the key and does not contradict it. Different words are fine, and extra detail is fine. A guess in a list of other possibilities, general advice to check something, or "I do not know" is not correct.

QUESTION: {q}

KEY: {key}

ANSWER: {answer}"""


def shape(**types):
    return json.dumps({"type": "object", "properties": {k: {"type": t} for k, t in types.items()},
                       "required": list(types), "additionalProperties": False})


def ask(model, prompt, schema):
    """One reply from a model that has no tools and no memory."""
    out = subprocess.run(["omp", "-p", "--no-tools", "--no-session", "--no-title", "--no-skills",
                          "--no-rules", "--no-extensions", "--no-context-files",
                          "--model", model, "--output-schema", schema, prompt],
                         capture_output=True, text=True, timeout=600, cwd="/")
    if out.returncode:
        raise RuntimeError(out.stderr[-400:])
    return json.loads(out.stdout)


def read_lines(path):
    return [json.loads(x) for x in path.read_text().splitlines()] if path.exists() else []


def each(fn, jobs, path, workers):
    """Run the jobs in parallel. Append each result, so that a stopped run can continue."""
    failed = 0
    with futures.ThreadPoolExecutor(workers) as pool, path.open("a") as out:
        for job in futures.as_completed([pool.submit(fn, *j) for j in jobs]):
            try:
                out.write(json.dumps(job.result()) + "\n")
                out.flush()
            except Exception as e:  # One failed session must not lose the others.
                failed += 1
                print(f"failed: {e}", file=sys.stderr)
    print(f"{len(jobs) - failed} done, {failed} failed")
    return 1 if failed else 0


def questions(a):
    path = a.work / "questions.jsonl"
    seen = {q["note"] for q in read_lines(path)}
    notes = [p for p in sorted(a.notes.rglob("*.md"))
             if str(p.relative_to(a.notes)) not in seen and 300 < p.stat().st_size < 4000]
    if not notes:
        raise SystemExit(f"no unused note of 300 to 4000 bytes in {a.notes}")
    picked = random.Random(a.seed).sample(notes, min(a.count, len(notes)))

    def one(p):
        r = ask(a.model, ASK + p.read_text(), shape(usable="boolean", local="boolean",
                                                    question="string", key="string"))
        return {"id": secrets.token_hex(4), "note": str(p.relative_to(a.notes)), "q": r["question"],
                "key": r["key"], "use": r["usable"] and r["local"]}
    code = each(one, [(p,) for p in picked], path, a.workers)
    print(sum(q["use"] for q in read_lines(path)), "questions can be used")
    return code


@contextlib.contextmanager
def one_model(model):
    """Serve one model on a local port, with a token that works only here.

    `omp auth-gateway stdio` holds the sign-in, outside the sandbox. A session
    that reads its own token can only send more prompts to the same model.
    """
    token, name, waiting, lock = secrets.token_hex(24), model.split("/")[-1], {}, threading.Lock()
    # Its own folder, because a project setting can turn the fallback models off.
    with tempfile.TemporaryDirectory() as cwd:
        (pathlib.Path(cwd) / ".omp").mkdir()
        (pathlib.Path(cwd) / ".omp/config.yml").write_text("retry:\n  modelFallback: false\n")
        omp = subprocess.Popen([OMP, "auth-gateway", "stdio"], cwd=cwd, text=True, stderr=subprocess.DEVNULL,
                               stdin=subprocess.PIPE, stdout=subprocess.PIPE)

        def replies():
            for line in omp.stdout:
                reply = json.loads(line)
                if reply.get("id") in waiting:
                    waiting.pop(reply["id"]).set_result(reply)
            for job in list(waiting.values()):
                job.set_exception(RuntimeError("the gateway stopped"))

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if self.headers["Authorization"] != f"Bearer {token}":
                    return self.reply(401, "")
                asked = {body.pop("modelId", model), body.pop("model", model)}
                if self.path != "/v1/pi/stream" or asked != {model}:
                    return self.reply(403, "")
                key, job = secrets.token_hex(8), futures.Future()
                with lock:
                    waiting[key] = job
                    omp.stdin.write(json.dumps({"id": key, "path": self.path, "body": body | {"model": model}}) + "\n")
                    omp.stdin.flush()
                r = job.result(timeout=420)
                text = r["body"] if isinstance(r["body"], str) else json.dumps(r["body"])
                used = set(re.findall(r'"role":"assistant".{0,99999}?"model":"([^"]+)"', text))
                # A fallback model must not answer in place of the model under test.
                self.reply(502 if used - {model, name} else r["status"], text)

            def reply(self, status, text):
                self.send_response(status)
                self.send_header("Content-Type", "text/event-stream" if status == 200 else "application/json")
                self.end_headers()
                self.wfile.write(text.encode())

            def log_message(self, *_):
                pass

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        try:
            omp.stdout.readline()  # The first line says that the gateway is ready.
            for work in (replies, server.serve_forever):
                threading.Thread(target=work, daemon=True).start()
            yield server.server_port, token
        finally:
            server.shutdown()
            omp.terminate()
            omp.wait()


def profile(deny, allow, box, port=None):
    """A sandbox profile. The last rule that matches wins."""
    paths = lambda ps: " ".join(f'(subpath "{pathlib.Path(p).resolve()}")' for p in ps)
    text = f"(version 1)(allow default)(deny file-read-data file-write* {paths(deny)})"
    if allow:
        text += f"(allow file-read-data {paths(allow)})"
    text += f"(allow file-read-data file-write* {paths([box])})(deny network*)"
    return text + (f'(allow network-outbound (remote ip "localhost:{port}"))' if port else "")


def session(q, name, arm, a, port, token):
    blind = secrets.token_hex(5)
    box = (a.work / "box" / blind).resolve()
    bins, cwd, home, tmp = box / "bin", box / "project", box / "home", box / "tmp"
    agent = home / ".omp/agent"
    for d in (bins, cwd, tmp, agent, home / ".omp/cache"):
        d.mkdir(parents=True)
    fill = lambda s: s.replace("{notes}", str(a.notes)).replace("{box}", str(box))
    for f in RUNTIME:
        (home / f).symlink_to(HOME / f)
    for src, dst in arm.get("copy", {}).items():
        src, dst = pathlib.Path(fill(src)).expanduser(), home / dst
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(src, dst) if src.is_dir() else shutil.copy(src, dst)
    scripts = {c: f"#!/bin/sh\necho '{c}: not available in this session' >&2\nexit 1\n" for c in BLOCK}
    scripts |= {c: fill(text) for c, text in arm.get("commands", {}).items()}
    for c, text in scripts.items():
        (bins / c).write_text(text)
        (bins / c).chmod(0o755)
    (agent / "config.yml").write_text("setupVersion: 3\nadvisor:\n  enabled: false\n" + fill(arm.get("config", "")))
    (agent / "models.yml").write_text(
        f"providers:\n  {a.model.split('/')[0]}:\n    baseUrl: http://127.0.0.1:{port}\n"
        f"    transport: pi-native\n    apiKey: {token}\n")
    (box / "seal.sb").write_text(profile([*DENY, a.notes, a.work],
                                         [OMP, *(HOME / f for f in RUNTIME), *map(fill, arm.get("read", []))],
                                         box, port))
    sealed = ["sandbox-exec", "-f", str(box / "seal.sb")]
    if subprocess.run([*sealed, "cat", str(a.work / "questions.jsonl")], capture_output=True).returncode == 0:
        raise RuntimeError("the sandbox does not hide the answer keys")
    env = {k: os.environ[k] for k in ("USER", "LOGNAME", "LANG", "TERM", "SHELL") if k in os.environ}
    env |= {"HOME": str(home), "TMPDIR": str(tmp), "PATH": f"{bins}:/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin"}
    env |= {k: fill(v) for k, v in arm.get("env", {}).items()}
    run = subprocess.run([*sealed, str(OMP), "-p", "--no-title", "--only-mcp", "none", "--model", a.model,
                          "--max-time", "7m", "--max-cost", "2", "--tools", arm.get("tools", "bash,read"),
                          "--session-dir", str(box / "log"), "--append-system-prompt", RULES,
                          "\n\n".join(filter(None, [q["q"], fill(arm.get("prompt", ""))]))],
                         cwd=cwd, env=env, capture_output=True, text=True, timeout=600)
    r = {"blind": blind, "id": q["id"], "arm": name, "usd": 0.0, "calls": 0, "answer": run.stdout.strip()}
    for log in (box / "log").rglob("*.jsonl"):
        for line in log.read_text(errors="replace").splitlines():
            m = json.loads(line).get("message") or {}
            if m.get("role") == "assistant":
                r["usd"] += ((m.get("usage") or {}).get("cost") or {}).get("total", 0)
                r["calls"] += sum(c.get("type") == "toolCall" for c in m.get("content") or [])
    shutil.rmtree(box, ignore_errors=True)
    if run.returncode or not r["answer"]:
        raise RuntimeError(f"{q['id']} {name}: {run.stderr[-300:]}")
    return r


def run(a):
    arms = json.loads(a.arms.read_text())
    done = {(r["id"], r["arm"]) for r in read_lines(a.work / "answers.jsonl")}
    jobs = [(q, name, arm) for q in read_lines(a.work / "questions.jsonl") if q["use"]
            for name, arm in arms.items() if (q["id"], name) not in done]
    if not jobs:
        raise SystemExit("no question is without an answer; run `questions` to add some")
    random.shuffle(jobs)
    with one_model(a.model) as (port, token):
        return each(lambda *job: session(*job, a, port, token), jobs, a.work / "answers.jsonl", a.workers)


def grade(a):
    qs = {q["id"]: q for q in read_lines(a.work / "questions.jsonl")}
    path = a.work / "grades.jsonl"
    done = {g["blind"] for g in read_lines(path)}
    schema = shape(correct="boolean", why="string")

    def one(r):
        prompt = GRADE.format(q=qs[r["id"]]["q"], key=qs[r["id"]]["key"], answer=r["answer"])
        votes = [ask(m, prompt, schema) for m in a.graders]
        agree = len({v["correct"] for v in votes}) == 1
        if not agree:
            votes.append(ask(a.graders[0], prompt + "\n\nTwo graders disagree. Read both reasons, then decide.\n"
                             + "\n".join(f"- {v['correct']}: {v['why']}" for v in votes), schema))
        return {"blind": r["blind"], "id": r["id"], "arm": r["arm"],
                "correct": votes[-1]["correct"], "agree": agree}
    return each(one, [(r,) for r in read_lines(a.work / "answers.jsonl") if r["blind"] not in done],
                path, a.workers)


def mcnemar(b, c):
    """Exact two-sided p value. Only the questions with different results count."""
    n = b + c
    return min(1.0, 2 * sum(comb(n, k) for k in range(max(b, c), n + 1)) / 2 ** n) if n else 1.0


def interval(b, c, n, level):
    """Tango score interval for the difference between two paired rates."""
    z = NormalDist().inv_cdf(1 - level / 2)

    def score(d):
        t = (2 * n - b + c) * d - b - c
        q = (sqrt(max(t * t + 8 * n * c * d * (1 - d), 0)) - t) / (4 * n)
        gap, var = b - c - n * d, n * (2 * q + d * (1 - d))
        return gap / sqrt(var) if var > 1e-15 else (gap > 0) * 1e9 - (gap < 0) * 1e9

    def root(target, lo, hi):
        for _ in range(100):
            mid = (lo + hi) / 2
            lo, hi = (mid, hi) if score(mid) > target else (lo, mid)
        return (lo + hi) / 2
    d = (b - c) / n
    return root(z, -1 + 1e-9, d), root(-z, d, 1 - 1e-9)


def verdict(b, c, n, look, margin):
    """The levels .025, .0125, ... add up to less than .05, so more looks stay honest."""
    level = .05 / 2 ** look
    p, (lo, hi) = mcnemar(b, c), interval(b, c, n, level)
    if p < level:
        result = "settled: the first is better" if b > c else "settled: the second is better"
    elif -margin < lo and hi < margin:
        result = f"settled: equal within {margin * 100:g} points"
    else:
        result = "not settled: add questions, then report the next look"
    return p, lo, hi, level, result


def report(a):
    grades = read_lines(a.work / "grades.jsonl")
    if not grades:
        raise SystemExit("no grades; run `grade` first")
    answers = {r["blind"]: r for r in read_lines(a.work / "answers.jsonl")}
    arms = {}
    for g in grades:
        arms.setdefault(g["arm"], {})[g["id"]] = g["correct"]
    for name, got in sorted(arms.items(), key=lambda x: -mean(x[1].values())):
        usd = mean(answers[g["blind"]]["usd"] for g in grades if g["arm"] == name)
        print(f"{name:16}{sum(got.values()):4} of {len(got):<4}{mean(got.values()):6.0%}  {usd:.2f} USD per answer")
    print(f"the graders agreed on {mean(g['agree'] for g in grades):.0%} of {len(grades)} answers")
    if a.first:
        x, y = arms[a.first], arms[a.second]
        both = x.keys() & y.keys()
        b, c = sum(x[i] > y[i] for i in both), sum(x[i] < y[i] for i in both)
        p, lo, hi, level, result = verdict(b, c, len(both), a.look, a.margin / 100)
        print(f"\n{a.first} vs {a.second}, {len(both)} questions: only the first was right on {b}, only the second on {c}")
        print(f"difference {(b - c) / len(both):+.1%}, {1 - level:.2%} interval {lo:+.1%} to {hi:+.1%}, p = {p:.2g}\n{result}")
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--work", type=pathlib.Path, default=pathlib.Path("bench-work"))
    p.add_argument("--workers", type=int, default=6)
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("questions")
    s.add_argument("notes", type=pathlib.Path)
    s.add_argument("--count", type=int, default=100)
    s.add_argument("--seed", type=int, default=1)
    s.add_argument("--model", required=True)
    s = sub.add_parser("run")
    s.add_argument("notes", type=pathlib.Path)
    s.add_argument("--arms", type=pathlib.Path, required=True)
    s.add_argument("--model", required=True)
    s = sub.add_parser("grade")
    s.add_argument("--graders", nargs=2, required=True, metavar="MODEL", help="use two vendors")
    s = sub.add_parser("report")
    s.add_argument("first", nargs="?")
    s.add_argument("second", nargs="?")
    s.add_argument("--look", type=int, default=1, help="1 for the first report, 2 after you add questions, ...")
    s.add_argument("--margin", type=float, default=5, help="points that count as equal")
    a = p.parse_args(argv)
    if bool(getattr(a, "first", None)) != bool(getattr(a, "second", None)):
        p.error("name two setups, or none")
    a.work.mkdir(mode=0o700, parents=True, exist_ok=True)
    a.work = a.work.resolve()
    if hasattr(a, "notes"):
        a.notes = a.notes.expanduser().resolve()
    return globals()[a.cmd](a)


if __name__ == "__main__":
    raise SystemExit(main())
