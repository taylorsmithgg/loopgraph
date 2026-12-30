"""Turn the memory corpus into a knowledge base a person can read.

Four stages, in this order, and every memory leaves at exactly one of them:

    collect   read the corpus, and the per-project folders on request
    withhold  anything carrying a credential value; for a shared audience,
              every section that is only for its owner as well
    refine    superseded, duplicate, and reviewed-as-not-worth-a-page
    write     one page per memory, one page per topic, one index

A verdict names the section a page belongs to, and the section decides who can
have the page. So one review serves every audience, and nobody decides twice.

A shared page keeps the fact and loses the name: a client, a host or an account
becomes a label. Leaving out every page that names one was measured first, and
it removed 348 of 668 pages, most of them general facts that gave one client as
their example. What is about one client has its own section, which never leaves.

Relevance is a recorded verdict, not a pattern. A lexical rule for "this is a
one-off status record" was tried first and measured on 70 hand-labelled
memories it had not been tuned on: 16 of the 30 it flagged were right. "Fixed
2026-09-30" opens a status note and a durable root cause equally often. So the
agent in the session reads each memory once, as it does for `retain`, and the
verdict is keyed on the text: an edited memory asks to be read again, and an
unchanged one never does. A memory nobody has read is left out and counted.
"""

from __future__ import annotations

import glob
import hashlib
import json
import os
import re
import sqlite3
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from urllib.parse import quote

from . import memory
from .db import utcnow

AUDIENCES = ("private", "shared")
# name -> (heading, whether other people get it). In index order.
SECTIONS = {
    "machine": ("How my machine works", False),
    "access": ("My accounts and permissions", False),
    "preference": ("How I want work done", False),
    "decision": ("Decisions and their reasons", True),
    "project": ("How our systems work", True),
    "lesson": ("Lessons that anyone can use", True),
    "client": ("Facts about one client", False),
    "personal": ("Personal and confidential", False),
}
VERDICTS = (*SECTIONS, "drop")
MARKER = ".loopgraph-export.json"
# A topic page with two entries is an index of an index.
MIN_TOPIC = 5
# A page older than this says so. It names no age, so a page changes once.
OLD_DAYS = 90
_RETIRED = re.compile(r"\W*superseded\b", re.I)


@dataclass
class Memory:
    id: str
    body: str
    raw: str
    description: str
    created: str
    tags: list[str]
    main: bool                      # from the corpus the index covers
    key: str = field(init=False)
    section: str = field(init=False, default="")    # set by `triage`

    def __post_init__(self) -> None:
        self.key = hashlib.sha256(self.body.encode()).hexdigest()[:16]


def verdicts_path() -> str:
    return os.environ.get("LOOPGRAPH_EXPORT_VERDICTS") or os.path.join(
        os.path.expanduser("~"), ".loopgraph", "export-verdicts.jsonl")


def project_folders() -> list[str]:
    """Every per-project memory folder Claude Code keeps on this machine."""
    return sorted(glob.glob(os.path.join(
        os.path.expanduser("~"), ".claude", "projects", "*", "memory")))


def _read(path: str, main: bool) -> Memory:
    with open(path, encoding="utf-8", errors="replace") as fh:
        raw = fh.read()
    meta, body = {}, raw
    m = memory.FRONTMATTER.match(raw)
    if m:
        body = raw[m.end():]
        for line in m.group(1).splitlines():
            k, sep, v = line.partition(":")
            if sep:
                meta.setdefault(k.strip(),
                                v.strip().strip('"').replace('\\"', '"'))
    created = meta.get("created") or meta.get("modified") or datetime.fromtimestamp(
        os.path.getmtime(path), timezone.utc).isoformat()
    return Memory(
        id=os.path.splitext(os.path.basename(path))[0], body=body.strip(),
        raw=raw, description=meta.get("description", ""), created=created[:10],
        tags=[t.strip().lower() for t in meta.get("tags", "").split(",")
              if t.strip()], main=main)


