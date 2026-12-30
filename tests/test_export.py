"""The export: what reaches a page, what must not, and what it may delete."""

import json
import os
import re
from urllib.parse import unquote

import pytest

from loopgraph import export
from loopgraph.cli import main
from loopgraph.memory import open_memory, relate, retain, supersede, write_markdown


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("LOOPGRAPH_MEMORY_DB", str(tmp_path / "memory.db"))
    monkeypatch.setenv("LOOPGRAPH_EXPORT_VERDICTS", str(tmp_path / "v.jsonl"))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    conn = open_memory()
    corpus = str(tmp_path / "corpus")

    class Store:
        out = str(tmp_path / "kb")

        def __init__(self):
            self.conn, self.corpus = conn, corpus

        def add(self, text, mid, verdict="lesson", replaces=None, tags=()):
            if replaces:
                supersede(conn, replaces, text, id=mid)
            else:
                retain(conn, text, id=mid)
            write_markdown(corpus, mid, text, "world", tags=tags)
            if verdict:
                export.record_verdicts(
                    verdict, [m for m in export.collect(corpus) if m.id == mid])

        def run(self, *args):
            return main(["mem", "--corpus", corpus, *args])

        def pages(self):
            return sorted(os.listdir(os.path.join(self.out, "pages")))

        def everything(self):
            return "".join(open(os.path.join(d, f), encoding="utf-8").read()
                           for d, _, fs in os.walk(self.out) for f in fs)

        def broken_links(self):
            return [(f, link) for d, _, fs in os.walk(self.out)
                    for f in fs if f.endswith(".md")
                    for link in re.findall(r"\]\(([^)]+)\)",
                                           open(os.path.join(d, f)).read())
                    if not os.path.exists(os.path.join(d, unquote(link)))]

    return Store()


@pytest.fixture
def clients(tmp_path, monkeypatch):
    conf = tmp_path / "s.toml"
    conf.write_text('terms = ["acme", "globex"]\nterms_why = "a client"\n')
    monkeypatch.setenv("LOOPGRAPH_SENSITIVE_CONFIG", str(conf))


def test_each_reason_keeps_a_memory_out(store, capsys):
    store.add("nginx resolves a proxy_pass host once, at config load", "nginx")
    store.add("the region is us-east-1", "region-old")
    store.add("the region is us-east-2", "region", replaces="region-old")
    store.add("SUPERSEDED by another note", "retired")
    store.add("nginx resolves a proxy_pass host once, at config load", "nginx-copy")
    store.add("the volume shrink finished on Monday", "shrink", verdict="drop")
    store.add("nobody has read this one", "unread", verdict=None)
    store.add("log in with password: hunter2hunter2", "leak")
    assert store.run("export", store.out, "--json") == 0
    got = json.loads(capsys.readouterr().out)
    assert got["kept"] == ["nginx", "region"]
    assert got["left_out"] == {
        "superseded": ["region-old", "retired"], "duplicate": ["nginx-copy"],
        "not relevant": ["shrink"], "not reviewed": ["unread"],
        "credential": ["leak"]}
    assert store.pages() == ["nginx.md", "region.md"]
    assert "hunter2" not in store.everything()


def test_an_edited_memory_needs_a_new_verdict(store, capsys):
    store.add("the limit is 30 seconds", "limit")
    write_markdown(store.corpus, "limit", "the limit is 60 seconds", "world")
    assert store.run("export", store.out, "--dry-run") == 0
    assert "not reviewed: 1" in capsys.readouterr().out
    assert not os.path.exists(store.out)


def test_shared_refuses_without_a_list_of_clients(store, capsys):
    store.add("nginx resolves a host once", "nginx")
    assert store.run("export", store.out, "--audience", "shared") == 2
    assert "client names" in capsys.readouterr().err
    assert not os.path.exists(store.out)


def test_shared_keeps_the_fact_and_hides_the_name(store, clients):
    store.add("the cutover needs two steps", "acme-cutover")
    store.add("read [[acme-cutover]] before the Acme cutover", "pointer")
    for i in range(3):
        store.add(f"tagged {i}", f"tagged{i}", tags=["acme_prod"])
    store.add("the host is 192.0.2.10", "host")
    store.add("seen at acme, globex/Acme and in acme_prod", "several")
    assert store.run("export", store.out, "--audience", "shared") == 0
    text = store.everything()
    assert not re.search("acme|globex|192.0.2.10", text, re.I)
    assert "the host is [IP address]" in text
    assert "seen at [client] and in [client]_prod" in text
    assert ("read [the cutover needs two steps](client-cutover.md) before the "
            "[client] cutover") in text
    assert store.broken_links() == []


