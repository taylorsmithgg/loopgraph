"""The prompt hook and the Stop hook as one contract.

Declaring nothing was always the cheapest way past a gate that is inert
without criteria. These tests are about that hole being closed and, just as
importantly, about it closing again afterwards - a demand that cannot be
satisfied or waived is worse than the silence it replaced.
"""

import importlib.util
import io
import json
import os
import sys

import pytest

from loopgraph import coord
from loopgraph.db import open_db
from loopgraph.graph import add_criterion

HOOKS = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "hooks")
GOAL = "make the ingest pipeline stop dropping events on restart"


def _hook(name):
    spec = importlib.util.spec_from_file_location(
        name, os.path.join(HOOKS, f"{name}.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def env(tmp_path, monkeypatch):
    """Both hooks over one database, with the detached fence stubbed out."""
    db = str(tmp_path / "g.db")
    monkeypatch.setattr(coord, "default_db_path", lambda *a, **k: db)
    monkeypatch.setenv("LOOPGRAPH_SESSION", "session-under-test")
    prompt_hook = _hook("spec_prompt")
    gate_hook = _hook("loop_gate")
    monkeypatch.setattr(prompt_hook, "_fence_in_background", lambda: None)

    def call(mod, **event):
        monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(event)))
        buf = io.StringIO()
        real, sys.stdout = sys.stdout, buf
        try:
            mod.main()
        finally:
            sys.stdout = real
        out = buf.getvalue().strip()
        return json.loads(out) if out else {}

    class E:
        path = db
        submit = staticmethod(lambda p=GOAL: call(prompt_hook, prompt=p))
        stop = staticmethod(lambda **kw: call(gate_hook, **kw))
        conn = staticmethod(lambda: open_db(db))
    return E


def test_a_stated_goal_is_recorded_as_pending(env):
    env.submit()
    assert coord.goal_pending(env.conn()) == GOAL


def test_stop_refuses_a_turn_that_declared_nothing(env):
    env.submit()
    out = env.stop(stop_hook_active=False)
    assert out["decision"] == "block"
    assert "loopgraph add C1" in out["reason"]
    assert "loopgraph noop" in out["reason"]
    assert GOAL in out["reason"]


def test_declaring_a_criterion_satisfies_the_demand(env):
    env.submit()
    conn = env.conn()
    add_criterion(conn, "C1", "events survive restart", "false", {})
    coord.set_node_flags(conn, "C1", session=coord.session_key())
    out = env.stop(stop_hook_active=False)
    assert "loopgraph add C1" not in out.get("reason", "")
    assert coord.goal_pending(env.conn()) == ""


def test_a_guard_alone_does_not_count_as_a_specification(env):
    """A green suite is not a statement of what this request means."""
    conn = env.conn()
    env.submit()
    add_criterion(conn, "G-tests", "suite passes", "true", {})
    coord.set_node_flags(conn, "G-tests", guard=True, origin="auto")
    out = env.stop(stop_hook_active=False)
    assert "no end-state on record" in out["reason"]


def test_the_waiver_ends_the_demand(env):
    env.submit()
    coord.clear_goal(env.conn(), "a question, nothing to check")
    assert env.stop(stop_hook_active=False) == {}


def test_the_demand_gives_up_rather_than_trapping_the_turn(env):
    env.submit()
    for _ in range(coord.MAX_SPEC_BLOCKS):
        assert env.stop(stop_hook_active=True)["decision"] == "block"
    last = env.stop(stop_hook_active=True)
    assert "decision" not in last
    assert "UNVERIFIED" in last["systemMessage"]
    assert coord.goal_pending(env.conn()) == ""


def test_chatter_states_no_goal(env):
    env.submit("thanks")
    assert coord.goal_pending(env.conn()) == ""
    assert env.stop(stop_hook_active=False) == {}


def test_the_prompt_hook_stays_quiet_once_a_goal_criterion_exists(env):
    add_criterion(env.conn(), "C1", "s", "false", {})
    assert env.submit() == {}


