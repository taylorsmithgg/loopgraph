---
title: Memory
description: Retain, recall, supersede on the same graph -- deterministic BM25 retrieval, and a default-deny recall scope you configure with your own terms.
---

# Memory

`loopgraph mem` (or the `mem` shim) is memory on the same graph: `retain`,
`recall`, `supersede`, `history`, `forget`, `import`.

It exists because of what the alternatives ask for. Hindsight, Supermemory,
Graphiti, Mem0 and LangMem each want their own store, sitting beside a graph
that already has typed nodes, typed edges and an append-only delta log with a
logical clock. The store was never the missing piece. Retrieval was.

## The two places a memory lives

Each memory is a markdown file you can read and edit, and an entry in a
search index built from those files. The files are the real thing. The index
only makes them findable, and `mem reindex` rebuilds it from the files at any
time.

Both halves matter when you delete a memory. `mem forget` clears the file and
the search entry together, and it tells you when it only found one:

```console
$ mem forget the-edge-collector-is-32-bit
Forgot the-edge-collector-is-32-bit. Its search entry had already been
deleted, so only the other half needed clearing up.
```

Nothing is wrong there. One half had already gone and the command tidied up
the rest. You only get an error when neither half exists:

```console
$ mem forget somehing-mistyped
There is no memory called somehing-mistyped. Search for the right name with:
mem recall "<a few words>"
```

## Security notes, collected for one review

When you save a memory that contains something private -- a password, an
internal address, a client name from your own term list -- loopgraph keeps
that memory and quietly writes itself a note about it. It does not interrupt
you. An earlier version announced every one, printed 98 times in a single
session, and a running commentary about security teaches you to skim the one
category you should never skim.

Read the notes when it suits you:

```console
$ loopgraph security
12 security notes are waiting for you. The oldest is 5 days old.

    12  credential material or its location
        the-staging-login-keeps-its-token-in-a-file
        the-demo-app-reads-its-password-from-the-env
        and 10 more

Run `loopgraph security --clear` once you have handled them.
```

Two housekeeping commands go with it. `--clear` marks everything currently
listed as reviewed. `--prune` drops notes about memories you have since
forgotten, and it leaves everything else alone -- notes you filed by hand
about an account or a host are never touched by it.

## How it behaves

**Global, not per-repo.** One file, `~/.loopgraph/memory.db`. A trap learned in
one repo is worth the most in a different one.

**Three kinds**, after Hindsight's pathways: `world` (how things are),
`experience` (what happened to us), `model` (what we concluded).

**Recall is deterministic.** BM25 over FTS5 with a recency half-life, and no
model in the path. Recall runs at session start and on demand, so a model call
there would tax every session for a lookup that ranking already does.

**Extraction runs in the session, not a subprocess.** Every surveyed system
calls an LLM at retain time. A nested `claude -p` takes minutes or dies on
auth, and it would ship memory content somewhere the conversation had not
already been. The agent holding the conversation already knows what happened,
so it calls `retain` itself.

**Superseding keeps the old belief** and links it to the one that replaced it.
Delete it instead and the graph ends up asserting we always knew the new thing.

One tuning note: recall gates on **term coverage, not a BM25 floor**. An
absolute score floor is a function of corpus size, so a floor tuned against 75
memories silences a store with five — which is exactly when a new install gets
judged.

## Export to a knowledge base

`mem export <folder>` writes one Markdown page per memory, one page per topic
and an index. The links are plain relative links, so any viewer follows them.

Not every memory gets a page. The export leaves out a memory that holds a
credential, one that a newer memory replaced, and an exact copy. It also leaves
out a memory that nobody has reviewed. The report counts each group, and
`--json` names every memory in it.

One memory store gives two layers. You say once what a memory is about, and
that decides which layers get it:

| Section | What it holds | `private` | `shared` |
|---|---|---|---|
| `machine` | How your computer and your tools work | yes | no |
| `access` | Your accounts and permissions | yes | no |
| `preference` | How you want work done | yes | no |
| `client` | Facts about one client | yes | no |
| `personal` | Personal and confidential facts | yes | no |
| `decision` | What was decided, and why | yes | yes |
| `project` | How your systems and projects work | yes | yes |
| `lesson` | What anyone can use again | yes | yes |

