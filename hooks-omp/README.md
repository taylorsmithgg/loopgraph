# OMP extension

`loopgraph.ts` runs the loop gate inside [OMP](https://omp.sh). It is an
adapter: the gate itself is `../hooks/spec_prompt.py` and `../hooks/loop_gate.py`,
run as subprocesses with the JSON that Claude Code sends to a hook.

| OMP event | hook | effect |
|---|---|---|
| `input`, `before_agent_start` | `spec_prompt.py` | open a turn, ask for an end-state |
| `context` | none | place the contract after the user message |
| `tool_result` | none | note whether the turn changed anything, and when |
| `session_stop` | `loop_gate.py` | continue the turn, or let it end |

## Install

```sh
ln -s "$LOOPGRAPH_HOME/hooks-omp/loopgraph.ts" ~/.omp/agent/extensions/loopgraph.ts
```

A linked file finds the repository by itself. A copied file needs
`LOOPGRAPH_HOME`. The `loopgraph` command must be on `PATH` for the agent.

Turn it off in `~/.omp/agent/config.yml`:

```yaml
disabledExtensions:
  - extension-module:loopgraph
```

## Who is declaring

The gate holds a session to its own criteria, so the CLI and the adapter must
agree on the session. Two things settle it:

- The CLI reads the session id from the name of `PI_SESSION_FILE`, then from
  `PI_SESSION_ID`. OMP's Python kernel keeps the `PI_SESSION_ID` that the OMP
  process inherited, and a criterion declared from the kernel looked foreign.
- The prompt suggests an id such as `3fa9c1d07e2b-C1`. The prefix is twelve hex digits
  of the session and turn, and a criterion declared under it belongs to that
  session and turn, whatever the environment of the declaring process says.

## What counts as a change

A turn that changed nothing is not asked for an end-state. The adapter looks at
the working tree (commit, tracked diff, untracked files) at the prompt, after
tool calls and at the stop. One look runs at a time, a look may take 4 s, and a
stop waits 6 s for one. A look with no answer counts as a change. Outside a
repository the tool name and the command are the evidence.

## Limits that OMP sets

- OMP stops waiting for a handler after 30 s. The stop hook gets a 16 s budget
  and the adapter stops it 27 s after the stop began. A check that does not fit is named in the
  block, and the agent runs it with `loopgraph run <id>`.
- `session_stop` does not fire for a subagent. Only the main session is gated.
- A continuation arrives as a new prompt. Each one starts with
  `[gate continuation]`, and a prompt that carries the marker opens no turn.

## Log

One row per prompt and per stop in `~/.loopgraph/omp-gate.jsonl`: the session,
the turn, whether the turn changed anything, the decision, the time the hook
took, and any error. An error row means the gate did not judge that stop.
