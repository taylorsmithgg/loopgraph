"""schedule/update.sh moves the checkout that every session runs, so it must
never lose work in it or leave it broken."""

import os
import pathlib
import subprocess

import pytest

SCRIPT = pathlib.Path(__file__).resolve().parent.parent / "schedule" / "update.sh"


def git(cwd, *args):
    return subprocess.run(
        ["git", "-c", "user.email=t@example.invalid", "-c", "user.name=t", *args],
        cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def world(tmp_path):
    """A remote, a checkout of it, and a `uv` that fails when the checkout
    holds a file named `broken`."""
    remote, checkout, bins = tmp_path / "remote", tmp_path / "checkout", tmp_path / "bin"
    remote.mkdir()
    bins.mkdir()
    git(remote, "init", "-q", "-b", "main")
    (remote / "f").write_text("one")
    git(remote, "add", "-A")
    git(remote, "commit", "-qm", "one")
    git(tmp_path, "clone", "-q", str(remote), str(checkout))
    for name, body in {"uv": f'echo "$@" >> "{tmp_path}/uv.log"; [ ! -e "{checkout}/broken" ]',
                       "osascript": f'echo note >> "{tmp_path}/notes"'}.items():
        (bins / name).write_text(f"#!/bin/sh\n{body}\n")
        (bins / name).chmod(0o755)

    class World:
        home = tmp_path

        def __init__(self):
            self.checkout = checkout

        def publish(self, name="f", text="two"):
            (remote / name).write_text(text)
            git(remote, "add", "-A")
            git(remote, "commit", "-qm", text)
            return git(remote, "rev-parse", "HEAD")

        def update(self, source=remote):
            env = {"HOME": str(tmp_path), "PATH": f"{bins}:{os.environ['PATH']}",
                   "LOOPGRAPH_HOME": str(checkout), "LOOPGRAPH_UPDATE_REMOTE": str(source)}
            return subprocess.run(["sh", str(SCRIPT)], env=env,
                                  capture_output=True, text=True)

        def head(self):
            return git(checkout, "rev-parse", "HEAD")

        def notes(self):
            path = tmp_path / "notes"
            return len(path.read_text().splitlines()) if path.exists() else 0

    return World()


def test_a_new_version_arrives(world):
    new = world.publish()
    assert world.update().returncode == 0
    assert world.head() == new


def test_uncommitted_work_stays_and_a_person_hears_once(world):
    old = world.head()
    world.publish()
    (world.checkout / "f").write_text("my work")
    assert [world.update().returncode for _ in range(2)] == [1, 1]
    assert world.head() == old
    assert (world.checkout / "f").read_text() == "my work"
    assert world.notes() == 1


def test_a_local_commit_stays(world):
    (world.checkout / "mine").write_text("x")
    git(world.checkout, "add", "-A")
    git(world.checkout, "commit", "-qm", "mine")
    mine = world.head()
    assert world.update().returncode == 0          # ahead: nothing to do
    world.publish()
    assert world.update().returncode == 1          # diverged: a person decides
    assert world.head() == mine


def test_another_branch_is_left_alone(world):
    git(world.checkout, "switch", "-qc", "feature")
    old = world.head()
    world.publish()
    assert world.update().returncode == 1
    assert world.head() == old


def test_a_version_that_does_not_start_is_undone(world):
    old = world.head()
    world.publish("broken")
    assert world.update().returncode == 1
    assert world.head() == old
    assert not (world.checkout / "broken").exists()


def test_no_network_is_not_a_problem(world):
    old = world.head()
    assert world.update(source=world.home / "nowhere").returncode == 0
    assert world.head() == old and world.notes() == 0


def test_your_own_step_runs_before_the_export(world):
    step = world.home / ".loopgraph" / "before-export"
    step.parent.mkdir()
    step.write_text(f'#!/bin/sh\necho step >> "{world.home}/uv.log"\n')
    world.update()
    assert not (world.home / "uv.log").exists()     # not executable, not run
    step.chmod(0o755)
    pages = world.home / "loopgraph-shared"
    pages.mkdir()
    (pages / ".loopgraph-export.json").write_text("{}")
    assert world.update().returncode == 0
    calls = (world.home / "uv.log").read_text()
    assert calls.index("step") < calls.index("mem export")
    step.write_text("#!/bin/sh\nexit 1\n")
    assert world.update().returncode == 1 and world.notes() == 1


@pytest.mark.parametrize("name", ["loopgraph-kb", "loopgraph-shared"])
def test_only_an_existing_export_is_refreshed(world, name):
    pages = world.home / name
    pages.mkdir()
    calls = world.home / "uv.log"
    calls.touch()
    world.update()
    assert "mem export" not in calls.read_text()
    (pages / ".loopgraph-export.json").write_text("{}")
    world.update()
    assert calls.read_text().count("mem export") == 1
    assert f"mem export {pages} --all-projects" in calls.read_text()
