"""Held-out recall, as a guard rather than a one-off measurement.

The number this locks in was itself produced by catching a bad measurement:
the alias table was tuned against tools/recall_eval.py and then scored 12/12
on it, which is training on the test set. tools/recall_eval_holdout.py exists
because that number meant nothing, and this file exists because a measurement
nobody re-runs decays into a claim.

Floors, not exact values. A change that improves ranking should pass without
anyone editing the test; only a regression fails. And it skips rather than
fails when the corpus or its questions are not on this machine -- a guard that
goes red for everyone who is not the author gets deleted, and then guards
nothing. The questions, the baseline date, the size and the floors are in
~/.loopgraph/recall_eval.toml, because they describe one private corpus. The
numbers in the comments are the author's.

The measurement is taken against a fixed-size slice of the corpus, not the
whole of it. Measured against the live corpus these floors decayed on their
own: the corpus grew from 214 memories to 711, so the same twenty questions
were competing against 3.3x the documents for the same five slots, and
recall@1 halved from 10 to 5 without a line of ranking code changing. A
number that falls because the corpus grew is not a regression, and a guard
that reports one is a guard that gets re-baselined every few weeks until
nobody believes it. Pinning the size is what makes the floors comparable
from one month to the next.
"""
import hashlib
import importlib.util
import os
import sqlite3
import tempfile

import pytest

