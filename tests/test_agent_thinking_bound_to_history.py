"""Models that bind signed thinking to what precedes it reject a request whose
earlier messages have changed since. A run keeps what it has already sent, and
recovers when that is not enough."""

import copy
import json
from types import SimpleNamespace

import pytest

from agent.protocol.agent_stream import AgentStreamExecutor


def _prefix(messages, index):
    return json.dumps(messages[:index], sort_keys=True)


class _BindingModel:
    """Signs its thinking with everything before it, and checks that on every call."""

    model = "test"

    def __init__(self, *steps):
        self.steps = list(steps)
        self.requests = []

    def call_stream(self, request):
        messages = copy.deepcopy(request.messages)
        self.requests.append(messages)
        for i, msg in enumerate(messages):
            for block in msg["content"] if isinstance(msg["content"], list) else []:
                if block.get("signature", _prefix(messages, i)) != _prefix(messages, i):
                    yield {"error": True, "status_code": 400, "message":
                           f"messages.{i}.content.0: Invalid `signature` in `thinking` block."}
                    return
        step = self.steps.pop(0)
        thinking = {"type": "thinking", "thinking": "hm", "signature": _prefix(messages, len(messages))}
        delta = {"_claude_content_blocks": [thinking, {"type": "tool_use" if step == "tool" else "text"}]}
        if step == "tool":
            delta["tool_calls"] = [{"index": 0, "id": f"call-{len(self.requests)}",
                                    "function": {"name": "check", "arguments": "{}"}}]
        else:
            delta["content"] = step
        yield {"choices": [{"delta": delta, "finish_reason": "tool_calls" if step == "tool" else "stop"}]}


@pytest.fixture
def run(monkeypatch):
    monkeypatch.setattr("agent.tools.ToolManager", lambda: None)
    monkeypatch.setattr("agent.plugin.sync_tools_into_agent", lambda *a, **k: None)
    monkeypatch.setattr(AgentStreamExecutor, "_trim_messages", lambda self: None)
    monkeypatch.setattr(AgentStreamExecutor, "_is_thinking_enabled", lambda self: True)

    def start(model, during_tool):
        history = [{"role": "user", "content": [{"type": "text", "text": "earlier"}]},
                   {"role": "assistant", "content": [{"type": "text", "text": "yes"}]}]
        agent = SimpleNamespace(name="a", messages=history, tools=[], memory_manager=None)
        executor = AgentStreamExecutor(agent=agent, model=model, system_prompt="", tools=[], messages=history)
        monkeypatch.setattr(executor, "_execute_tool", lambda call: during_tool(executor) or {
            "status": "success", "result": "ok", "execution_time": 0})
        return executor, executor.run_stream("and now?")
    return start


def _summary(executor):
    kept = [{"messages": executor.messages[:2]}]
    return executor._build_context_summary_callback([{"messages": []}], kept)


def test_a_summary_ready_during_a_run_is_written_after_it(run):
    model = _BindingModel("tool", "done")
    executor, answer = run(model, lambda ex: _summary(ex)("they talked"))
    assert answer == "done"
    assert len(model.requests) == 2, "no request was rejected"
    assert "they talked" not in json.dumps(model.requests)
    assert "they talked" in executor.messages[0]["content"][0]["text"]


def test_a_summary_ready_after_the_run_is_written_at_once(run):
    ready = []
    executor, _ = run(_BindingModel("tool", "done"), lambda ex: ready.append(_summary(ex)))
    ready[0]("they talked")
    assert "they talked" in executor.messages[0]["content"][0]["text"]


def test_thinking_is_left_out_once_the_history_before_it_changed(run):
    def change(executor):
        executor.messages[0]["content"][0]["text"] = "changed"

    model = _BindingModel("tool", "done")
    executor, answer = run(model, change)
    assert answer == "done"
    assert len(model.requests) == 3, "rejected once, then answered"
    first = next(m for m in executor.messages if m["role"] == "assistant" and len(m["content"]) > 1)
    assert first["content"][0] == {"type": "thinking", "thinking": "hm"}, "still there to be shown"


def test_a_rejection_that_is_not_about_the_history_is_not_retried_forever(run):
    class Refusing(_BindingModel):
        def call_stream(self, request):
            self.requests.append(request)
            yield {"error": True, "status_code": 400, "message": "Invalid `signature` in `thinking` block"}

    model = Refusing()
    with pytest.raises(Exception):
        run(model, lambda ex: None)
    assert len(model.requests) == 1