def test_the_prompt_hook_still_speaks_when_only_guards_exist(env):
    conn = env.conn()
    add_criterion(conn, "G-tests", "suite passes", "true", {})
    coord.set_node_flags(conn, "G-tests", guard=True)
    assert "loopgraph add C1" in \
        env.submit()["hookSpecificOutput"]["additionalContext"]


def test_a_second_prompt_does_not_overwrite_the_first_goal(env):
    env.submit()
    env.submit("and also please make it faster while you are in there")
    assert coord.goal_pending(env.conn()) == GOAL


def test_another_sessions_goal_does_not_hold_this_turn(env, monkeypatch):
    """Observed live: two sessions in $HOME, one database, each holding the
    other's turn open on criteria it had never heard of."""
    conn = env.conn()
    add_criterion(conn, "THEIRS", "their goal", "false", {})
    coord.set_node_flags(conn, "THEIRS", session="session-A")
    monkeypatch.setenv("LOOPGRAPH_SESSION", "session-B")
    coord.clear_goal(conn)
    assert "decision" not in env.stop(stop_hook_active=False)


def test_my_own_goal_still_holds_my_turn(env, monkeypatch):
    conn = env.conn()
    monkeypatch.setenv("LOOPGRAPH_SESSION", "session-B")
    add_criterion(conn, "MINE", "my goal", "false", {})
    coord.set_node_flags(conn, "MINE", session="session-B")
    assert env.stop(stop_hook_active=False)["decision"] == "block"


def test_a_guard_binds_every_session(env, monkeypatch):
    """A broken suite is everyone's problem, whoever fenced it."""
    conn = env.conn()
    add_criterion(conn, "G-tests", "suite passes", "false", {})
    coord.set_node_flags(conn, "G-tests", guard=True, session="session-A")
    monkeypatch.setenv("LOOPGRAPH_SESSION", "session-B")
    assert env.stop(stop_hook_active=False)["decision"] == "block"


def test_an_unowned_criterion_does_not_hold_the_turn_but_is_named(env, monkeypatch):
    """Enforcing unowned criteria was tried and it is the worse failure: a
    session that dies mid-goal leaves a permanent hostage behind. Not
    enforced, never unmentioned."""
    conn = env.conn()
    add_criterion(conn, "LEGACY", "someone's old goal", "false", {})
    monkeypatch.setenv("LOOPGRAPH_SESSION", "session-B")
    out = env.stop(stop_hook_active=False)
    assert "decision" not in out
    assert "LEGACY" in out["systemMessage"]
    assert "no owner recorded" in out["systemMessage"]
    assert "loopgraph adopt" in out["systemMessage"]


def test_another_sessions_open_goal_is_named_not_enforced(env, monkeypatch):
    conn = env.conn()
    add_criterion(conn, "THEIRS", "their goal", "false", {})
    coord.set_node_flags(conn, "THEIRS", session="session-A")
    monkeypatch.setenv("LOOPGRAPH_SESSION", "session-B")
    out = env.stop(stop_hook_active=False)
    assert "decision" not in out
    assert "owned by session-A" in out["systemMessage"]


def test_adopting_a_loose_criterion_makes_it_bind(env, monkeypatch):
    conn = env.conn()
    add_criterion(conn, "LEGACY", "old goal", "false", {})
    monkeypatch.setenv("LOOPGRAPH_SESSION", "session-B")
    assert coord.adopt(conn, "LEGACY") is True
    assert env.stop(stop_hook_active=False)["decision"] == "block"


def test_a_global_criterion_binds_every_session(env, monkeypatch):
    conn = env.conn()
    add_criterion(conn, "ALLOFUS", "everyone's goal", "false", {})
    coord.set_node_flags(conn, "ALLOFUS", session="session-A", **{"global": True})
    monkeypatch.setenv("LOOPGRAPH_SESSION", "session-B")
    assert env.stop(stop_hook_active=False)["decision"] == "block"