def collect(corpus: str, extra: list[str] = ()) -> list[Memory]:
    """The corpus first, so its copy wins when a project folder repeats it."""
    out = []
    main = os.path.realpath(corpus)
    folders = [main] + [d for d in map(os.path.realpath, extra) if d != main]
    for d in dict.fromkeys(folders):
        # By name without the suffix, so `x` comes before its copy `x-2`.
        for path in sorted(glob.glob(os.path.join(glob.escape(d), "*.md")),
                           key=lambda p: p[:-3]):
            if os.path.basename(path) != "MEMORY.md":
                out.append(_read(path, d == main))
    return out


def load_verdicts(path: str | None = None) -> dict[str, str]:
    """key -> verdict. The last line for a key wins, so a change is an append."""
    try:
        with open(path or verdicts_path(), encoding="utf-8") as fh:
            rows = [json.loads(line) for line in fh if line.strip()]
    except FileNotFoundError:
        return {}
    return {r["key"]: r["verdict"] for r in rows}


def record_verdicts(verdict: str, memories: list[Memory],
                    path: str | None = None) -> None:
    path = path or verdicts_path()
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    now = utcnow()
    with open(path, "a", encoding="utf-8") as fh:
        fh.write("".join(json.dumps({"key": m.key, "id": m.id,
                                     "verdict": verdict, "ts": now}) + "\n"
                         for m in memories))


def mask(text: str) -> str:
    """Put a label where the text names a client, a host or an account.

    Looks twice, the second time with slugs opened up: a client in
    `acme-tenant-cutover` is not on a word boundary, and page names, tags and
    links are all slugs. Both passes have the same offsets. A list of clients
    becomes one label: how many there are is a fact about them too.

    The engagement pattern finds a sentence and not a name, so it has nothing
    to replace.
    """
    text = text.replace(os.path.expanduser("~"), "~")
    opened = re.sub(r"[-_]", " ", text)
    found = sorted((*hit.span(), why) for pattern, why in
                   memory.IDENTITY_PATTERNS + memory.load_sensitive_patterns()
                   if why != "a named client engagement"
                   for t in (text, opened) for hit in re.finditer(pattern, t))
    out, end, last = [], 0, None
    for start, stop, why in found:
        if start >= end:
            gap = text[end:start]
            if why != last or not re.fullmatch(r"[ ,/]*", gap):
                out += [gap, "[", re.sub(r"^an? ", "", why), "]"]
            last = why
        end = max(end, stop)
    return "".join(out) + text[end:]


def triage(conn: sqlite3.Connection, memories: list[Memory],
           audience: str = "private", verdicts: dict[str, str] | None = None,
           ) -> tuple[list[Memory], dict[str, list[Memory]]]:
    """Split into what gets a page and what does not, by reason."""
    if audience not in AUDIENCES:
        raise ValueError(f"audience must be one of {AUDIENCES}")
    shared = audience == "shared"
    if shared and not memory.load_sensitive_patterns():
        raise ValueError(
            "a shared export needs your list of client names first. Without "
            f"it nothing here can recognise one. Add them to "
            f"{memory.sensitive_config_path()}")
    if not conn.execute("SELECT 1 FROM nodes WHERE type='memory'").fetchone():
        raise ValueError("the search index is empty, and it holds the record "
                         "of which memories were replaced. Run: mem reindex")
    verdicts = load_verdicts() if verdicts is None else verdicts
    replaced = {r["dst"] for r in conn.execute(
        "SELECT dst FROM edges WHERE rel_type = 'supersedes'")}

    kept, out, seen = [], defaultdict(list), set()
    for m in memories:
        if memory.sensitivity(m.raw):
            reason = "credential"
        elif (m.main and m.id in replaced) or _RETIRED.match(m.body):
            reason = "superseded"
        elif m.key in seen:
            reason = "duplicate"
        elif verdicts.get(m.key) not in VERDICTS:
            reason = "not reviewed"
        elif verdicts[m.key] == "drop":
            reason = "not relevant"
        elif shared and not SECTIONS[verdicts[m.key]][1]:
            reason = "private section"
        else:
            reason = ""
            m.section = verdicts[m.key]
        seen.add(m.key)
        if reason:
            out[reason].append(m)
        else:
            kept.append(m)
    return kept, dict(out)


