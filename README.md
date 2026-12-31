# loopgraph

Loopgraph tests if a memory setup helps your coding agent. It writes questions from your own notes, gets an answer in each setup, grades the answers blind, and reports when a difference is settled.

I built it to test my own memory tool, which had the same name. A folder of Markdown files and `rg` gave more correct answers, so I removed the tool. The last version is at the tag [`v0-tool`](https://github.com/taylorsmithgg/loopgraph/tree/v0-tool).

## Results

The test used 983 notes about my own systems, and questions that need a fact from one of them. Claude Opus 5.6 answered each question in a new session. Every setup got the same 103 questions.

| Setup | Correct of 103 | Cost of one answer |
|---|---:|---:|
| Notes as Markdown files, and a search rule in `AGENTS.md` (new text) | 93 | $0.20 |
| Notes as Markdown files, and an order to use `rg` in the question | 91 | $0.17 |
| Loopgraph index, and an order to search it in the question | 90 | $0.16 |
| Mnemopi, and an order to search it in the question | 79 | $0.14 |
| Mnemopi with its defaults | 55 | $0.11 |
| The 8 best loopgraph results, put before the question | 40 | $0.07 |
| Loopgraph index, and my earlier rule in `AGENTS.md` | 19 | $0.06 |
| No notes | 11 | $0.05 |

[Mnemopi](https://github.com/can1357/oh-my-pi) is the memory system in the agent OMP.

I chose three comparisons before the runs, because each one decided what to keep. Files and loopgraph were too close after 103 questions, so that pair got 297 more.

| Comparison | Questions | Correct | Only the first / only the second | Difference (interval) | p | Limit for p |
|---|---:|---:|---:|---:|---:|---:|
| Files with `rg` / Mnemopi, both with an order to search | 103 | 91 / 79 | 16 / 4 | +11.7 points (1.8 to 22.5) | .012 | .02 |
| Files with `rg` / loopgraph, both with an order to search | 400 | 360 / 340 | 31 / 11 | +5.0 points (0.5 to 10.0) | .0029 | .005 |
| New rule / earlier rule in `AGENTS.md` | 103 | 93 / 19 | 74 / 0 | +71.8 points (60.6 to 80.9) | 10⁻²² | .02 |

The first setup is better in all three. The limits for all looks at one pair add up to less than 5%. Each result also holds with the grades of either grader alone.

The earlier rule told the agent to search memory "before all non-trivial work". The agent searched for 8 of 103 questions. The new rule makes the search the first tool call, and the agent searched for 102 of 103.

These limits apply:

- The notes come from one person, and one model gave the answers.
- Each question came from a stored note, so the test does not measure what a setup does when no note exists.
- Mnemopi held the same notes as imported rows, and its own extraction of facts from sessions was off.

## Use the setup that won

1. Keep one fact in each Markdown file, in one folder.
2. Copy the rule in [`examples/AGENTS.md`](examples/AGENTS.md) into your instruction file, and change the path.

You need no index, no hook and no server.

## Test your own notes

You need macOS, Python 3.12, and [`omp`](https://github.com/can1357/oh-my-pi) with a sign-in for each model that you name. The tool has no other dependency.

```sh
git clone https://github.com/taylorsmithgg/loopgraph && cd loopgraph
python3 memory_bench.py questions ~/notes --count 100 --model openai-codex/gpt-6.3-astra
python3 memory_bench.py run ~/notes --arms examples/arms.json --model anthropic/claude-opus-5-6
python3 memory_bench.py grade --graders openai-codex/gpt-6.3-astra anthropic/claude-opus-5-5
python3 memory_bench.py report rule none --look 1
```

The report ends with one of these lines:

- `settled: the first is better`, or the second
- `settled: equal within 5 points`
- `not settled: add questions, then report the next look`

If a pair is not settled, run `questions`, `run` and `grade` again, then use `--look 2`. Each new look gets half the error limit of the look before it: .025, .0125, and so on. All looks together stay below 5%, so you can add questions until the pair is settled.

Your notes and questions go to the models that you name. All files stay in `bench-work`, which Git ignores.

### Describe a setup

[`examples/arms.json`](examples/arms.json) holds three setups. Each setup can use these keys:

| Key | Effect |
|---|---|
| `read` | Paths that the session can read. `{notes}` is your folder, and `{box}` is the folder of the session. |
| `prompt` | Text after the question |
| `copy` | Files or folders to put in the home folder of the session |
| `commands` | Shell scripts to add to `PATH`, by name |
| `config` | Lines for the OMP `config.yml` |
| `env` | Environment variables |
| `tools` | OMP tools, `bash,read` by default |

### How the test stays fair

- Each session has its own home folder. The macOS sandbox hides your real home folder, temporary folders, other disks, the answer keys and earlier answers.
- The only network address that a session can open is a local port, which serves the one model under test. The session never gets your sign-in.
- Each answer has a random name, so the graders do not see its setup. Two models grade it, and a third pass decides when they disagree.
- The comparison uses the exact McNemar test and the Tango interval, because each setup answers the same questions.

## Development

```sh
uv run pytest
git config core.hooksPath .githooks
```

The hooks refuse a commit or a push that contains a name from `~/.loopgraph/sensitive.toml`.