from loopgraph import memory

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _holdout():
    path = os.path.join(ROOT, "tools", "recall_eval_holdout.py")
    spec = importlib.util.spec_from_file_location("holdout", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


HOLDOUT = _holdout().CONF

# The corpus every measurement below runs against: every memory created on or
# before the day the floors were recorded. One predicate, nothing else -- no
# sampling and no separate union of the target memories, because on this
# machine the cut already lands on exactly the original corpus. 214 memories,
# all 29 rows the twenty cases target, 185 distractors. So this is not a
# sample of what the floors were measured against, it is that corpus.
#
# An earlier version sampled by a stable hash of the id, which is not stable
# over a growing population: a newly retained memory whose hash sorted early
# entered the set and evicted one, so the composition churned as the corpus
# grew and the floors drifted again on a longer period. The date cut removes
# growth from the selection instead of slowing it down. The set now changes
# only when a memory inside it is forgotten, and then the size assert fails
# loudly rather than the denominator changing in silence.
BASELINE_DATE = HOLDOUT.get("baseline_date", "")
PINNED_SIZE = HOLDOUT.get("pinned_size")

# Measured 2026-08-17 with first-line weighting, a length penalty, and
# mutual/degree-capped autolinking. Raise these when a change earns it; never
# lower them silently. @1 went 9 -> 10 by REMOVING links, which is why the
# graph is guarded by this number and not by how connected it looks.
#
# Re-measured 2026-09-02 on the date-cut corpus: @1 10, @5 16, both equal to
# the values recorded above. That equality is the check on the reconstruction
# -- the live corpus had grown to 711 by then and read @1 5, @5 15, and it
# was dilution rather than any ranking change that moved it. No margin under
# the measured value: margin absorbs drift, and the date cut leaves none to
# absorb, so a floor a point low would just hide the next real regression.
FLOOR_AT5 = HOLDOUT.get("floor_at5")
FLOOR_AT1 = HOLDOUT.get("floor_at1")
CASES = HOLDOUT["cases"]


def _corpus_present() -> bool:
    if not CASES:
        return False
    try:
        conn = memory.open_memory()
        n = conn.execute(
            "SELECT count(*) FROM nodes WHERE type='memory'").fetchone()[0]
        return n >= 100
    except Exception:
        return False


needs_corpus = pytest.mark.skipif(
    not _corpus_present(),
    reason="needs a memory corpus and its questions; nothing to measure without them")


def _cache_key(rows: list[tuple]) -> str:
    """What the built database is a function of.

    The corpus contents, and every module in the package. Keying on the
    corpus alone would let a cached index built by the previous autolink
    survive a change to autolink, and autolink is part of what these floors
    measure -- @1 went 9 to 10 by removing links. A stale hit would report
    the old code's number as the new code's.

    Every module rather than memory.py alone: autolink reaches `link` in
    graph.py and the delta and meta writes in db.py, so a mutual or degree
    cap changed there would build a different graph behind an unchanged key.
    Hashing the whole package costs a few milliseconds and needs no judgement
    about which file the ranking really depends on.
    """
    h = hashlib.sha256(BASELINE_DATE.encode())
    for mid, statement, created, kind, tags in rows:
        h.update(f"\0{mid}\0{statement}\0{created}\0{kind}\0{tags}".encode())
    pkg = os.path.dirname(memory.__file__)
    for name in sorted(os.listdir(pkg)):
        if name.endswith(".py"):
            h.update(open(os.path.join(pkg, name), "rb").read())
    return h.hexdigest()[:16]


def _pinned_corpus():
    """The baseline corpus, rebuilt in a scratch database.

    Selection is one predicate -- created_at on or before the baseline -- so
    growth cannot touch it: a memory retained afterwards never enters, and
    the set changes only when one inside it is forgotten. Returns the
    connection, its size and the ids present, so callers can fail on a
    shortfall rather than measure a quietly different denominator.

    `ORDER BY created_at, id` is there to make the build deterministic, not
    to make it faithful: date order and hash order build 101 and 104 edges
    and both score @1 10, @5 16, so the ordering does not affect what these
    floors measure.

    Building costs about forty seconds either way, from 214 retains each
    autolinking against the rows already inserted. Why these 214 cost four
    times what a same-sized sample drawn across the whole corpus did was not
    investigated, because the cache below made it moot: 40s once per change
    to the corpus or the package, 0.3s after.
    """
    live = memory.open_memory()
    rows = []
    for r in live.execute(
            "SELECT id, statement, created_at FROM nodes WHERE type='memory' "
            "AND substr(created_at, 1, 10) <= ? ORDER BY created_at, id",
            (BASELINE_DATE,)):
        meta = memory.mem_meta(live, r["id"])
        rows.append((r["id"], r["statement"], r["created_at"],
                     meta.get("kind", "world"), tuple(meta.get("tags", []))))
    ids = {r[0] for r in rows}

    path = os.path.join(tempfile.gettempdir(),
                        f"loopgraph-pinned-{_cache_key(rows)}.db")
    if os.path.exists(path):
        return memory.open_memory(path), len(rows), ids

    # One file per builder. Two suite runs at once shared one `.building`
    # path, and each wrote into the other's database: a disk I/O error in one
    # run, and in another a cache of zero memories.
    building = f"{path}.building.{os.getpid()}"
    if os.path.exists(building):
        os.remove(building)
    conn = memory.open_memory(building)
    for mid, statement, created, kind, tags in rows:
        memory.retain(conn, statement, kind=kind, tags=tags, id=mid,
                      created_at=created)
    # The rows live in the write-ahead log until a checkpoint, and the rename
    # moves the main file only. Seen 2026-11-12: a build was renamed with its
    # rows still in the log, the cache held zero memories, and every later run
    # scored 0/20 in 0.2 s. Fold the log in, then count what the file holds.
    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    conn.close()
    check = sqlite3.connect(f"file:{building}?mode=ro&immutable=1", uri=True)
    built = check.execute(
        "SELECT count(*) FROM nodes WHERE type='memory'").fetchone()[0]
    check.close()
    assert built == len(rows), (
        f"pinned corpus built {built} of {len(rows)} memories; not caching it")
    # Rename only once it is complete: an interrupted build must not be
    # picked up as a cache hit and measured as if it were the whole corpus.
    os.replace(building, path)
    return memory.open_memory(path), len(rows), ids


@pytest.fixture(scope="module")
def pinned():
    if not _corpus_present():
        pytest.skip("needs a memory corpus and its questions")
    return _pinned_corpus()


def _score(conn, cases) -> tuple[int, int]:
    at1 = at5 = 0
    for question, needles in cases:
        ids = [h["id"] for h in memory.recall(conn, question, k=5, scope="full")]
        pos = next((i for i, x in enumerate(ids, 1)
                    if any(w in x.lower() for w in needles)), None)
        at1 += pos == 1
        at5 += bool(pos and pos <= 5)
    return at1, at5


@needs_corpus
def test_the_pinned_corpus_is_the_one_the_floors_were_measured_on(pinned):
    """A smaller corpus is an easier task, so a forgotten baseline memory has
    to fail here rather than quietly flatter the floors.

    Exact equality, not a floor, and that is a decision with a cost: one
    `mem forget` of a pre-baseline memory reds this until someone updates
    pinned_size and re-measures. A floor would let the corpus shrink quietly
    instead, and a shrinking distractor pool makes every case easier, so the
    floors would keep passing while meaning less each time -- which is the
    drift this whole file was rewritten to stop. Rare event, loud failure,
    and the message says what to do.
    """
    _, size, ids = pinned
    assert size == PINNED_SIZE, (
        f"the baseline corpus rebuilt to {size} memories, not {PINNED_SIZE}. "
        "A pre-baseline memory has been forgotten, so the floors below no "
        f"longer compare with the recorded ones. Set pinned_size to {size}, "
        "re-measure both floors on the new corpus, and record the reading "
        "and the date next to them -- a smaller corpus is an easier task, so "
        "the new numbers are not comparable with the old and must not be "
        "copied across.")
    uncovered = []
    for question, needles in CASES:
        if not any(w in i.lower() for i in ids for w in needles):
            uncovered.append(question)
    assert uncovered == [], (
        "no memory in the baseline corpus answers these, so they measure "
        f"nothing: {uncovered}")


@needs_corpus
def test_holdout_recall_has_not_regressed(pinned):
    conn, _, _ = pinned
    at1, at5 = _score(conn, CASES)
    # Both numbers in both messages. With one assert per floor the second
    # never speaks until the first passes, and @1 sat at 5 against a floor of
    # 10 for weeks behind an @5 failure that read as the whole story.
    reading = f"@1 {at1}/{len(CASES)} (floor {FLOOR_AT1}), " \
              f"@5 {at5}/{len(CASES)} (floor {FLOOR_AT5})"
    assert at5 >= FLOOR_AT5, f"held-out recall@5 regressed: {reading}"
    assert at1 >= FLOOR_AT1, f"held-out recall@1 regressed: {reading}"


@needs_corpus
def test_the_tuned_eval_is_still_labelled_as_contaminated():
    """It stays in the repo because it is a useful regression signal, and it
    stays labelled because someone will otherwise quote its number again."""
    path = os.path.join(ROOT, "tools", "recall_eval.py")
    head = open(path, encoding="utf-8").read(1200).lower()
    assert "contaminated" in head or "training on the test set" in head


@needs_corpus
def test_safe_scope_still_returns_something_for_every_question(pinned):
    """Half this corpus is withheld from harnesses not trusted with client
    content, which is inherent to the content. Returning NOTHING at all would
    be a different failure, and is the one worth guarding."""
    conn, _, _ = pinned
    empty = [q for q, _ in CASES
             if not memory.recall(conn, q, k=5, scope="safe")]
    assert empty == [], f"safe scope returned nothing for: {empty}"
