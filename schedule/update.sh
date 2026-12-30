#!/bin/sh
# Keep this checkout, the memory index and the exported pages current.
# launchd runs it every hour; see README.md in this directory.
#
# Every session on the machine runs the code in this checkout, so an update
# must never destroy work in it or leave it broken. It moves `main` forward
# only, only when no tracked file has a change, and it moves back when the new
# version does not start.
set -u

home=${LOOPGRAPH_HOME:-$(cd "$(dirname "$0")/.." && pwd)}
# HTTPS, because a background job has no SSH agent and the repository is public.
remote=${LOOPGRAPH_UPDATE_REMOTE:-https://github.com/taylorsmithgg/loopgraph.git}
corpus=${LOOPGRAPH_MEMORY_CORPUS:-$HOME/.claude/projects/$(printf %s "$HOME" | tr / -)/memory}
state=$HOME/.loopgraph/update.state
export GIT_TERMINAL_PROMPT=0
problem=

git() { command git -C "$home" "$@"; }
lg() { uv run --quiet --project "$home" loopgraph "$@"; }
say() { echo "$(date '+%Y-%m-%d %H:%M:%S') $*"; }

starts() {
    lg --help >/dev/null && lg mem stats >/dev/null &&
        uv run --quiet --project "$home" python -c \
            'import ast, pathlib, sys
for p in pathlib.Path(sys.argv[1]).glob("*.py"): ast.parse(p.read_text())' "$home/hooks"
}

update_code() {
    # No network is normal on a laptop. The next run tries again.
    git fetch --quiet "$remote" +refs/heads/main:refs/remotes/origin/main ||
        { say "cannot reach $remote"; return; }
    new=$(git rev-parse origin/main)
    git merge-base --is-ancestor "$new" HEAD && return
    if [ "$(git branch --show-current)" != main ]; then
        problem="a new version waits, but the checkout is not on main"; return
    fi
    if [ -n "$(git status --porcelain --untracked-files=no)" ]; then
        problem="a new version waits, but the checkout has uncommitted changes"; return
    fi
    old=$(git rev-parse HEAD)
    git merge --quiet --ff-only "$new" ||
        { problem="a new version waits, but main cannot move forward to it"; return; }
    if starts; then
        say "updated $(git rev-parse --short "$old") to $(git rev-parse --short "$new")"
    else
        [ "$(git rev-parse HEAD)" = "$new" ] && git reset --quiet --keep "$old"
        problem="version $(git rev-parse --short "$new") does not start; went back"
    fi
}

mkdir -p "$HOME/.loopgraph"
update_code
if [ -d "$corpus" ]; then
    lg mem import "$corpus" >/dev/null || problem="${problem:+$problem; }the memory import failed"
fi
# Your own step, for example one that adds new clients to sensitive.toml. The
# shared pages need that list, so a failure here is a problem to report.
prepare=$HOME/.loopgraph/before-export
if [ -x "$prepare" ]; then
    "$prepare" || problem="${problem:+$problem; }$prepare failed"
fi
# The marker says that an export made this folder, and for whom. Never start
# one here.
for pages in "$HOME/loopgraph-kb" "$HOME/loopgraph-shared"; do
    [ -f "$pages/.loopgraph-export.json" ] || continue
    lg mem export "$pages" --all-projects >/dev/null ||
        problem="${problem:+$problem; }the export to $pages failed"
done

# Tell a person once for each new problem, not every hour.
before=$(sed -n 2p "$state" 2>/dev/null)
printf '%s\n%s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "${problem:-ok}" > "$state"
[ -z "$problem" ] && exit 0
say "PROBLEM: $problem"
[ "$before" = "$problem" ] || osascript -e 'on run a' \
    -e 'display notification (item 1 of a) with title "loopgraph did not update"' \
    -e 'end run' "$problem" >/dev/null 2>&1
exit 1
