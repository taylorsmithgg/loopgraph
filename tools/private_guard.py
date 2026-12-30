#!/usr/bin/env python3
"""Refuse a commit or a push that carries a value from your private list.

The list is `~/.loopgraph/sensitive.toml`, the file that also labels memories.
Its `[publish]` table takes the same keys for names that matter only here: an
employer, a colleague, an internal system. The path of your home directory is
always on the list.

    [publish]
    terms = ["acme", "orion-prod"]

    [[publish.pattern]]
    regex = '\\b10(?:\\.\\d{1,3}){3}\\b'
    why = "an internal address"

No list means no check. A list that cannot be read stops the commit. A term
also matches inside `acme-console` and `acme_prod`, because a name in an
identifier is still the name.

The hooks in `.githooks` call this with `staged`, `message FILE` and
`push REMOTE`. `all` reads every object in the repository. The push check is
the one that counts: `--no-verify` and tools that write commits themselves
skip the other two.
"""
import os
import re
import subprocess
import sys

SCISSORS = "# ------------------------ >8"


def git(*args: str, stdin: bytes | None = None) -> bytes:
    return subprocess.run(["git", *args], input=stdin, check=True,
                          stdout=subprocess.PIPE).stdout


def load_rules(path: str) -> list:
    import tomllib
    with open(path, "rb") as fh:
        conf = tomllib.load(fh)
    # Claude Code writes the same path with dashes: `-Users-you-src`.
    home = re.escape(os.path.expanduser("~")).replace("/", "[/-]")
    rules = [(re.compile(home + r"(?!\w)"), "your home directory")]
    for table in (conf, conf.get("publish", {})):
        if table.get("terms"):
            words = "|".join(re.escape(t) for t in
                             sorted(table["terms"], key=len, reverse=True))
            rules.append((re.compile(rf"(?i)(?<![a-z0-9])(?:{words})(?![a-z0-9])"),
                          table.get("terms_why", "a private name")))
        rules += [(re.compile(p["regex"]), p.get("why", "a private pattern"))
                  for p in table.get("pattern", [])]
    return rules


def objects(listing: bytes):
    """(where, text) for each object of a `git rev-list --objects` listing."""
    names: dict[str, str] = {}
    for line in listing.decode("utf-8", "replace").splitlines():
        sha, _, name = line.partition(" ")
        names[sha] = name
    out = git("cat-file", "--batch", stdin="\n".join(names).encode()) if names else b""
    at = 0
    while at < len(out):
        end = out.index(b"\n", at)
        sha, kind, size = out[at:end].decode().split()
        body = out[end + 1:end + 1 + int(size)]
        at = end + 2 + int(size)
        if kind == "tree":      # file names, between the mode and the binary id
            body = b"\n".join(re.findall(rb"\d{5,6} ([^\0]+)\0", body))
        yield f"{kind} {sha[:9]} {names[sha]}".strip(), body.decode("utf-8", "replace")


def staged():
    paths = [p for p in git("diff", "--cached", "--name-only", "--diff-filter=d",
                            "-z").decode().split("\0") if p]
    for p in paths:
        yield p, p
        # A submodule has no content here, only a commit id.
        shown = subprocess.run(["git", "show", f":{p}"], capture_output=True)
        yield p, shown.stdout.decode("utf-8", "replace")


def message(path: str):
    text = open(path, encoding="utf-8", errors="replace").read()
    yield "commit message", text.partition(SCISSORS)[0]


def push(remote: str):
    for line in sys.stdin.read().splitlines():
        _, local, remote_ref, _ = line.split()
        if set(local) == {"0"}:
            continue            # a branch deletion publishes nothing
        yield "branch name", remote_ref
        yield from objects(git("rev-list", "--objects", local,
                               "--not", f"--remotes={remote}"))


def everything():
    yield from objects(git("rev-list", "--objects", "--all"))


def main(argv: list[str]) -> int:
    path = os.environ.get("LOOPGRAPH_SENSITIVE_CONFIG") or os.path.expanduser(
        "~/.loopgraph/sensitive.toml")
    if not os.path.exists(path):
        return 0
    try:
        rules = load_rules(path)
    except Exception as e:      # any doubt about the list stops the commit
        print(f"private guard: cannot use {path} ({e!r}). Nothing was checked, "
              "so this is refused.", file=sys.stderr)
        return 1
    source = {"staged": staged, "message": message, "push": push,
              "all": everything}[argv[0]](*argv[1:])
    found = []
    for where, text in source:
        for rx, why in rules:
            for m in rx.finditer(text):
                found.append(f"  {where}:{text.count(chr(10), 0, m.start()) + 1}: "
                             f"{m.group(0)!r} ({why})")
    if not found:
        return 0
    print(f"private guard: {len(found)} private value(s). This is refused.\n"
          + "\n".join(dict.fromkeys(found)), file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
