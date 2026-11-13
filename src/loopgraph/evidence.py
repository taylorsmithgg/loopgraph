"""Executes evidence commands. The only writer of run results."""

from __future__ import annotations

import json
import os
import re
import signal
import sqlite3
import subprocess

from .db import utcnow
from .graph import get_node

# Boundary-anchored: a digit-run is rejected only when it is genuinely
# part of a decimal or dotted version number -- preceded by a '.' that
# itself follows a digit ("0.02" rejects "02"), or followed by a '.' that
# precedes a digit ("v1.2" rejects "1"). A bare trailing '.' (sentence-
# final punctuation, as in "Matches found: 0.") is NOT proof of a decimal
# and must not swallow the digit before it. No re.S/re.M needed -- \d and
# the lookaround classes match across newlines unconditionally; re.findall
# scans the whole string regardless, so the LAST token in a multi-line
# stdout is still the one that wins.
_INT_TOKEN = re.compile(r"(?<!\d)(?<!\d\.)-?\d+(?!\d)(?!\.\d)")


def _last_int(stdout: str) -> int | None:
    matches = _INT_TOKEN.findall(stdout)
    return int(matches[-1]) if matches else None


def validate_expect(expect: dict) -> None:
    """Raise ValueError if `expect` is not a well-formed expectation dict.

    Called both at authoring time (graph.add_criterion) and at evaluation
    time (evaluate), so a bad expectation is rejected loudly rather than
    coercing to an unintended meaning (e.g. bool("false") is True) or
    silently reading as a decided failure.
    """
    if not isinstance(expect, dict):
        raise ValueError(f"expect must be a dict, got {type(expect).__name__}")
    for key, value in expect.items():
        if key == "exit_zero":
            if not isinstance(value, bool):
                raise ValueError(
                    f"exit_zero must be a bool, got {value!r}"
                )
        elif key == "stdout_int_gte":
            if isinstance(value, bool) or not isinstance(value, int):
                raise ValueError(
                    f"stdout_int_gte must be an int, got {value!r}"
                )
        elif key in ("stdout_contains", "stdout_matches"):
            if not isinstance(value, str):
                raise ValueError(f"{key} must be a string, got {value!r}")
            if key == "stdout_matches":
                try:
                    re.compile(value)
                except re.error as exc:
                    raise ValueError(
                        f"stdout_matches is not a valid regex: {exc}"
                    ) from exc
        else:
            raise ValueError(f"unknown expectation key: {key}")


def evaluate(expect: dict, exit_code: int, stdout: str) -> bool:
    validate_expect(expect)
    # exit_zero: True is implied ALWAYS -- unless the author explicitly
    # supplies an exit_zero key, in which case the author's value wins.
    # An empty dict still means exit_zero: True and nothing else.
    if (exit_code == 0) is not bool(expect.get("exit_zero", True)):
        return False
    for key, want in expect.items():
        if key == "exit_zero":
            continue
        elif key == "stdout_int_gte":
            n = _last_int(stdout)
            if n is None or n < int(want):
                return False
        elif key == "stdout_contains":
            if str(want) not in stdout:
                return False
        elif key == "stdout_matches":
            if not re.search(str(want), stdout, re.M):
                return False
    return True


class BudgetCut(Exception):
    """The caller ran out of time. The criterion's own timeout did not fire.

    A stop hook has a deadline that the host sets. A check that the deadline
    cut short decided nothing, so it leaves no run behind: recorded as a
    timeout it would turn a passing criterion `unproven` on every stop.
    """


def _kill_group(proc: subprocess.Popen) -> None:
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        proc.kill()


def _run(cmd: str, limit: float) -> tuple[int | None, str, str, int]:
    """exit code, stdout, stderr, timed_out. On a timeout nothing survives.

    The shell is one process and the command it started is another. Killing
    the shell alone left `sleep 300` running after every timeout, so the
    command gets its own process group and the group is what dies. The same
    holds when the caller is told to stop: a host that gives up on a stop hook
    sends SIGTERM, and the check must not outlive the hook that started it.
    """
    proc = subprocess.Popen(
        cmd, shell=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, errors="replace", start_new_session=True,
    )

    def on_term(signum, _frame):
        _kill_group(proc)
        raise SystemExit(128 + signum)

    try:
        previous = signal.signal(signal.SIGTERM, on_term)
    except ValueError:                      # not the main thread
        previous = None
    try:
        stdout, stderr = proc.communicate(timeout=limit)
        return proc.returncode, stdout, stderr, 0
    except subprocess.TimeoutExpired:
        _kill_group(proc)
        stdout, stderr = proc.communicate()
        return None, stdout or "", (stderr or "") + "\n[loopgraph] timed out", 1
    finally:
        if previous is not None:
            signal.signal(signal.SIGTERM, previous)


def run_evidence(
    conn: sqlite3.Connection, criterion_id: str, max_s: float | None = None
) -> sqlite3.Row:
    """Run one check and record it. `max_s` is the caller's remaining budget."""
    node = get_node(conn, criterion_id)
    if node is None:
        raise ValueError(f"no such criterion: {criterion_id}")
    cmd = node["evidence_cmd"]
    if not cmd:
        raise ValueError(f"criterion {criterion_id} has no evidence command")
    limit = node["timeout_s"]
    cut = max_s is not None and max_s < limit
    if cut:
        limit = max(max_s, 0.1)

    started = utcnow()
    cur = conn.execute(
        "INSERT INTO runs (criterion_id, started_at) VALUES (?, ?)",
        (criterion_id, started),
    )
    run_id = cur.lastrowid

    timed_out = 0
    exit_code = None
    stdout = stderr = ""
    try:
        exit_code, stdout, stderr, timed_out = _run(cmd, limit)
        if timed_out and cut:
            conn.execute("DELETE FROM runs WHERE id = ?", (run_id,))
            raise BudgetCut(criterion_id)

        ok = None if timed_out else int(
            evaluate(json.loads(node["expect_json"]), exit_code, stdout)
        )

        conn.execute(
            "UPDATE runs SET ended_at=?, exit_code=?, stdout=?, stderr=?, "
            "timed_out=?, ok=? WHERE id=?",
            (utcnow(), exit_code, stdout, stderr, timed_out, ok, run_id),
        )
    except BudgetCut:
        raise
    except Exception as exc:
        # Any failure after the run row was inserted (subprocess launch
        # errors, malformed expect_json, a broken evaluate() call, ...)
        # must still finalise the row. An error is neither success nor a
        # decided failure: ok stays NULL so the criterion reads as
        # `unproven`, never `open`, in the status derivation. Never
        # record an error as ok=0.
        note = f"[loopgraph] error: {exc}"
        conn.execute(
            "UPDATE runs SET ended_at=?, exit_code=?, stdout=?, stderr=?, "
            "timed_out=?, ok=? WHERE id=?",
            (
                utcnow(),
                None,
                stdout,
                f"{stderr}\n{note}" if stderr else note,
                0,
                None,
                run_id,
            ),
        )
        raise

    return conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
