"""Every tool_use in a multi-tool turn must receive a paired tool_result on partial abort.

Previously, AgentStreamExecutor.run_stream()'s finally block branched with
`if tool_result_blocks: ... elif tool_calls: ...`, assuming a turn either
completed all calls or zero calls. When a multi-tool turn aborted after at
least one call succeeded or failed (via `critical_error` or an unexpected
exception mid-loop), remaining `tool_use` blocks were left permanently unpaired
in `self.messages`.
"""

from types import SimpleNamespace

import pytest

from agent.protocol.agent_stream import AgentStreamExecutor
from agent.tools.base_tool import BaseTool, ToolResult


class _FailTool(BaseTool):
    name = "flaky"
    description = "Always fails"
    params = {"type": "object", "properties": {"n": {"type": "integer"}}}

    def execute(self, params):
        return ToolResult.fail(f"boom {params.get('n')}")


class _OkTool(BaseTool):
    name = "ok_tool"
    description = "Always succeeds"
    params = {"type": "object", "properties": {}}

    def execute(self, params):
        return ToolResult.success("done")


class _BadJsonTool(BaseTool):
    name = "bad_json"
    description = "Returns a dict containing a non-JSON-serializable value"
    params = {"type": "object", "properties": {}}

    def execute(self, params):
        return ToolResult.success({"bad": object()})


class _StubStreamExecutor(AgentStreamExecutor):
    def __init__(self, tools: dict, responses: list[dict]):
        agent = SimpleNamespace(
            name="test-agent",
            messages=[],
            _get_model_context_window=lambda: 128000,
            _get_output_reserve_tokens=lambda: 4096,
        )
        super().__init__(
            agent=agent,
            model=SimpleNamespace(model="test-model"),
            system_prompt="",
            tools={},
            max_turns=5,
            messages=agent.messages,
        )
        self.cancel_event = None
        self.tools = tools
        self._responses = list(responses)

    def _permission_denial(self, tool_name, arguments):
        return None

    def _emit_event(self, event_type, data=None):
        pass

    def _is_thinking_enabled(self):
        return False

    def _trim_messages(self):
        pass

    def _call_llm_stream(self, *args, **kwargs):
        content, tool_calls, stop_reason = self._responses.pop(0)
        blocks = []
        if content:
            blocks.append({"type": "text", "text": content})
        for tc in tool_calls:
            blocks.append(
                {
                    "type": "tool_use",
                    "id": tc["id"],
                    "name": tc["name"],
                    "input": tc.get("arguments", {}),
                }
            )
        self.messages.append({"role": "assistant", "content": blocks})
        return content, tool_calls, stop_reason


def _assistant_and_user_tool_ids(messages):
    assistant_msg = messages[-2]
    user_msg = messages[-1]
    assert assistant_msg["role"] == "assistant"
    assert user_msg["role"] == "user"
    use_ids = [b["id"] for b in assistant_msg["content"] if b.get("type") == "tool_use"]
    res_blocks = {
        b["tool_use_id"]: b
        for b in user_msg["content"]
        if isinstance(b, dict) and b.get("type") == "tool_result"
    }
    return use_ids, res_blocks


def test_critical_error_mid_multitool_turn_pairs_every_tool_use():
    # 10 calls in one turn: c0..c7 record 8 consecutive failures; c8 triggers
    # critical_error and returns early before c9 ever executes.
    calls = [{"id": f"c{i}", "name": "flaky", "arguments": {"n": i}} for i in range(10)]
    executor = _StubStreamExecutor(
        tools={"flaky": _FailTool()},
        responses=[("", calls, "tool_use")],
    )

    response = executor.run_stream("run flaky calls")
    assert response

    use_ids, res_blocks = _assistant_and_user_tool_ids(executor.messages)
    assert use_ids == [f"c{i}" for i in range(10)]
    assert set(res_blocks.keys()) == set(use_ids)
    # Triggering call carries the fatal error reason and is_error=True;
    # unrun trailing call gets an interrupted error block.
    assert res_blocks["c8"]["is_error"] is True
    assert res_blocks["c8"]["content"].startswith("Error:")
    assert res_blocks["c9"]["is_error"] is True
    assert "interrupted" in res_blocks["c9"]["content"].lower()


def test_unexpected_exception_after_first_tool_pairs_remaining_tool_uses():
    calls = [
        {"id": "ok_0", "name": "ok_tool", "arguments": {}},
        {"id": "bad_1", "name": "bad_json", "arguments": {}},
        {"id": "ok_2", "name": "ok_tool", "arguments": {}},
    ]
    executor = _StubStreamExecutor(
        tools={"ok_tool": _OkTool(), "bad_json": _BadJsonTool()},
        responses=[("", calls, "tool_use")],
    )

    with pytest.raises(TypeError):
        executor.run_stream("run mixed calls")

    use_ids, res_blocks = _assistant_and_user_tool_ids(executor.messages)
    assert use_ids == ["ok_0", "bad_1", "ok_2"]
    assert set(res_blocks.keys()) == set(use_ids)
    # Completed first call keeps its real result; failed/unrun calls are repaired.
    assert res_blocks["ok_0"]["content"] == "done"
    assert res_blocks["ok_0"].get("is_error") is not True
    assert res_blocks["bad_1"]["is_error"] is True
    assert res_blocks["ok_2"]["is_error"] is True
