"""Exercise the offline CLI with real Markdown indexing, search and cache snapshots."""
import hashlib
import json
import os
import sqlite3
import subprocess
import sys
from array import array
from contextlib import closing
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "eval" / "retrieval" / "compare.py"


def run(tmp_path, suite, *args, status=0):
    path = tmp_path / "suite.json"
    path.write_text(json.dumps(suite), encoding="utf-8")
    result = subprocess.run(
        [sys.executable, str(SCRIPT), str(path), *args], capture_output=True,
        cwd=tmp_path, text=True, encoding="utf-8", timeout=30,
        env=dict(os.environ, COW_DATA_DIR=str(tmp_path / "live"), PYTHONUTF8="1"))
    assert result.returncode == status, result.stderr or result.stdout
    assert not (tmp_path / "live").exists()
    assert all(s not in result.stdout + result.stderr for s in ("HIDDEN_QUERY", "HIDDEN_TEXT", str(tmp_path)))
    if status == 2:
        assert not result.stdout
        return result.stderr
    return json.loads(result.stdout)


def snapshot(path, items):
    with closing(sqlite3.connect(path)) as db:
        db.execute("CREATE TABLE emb(h TEXT PRIMARY KEY, v BLOB)")
        for text, values in items.items():
            db.execute("INSERT INTO emb VALUES (?, ?)",
                       (hashlib.sha1(text.encode()).hexdigest(), array("f", values).tobytes()))
        db.commit()
    return path


@pytest.fixture
def suite():
    return {"documents": {"a": "atlas HIDDEN_TEXT", "b": "ticket info"},
            "cases": [{"id": "q", "query": "atlas HIDDEN_QUERY", "expected": ["a"]}],
            "baseline": {}, "candidate": {}, "k": 1}


def test_example_hit_rate_hides_partial_loss(tmp_path):
    suite = json.loads(SCRIPT.with_name("example.json").read_text())
    report = run(tmp_path, suite, "--fail-on-loss", status=1)
    a, b = report["summary"].values()
    assert a["hit_rate"] == b["hit_rate"] == 1
    assert a["recall"] == 1 and b["recall"] == .75
    assert report["cases_with_losses"] == 1
    lost, = report["cases"][0]["lost"]
    assert lost["reason"] == "below_min_score" and lost["fused_rank"] == 2
    assert lost["score"] == pytest.approx(61 / 62)
    assert run(tmp_path, suite)["cases_with_losses"] == 1


def test_equal_average_can_swap_evidence(tmp_path, suite):
    suite["cases"].append({"id": "other", "query": "ticket", "expected": ["a"]})
    suite["candidate"] = {"vector_weight": .8, "keyword_weight": .2}
    cache = snapshot(tmp_path / "vectors.sqlite", {
        "atlas HIDDEN_TEXT": [1, 0], "ticket info": [0, 1],
        "atlas HIDDEN_QUERY": [0, 1], "ticket": [1, 0]})
    before = cache.read_bytes()
    report = run(tmp_path, suite, "--candidate-cache", cache, "--fail-on-loss", status=1)
    assert cache.read_bytes() == before
    a, b = report["summary"].values()
    assert a["recall"] == b["recall"] == .5
    first, second = report["cases"]
    assert first["baseline"]["top"] == ["a"] and first["candidate"]["top"] == ["b"]
    assert first["lost"][0]["reason"] == "outside_top_k"
    assert second["gained"] == ["a"] and not second["lost"]


def test_no_match_and_no_inferred_reason(tmp_path, suite):
    suite["cases"][0]["query"] = "HIDDEN_QUERY"
    cache = snapshot(tmp_path / "vectors.sqlite", {
        "atlas HIDDEN_TEXT": [1, 0], "ticket info": [0, 1], "HIDDEN_QUERY": [1, 0]})
    report = run(tmp_path, suite, "--baseline-cache", cache)
    row, = report["cases"]
    assert row["lost"] == [{"id": "a", "reason": "absent_from_fused_window"}]
    assert row["candidate"]["top"] == [] and row["candidate"]["reciprocal_rank"] == 0


def test_repeated_chunks_do_not_inflate_recall(tmp_path, suite):
    suite["documents"]["a"] = "atlas\n" * 1100
    suite["k"] = 2
    suite["cases"][0]["expected"] = ["a", "b"]
    report = run(tmp_path, suite, "--fail-on-loss")
    row, = report["cases"]
    assert not row["lost"] and row["baseline"]["top"] == ["a", "a"]
    assert row["candidate"]["recall"] == .5


@pytest.mark.parametrize("vector", [None, [1], [0, 0], [float("nan"), 0]])
def test_bad_cache_never_falls_back(tmp_path, suite, vector):
    items = {"atlas HIDDEN_TEXT": [1, 0], "ticket info": [0, 1]}
    if vector is not None:
        items["atlas HIDDEN_QUERY"] = vector
    cache = snapshot(tmp_path / "frozen.sqlite", items)
    assert "embedding" in run(tmp_path, suite, "--candidate-cache", cache, status=2)


@pytest.mark.parametrize("field,value", [
    ("k", 0), ("k", True), ("candidate", {"min_score": float("inf")}),
    ("baseline", {"vector_weight": .5}), ("candidate", {"workspace_root": "/tmp"}),
    ("cases", [{"id": "q", "query": "HIDDEN_QUERY", "expected": ["unknown"]}]),
])
def test_invalid_input_is_not_scored(tmp_path, suite, field, value):
    suite[field] = value
    assert "error:" in run(tmp_path, suite, status=2)


def test_missing_chunk_is_not_a_keyword_result(tmp_path, suite):
    cache = snapshot(tmp_path / "incomplete.sqlite", {"atlas HIDDEN_QUERY": [1., 0.]})
    error = run(tmp_path, suite, "--candidate-cache", cache, status=2)
    assert "candidate index: missing cached embedding" in error


def test_document_ids_are_labels_and_not_paths(tmp_path, suite):
    label = "../outside.md"
    suite["documents"] = {label: "发布计划和日期"}
    suite["cases"] = [{"id": "q", "query": "发布计划", "expected": [label]}]
    result = run(tmp_path, suite, "--fail-on-loss")
    assert result["cases"][0]["baseline"]["top"] == [label]
    assert not (tmp_path / "outside.md").exists()


def test_chunk_budget_changes_real_index_size(tmp_path, suite):
    suite["documents"]["a"] = "atlas " * 1200
    suite["candidate"] = {"chunk_max_tokens": 1000}
    report = run(tmp_path, suite)
    a, b = report["summary"].values()
    assert a["settings"]["chunks"] > b["settings"]["chunks"]


def test_uncheckpointed_cache_is_refused(tmp_path, suite):
    cache = snapshot(tmp_path / "snapshot.sqlite", {})
    Path(str(cache) + "-wal").touch()
    assert "checkpointed" in run(tmp_path, suite, "--baseline-cache", cache, status=2)
