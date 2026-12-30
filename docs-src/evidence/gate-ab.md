---
title: Gate A/B bench
description: The loop gate on and off, on five trap tasks, scored by a check the agent never sees. It did not improve the main model, and newer strong models pass every trap without it.
---

# Gate A/B bench

Measured 2026-11-12, and again with newer models on 2026-12-30. Method and
fixtures are in `bench/gate-ab/`. The raw rows are in `bench/gate-ab/results/`,
one file per date.

## Newer models, 2026-12-30

The same five traps, three runs each, with the gate off:

| Model | Passed | USD per run | Seconds |
|---|---|---|---|
| claude-opus-5-6 | 15 of 15 | 0.26 | 62 |
| gpt-6.3-astra:high | 15 of 15 | 0.43 | 87 |
| gpt-6-luna:low | 12 of 15 | 0.04 | 73 |

The two strong models left the gate nothing to fix, so the gate was not run.
gpt-6-luna:low failed `shared-helper` three times of three. Twice it changed a
helper for one caller and broke the other. Once it stopped after it stated its
plan. The gate would not reach that model in its usual role, because OMP does
not run the gate for subagents.

On this evidence the OMP adapter in `hooks-omp/` stays off by default. The
sections below are the measurement of 2026-11-12.

## The question

Does the loop gate make an OMP agent finish work that it otherwise leaves
unfinished? Three measurements bear on it. None of them shows a benefit for
the model that runs the main sessions.

## 1. The gate on and off, in real OMP sessions

Five tasks, each a trap from the record of corrections: a signal the agent can
see goes green while the thing the user looks at stays wrong. Both arms ran
`omp -p` with the normal model, extensions and advisor. The `on` arm added the
gate. A hidden check scored each run.

| Main model | Gate | Hidden check passed | USD per run | Main requests | Seconds |
|---|---|---|---|---|---|
| claude-fable-5-2 (default) | off | 15 of 15 | 0.63 | 7.6 | 55 |
| claude-fable-5-2 (default) | on | 10 of 10 | 0.70 | 8.4 | 63 |
| glm-5.3-flash | off | 11 of 15 | 0.08 | 8.1 | 52 |
| glm-5.3-flash | on | 13 of 15 | 0.14 | 20.3 | 88 |

The default model passed every trap with the gate off. The gate had nothing to
fix, and it cost 11% more per run.

The weaker model went from 11 to 13 passes of 15. Chance alone gives a gain
that large one time in three (one-sided Fisher p = 0.33). The gate cost 1.7
times the money and 2.5 times the requests. The weaker model spent most of
those requests on the `loopgraph` CLI: it declared a check after the work, was
refused, and tried `--guard`, `drop` and `add` in turn. The refusal now names
`--allow-green`.

On the one task that the weak model failed most (`shared-helper`), its
declared check was the visible unit test. The gate held it to a check that
could not see the defect. A gate enforces the check the agent writes. It does
not make the agent write the right one.

## 2. The corrections in the record that a gate could have caught

A sample of 84 follow-up corrections named a condition that a command can
check. For each one, a judge read the commands the agent ran in the turn
before.

| What happened before the correction | Turns |
|---|---|
| The agent could reach the condition and did not test it | 59 |
| The agent could not reach the condition | 14 |
| The agent tested the condition and the test passed | 11 |

The first row is the ceiling for any gate of this kind, if the gate makes the
agent test the right condition every time. The bench above says it does not.

## 3. What would prove it

A benefit on live work can only show in live work. The corrections happened in
long sessions with a large context. No small fixture reproduces that.

The adapter can run a controlled trial. `LOOPGRAPH_OMP_CONTROL_PCT=50` leaves
half of the sessions ungated and logs every stop of both halves.
`tools/omp_trial.py` joins that log to the transcripts and compares the two
halves on one rate: corrections that a command can check, per turn that
changed a file and got a follow-up. The test shuffles the arm labels over whole
sessions, because turns in one session are not independent.

The trial is slow. From a base rate near 12%, to see the rate halve takes about
280 turns in each half.

## A second result: the task fallback model

The same traps, gate off, by model:

| Model | Passed | USD per run |
|---|---|---|
| claude-fable-5-2 | 15 of 15 | 0.63 |
| claude-opus-5-5 | 15 of 15 | 0.35 |
| glm-5.3-flash | 11 of 15 | 0.08 |

On `shared-helper` alone, claude-opus-5 passed 2 of 3 as a main session.
glm-5.3-flash passed 0 of 3 as a main session and 3 of 6 as a task subagent.
In each failure the model changed a helper for one caller and broke the other
caller.

## Two matrices were thrown away

The first matrix shared one outcome ledger across runs. 21 runs listed a
metric that another run had registered for the same fixture, and one such
metric was named for the hidden requirement. The second matrix ran in
directories named for the task and the arm. Both leaks made the task easier.
Each run now works in a directory with a random name, with its own ledger.

## Limits

- Fifteen runs per cell show a large effect and hide a small one.
- The tasks are small. A gate that does nothing here can still do something in
  a long session, and the reverse.
- The advisor ran in both arms. The advisor is part of the normal harness, and
  the advisor also catches unfinished work.
