"""Exercise failure-guard exits through the real tool loop and its callers."""
import pytest

from tests.test_trajectory_eval import _LookupTool, _ScriptedExecutor, _call
from agent.tools.base_tool import ToolResult


# Six actual failures and two refusals trip the guard on the ninth call.
BATCHES = [(1,) * 9, (8, 1), (7, 3), (5, 5), (10,), (3, 3, 3), (4, 4, 3)]


def _batches(sizes):
    start = 0
    for size in sizes:
        yield [_call(i, str(i)) for i in range(start, start + size)]
        start += size


def _check_pairs(messages, count):
    blocks = [b for m in messages if isinstance(m.get("content"), list) for b in m["content"]]
    calls = [b["id"] for b in blocks if b["type"] == "tool_use"]
    results = [b for b in blocks if b["type"] == "tool_result"]
    assert len(calls) == count
    assert [b["tool_use_id"] for b in results] == calls
    return results


@pytest.mark.parametrize("sizes", BATCHES)
def test_critical_error_closes_each_call_once(sizes):
    events = []
    tool = _LookupTool([ToolResult.fail("offline")] * 6)
    executor = _ScriptedExecutor([("", calls) for calls in _batches(sizes)], tool, events.append)
    executor.max_turns = 20
    answer = executor.run_stream("look up")
    results = _check_pairs(executor.messages, sum(sizes))
    assert results[8]["is_error"] and answer in results[8]["content"]
    assert all(r["is_error"] and "Skipped" in r["content"] for r in results[9:])
    assert sum(e["type"] == "tool_execution_start" for e in events) == 6
    assert sum(e["type"] == "turn_end" for e in events) == len(sizes)
    assert events[-1]["type"] == "agent_end"
    assert events[-1]["data"]["termination_reason"] == "critical_error"


def test_critical_error_keeps_completed_siblings():
    calls = next(_batches([3]))
    executor = _ScriptedExecutor([("", calls)], None, None)
    executor._run_parallel_calls = lambda batch: {
        calls[0]["id"]: {"status": "critical_error", "result": "stop"},
        calls[1]["id"]: {"status": "success", "result": "already done"},
    }
    executor._execute_tool = lambda call: pytest.fail("started a call after the guard stopped the run")
    assert executor.run_stream("look up") == "stop"
    first, second, third = _check_pairs(executor.messages, 3)
    assert first["is_error"] and second["content"] == "already done"
    assert third["is_error"] and "Skipped" in third["content"]


def test_exception_after_a_result_closes_only_missing_calls():
    calls = next(_batches([3]))
    executor = _ScriptedExecutor([("", calls)], None, None)

    def execute(call):
        if call is calls[0]:
            return {"status": "success", "result": "kept"}
        raise RuntimeError("interrupted")

    executor._execute_tool = execute
    with pytest.raises(RuntimeError, match="interrupted"):
        executor.run_stream("look up")
    first, second, third = _check_pairs(executor.messages, 3)
    assert first["content"] == "kept"
    assert second["is_error"] and third["is_error"]


def test_critical_failure_on_last_step_skips_summary():
    events = []
    executor = _ScriptedExecutor([("", [_call()]), ("next answer", [])], None, events.append)
    executor.max_turns = 1
    executor._execute_tool = lambda call: {"status": "critical_error", "result": "stop"}
    assert executor.run_stream("look up") == "stop"
    assert events[-1]["data"]["termination_reason"] == "critical_error"
    assert executor.run_stream("next") == "next answer"
    assert not events[-1]["data"].get("termination_reason")