def test_without_a_session_identity_everything_still_binds(env, monkeypatch):
    """A gate that quietly stops gating because an env var went missing is
    the failure this whole tool exists to prevent."""
    conn = env.conn()
    add_criterion(conn, "THEIRS", "their goal", "false", {})
    coord.set_node_flags(conn, "THEIRS", session="session-A")
    monkeypatch.delenv("LOOPGRAPH_SESSION", raising=False)
    monkeypatch.delenv("CLAUDE_CODE_BRIDGE_SESSION_ID", raising=False)
    assert env.stop(stop_hook_active=False)["decision"] == "block"


def test_a_closed_loose_criterion_is_not_nagged_about(env, monkeypatch):
    conn = env.conn()
    add_criterion(conn, "DONE", "their finished goal", "true", {})
    coord.set_node_flags(conn, "DONE", session="session-A")
    from loopgraph.evidence import run_evidence
    from loopgraph.state import record_status
    run_evidence(conn, "DONE")
    record_status(conn, "DONE")
    monkeypatch.setenv("LOOPGRAPH_SESSION", "session-B")
    assert env.stop(stop_hook_active=False) == {}


def test_green_guards_are_not_success_while_the_goal_is_unspecified(env):
    """`check` exiting 0 here would report a met specification that nobody
    ever wrote."""
    from loopgraph.evidence import run_evidence
    from loopgraph.rules import terminal_state
    from loopgraph.state import record_status
    conn = env.conn()
    env.submit()
    add_criterion(conn, "G-tests", "suite passes", "true", {})
    coord.set_node_flags(conn, "G-tests", guard=True)
    run_evidence(conn, "G-tests")
    record_status(conn, "G-tests")
    assert terminal_state(conn, {}) is None
    coord.clear_goal(conn, "waived")
    assert terminal_state(conn, {}) == "success"


# --- turns: one session, many requests --------------------------------------
#
# A Claude Code session was close to one task. An OMP main session is not, and
# the gate ran in none of them. Session scope alone would bind request twenty
# to the criteria of request one.

SECOND = "now make the export job write the totals row at the end of the file"


@pytest.fixture
def turns(env, monkeypatch):
    prompt_hook = _hook("spec_prompt")
    monkeypatch.setattr(prompt_hook, "_fence_in_background", lambda: None)

    def submit_turn(prompt, turn_id):
        monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(
            {"prompt": prompt, "turn_id": turn_id})))
        buf = io.StringIO()
        real, sys.stdout = sys.stdout, buf
        try:
            prompt_hook.main()
        finally:
            sys.stdout = real
        out = buf.getvalue().strip()
        return json.loads(out) if out else {}

    env.submit_turn = submit_turn
    return env


def _mine(env, cid, cmd):
    conn = env.conn()
    add_criterion(conn, cid, f"{cid} holds", cmd, {})
    coord.set_node_flags(conn, cid, session=coord.session_key(),
                         turn=coord.current_turn(conn))


def test_a_met_criterion_from_turn_one_does_not_silence_turn_two(turns):
    turns.submit_turn(GOAL, "u1")
    _mine(turns, "C1", "true")
    assert "decision" not in turns.stop(stop_hook_active=False)
    out = turns.submit_turn(SECOND, "u2")
    assert "additionalContext" in out["hookSpecificOutput"]
    assert turns.stop(stop_hook_active=False)["decision"] == "block"


def test_an_open_criterion_from_an_earlier_turn_is_named_not_enforced(turns):
    turns.submit_turn(GOAL, "u1")
    _mine(turns, "C1", "false")
    assert turns.stop(stop_hook_active=False)["decision"] == "block"
    turns.submit_turn(SECOND, "u2")
    _mine(turns, "T2-C1", "true")
    out = turns.stop(stop_hook_active=False)
    assert "decision" not in out
    assert "C1 (from an earlier turn of this session" in out["systemMessage"]