```console
$ mem retain "<the fact>" --about lesson
$ mem review --limit 20
$ mem verdict project 3f1c0a9be2d47781
$ mem verdict drop 90ab12cd34ef5678
$ mem export ~/my-kb
$ mem export ~/team-kb --audience shared
```

A shared page keeps the fact and hides the name. A client, an address, an
account number or a tenant id becomes a label such as `[client]`. The export
finds clients in the list of [your own terms](#your-own-terms), and it refuses
to run until you have one. The export cannot find a person, or a client that is
not in the list. Read the pages before you publish them.

A folder keeps its audience. A second export to the same folder uses it again,
and an export for the other audience is refused.

A verdict belongs to the text. When a memory changes, `mem review` lists it
again. Run the export again on the same folder to update it. It removes only
pages that an earlier export wrote.

`--all-projects` adds the memory folders of single projects.

A page that is more than 90 days old says so, and the index counts such pages.
An old fact can still be true, so the export keeps it.

### Give people a copy that you approved

The hourly job writes the shared folder again, so a review of today's pages
says nothing about the pages of tomorrow. Keep a second folder for the copy
that people read, and move only what you have read:

```console
$ diff -ru ~/loopgraph-approved ~/loopgraph-shared
$ rsync -a --delete --exclude .loopgraph-export.json \
    ~/loopgraph-shared/ ~/loopgraph-approved/
```

Read the output of `diff` before you run `rsync`. Publish the approved folder,
never the shared one.

## Recall scope

One store is reachable from every harness on the machine, and those harnesses
do not all run the same vendor's model.

So recall hides a sensitive memory by default. Set `LOOPGRAPH_MEM_SCOPE=full`
to see them. The important part is that a search never pretends the hidden
ones do not exist. It counts them and says so:

```console
$ mem recall "who owns that subscription"
__withheld__  (model)
  3 more memories matched, but they name a client, a host or a credential,
  and this tool is not set up to see those. To include them, run the search
  again with --scope full, or run it from a tool you trust with that detail.
```

An empty result would read as "nothing is known", which is a different and
much worse answer.

The shipped classifier knows only patterns that identify anyone's private work:
IP addresses, emails, AWS ARNs and account ids, credential material, in-cluster
DNS, private URLs.

What it deliberately does **not** ship is a list of employers, clients or
clusters. Those differ per operator, and a list of them committed to a public
repository is the leak it was written to prevent.

## Your own terms

Yours go in `~/.loopgraph/sensitive.toml`, which loopgraph reads at
classification time and never writes to. Override the location with
`LOOPGRAPH_SENSITIVE_CONFIG`.

```toml
# Literal terms, matched case-insensitively on word boundaries.
terms = ["acme", "acme-console", "orion"]
terms_why = "an internal system or client name"

# Regexes, for shapes a word list cannot express.
[[pattern]]
regex = '\b(?:ACME|GLBX)[-_][A-Z0-9-]{2,}\b'
why = "a client host or tenant code"
```

Note that this is an explicit term list rather than a rule like "any three
capitals." A classifier that fires on `AWS`, `SQL` and `CPU` marks everything,
and one that marks everything teaches its operator to run `--scope full` by
reflex. That is worse than having no classifier at all.

Edit the file and the change takes effect immediately. There is no restart,
because a term added after a leak scare should not have to wait for one.

A config that cannot be parsed prints to stderr and is skipped. It is never
silently ignored — a redactor that quietly stops redacting looks exactly like
one with nothing to redact.

### Keep the names out of a public repository

`tools/private_guard.py` reads the same file and refuses a commit or a push
that carries a name from it. Here a config that cannot be parsed refuses the
commit. A `[publish]` table takes the names that matter only there, such as
your employer or a colleague. It does not change how a memory is labelled.

```toml
[publish]
terms = ["initech", "pat lee"]

[[publish.pattern]]
regex = '\b10(?:\.\d{1,3}){3}\b'
why = "an internal address"
```

In a clone of loopgraph, `git config core.hooksPath "$PWD/.githooks"` turns the
check on. For another repository, copy `.githooks/` and
`tools/private_guard.py` into it. The push hook reads every new object, so it
also stops a commit made with `--no-verify`.
