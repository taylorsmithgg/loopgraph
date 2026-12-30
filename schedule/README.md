# Automatic update

`update.sh` runs every hour and does four things:

- It moves `main` in this checkout forward to `main` on GitHub.
- It adds memory files that no session put in the index.
- It runs `~/.loopgraph/before-export` if that file exists and is executable.
  Use it to keep the client list in `~/.loopgraph/sensitive.toml` current.
- It refreshes the pages in `~/loopgraph-kb` and `~/loopgraph-shared`. It skips
  a folder that no export made, and each folder keeps its audience.

It does not touch a checkout that has uncommitted changes, is on another
branch, or has commits that GitHub does not have in its history. If the new
version does not start, it goes back to the old one. In each of these cases
macOS shows one notification.

The job does not pick up an edit to a memory file that is already in the
index. Use `mem retain --supersedes` to change a memory. A new memory gets a
page only when somebody says what it is about, with `mem retain --about` or
`mem verdict`.

    sed -e "s|{{UV_DIR}}|$(dirname "$(command -v uv)")|g" \
        -e "s|{{LOOPGRAPH}}|$PWD|g" \
        -e "s|{{HOME}}|$HOME|g" \
        schedule/com.loopgraph.update.plist.template \
      > ~/Library/LaunchAgents/com.loopgraph.update.plist
    launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.loopgraph.update.plist

`~/.loopgraph/update.state` holds the time and the result of the last run.
`~/.loopgraph/update.log` holds each update and each problem. To remove the
job:

    launchctl bootout gui/$(id -u)/com.loopgraph.update
    rm ~/Library/LaunchAgents/com.loopgraph.update.plist

# Scheduled distillation

`harvest` mines transcripts for what recurred across sessions; `reflect` finds
experience nobody generalised from. Both worked from the day they were written
and had been run seven times in the life of the corpus, because each was a
thing a person had to remember while busy. Nothing here is new capability —
this is the same capability with the human removed from the trigger.

    launchd (06:20 daily)
        └─ loopgraph distill --run      ~1,500 transcripts, seconds
             └─ ~/.loopgraph/distill.json
                  └─ session_brief reads the FILE at session start (~230 tokens)

Mining in the session's critical path would put seconds on every start, and a
brief that slows the session down gets removed — which returns the whole thing
to being manual while looking automated.

## Install

    sed -e "s|{{UV}}|$(command -v uv)|g" \
        -e "s|{{LOOPGRAPH}}|$PWD|g" \
        -e "s|{{HOME}}|$HOME|g" \
        schedule/com.loopgraph.distill.plist.template \
      > ~/Library/LaunchAgents/com.loopgraph.distill.plist
    launchctl load ~/Library/LaunchAgents/com.loopgraph.distill.plist
    launchctl start com.loopgraph.distill      # prove the SCHEDULER can run it

## Watch it fail

A dead schedule is the failure this replaces, so verify the alarm works
before trusting it:

    launchctl unload ~/Library/LaunchAgents/com.loopgraph.distill.plist
    loopgraph distill          # must say "last ran Nd ago ... may be dead"

The staleness warning is printed BEFORE the findings, deliberately: candidates
under a heading that does not mention their age are read as today's.
