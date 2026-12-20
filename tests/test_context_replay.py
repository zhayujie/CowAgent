"""The replay must find request corruption even when the agent reports success."""

import pytest

from tests.context_replay import ACK, FACT, NEXT, QUOTE, REPORTS, SYSTEM, TASK, UPDATES, evaluate, replay


def test_full_request_keeps_out_of_order_parallel_results():
    result, wire, _ = replay(8000, "early")
    assert result["failures"] == []
    assert result["calls"] == ["scan", "lint", "build"]
    assert [m["tool_call_id"] for m in wire if m["role"] == "tool"] == ["scan", "build", "lint"]


@pytest.mark.parametrize("timing", ["early", "late", "missing"])
def test_snapshot_is_taken_at_the_transport_boundary(timing):
    report, wire, executor = replay(4600, timing)
    assert report["failures"] == []
    assert report["summary"] == (timing == "early")
    assert (FACT in str(executor.messages)) == (timing != "missing")
    assert (FACT in str(wire)) == (timing == "early")


@pytest.mark.parametrize("fault", ["missing", "duplicate", "swapped", "gap", "partial", "wrong-input"])
def test_replay_detects_invalid_batches(fault):
    report, wire, _ = replay(8000, "missing")
    tools = [m for m in wire if m["role"] == "tool"]
    batch = next(m for m in wire if len(m.get("tool_calls", [])) == 2)
    if fault == "missing":
        wire.remove(tools[-1])
    elif fault == "duplicate":
        wire.insert(wire.index(tools[-1]), tools[-1])
    elif fault == "swapped":
        tools[-1]["content"], tools[-2]["content"] = tools[-2]["content"], tools[-1]["content"]
    elif fault == "gap":
        wire.insert(wire.index(tools[-1]), {"role": "user", "content": "wait"})
    elif fault == "partial":
        batch["tool_calls"].pop()
        wire.remove(tools[-2])
    else:
        batch["tool_calls"][0]["function"]["arguments"] = "{}"
    assert "pairs" in evaluate(wire, report["estimate"], 8000)["failures"]


def test_a_summary_quoting_old_instructions_cannot_mask_a_lost_correction():
    report, wire, _ = replay(4600, "early")
    correction = next(m for m in wire if UPDATES[0] in str(m))
    correction["content"] = "No update"
    first = wire[1]["content"][0]
    first["text"] = UPDATES[0] + first["text"]
    assert "updates" in evaluate(wire, report["estimate"], 4600)["failures"]


def test_exact_budget_and_text_only_turn():
    wire = [
        {"role": "system", "content": SYSTEM},
        {"role": "user", "content": "\n".join((TASK, *UPDATES))},
        {"role": "assistant", "content": ACK},
        {"role": "user", "content": NEXT},
    ]
    assert evaluate(wire, 100, 100)["failures"] == []
    assert evaluate(wire, 101, 100)["failures"] == ["budget"]
    wire[1]["content"] += REPORTS["lint"]
    assert evaluate(wire, 100, 100)["failures"] == ["no_leak"]


def test_valid_empty_pair_set_does_not_supply_the_requested_reports():
    wire = [
        {"role": "system", "content": SYSTEM},
        {"role": "user", "content": "\n".join((TASK, *UPDATES))},
        {"role": "assistant", "content": ACK},
        {"role": "user", "content": QUOTE},
    ]
    assert evaluate(wire, 100, 100, require_reports=True)["failures"] == ["reports"]


def test_both_reports_are_visible_in_a_roomy_request():
    report, _, _ = replay(8000, "missing", require_reports=True)
    assert report["failures"] == []
