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

## Limits that OMP sets

- OMP stops waiting for a handler after 30 s. The stop hook gets a 20 s budget
  and the adapter stops it at 27 s. A check that does not fit is named in the
  block, and the agent runs it with `loopgraph run <id>`.
- `session_stop` does not fire for a subagent. Only the main session is gated.
- A continuation arrives as a new prompt. Each one starts with
  `[gate continuation]`, and a prompt that carries the marker opens no turn.

## Log

One row per prompt and per stop in `~/.loopgraph/omp-gate.jsonl`: the session,
the turn, whether the turn changed anything, the decision, the time the hook
took, and any error. An error row means the gate did not judge that stop.
