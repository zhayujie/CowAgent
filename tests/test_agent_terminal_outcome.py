"""Exercise failure-guard exits through the real tool loop and its callers."""
import json
import threading
from unittest.mock import Mock

import pytest

from agent.memory.conversation_store import ConversationStore
from agent.protocol import Agent, LLMModel, get_cancel_registry
from agent.registry import AgentProfile, AgentRegistry
from agent.routing import AgentRouter
from agent.task import runner, store as st
from agent.tools.base_tool import ToolResult
from bridge.agent_bridge import AgentBridge
from bridge.reply import ReplyType
from config import conf
from tests.test_trajectory_eval import _LookupTool, _ScriptedExecutor, _call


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


class _BatchModel(LLMModel):
    def __init__(self, sizes, mode):
        super().__init__("offline-test")
        self.batches = iter(_batches(sizes))
        self.mode = mode
        self.requests = []

    def call_stream(self, request):
        self.requests.append(request)
        calls = next(self.batches, [])
        if calls:
            tools = [{
                "index": i, "id": c["id"], "type": "function",
                "function": {"name": c["name"], "arguments": json.dumps(c["arguments"])},
            } for i, c in enumerate(calls)]
            yield {"choices": [{"delta": {"tool_calls": tools}, "finish_reason": "tool_calls"}]}
        else:
            if self.mode == "cancel":
                get_cancel_registry().get_event("offline-run").set()
            yield {"choices": [{"delta": {"content": "answer"}, "finish_reason": "stop"}]}


@pytest.mark.parametrize("sizes, mode", [(sizes, "critical") for sizes in BATCHES] + [
    ((1,), "success"), ((1,), "recover"), ((1, 1), "limit"), ((1,), "cancel"),
])
def test_critical_run_never_delivers_success(tmp_path, monkeypatch, sizes, mode):
    # Use real streaming, step persistence and round settlement. No external delivery.
    monkeypatch.setitem(conf(), "agent_workspace", str(tmp_path))
    model = _BatchModel(sizes, mode)
    result = ToolResult.fail("offline") if mode in ("critical", "recover") else ToolResult.success("ok")
    tool = _LookupTool([result] * 6)
    agent = Agent("test", model=model, tools=[tool], enable_skills=False, workspace_dir=str(tmp_path),
                  max_steps=1 if mode in ("limit", "cancel") else 20, output_mode="logger")
    bridge = AgentBridge.__new__(AgentBridge)
    bridge.agent_registry = AgentRegistry([AgentProfile("primary", "Primary", str(tmp_path))], "primary")
    bridge.agent_router = AgentRouter(bridge.agent_registry)
    bridge._agent_instances = {}
    bridge._agents_lock = threading.RLock()
    bridge.get_agent = lambda **kwargs: agent
    bridge._schedule_mcp_hot_reload = lambda *args: None
    db = ConversationStore(tmp_path / "history.db")
    bridge.get_conversation_store = lambda *args, **kwargs: db
    tasks = st.TaskStore(str(tmp_path / "tasks.db"))
    monkeypatch.setattr(runner, "_bridge_ref", bridge)
    monkeypatch.setattr(st, "_store", tasks)
    events = []
    web = Mock()
    web.open_background_stream.return_value = events.append
    monkeypatch.setattr("agent.task.origin.serving_web_channel", lambda: web)
    deliver = Mock()
    monkeypatch.setattr(runner, "deliver_result", deliver)
    monkeypatch.setattr(runner.TaskRunner, "_notify_failure", Mock())
    tasks.create_task("test", "look up")
    task, = tasks.claim_next(1)
    outcome = {}
    try:
        reply = runner._run_agent(task, "primary", "look up", "offline-run", outcome)
        runner.TaskRunner()._finish(task, reply, step_limit=outcome["step_limit"])
        run, = db.list_runs()
        _check_pairs(db.load_messages(run["session_id"]), sum(sizes))
    finally:
        db.close_thread_connection()

    saved = tasks.get_task(task["id"])
    assert deliver.call_count == int(mode in ("success", "recover"))
    if mode == "critical":
        assert reply.type == ReplyType.ERROR
        assert run["status"] == saved["status"] == "failed"
        assert run["error"] and len(model.requests) == len(sizes)
    elif mode == "limit":
        assert not model.requests[-1].tools
        assert "决策步骤" in model.requests[-1].messages[-1]["content"][0]["text"]
        assert saved["error_kind"] == st.ERROR_STEP_LIMIT
        assert run["status"] == saved["status"] == "failed"
    elif mode == "cancel":
        assert run["status"] == "cancelled" and saved["status"] == st.WAITING
        assert events[-1]["data"]["termination_reason"] == "cancelled"
        assert events[-2]["type"] == "agent_cancelled"
    else:
        assert run["status"] == saved["status"] == "done"