# --- write -------------------------------------------------------------------

def _title(m: Memory) -> str:
    """A written description if there is one. `retain` fills that field with
    the cut-off first line, and then the first sentence says it better."""
    text = m.description
    if not text or " ".join(m.body.split()).startswith(
            " ".join(text.split())[:60]):
        text = re.split(r"(?<=[\w)'\"`])\. (?=\W*[A-Z])|\n", m.body, maxsplit=1)[0]
    text = re.sub(r"[*`#\[\]]|^\W+", "", text).strip().rstrip(".")
    if len(text) > 110:
        text = text[:110].rsplit(" ", 1)[0] + "…"
    return text or m.id


def _file(name: str) -> str:
    return re.sub(r"[^\w.-]+", "-", re.sub(r"[\[\]]", "", name)) + ".md"


def _topics(kept: list[Memory], mask) -> dict[str, list[Memory]]:
    """Each memory under its most widely shared tag, so topics stay few. Half
    the corpus has no tags, so a tag inside a memory's name counts as well.
    A tag that `mask` changes names somebody, so it is no topic."""
    def slug(text: str) -> str:
        return "-" + re.sub(r"[\W_]+", "-", text.lower()).strip("-") + "-"

    vocabulary = {t: slug(t) for t in {t for m in kept for t in m.tags}
                  if mask(t) == t}
    tags = [sorted((set(m.tags) & set(vocabulary))
                   | {t for t, s in vocabulary.items() if s in slug(m.id)})
            for m in kept]
    freq = Counter(t for ts in tags for t in ts)
    out = defaultdict(list)
    for m, ts in zip(kept, tags):
        best = max(ts, key=lambda t: freq[t], default="other")
        out[best if freq[best] >= MIN_TOPIC else "other"].append(m)
    small = [t for t, ms in out.items() if len(ms) < MIN_TOPIC and t != "other"]
    for t in small:
        out["other"] += out.pop(t)
    return dict(sorted(out.items(), key=lambda kv: (kv[0] == "other", kv[0])))


