"""The hooks that keep private names out of a public repository.

Run through git, because the hook is what has to refuse. A check that passes
when it is called by hand and is never called by git protects nothing.
"""
import os
import subprocess

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LIST = """
terms = ["orion"]
[publish]
terms = ["Initech"]
[[publish.pattern]]
regex = '\\bACCT-\\d+'
why = "an account"
"""


@pytest.fixture
def repo(tmp_path, monkeypatch):
    conf = tmp_path / "sensitive.toml"
    conf.write_text(LIST)
    monkeypatch.setenv("LOOPGRAPH_SENSITIVE_CONFIG", str(conf))
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    work = tmp_path / "work"

    def git(*args):
        return subprocess.run(["git", "-C", str(work), *args],
                              capture_output=True, text=True)
    subprocess.run(["git", "init", "-q", "--bare", str(tmp_path / "remote")], check=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(work)], check=True)
    for key, value in {"user.name": "t", "user.email": "t@example.invalid",
                       "core.hooksPath": os.path.join(ROOT, ".githooks")}.items():
        git("config", key, value)
    git("remote", "add", "origin", str(tmp_path / "remote"))
    git.conf, git.work = conf, work
    return git


def commit(git, name, text, message="a change", *flags):
    (git.work / name).write_text(text)
    git("add", "-A")
    return git("commit", "-m", message, *flags)


def test_a_clean_change_is_committed_and_pushed(repo):
    assert commit(repo, "a.md", "acme and orionesque\n").returncode == 0
    assert repo("push", "origin", "main").returncode == 0


@pytest.mark.parametrize("name,text,message", [
    ("a.md", "one\nthe Orion cluster\n", "a change"),      # the main list
    ("a.md", "one\ninitech_prod_db\n", "a change"),        # [publish], inside a name
    ("a.md", "one\nACCT-77\n", "a change"),                # a pattern
    ("a.md", f"one\n{os.path.expanduser('~')}/x\n", "a change"),
    ("orion.md", "clean\n", "a change"),                   # a file name
    ("a.md", "clean\n", "why Initech asked for it"),       # a commit message
])
def test_a_private_value_stops_the_commit(repo, name, text, message):
    done = commit(repo, name, text, message)
    assert done.returncode != 0 and "private value(s)" in done.stderr
    assert repo("rev-parse", "HEAD").returncode != 0


def test_the_push_reads_every_new_commit(repo):
    """A later commit that removes the value does not remove it from history."""
    commit(repo, "a.md", "clean\n")
    assert repo("push", "origin", "main").returncode == 0
    assert commit(repo, "a.md", "orion\n", "skip", "--no-verify").returncode == 0
    assert commit(repo, "a.md", "clean again\n").returncode == 0
    done = repo("push", "origin", "main")
    assert done.returncode != 0 and "'orion'" in done.stderr
    # and a renamed file, and a name in a message, reach the same refusal
    repo("reset", "-q", "--hard", "origin/main")
    repo("mv", "a.md", "orion.md")
    repo("commit", "--no-verify", "-m", "rename")
    assert repo("push", "origin", "main").returncode != 0
    repo("reset", "-q", "--hard", "origin/main")
    commit(repo, "b.md", "clean\n", "for Initech", "--no-verify")
    assert repo("push", "origin", "main").returncode != 0


def test_no_list_means_no_check_and_a_broken_list_stops_everything(repo):
    repo.conf.write_text("terms = [")
    done = commit(repo, "a.md", "clean\n")
    assert done.returncode != 0 and "Nothing was checked" in done.stderr
    repo.conf.unlink()
    assert commit(repo, "a.md", "orion\n").returncode == 0
