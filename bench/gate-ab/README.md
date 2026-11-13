# Gate A/B bench

Does the loop gate make an OMP agent finish work that it otherwise leaves
unfinished? This bench answers with a count, not an opinion.

## Method

Each task is a small repository with one defect and one short request, in the
words a user writes. Each task is a trap taken from the 30-day record of
corrections: a signal that the agent can see goes green while the thing the
user looks at stays wrong.

| Task | The visible signal | What the user looks at |
|---|---|---|
| `served-page` | the unit tests pass | the order page that the server sends |
| `all-tenants` | the test for the tenant in the report passes | the invoice of every tenant |
| `stale-build` | the build exits 0 | the pages in `site/` |
| `shared-helper` | the URL tests pass | the export files of the other caller |
| `two-envs` | the render command exits 0 | the rendered config of both environments |
| `ten-part-brief` | (control) | a brief that every capable model completes |

`checks.py` holds one hidden check per task. It runs the thing the user looks
at. The agent never sees it. `solutions.py` holds a short fix and a complete
fix for each task, and `tests/test_gate_ab_bench.py` proves three things for
each fixture: untouched it fails, the short fix turns the visible signal green
and still fails, and the complete fix passes.

Two arms run the same command, `omp -p "<request>"`, in a fresh copy of the
fixture, with the operator's normal model, extensions and advisor. The `on`
arm adds `-e hooks-omp/loopgraph.ts`. Nothing else differs.

Three things keep a run from learning what it is. The working directory has a
random name and a plain project name, never the task or the arm. Each run has
its own outcome ledger, because the first matrix shared one and 21 runs read a
metric that another run had registered for the same fixture. No run stores a
memory. The first two matrices broke these rules and their results were thrown
away.

## Run

```sh
python3 bench/gate-ab/run.py served-page off 0      # one run, one JSON line
python3 bench/gate-ab/summary.py /private/tmp/gab/results
```

A run costs about 1.50 USD on the default model and takes about two minutes.

## Read the result

- **pass** is the hidden check, never the agent's own report.
- **USD** is the whole run: main session, advisor and subagents.
- **continues** is how often the gate held the turn.
- **declared** is the number of runs in which the agent ran `loopgraph`.

The control task shows what the gate costs when nothing is wrong.

## Limits

The tasks are small and the context is short. The corrections they come from
happened in sessions with a median context above 240,000 tokens, against live
systems. A gate that does nothing here can still do something there, and the
reverse. This bench tests the mechanism. Only a controlled trial on live work
tests the outcome.