@pytest.mark.parametrize("address", [
    "192.0.2.0/24", "2001:db8:b29:3504::/64", "2001:db8::1", "2001:db8:1::a:b",
    "2001:db8:0:1:2:3:4:5", "fe80::1ff:fe23:4567:890a", "ip-192-0-2-10"])
def test_shared_hides_an_address_with_its_range(store, clients, address):
    store.add(f"egress is `{address}` for all", "egress")
    assert store.run("export", store.out, "--audience", "shared") == 0
    assert "egress is `[IP address]` for all" in store.everything()


@pytest.mark.parametrize("name", [
    "vpc-0123456789abcdef0", "nat-0123456789abcdef0", "i-01234567",
    "j-0123456789AB", "tail0123ab.ts.net", "host.tail0123ab.ts.net",
    "web-123.us-east-1.elb.amazonaws.com", "example.onmicrosoft.com",
    "internal-k8s-web-web-0123456789"])
def test_shared_hides_a_bare_infrastructure_name(store, clients, name):
    store.add(f"the connector is in `{name}` today", "infra")
    assert store.run("export", store.out, "--audience", "shared") == 0
    assert name not in store.everything()


@pytest.mark.parametrize("text", [
    "at 23:52:32 UTC", "thumbprint 11:A3:43:E8:58:19:E5:BD", "route ::/0",
    "call std::string", "EXPLAINABILITY of i-frames", "use sts.amazonaws.com"])
def test_shared_keeps_what_only_looks_like_an_address(store, clients, text):
    store.add(text, "plain")
    assert store.run("export", store.out, "--audience", "shared") == 0
    assert text in store.everything()


def test_only_shared_sections_reach_a_shared_export(store, clients):
    for section in export.SECTIONS:
        store.add(f"a fact about {section}", section, verdict=section)
    assert store.run("export", store.out, "--audience", "shared") == 0
    assert store.pages() == ["decision.md", "lesson.md", "project.md"]


def test_a_folder_keeps_its_audience(store, clients, tmp_path, capsys):
    store.add("alpha", "alpha")
    store.add("my sign-in", "sign-in", verdict="access")
    assert store.run("export", store.out, "--audience", "shared") == 0
    assert store.run("export", store.out) == 0
    assert store.run("export", store.out, "--audience", "private") == 2
    assert "holds a shared export" in capsys.readouterr().err
    assert store.pages() == ["alpha.md"]
    store.out = str(tmp_path / "mine")
    assert store.run("export", store.out) == 0
    assert store.run("export", store.out, "--audience", "shared") == 2
    assert store.pages() == ["alpha.md", "sign-in.md"]


def test_the_writer_can_say_what_a_memory_is_about(store, capsys):
    assert store.run("retain", "a labelled fact", "--about", "lesson") == 0
    assert "mem verdict" not in capsys.readouterr().err
    assert store.run("retain", "a fact without a label") == 0
    key = capsys.readouterr().err.split()[-1]
    store.run("export", store.out)
    assert len(store.pages()) == 1
    assert store.run("verdict", "machine", key) == 0
    store.run("export", store.out)
    assert len(store.pages()) == 2


def test_a_verdict_from_before_the_sections_asks_for_a_review(store, capsys):
    store.add("alpha", "alpha", verdict="keep")
    assert store.run("export", store.out, "--dry-run") == 0
    assert "not reviewed: 1" in capsys.readouterr().out


def test_links_resolve_or_become_text(store):
    store.add("alpha", "alpha")
    store.add("gone", "gone", verdict="drop")
    store.add("see [[Alpha]] and [[gone]]; test with [[ -f x ]]", "beta")
    relate(store.conn, "alpha", "beta")
    store.run("export", store.out)
    beta = open(os.path.join(store.out, "pages", "beta.md")).read()
    assert "see [alpha](alpha.md) and gone; test with [[ -f x ]]" in beta
    alpha = open(os.path.join(store.out, "pages", "alpha.md")).read()
    assert "(beta.md)" in alpha.split("## Related")[1]


