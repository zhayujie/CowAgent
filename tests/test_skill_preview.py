import os
import subprocess
import sys
from pathlib import Path

import pytest

from eval.skill_preview import Measurement, compare


@pytest.fixture
def revisions(tmp_path):
    paths = (tmp_path / "before", tmp_path / "after")
    for path in paths:
        path.write_bytes(path.name.encode())
    return paths


def score(skill, example):
    return Measurement(skill == b"after", 4)


@pytest.mark.parametrize("bad", [None, Measurement(True, -1), Measurement(True, False), Measurement(1, 2)])
def test_invalid_measurement_requires_review(revisions, bad):
    def evaluate(skill, case):
        return bad if skill == b"after" else score(skill, case)

    report = compare(*revisions, {"one": 1}, evaluate)
    assert report.verdict == "review"
    assert report.trial(2, lambda: True) is None


def test_failure_does_not_drop_a_pair(revisions):
    def evaluate(skill, case):
        if case == 2 and skill == b"before":
            raise ValueError("missing input")
        return score(skill, case)

    report = compare(*revisions, {"first": 1, "second": 2}, evaluate)
    assert report.verdict == "review"
    assert report.pairs["second"] == (None, Measurement(True, 4))


@pytest.mark.parametrize("index", [0, 1])
@pytest.mark.parametrize("replace", [False, True])
def test_confirmed_trial_rechecks_both_files(revisions, index, replace):
    report = compare(*revisions, {"one": 1}, score)

    def confirm():
        path = revisions[index]
        if replace:
            copy = path.with_suffix(".new")
            copy.write_bytes(path.read_bytes())
            copy.replace(path)
        else:
            path.write_bytes(b"edited")
        return True

    assert report.trial(2, confirm) is None


def test_one_confirmed_trial_at_budget_limit(revisions):
    seen = []

    def evaluate(skill, case):
        seen.append((skill, case))
        return Measurement(skill == b"after", 5 if skill == b"after" else 4)

    report = compare(*revisions, {"one": 1}, evaluate)
    assert report.verdict == "eligible"
    assert report.trial(2, lambda: False) is None
    assert report.trial(2, lambda: True) == Measurement(True, 5)
    assert report.trial(3, lambda: True) is None
    assert seen == [(b"before", 1), (b"after", 1), (b"after", 2)]


def test_no_gain_or_no_evidence(revisions):
    assert compare(*revisions, {}, score).verdict == "review"
    assert compare(*revisions, {"one": 1}, lambda *_: Measurement(True, 1)).verdict == "no improvement"
    with pytest.raises(ValueError):
        compare(*revisions, {"one": 1}, score, -1)


@pytest.mark.parametrize(
    "variant,budget,answer,expected",
    [
        ("inclusive", 100, "yes", "regression"),
        ("rescan", 25, "yes", "over budget"),
        ("single-pass", 25, "no", "eligible"),
        ("single-pass", 25, "yes", "eligible"),
    ],
)
def test_offline_evolution_and_restore(tmp_path, variant, budget, answer, expected):
    result = subprocess.run(
        [sys.executable, "-m", "eval.shift_preview", variant, "--max-growth-pct", str(budget), "--trial"],
        cwd=Path(__file__).resolve().parents[1],
        env=dict(os.environ, TMPDIR=str(tmp_path), COW_DATA_DIR=str(tmp_path / "live")),
        input=answer + "\n",
        text=True,
        capture_output=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert f"Decision: {expected}" in result.stdout
    assert "Restore verified" in result.stdout
    assert ("Trial: pass" in result.stdout) == (expected == "eligible" and answer == "yes")
    assert ("Confirm" in result.stdout) == (expected == "eligible")
    if variant == "inclusive":
        assert "handoff: pass -> fail" in result.stdout
        assert "4/6 -> 5/6" in result.stdout
    else:
        assert "4/6 -> 6/6" in result.stdout
    assert ("12 -> 21" if variant == "rescan" else "12 -> 12") in result.stdout
    assert not list(tmp_path.iterdir())


def test_zero_baseline_work_cannot_hide_extra_work(revisions):
    def evaluate(skill, case):
        return Measurement(skill == b"after", int(skill == b"after"))

    report = compare(*revisions, {"one": 1}, evaluate, 100)
    assert report.verdict == "over budget"
    assert report.trial(2, lambda: pytest.fail("Unexpected confirmation")) is None


def test_missing_candidate_cancels_trial(revisions):
    report = compare(*revisions, {"one": 1}, score)
    revisions[1].unlink()
    assert report.trial(2, lambda: True) is None


def test_failed_trial_consumes_confirmation(revisions):
    def evaluate(skill, case):
        if case == 2:
            raise ValueError("Could not measure")
        return score(skill, case)

    report = compare(*revisions, {"one": 1}, evaluate)
    assert report.trial(2, lambda: True) is None
    assert report.trial(3, lambda: True) is None


def test_concurrent_confirmations_allow_one_trial(revisions):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    barrier = Barrier(2, timeout=5)
    report = compare(*revisions, {"one": 1}, score)

    def confirm():
        barrier.wait()
        return True

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda case: report.trial(case, confirm), (2, 3)))
    assert results.count(Measurement(True, 4)) == 1
    assert results.count(None) == 1
