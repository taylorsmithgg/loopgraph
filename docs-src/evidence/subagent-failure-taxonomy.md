---
title: Subagent failure taxonomy
description: The five ways parallel agents fail, and which mechanism answers each one.
---

# Subagent failure taxonomy

One long session, classified by hand. It dispatched 35 agents that left a
completion record. The counts are from that session. The examples are invented.

| lifetime | agents |
|---|---|
| > 24 h | 5 |
| 1–4 h | 20 |
| < 1 h | 10 |

An agent that ran for days was mostly outstanding across a suspension, not
computing. The effect is the same: its premises are days old on return.

## A. Expired conclusions from long-outstanding agents

Four instances, all among the five agents that ran for more than a day.

An agent plans the removal of a module. While it runs, someone else removes the
module. The plan is correct for the day the agent started and useless on the
day it returns.

**Mechanism:** the agent's picture of the repository is correct at dispatch and
decays while `main` moves. The failure happens at return time.

**What contained it:** two of the four agents noticed and declined to ship.
The other two did not, and nothing in the system stopped them.

## B. Duplicate artifacts shipped

One instance.

Two agents had looked at the same request and refused it, because the rule
already existed under another vendor's prefix. A third agent could not see the
refusals and shipped the rule again: `azure_late_login` beside
`entra_late_login`.

**Caught by:** review on return. No automated guard existed.

## C. Namespace collisions between parallel agents

Two instances.

Two agents each add a migration and each pick the next free number. The file
names differ, so git reports no conflict, and the order in which the
migrations run is now undefined.

**Mechanism:** nothing reserves an identifier.

## D. Kills that lose in-flight work

Four instances: a usage limit that stopped every agent at once, a spawn limit,
background tasks with no completion record, and an agent that died in the
middle of a merge.

**Mechanism:** nothing records what an agent finished before it died, so the
replacement starts from zero.

## E. Rediscovered facts

At least three instances. The clearest: `glab mr merge` printed success while
the merge request stayed open.

**Mechanism:** a fact learned the hard way stays in the context of one session
and does not reach the agents it dispatches.

## Redundancy that worked

Three agents hit the same existing bug. Two declined to claim it and one fixed
it. Another agent reached the shipped design from scratch, which is a real
check on that design. A mechanism that removes all overlap also removes this.

## What each category needs

| category | instances | mechanism | caught by, before loopgraph |
|---|---|---|---|
| A. Expired conclusions | 4 | premises decay while an agent is outstanding | agent honesty, 2 of 4 |
| B. Duplicate artifacts | 1 | a sibling's conclusion is unreachable | review |
| C. Namespace collisions | 2 | no identifier reservation | luck, then a manual renumber |
| D. Kills losing in-flight work | 4 | no completion record before death | nothing |
| E. Rediscovered facts | 3+ | session context does not reach agents | repetition |

The dominant failure is A, and its root cause is agent lifetime. A bound on
lifetime addresses A directly and shrinks the window for C and D.

The criteria model alone addresses none of these. It gates the end of a session
on goal completion, and every failure here is an agent that returns too late or
collides. [Coordination](../coordination.md) is the answer to that.
