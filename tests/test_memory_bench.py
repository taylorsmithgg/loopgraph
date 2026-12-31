"""The parts that decide a result: the statistics, the seal and the counts."""
import json
import random
import shutil
import subprocess
from math import log, sqrt

import pytest

import memory_bench as mb


@pytest.mark.parametrize("b, c, p", [(0, 0, 1.0), (4, 0, .125), (6, 0, .03125), (9, 2, .0654296875), (5, 5, 1.0)])
def test_mcnemar_is_the_exact_binomial_test(b, c, p):
    assert mb.mcnemar(b, c) == pytest.approx(p)
    assert mb.mcnemar(c, b) == pytest.approx(p)


@pytest.mark.parametrize("b, c, n", [(1, 0, 43), (9, 2, 103), (3, 12, 200)])
def test_interval_ends_where_the_score_test_rejects(b, c, n):
    """Find the most probable rates for each limit by search, not by the formula."""
    for d in mb.interval(b, c, n, .05):
        low = max(0, -d)
        grid = [low + (1 - abs(d)) / 2 * k / 200000 for k in range(1, 200000)]
        q = max(grid, key=lambda q: b * log(q + d) + c * log(q) + (n - b - c) * log(1 - d - 2 * q))
        assert abs(b - c - n * d) / sqrt(n * (2 * q + d - d * d)) == pytest.approx(1.96, abs=5e-3)


def test_interval_covers_the_true_difference():
    rng, hits = random.Random(7), 0
    for _ in range(600):
        draws = [rng.random() for _ in range(100)]
        b, c = sum(u < .12 for u in draws), sum(.12 <= u < .15 for u in draws)
        lo, hi = mb.interval(b, c, 100, .05)
        hits += lo <= .09 <= hi
    assert .92 < hits / 600 < .98


@pytest.mark.parametrize("b, c, n, look, start", [
    (20, 2, 100, 1, "settled: the first"),
    (2, 20, 100, 1, "settled: the second"),
    (1, 1, 400, 1, "settled: equal"),
    (4, 0, 30, 1, "not settled"),
    (8, 1, 100, 1, "not settled"),
    (9, 1, 100, 1, "settled: the first"),
    (9, 1, 100, 2, "not settled"),
])
def test_verdict(b, c, n, look, start):
    assert mb.verdict(b, c, n, look, .05)[-1].startswith(start)


def test_all_looks_together_stay_below_five_percent():
    assert sum(mb.verdict(1, 1, 100, look, .05)[3] for look in range(1, 40)) <= .05


@pytest.mark.skipif(not shutil.which("sandbox-exec"), reason="macOS only")
def test_the_seal_hides_the_notes_until_a_setup_allows_them(tmp_path):
    notes, box = tmp_path / "notes", tmp_path / "box"
    notes.mkdir()
    box.mkdir()
    (notes / "a.md").write_text("fact")

    def read(allow):
        (box / "p.sb").write_text(mb.profile([notes], allow, box))
        return subprocess.run(["sandbox-exec", "-f", box / "p.sb", "cat", notes / "a.md"],
                              capture_output=True, text=True).stdout
    assert read([]) == ""
    assert read([notes]) == "fact"


def test_report_pairs_the_answers_by_question(tmp_path, capsys):
    rows = [("q1", "files", True), ("q1", "none", False), ("q2", "files", True),
            ("q2", "none", True), ("q3", "files", False)]
    grades = [{"blind": str(n), "id": q, "arm": a, "correct": ok, "agree": True}
              for n, (q, a, ok) in enumerate(rows)]
    (tmp_path / "grades.jsonl").write_text("\n".join(map(json.dumps, grades)))
    (tmp_path / "answers.jsonl").write_text("\n".join(json.dumps(g | {"usd": .1}) for g in grades))
    assert mb.main(["--work", str(tmp_path), "report", "files", "none"]) == 0
    out = capsys.readouterr().out
    assert "files vs none, 2 questions: only the first was right on 1, only the second on 0" in out
    assert "not settled" in out