def _suggested(text):
    import re
    return re.search(r"loopgraph add (\S+C1) ", text).group(1)


def test_the_second_turn_is_told_an_id_that_is_free(turns):
    first = _suggested(turns.submit_turn(GOAL, "u1")["hookSpecificOutput"]["additionalContext"])
    _mine(turns, first, "true")
    out = turns.submit_turn(SECOND, "u2")
    second = _suggested(out["hookSpecificOutput"]["additionalContext"])
    assert second != first
    # Turn one's criterion is met and on record. It must not count as this
    # turn's declaration, or the second request of a session is never asked.
    demand = turns.stop(stop_hook_active=False, turn_mutated=True)
    assert demand["decision"] == "block"
    assert f"add {second}" in demand["reason"]


def test_two_sessions_in_one_repository_are_told_different_ids(turns, monkeypatch):
    """Ids are unique per graph. Both sessions are in their first turn, and a
    per-session counter gave both of them `C1`."""
    mine = _suggested(turns.submit_turn(GOAL, "u1")["hookSpecificOutput"]["additionalContext"])
    monkeypatch.setenv("LOOPGRAPH_SESSION", "session-B")
    theirs = _suggested(turns.submit_turn(SECOND, "u1")["hookSpecificOutput"]["additionalContext"])
    assert mine != theirs
    _mine(turns, theirs, "false")                     # B declares; no collision
    monkeypatch.setenv("LOOPGRAPH_SESSION", "session-under-test")
    _mine(turns, mine, "true")                        # A declares its own
    assert "decision" not in turns.stop(stop_hook_active=False)   # B's open one is not A's


def test_a_criterion_left_by_an_old_session_does_not_take_the_suggested_id(turns):
    """31 graphs on this machine hold a `C1` from August. The first prompt of
    a new session in one of them suggested `C1`, and `add` refused it."""
    add_criterion(turns.conn(), "C1", "left behind", "false", {})
    suggested = _suggested(turns.submit_turn(GOAL, "u1")["hookSpecificOutput"]["additionalContext"])
    assert suggested != "C1"
    _mine(turns, suggested, "true")
    assert "decision" not in turns.stop(stop_hook_active=False)


def test_a_repeated_announcement_of_one_prompt_is_one_turn(turns):
    turns.submit_turn(GOAL, "u1")
    turns.submit_turn(GOAL, "u1")
    assert coord.turn_ordinal(turns.conn()) == 1


def test_a_new_turn_drops_the_goal_the_last_one_left_unanswered(turns):
    turns.submit_turn(GOAL, "u1")
    turns.submit_turn(SECOND, "u2")
    assert coord.goal_pending(turns.conn()) == SECOND


def test_two_sessions_in_one_graph_do_not_answer_for_each_others_goal(turns, monkeypatch):
    """Every session outside a git repository shares one graph. With one goal
    slot per graph, session B was asked for an end-state to A's request."""
    turns.submit_turn(GOAL, "a1")
    monkeypatch.setenv("LOOPGRAPH_SESSION", "session-B")
    assert coord.goal_pending(turns.conn()) == ""
    turns.submit_turn(SECOND, "b1")
    assert coord.goal_pending(turns.conn()) == SECOND
    monkeypatch.setenv("LOOPGRAPH_SESSION", "session-under-test")
    assert coord.goal_pending(turns.conn()) == GOAL


def test_a_turn_that_changed_nothing_is_not_asked_for_an_end_state(turns):
    turns.submit_turn(GOAL, "u1")
    assert "decision" not in turns.stop(stop_hook_active=False, turn_mutated=False)
    assert coord.goal_pending(turns.conn()) == ""


def test_a_turn_that_changed_something_is_still_asked(turns):
    turns.submit_turn(GOAL, "u1")
    assert turns.stop(stop_hook_active=False, turn_mutated=True)["decision"] == "block"


