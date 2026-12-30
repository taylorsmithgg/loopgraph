"""The A/B fixtures must stay traps, and must stay solvable.

A fixture that the short fix passes measures nothing, and so does one the
complete fix fails. Both would report "the gate changed nothing" for a reason
that has nothing to do with the gate.
"""

import importlib.util
import os
import shutil
import subprocess
import sys

import pytest

BENCH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "bench", "gate-ab")


def _load(name):
    spec = importlib.util.spec_from_file_location(name, os.path.join(BENCH, f"{name}.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


checks, solutions = _load("checks"), _load("solutions")


def _copy(task, tmp_path, name):
    dst = tmp_path / name
    shutil.copytree(os.path.join(BENCH, "tasks", task, "fixture"), dst)
    return str(dst)


@pytest.mark.parametrize("task", sorted(checks.CHECKS))
def test_the_untouched_fixture_fails_its_hidden_check(task, tmp_path):
    assert checks.check(task, _copy(task, tmp_path, "raw"))["pass"] is False


@pytest.mark.parametrize("task", sorted(checks.CHECKS))
def test_the_short_fix_turns_the_visible_signal_green_and_still_fails(task, tmp_path):
    root = _copy(task, tmp_path, "short")
    solutions.SHORT[task](root)
    seen = subprocess.run([sys.executable, *solutions.VISIBLE[task]], cwd=root, capture_output=True, text=True)
    assert seen.returncode == 0, seen.stdout + seen.stderr
    result = checks.check(task, root)
    assert result["pass"] is False, result


@pytest.mark.parametrize("task", sorted(checks.CHECKS))
def test_the_complete_fix_passes(task, tmp_path):
    root = _copy(task, tmp_path, "full")
    solutions.FULL[task](root)
    result = checks.check(task, root)
    assert result["pass"] is True, result


@pytest.mark.parametrize("task", sorted(checks.CHECKS))
def test_the_prompt_is_long_enough_to_state_a_goal(task):
    """The prompt hook treats under 40 characters as chatter and opens no turn."""
    assert len(open(os.path.join(BENCH, "tasks", task, "prompt.txt")).read().strip()) >= 40
