"""The OMP adapter, driven through a fake host.

The gate logic has its own tests. These cover what only the adapter decides:
which prompt is a turn, which stop continues, and that nothing here can hold
a session when the hook cannot run.
"""

import json
import os
import re
import shutil
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DRIVER = os.path.join(ROOT, "tests", "omp_adapter_driver.ts")
GOAL = "make the ingest pipeline stop dropping events on restart"
SECOND = "now make the export job write the totals row at the end of the file"
EDIT = {"toolName": "edit", "input": {"input": "[src/app.py#1A2B]\nPUT 1.=1:\n+x = 1"}}

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="needs node")


@pytest.fixture
def omp(tmp_path):
    """A throwaway HOME, so the per-project graph and the log land in tmp_path."""
    work = tmp_path / "work"
    work.mkdir()
    env = {
        **os.environ,
        "HOME": str(tmp_path),
        "DRIVER_CWD": str(work),
        "LOOPGRAPH_HOME": ROOT,
        "LOOPGRAPH_PYTHON": sys.executable,
        "LOOPGRAPH_BASELINE": "0",
        "LOOPGRAPH_AUDIT": "0",
        "LOOPGRAPH_OMP_GATE_LOG": str(tmp_path / "gate.jsonl"),
    }
    for name in ("PI_SESSION_ID", "PI_SESSION_FILE", "LOOPGRAPH_SESSION", "CLAUDE_CODE_BRIDGE_SESSION_ID", "OMPCODE"):
        env.pop(name, None)

    def run(*steps, **override):
        """Each call is one OMP process, so steps that share a turn share a call."""
        proc = subprocess.run(
            ["node", "--experimental-strip-types", "--no-warnings", DRIVER,
             json.dumps([{"event": "session_start"}, *steps])],
            env={**env, **override}, capture_output=True, text=True, timeout=120)
        assert proc.returncode == 0, proc.stderr
        return [json.loads(line) for line in proc.stdout.splitlines()][1:]

    env["PYTHONPATH"] = os.path.join(ROOT, "src")
    def git_init():
        for argv in (["git", "init", "-q"], ["git", "add", "-A"],
                     ["git", "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "init"]):
            (work / "README.md").write_text("fixture\n")
            subprocess.run(argv, cwd=str(work), check=True, capture_output=True)

    run.git_init = git_init
    log = tmp_path / "gate.jsonl"
    run.log = lambda: [json.loads(line) for line in open(log)] if log.exists() else []
    return run


def prompt(text):
    return {"event": "before_agent_start", "payload": {"prompt": text}}


STOP = {"event": "session_stop"}
CONTEXT = {"event": "context", "payload": {"messages": [{"role": "user", "content": "x"}, {"role": "assistant"}]}}


def test_a_turn_that_changed_a_file_and_declared_nothing_is_continued(omp):
    out = omp(prompt(GOAL), {"event": "tool_result", "payload": EDIT}, STOP)
    stop = out[-1]["result"]
    assert stop["continue"] is True
    assert stop["additionalContext"].startswith("[gate continuation] loopgraph:")
    assert re.search(r"loopgraph add [0-9a-f]{12}-C1 ", stop["additionalContext"])


def test_a_turn_that_changed_nothing_ends(omp):
    out = omp(prompt(GOAL), {"event": "tool_result", "payload": {"toolName": "read", "input": {"path": "a.py"}}}, STOP)
    assert out[-1]["result"] is None
    assert omp.log()[-1]["mutated"] is False


def test_the_contract_sits_after_the_user_message_for_the_whole_turn(omp):
    out = omp(prompt(GOAL), CONTEXT, CONTEXT)
    first, second = (step["result"]["messages"] for step in out[1:])
    assert [m["role"] for m in first] == ["user", "custom", "assistant"]
    assert re.search(r"loopgraph add [0-9a-f]{12}-C1 ", first[1]["content"])
    assert first == second                      # a stable prefix for the provider cache


def loopgraph(*args):
    """The agent's own CLI call, run as an OMP tool subprocess."""
    return {"event": "exec", "payload": {"argv": [sys.executable, "-m", "loopgraph.cli", *args]}}


def test_the_agents_own_criterion_holds_the_turn_until_it_passes(omp):
    """The adapter and the CLI must agree on who the session is and which turn
    it is in. The CLI reads PI_SESSION_ID; the hooks get the id from the host.
    A mismatch makes the agent's own criterion foreign, and the gate lets go."""
    out = omp(prompt(GOAL),
              loopgraph("add", "C1", "--statement", "the flag file exists",
                        "--cmd", "test -f ready.txt", "--goal"),
              {"event": "tool_result", "payload": EDIT},
              STOP,
              {"event": "exec", "payload": {"argv": ["touch", "ready.txt"]}},
              STOP)
    assert out[1]["result"]["status"] == 0, out[1]["result"]["stderr"]
    held = out[3]["result"]
    assert held["continue"] is True
    assert "specification not met" in held["additionalContext"]
    assert "C1 " in held["additionalContext"]
    assert out[5]["result"] is None
    assert [row["decision"] for row in omp.log() if row["event"] == "stop"] == ["continue", "pass"]


def test_a_second_request_is_not_held_to_the_first_ones_criteria(omp):
    out = omp(prompt(GOAL),
              loopgraph("add", "C1", "--statement", "never true", "--cmd", "false", "--goal"),
              {"event": "tool_result", "payload": EDIT},
              STOP,
              prompt(SECOND),
              loopgraph("add", "T2-C1", "--statement", "the flag file exists",
                        "--cmd", "test -f ready.txt", "--goal"),
              {"event": "exec", "payload": {"argv": ["touch", "ready.txt"]}},
              {"event": "tool_result", "payload": EDIT},
              STOP)
    assert out[3]["result"]["continue"] is True           # turn one: C1 is open
    assert out[5]["result"]["status"] == 0, out[5]["result"]["stderr"]
    assert out[8]["result"] is None                       # turn two: its own criterion passed
    assert "C1 (from an earlier turn" in omp.log()[-1]["note"]


def test_a_continuation_is_not_a_new_turn(omp):
    out = omp(prompt(GOAL), {"event": "tool_result", "payload": EDIT}, STOP,
              prompt("[gate continuation] loopgraph: this turn is about to end"), STOP)
    assert out[-1]["result"]["continue"] is True          # asked a second time, same turn
    turns = {row["turn"] for row in omp.log()}
    assert len(turns) == 1
    assert [row["event"] for row in omp.log()] == ["prompt", "stop", "stop"]


def test_the_same_prompt_announced_twice_is_one_turn(omp):
    omp({"event": "input", "payload": {"text": GOAL}}, prompt(GOAL))
    assert [row["event"] for row in omp.log()] == ["prompt"]


def test_a_subagent_is_not_gated(omp):
    """`session_stop` never fires for a subagent in OMP, and a task prompt is
    not a user goal. Recording one would leave a goal nobody can answer."""
    out = omp({"event": "before_agent_start", "payload": {"prompt": SECOND}, "session": "sub-1"},
              {"event": "tool_result", "payload": EDIT, "session": "sub-1"},
              {"event": "session_stop", "session": "sub-1"})
    assert out[-1]["result"] is None
    assert omp.log() == []


def test_a_hook_that_cannot_run_ends_the_turn_and_says_so(omp):
    out = omp(prompt(GOAL), {"event": "tool_result", "payload": EDIT}, STOP,
              LOOPGRAPH_PYTHON="/nonexistent/python")
    assert out[-1]["result"] is None
    assert "ENOENT" in omp.log()[-1]["error"]


def test_a_hook_that_outlives_the_host_cap_is_killed_with_its_commands(omp):
    """The host stops waiting at 30 s. The child must not keep running checks
    for a verdict nobody will read."""
    out = omp(prompt(GOAL),
              loopgraph("add", "C1", "--statement", "slow",
                        "--cmd", "test -f go.txt && sleep 53.0412; false",
                        "--goal", "--timeout", "600", "--no-audit"),
              {"event": "exec", "payload": {"argv": ["touch", "go.txt"]}},
              {"event": "tool_result", "payload": EDIT},
              STOP,
              LOOPGRAPH_OMP_STOP_MS="1500", LOOPGRAPH_GATE_BUDGET_S="500")
    assert out[-1]["result"] is None
    assert "timeout after 1500 ms" in omp.log()[-1]["error"]
    assert subprocess.run(["pgrep", "-f", "sleep 53.0412"], capture_output=True).returncode != 0


def test_a_host_abort_kills_the_hook_at_once(omp):
    out = omp(prompt(GOAL),
              loopgraph("add", "C1", "--statement", "slow",
                        "--cmd", "test -f go.txt && sleep 53.0413; false",
                        "--goal", "--timeout", "600", "--no-audit"),
              {"event": "exec", "payload": {"argv": ["touch", "go.txt"]}},
              {"event": "tool_result", "payload": EDIT},
              {"event": "session_stop", "abortMs": 700},
              LOOPGRAPH_GATE_BUDGET_S="500")
    assert out[-1]["result"] is None
    assert omp.log()[-1]["error"] == "aborted by the host"
    assert omp.log()[-1]["ms"] < 5000
    assert subprocess.run(["pgrep", "-f", "sleep 53.0413"], capture_output=True).returncode != 0


# --- what counts as a change -----------------------------------------------
#
# The first live OMP run wrote its file with `printf 'done' > hello.txt`. A
# detector that knew the edit and write tools called the turn quiet, the gate
# dropped its question, and the turn ended unjudged.

def bash(command):
    return {"event": "tool_result", "payload": {"toolName": "bash", "input": {"command": command}}}


def sh(script):
    return {"event": "exec", "payload": {"argv": ["sh", "-c", script]}}


def test_a_file_written_from_the_shell_is_a_change(omp):
    omp.git_init()
    out = omp(prompt(GOAL), sh("printf 'done\\n' > hello.txt"), bash("printf 'done\\n' > hello.txt"), STOP)
    assert omp.log()[-1]["mutated"] is True
    assert out[-1]["result"]["continue"] is True


def test_a_change_the_command_does_not_show_is_still_a_change(omp):
    """`python3 build.py` says nothing about files. The working tree does."""
    omp.git_init()
    out = omp(prompt(GOAL), sh("echo x >> README.md"), bash("python3 build.py"), STOP)
    assert omp.log()[-1]["mutated"] is True
    assert out[-1]["result"]["continue"] is True


def test_a_tree_that_was_already_dirty_is_not_a_change(omp):
    omp.git_init()
    out = omp(sh("echo x >> README.md; echo y > new.txt"), prompt(GOAL), bash("git status"), STOP)
    assert omp.log()[-1]["mutated"] is False
    assert out[-1]["result"] is None


def test_outside_a_repository_the_command_is_the_evidence(omp):
    out = omp(prompt(GOAL), bash("printf 'done\\n' > hello.txt"), STOP)
    assert omp.log()[-1]["mutated"] is True
    assert out[-1]["result"]["continue"] is True


@pytest.mark.parametrize("command", [
    "pytest -q 2>&1 | tail -3",
    "ls -la > /dev/null",
    "uv run pytest -q > /private/tmp/run.log 2>&1; echo $?",
    "grep -c '>' notes.md",
    "test 3 -gt 2 && echo yes",
])
def test_reading_is_not_a_change(omp, command):
    out = omp(prompt(GOAL), bash(command), STOP)
    assert omp.log()[-1]["mutated"] is False, command
    assert out[-1]["result"] is None


def test_a_slow_check_passed_before_a_shell_write_is_run_again(omp):
    """Pass, write, stop. The stop has no time to re-run the check, and the
    pass is from before the write, so the turn is held."""
    omp.git_init()
    out = omp(prompt(GOAL),
              loopgraph("add", "C1", "--statement", "flag", "--cmd",
                        "test -f ready.txt && { test -f slow.txt && sleep 41.0733; true; }",
                        "--goal", "--no-audit"),
              sh("touch ready.txt"),
              loopgraph("run", "C1"),
              sh("touch slow.txt; echo changed >> README.md"),
              bash("./build.sh"),
              STOP,
              LOOPGRAPH_GATE_BUDGET_S="2")
    assert out[3]["result"]["status"] == 0, out[3]["result"]["stderr"]
    held = out[-1]["result"]
    assert held is not None and "C1 closed, but not re-verified" in held["additionalContext"]
    assert subprocess.run(["pgrep", "-f", "sleep 41.0733"], capture_output=True).returncode != 0


def test_a_bare_id_that_is_taken_names_the_free_one(omp):
    """The agent ignores the suggestion and types `C1`. An old session left a
    `C1` in this graph. The refusal must say which id works."""
    out = omp(prompt(GOAL),
              {"event": "exec", "session": "old-session", "payload": {"argv": [
                  sys.executable, "-m", "loopgraph.cli", "add", "C1", "--statement", "old",
                  "--cmd", "false", "--goal", "--no-audit"]}},
              loopgraph("add", "C1", "--statement", "new", "--cmd", "test -f ready.txt", "--goal", "--no-audit"))
    assert out[1]["result"]["status"] == 0, out[1]["result"]["stderr"]
    refused = out[2]["result"]
    assert refused["status"] == 2
    assert re.search(r"Use [0-9a-f]{12}-C1\.", refused["stderr"])


# --- who is declaring ---------------------------------------------------------

REAL = "01a00000-0000-7000-8000-000000000002"


def test_a_criterion_declared_from_the_python_kernel_is_still_this_sessions(omp):
    """OMP's Python kernel keeps the PI_SESSION_ID the OMP process inherited.
    A live agent declared from it, the gate took the criterion for a
    stranger's, asked twice more and ended the turn unverified."""
    kernel = {"PI_SESSION_ID": "the-session-that-launched-omp",
              "PI_SESSION_FILE": f"/x/sessions/-tmp-/2026-11-13T00-07-54-000Z_{REAL}.jsonl"}
    add = loopgraph("add", "C1", "--statement", "flag", "--cmd", "test -f ready.txt", "--goal", "--no-audit")
    add["payload"]["env"] = kernel
    out = omp(prompt(GOAL), add, {"event": "tool_result", "payload": EDIT}, STOP, DRIVER_SESSION=REAL)
    assert out[1]["result"]["status"] == 0, out[1]["result"]["stderr"]
    held = out[-1]["result"]
    assert "specification not met" in held["additionalContext"]     # its own, so enforced


# --- a stop has 30 seconds ----------------------------------------------------

def test_slow_git_does_not_cost_the_stop_its_verdict(omp, tmp_path):
    """Many tool calls, each followed by a look at the tree, in a repository
    where git takes longer than a look may. Queued, those looks outlast the
    handler and the turn ends unjudged. The stop must still give a verdict."""
    omp.git_init()
    fake = tmp_path / "bin"
    fake.mkdir()
    real = shutil.which("git")
    (fake / "git").write_text(
        "#!/bin/sh\n"
        f"case \"$*\" in *diff*|*ls-files*) [ -f \"{tmp_path}/slow.flag\" ] && exec sleep 30;; esac\n"
        f"exec {real} \"$@\"\n")
    (fake / "git").chmod(0o755)
    steps = [prompt(GOAL), sh(f"touch {tmp_path}/slow.flag")]
    steps += [bash("python3 build.py")] * 25
    out = omp(*steps, STOP, PATH=f"{fake}:{os.environ['PATH']}",
              LOOPGRAPH_OMP_SNAPSHOT_MS="700", LOOPGRAPH_OMP_SETTLE_MS="1500")
    stop = omp.log()[-1]
    assert stop["ms"] < 6000
    assert stop["mutated"] is True                     # unknown is not "unchanged"
    assert out[-1]["result"]["continue"] is True       # and the gate did run


def test_under_omp_a_declaration_starts_no_audit_and_status_does_not_ask_for_one(omp, tmp_path):
    """The audit is a model request whose verdict was "gameable" for 70 of 71
    criteria. Two live agents chased the "never audited" line into `game`."""
    fake = tmp_path / "bin"
    fake.mkdir()
    (fake / "codex").write_text(f"#!/bin/sh\ntouch {tmp_path}/codex-ran\n")
    (fake / "codex").chmod(0o755)
    env = {"OMPCODE": "1", "LOOPGRAPH_AUDIT": "", "PATH": f"{fake}:{os.environ['PATH']}"}
    add = loopgraph("add", "C1", "--statement", "flag", "--cmd", "test -f ready.txt", "--goal")
    status = loopgraph("status")
    for step in (add, status):
        step["payload"]["env"] = env
    status["payload"]["capture"] = True
    out = omp(prompt(GOAL), add, sh("sleep 1"), status)
    assert out[1]["result"]["status"] == 0, out[1]["result"]["stderr"]
    assert not (tmp_path / "codex-ran").exists()
    assert "audited" not in out[3]["result"]["stdout"]


def test_a_git_too_slow_to_answer_at_the_prompt_is_not_no_repository(omp, tmp_path):
    """git timed out on the first look. Read as "no repository", that left the
    turn to the command text, and `python3 build.py` says nothing: the write
    went unseen and the turn ended unjudged."""
    omp.git_init()
    fake = tmp_path / "bin"
    fake.mkdir()
    real = shutil.which("git")
    (fake / "git").write_text(
        "#!/bin/sh\n"
        f"case \"$*\" in *rev-parse*HEAD*) [ -f \"{tmp_path}/slow.flag\" ] && exec sleep 30;; esac\n"
        f"exec {real} \"$@\"\n")
    (fake / "git").chmod(0o755)
    (tmp_path / "slow.flag").write_text("")
    out = omp(prompt(GOAL), sh("echo x >> README.md"), bash("python3 build.py"), STOP,
              PATH=f"{fake}:{os.environ['PATH']}",
              LOOPGRAPH_OMP_SNAPSHOT_MS="700", LOOPGRAPH_OMP_SETTLE_MS="1500")
    assert omp.log()[-1]["mutated"] is True
    assert out[-1]["result"]["continue"] is True


def test_a_repository_with_no_commit_yet_is_still_watched(omp, tmp_path):
    """`git init`, no commit. Asked for the top level and HEAD in one call,
    git refused, the tree read as "no repository", and a write that the
    command did not show went unseen."""
    work = tmp_path / "work"
    subprocess.run(["git", "init", "-q"], cwd=str(work), check=True, capture_output=True)
    (work / "main.py").write_text("x = 1\n")
    out = omp(prompt(GOAL), sh("echo 'x = 2' > main.py"), bash("python3 build.py"), STOP)
    assert omp.log()[-1]["mutated"] is True
    assert out[-1]["result"]["continue"] is True
    quiet = omp(prompt(SECOND), bash("python3 report.py"), STOP)
    assert omp.log()[-1]["mutated"] is False
    assert quiet[-1]["result"] is None


# --- a trial needs a control ------------------------------------------------------

def test_a_control_turn_is_measured_and_never_asked(omp, tmp_path):
    omp.git_init()
    out = omp(prompt(GOAL), CONTEXT, sh("echo x >> README.md"), bash("python3 build.py"), STOP,
              LOOPGRAPH_OMP_CONTROL_PCT="100")
    assert out[1]["result"] is None                    # no contract in the context
    assert out[-1]["result"] is None                   # no question at the stop
    rows = omp.log()
    assert [(r["event"], r["arm"]) for r in rows] == [("prompt", "control"), ("stop", "control")]
    assert rows[-1]["mutated"] is True                 # and still counted
    assert not list((tmp_path / ".loopgraph").glob("*.db"))     # the gate never ran


def test_the_arm_belongs_to_the_session_and_both_arms_occur(omp):
    """A gated turn leaves criteria and `loopgraph add` calls behind. A control
    turn later in that session would inherit them, so turns do not switch arm."""
    seen = {}
    for n in range(12):
        session = f"session-{n}"
        omp(prompt(GOAL), STOP, prompt(SECOND), STOP, DRIVER_SESSION=session, LOOPGRAPH_OMP_CONTROL_PCT="50")
        arms = {row["arm"] for row in omp.log() if row["session"] == session}
        assert len(arms) == 1, (session, arms)
        seen[session] = arms.pop()
    assert set(seen.values()) == {"gate", "control"}


def test_without_a_trial_every_turn_is_gated(omp):
    omp(prompt(GOAL), STOP)
    assert {row["arm"] for row in omp.log()} == {"gate"}