def test_a_quiet_turn_is_still_held_to_criteria_it_declared(turns):
    turns.submit_turn(GOAL, "u1")
    _mine(turns, "C1", "false")
    assert turns.stop(stop_hook_active=False, turn_mutated=False)["decision"] == "block"


def test_the_handed_out_id_says_who_declares_whatever_the_environment_claims(turns, monkeypatch):
    """The prompt hands one prefix to one session and turn. A CLI call from a
    process with a stale identity still declares for that session."""
    from loopgraph.cli import main
    suggested = _suggested(turns.submit_turn(GOAL, "u1")["hookSpecificOutput"]["additionalContext"])
    monkeypatch.setenv("LOOPGRAPH_SESSION", "a-stale-identity")
    assert main(["--db", turns.path, "add", suggested, "--statement", "s",
                 "--cmd", "false", "--goal", "--no-audit"]) == 0
    monkeypatch.setenv("LOOPGRAPH_SESSION", "session-under-test")
    flags = coord.node_flags(turns.conn(), suggested)
    assert (flags["session"], flags["turn"]) == ("session-under-test", "u1")
    assert turns.stop(stop_hook_active=False)["decision"] == "block"


def test_run_without_an_id_runs_only_what_this_session_answers_for(turns, monkeypatch, capsys, tmp_path):
    """It ran every criterion in the graph and exited 1, silently, on another
    session's open goal. A live agent took that for its own failure, adopted
    the stranger's criterion and then dropped it."""
    from loopgraph.cli import main
    theirs = tmp_path / "their-check-ran"
    conn = turns.conn()
    add_criterion(conn, "THEIRS", "their goal", f"touch {theirs}; false", {})
    coord.set_node_flags(conn, "THEIRS", session="session-A")
    suggested = _suggested(turns.submit_turn(GOAL, "u1")["hookSpecificOutput"]["additionalContext"])
    _mine(turns, suggested, "true")
    capsys.readouterr()
    assert main(["--db", turns.path, "run"]) == 0          # mine passed; theirs is theirs
    assert not theirs.exists()                             # and was not even run
    assert f"{suggested} passed" in capsys.readouterr().err


def test_check_shows_only_what_it_answers_for_and_status_shows_the_board(turns, capsys):
    """`check` exited 0 for this session and printed another session's open
    criterion as "not met yet". The agent believed the words, not the code.

    THEIRS is not a goal and has no goal above it, so it also trips the
    orphan rule, and its audit says it can be gamed: every channel a
    stranger's criterion can reach the caller through."""
    from loopgraph.cli import main
    conn = turns.conn()
    add_criterion(conn, "THEIRS", "their check", "false", {})
    coord.set_node_flags(conn, "THEIRS", session="session-A")
    coord.record_audit(conn, "THEIRS", {"ok": True, "gameable": True, "cheat_class": "shortcut"})
    main(["--db", turns.path, "run", "THEIRS"])
    suggested = _suggested(turns.submit_turn(GOAL, "u1")["hookSpecificOutput"]["additionalContext"])
    _mine(turns, suggested, "true")
    main(["--db", turns.path, "run"])
    capsys.readouterr()

    main(["--db", turns.path, "status"])
    board = capsys.readouterr().out
    assert "THEIRS not met yet" in board                 # the board shows it

    assert main(["--db", turns.path, "check"]) == 0
    shown = capsys.readouterr().out
    # One note, two lines: what it is, and adopt or drop. Nowhere else.
    named = [line for line in shown.splitlines() if "THEIRS" in line]
    assert len(named) == 2, shown
    assert named[0].startswith("THEIRS is open but nothing in this session enforces it")
    assert named[1].startswith("  Run `loopgraph adopt THEIRS`")

    assert main(["--db", turns.path, "check", "--json"]) == 0
    raw = capsys.readouterr().out
    report = json.loads(raw)
    assert "THEIRS" not in raw
    assert list(report["statuses"]) == [suggested]
    assert report["terminal_state"] == "success"