def test_every_link_in_the_output_has_a_target(store):
    for i in range(6):
        store.add(f"fact {i} about [the] cache", f"c{i}", tags=["cache layer/x"])
    store.add("an odd one", "odd", verdict="machine")
    store.run("export", store.out)
    assert store.broken_links() == []


def test_an_old_page_says_that_it_is_old(store):
    store.add("The old port is 9200.", "old-port")
    store.add("The new port is 9300.", "new-port")
    path = os.path.join(store.corpus, "old-port.md")
    text = open(path).read()
    open(path, "w").write(re.sub(r"created: \S+", "created: 2020-01-01", text))
    assert store.run("export", store.out) == 0
    old, new = (open(os.path.join(store.out, "pages", f)).read()
                for f in ("old-port.md", "new-port.md"))
    assert "More than 90 days old" in old and "days old" not in new
    assert "1 of them" in open(os.path.join(store.out, "index.md")).read()


def test_a_title_keeps_what_follows_a_colon(store):
    store.add("CORRECTION: the limit (incl. 5 retries) is 60 seconds. It was 30.", "c")
    store.run("export", store.out)
    page = open(os.path.join(store.out, "pages", "c.md")).read()
    assert page.startswith(
        "# CORRECTION: the limit (incl. 5 retries) is 60 seconds\n")


def test_a_title_shows_the_quotes_of_a_written_description(store):
    store.add("Look for exit 137.", "oom")
    with open(os.path.join(store.corpus, "oom.md"), "w") as fh:
        fh.write('---\ndescription: "A \\"killed\\" job ran out of memory"\n'
                 "---\nLook for exit 137.\n")
    store.run("export", store.out)
    page = open(os.path.join(store.out, "pages", "oom.md")).read()
    assert page.startswith('# A "killed" job ran out of memory\n')


def test_an_untagged_memory_borrows_a_common_tag_from_its_name(store):
    for i in range(4):
        store.add(f"fact {i}", f"c{i}", tags=["daily-reports"])
    store.add("no tags here", "project_daily_reports_deploy")
    store.add("part of a word is not a match", "daily-reportsx")
    store.run("export", store.out)
    assert sorted(os.listdir(os.path.join(store.out, "topics"))) == [
        "lesson-daily-reports.md", "lesson-other.md"]
    other = open(os.path.join(store.out, "topics", "lesson-other.md")).read()
    assert other.count("\n- ") == 1 and "daily-reportsx" in other


def test_a_rerun_removes_its_own_pages_and_nothing_else(store, capsys):
    store.add("alpha", "alpha")
    store.add("beta", "beta")
    store.run("export", store.out)
    mine = os.path.join(store.out, "pages", "my-note.md")
    open(mine, "w").write("mine")
    key = next(m.key for m in export.collect(store.corpus) if m.id == "beta")
    assert store.run("verdict", "drop", key) == 0
    capsys.readouterr()
    store.run("export", store.out)
    assert "removed 1 old" in capsys.readouterr().out
    assert store.pages() == ["alpha.md", "my-note.md"]
    store.run("export", store.out)
    assert "Wrote 0 new" in capsys.readouterr().out


def test_a_folder_that_is_not_an_export_is_refused(store, capsys):
    store.add("alpha", "alpha")
    before = sorted(os.listdir(store.corpus))
    assert store.run("export", store.corpus) == 2
    assert "not empty" in capsys.readouterr().err
    assert sorted(os.listdir(store.corpus)) == before


def test_two_folders_can_use_one_name(store, tmp_path):
    store.add("alpha from the main corpus", "alpha")
    other = tmp_path / "home/.claude/projects/p/memory"
    write_markdown(str(other), "alpha", "alpha from a project", "world")
    write_markdown(str(other), "copy", "alpha from the main corpus", "world")
    export.record_verdicts("lesson", export.collect(str(other)))
    assert store.run("export", store.out, "--all-projects") == 0
    assert store.pages() == ["alpha-2.md", "alpha.md"]


def test_a_verdict_for_an_unknown_key_records_nothing(store, capsys):
    store.add("alpha", "alpha", verdict=None)
    key = export.collect(store.corpus)[0].key
    assert store.run("verdict", "lesson", key, "feedfeedfeedfeed") == 2
    assert "Nothing was recorded" in capsys.readouterr().err
    assert export.load_verdicts() == {}