def render(conn: sqlite3.Connection, kept: list[Memory],
           known: set[str], audience: str = "private") -> dict[str, str]:
    """Relative path -> text. Plain relative links, so any viewer follows them.

    `known` is every memory collected. A link to one that has no page becomes
    plain text; `[[` that names no memory at all is shell syntax, left alone.
    """
    hide = mask if audience == "shared" else str
    pages, by_norm = {}, {}
    for m in kept:
        base, n = hide(m.id), 2
        name = _file(base)
        while name in pages:        # two folders can use one name
            name, n = _file(f"{base}-{n}"), n + 1
        pages[name] = m
        by_norm.setdefault(memory._norm(m.id), name)
    names = {id(m): name for name, m in pages.items()}
    known_norm = {memory._norm(k) for k in known}

    titles = {name: hide(_title(m)) for name, m in pages.items()}

    def to(name: str, base: str = "") -> str:
        return f"[{titles[name]}]({base}{quote(name)})"

    def relink(hit: re.Match) -> str:
        norm = memory._norm(hit.group(1))
        if norm in by_norm:
            return to(by_norm[norm])
        return hide(hit.group(1) if norm in known_norm else hit.group(0))

    def body(text: str) -> str:
        # Around the links, not through them: a hidden name in a link target
        # would leave a link to nowhere.
        out, end = [], 0
        for hit in memory.WIKILINK.finditer(text):
            out += [hide(text[end:hit.start()]), relink(hit)]
            end = hit.end()
        return "".join(out) + hide(text[end:])

    related = defaultdict(set)
    for r in conn.execute(
            "SELECT src, dst FROM edges WHERE rel_type = 'relates_to'"):
        a, b = (by_norm.get(memory._norm(r[k])) for k in ("src", "dst"))
        if a and b and a != b:
            related[a].add(b)
            related[b].add(a)

    oldest = (datetime.now(timezone.utc) - timedelta(days=OLD_DAYS)).date().isoformat()
    old = sum(m.created < oldest for m in kept)
    index = ["# Knowledge base", "", f"{len(kept)} pages."]
    if old:
        index[-1] += (f" {old} of them are more than {OLD_DAYS} days old, and "
                      "each one says so. Check such a fact before you use it.")
    files, topic_of = {}, {}
    for section, (heading, _) in SECTIONS.items():
        mine = [m for m in kept if m.section == section]
        if mine:
            index += ["", f"## {heading}", ""]
        for topic, ms in _topics(mine, hide).items():
            file = _file(f"{section}-{topic}")
            topic_of.update((id(m), (heading, topic, file)) for m in ms)
            index.append(f"- [{topic}](topics/{quote(file)}): {len(ms)}")
            rows = [f"- {to(names[id(m)], '../pages/')} ({m.created})" for m in
                    sorted(ms, key=lambda m: (m.created, m.id), reverse=True)]
            files[f"topics/{file}"] = "\n".join(
                [f"# {heading}: {topic}", "", *rows]) + "\n"
    files["index.md"] = "\n".join(index) + "\n"

    for name, m in pages.items():
        heading, topic, file = topic_of[id(m)]
        text = [f"# {titles[name]}", "",
                f"Recorded {m.created}. {heading}: "
                f"[{topic}](../topics/{quote(file)}).", ""]
        if m.created < oldest:
            text += [f"> More than {OLD_DAYS} days old, and possibly no longer "
                     "true. Check it before you use it.", ""]
        text.append(body(m.body))
        if related[name]:
            text += ["", "## Related", ""]
            text += [f"- {to(n)}" for n in sorted(related[name])]
        files[f"pages/{name}"] = "\n".join(text) + "\n"
    return files


def _marker(out: str) -> dict | None:
    try:
        with open(os.path.join(out, MARKER), encoding="utf-8") as fh:
            return json.load(fh)
    except FileNotFoundError:
        return None


def audience_of(out: str) -> str:
    """Who an earlier export wrote this folder for. A new folder is private."""
    return (_marker(out) or {}).get("audience", "private")


def write(out: str, files: dict[str, str], audience: str = "private") -> dict:
    """Write the pages, and remove the ones an earlier export left behind.

    Only names in the marker are ever removed, and a folder with content but
    no marker is refused: it belongs to somebody else. So is a folder for the
    other audience, because other people can already read a shared one.
    """
    marker = os.path.join(out, MARKER)
    earlier = _marker(out)
    if earlier is None and os.path.isdir(out) and os.listdir(out):
        raise ValueError(f"{out} is not empty and is not an earlier "
                         "export. Choose a new folder.")
    if earlier is not None and audience_of(out) != audience:
        raise ValueError(f"{out} holds a {audience_of(out)} export. Choose "
                         f"another folder for the {audience} one.")
    before = set(earlier["files"]) if earlier else set()
    for d in ("pages", "topics"):
        os.makedirs(os.path.join(out, d), exist_ok=True)
    # The marker covers old and new names before anything changes, so an
    # interrupted run leaves no page that the next one cannot account for.
    memory._write_atomic(marker, json.dumps(
        {"audience": audience, "files": sorted(before | set(files))}))
    changed = 0
    for rel, text in files.items():
        path = os.path.join(out, rel)
        try:
            with open(path, encoding="utf-8") as fh:
                if fh.read() == text:
                    continue
        except FileNotFoundError:
            pass
        memory._write_atomic(path, text)
        changed += 1
    removed = 0
    for rel in before - set(files):
        path = os.path.join(out, rel)
        if re.fullmatch(r"(?:pages|topics)/[^/]+\.md", rel) and os.path.exists(path):
            os.remove(path)
            removed += 1
    memory._write_atomic(marker, json.dumps(
        {"audience": audience, "files": sorted(files)}))
    return {"written": changed, "removed": removed}
