"""Offline comparisons never install or execute supplied skills."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from eval.skill_preview import compare, digest, review


def case(name, a, b, units=1):
    return {"id": name, "input": name, "expect": True, "critical": True,
            "current": {"output": a, "units": 1}, "candidate": {"output": b, "units": units}}


def test_more_passes_can_hide_a_regression():
    rows = [case("a", False, True), case("b", False, True), case("lost", True, 1)]
    report = compare(rows, "calls", 0)
    assert report["passed"] == {"current": 1, "candidate": 2}
    assert report["decision"] == "KEEP_CURRENT"
    assert report["critical_regressions"] == ["lost"]


@pytest.mark.parametrize("units,cap,result", [
    (2, 100, "TRIAL_ELIGIBLE"), (2, 99, "KEEP_CURRENT"),
    (None, 0, "REVIEW"), (True, 0, "REVIEW"), (-1, 0, "REVIEW"),
])
def test_budget(units, cap, result):
    assert compare([case("a", False, True, units)], "calls", cap)["decision"] == result


def test_missing_or_failed_observation_is_not_a_regression():
    for obs in (None, {}, {"error": "timeout", "output": True}):
        row = case("a", True, False)
        row["candidate"] = obs
        result = compare([row], "calls", 5)
        assert result["incomplete"] == ["a"] and not result["regressions"]
        assert result["decision"] == "REVIEW" and result["valid_pairs"] == 0


def test_duplicate_case():
    row = case("a", True, True)
    with pytest.raises(ValueError):
        compare([row, row], "calls", 0)


def test_bound_recording(tmp_path):
    a, b, log = [tmp_path / name for name in ("old.md", "new.md", "run.json")]
    a.write_bytes(b"old")
    b.write_bytes(b"new")
    log.write_text(json.dumps({"sha256": {"current": digest(b"old"), "candidate": digest(b"new")},
                               "unit": "calls", "cases": [case("a", False, True)]}))
    before = {p: p.read_bytes() for p in tmp_path.iterdir()}
    assert review(a, b, log, 0)["decision"] == "TRIAL_ELIGIBLE"
    assert before == {p: p.read_bytes() for p in tmp_path.iterdir()}
    with pytest.raises(ValueError):
        review(b, a, log, 0)
    b.write_bytes(b"later edit")
    with pytest.raises(ValueError):
        review(a, b, log, 0)
    log.write_text('{"x": 1, "x": 2}')
    with pytest.raises(ValueError, match="Duplicate"):
        review(a, b, log, 0)


@pytest.mark.parametrize("policy,cap,passed,work,code", [
    ("inclusive", 100, 5, 22, 2), ("expensive", 25, 6, 21, 2), ("fixed", 25, 6, 12, 0),
])
def test_host_preview(tmp_path, policy, cap, passed, work, code):
    # An empty reply declines. Blocked comparisons must never prompt.
    env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1]))
    run = subprocess.run([sys.executable, "-B", "-m", "eval.skill_preview", "--demo", policy,
                          "--max-growth-pct", str(cap), "--try-once"], cwd=tmp_path, env=env,
                         capture_output=True, text=True, input="\n", timeout=30)
    assert run.returncode == code, run.stderr
    report = json.loads(run.stdout)
    assert report["passed"] == {"current": 4, "candidate": passed}
    assert report["work"] == {"current": 12, "candidate": work}
    assert report["critical_regressions"] == (["shift-end"] if policy == "inclusive" else [])
    assert report["demo_restored"] and report["trial"] == "not run"
    assert ("Enter 'trial " in run.stderr) == (code == 0)
