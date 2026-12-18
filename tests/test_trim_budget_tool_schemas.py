"""Count tool definitions against the history budget, including on-demand MCP tools."""
import json
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from agent.protocol.agent_stream import AgentStreamExecutor, build_tools_schema
from tests import test_mcp_tool_retrieval as retrieval
from tests.test_agent_trim_budget import _MemoryManager, _make_turn_messages


class _BigTool:
    name = "big"
    description = "x" * 4000
    params = {"type": "object", "properties": {}}

    @staticmethod
    def is_available():
        return True

    @staticmethod
    def get_json_schema():
        return {}


def _executor(tools, tokens_per_message=10, max_tokens=130):
    memory_manager = _MemoryManager()
    agent = SimpleNamespace(
        memory_manager=memory_manager,
        max_context_tokens=max_tokens,
        _get_model_context_window=lambda: max_tokens,
        _get_output_reserve_tokens=lambda: 0,
        _estimate_message_tokens=lambda message: tokens_per_message,
        _estimate_text_tokens=lambda text: max(1, len(text) // 4),
    )
    executor = AgentStreamExecutor.__new__(AgentStreamExecutor)
    executor.agent = agent
    executor.messages = _make_turn_messages(6)   # 12 messages x 10 tokens = 120
    executor.system_prompt = "system"            # _estimate_message_tokens -> 10
    executor.max_context_turns = 50
    executor.tools = tools
    return executor, memory_manager


def test_schema_tokens_are_counted_in_the_budget():
    # 120 history + 10 system = 130 fits the old budget exactly; the big
    # tool's schema (~1000 estimated tokens) pushes the real prompt over.
    executor, memory_manager = _executor({"big": _BigTool()})

    assert executor._tool_schema_tokens() > 500
    executor._trim_messages()

    # The trim had to act: older turns were flushed to memory instead of
    # silently keeping an over-window prompt.
    assert memory_manager.flush_calls, "the schema tokens were not budgeted"


def test_history_only_budgets_still_trim_on_their_own():
    # No tools: the original behaviour (120 + 10 <= 130 keeps everything).
    executor, memory_manager = _executor({})

    assert executor._tool_schema_tokens() == 0
    executor._trim_messages()

    assert memory_manager.flush_calls == []
    assert len(executor.messages) == 12


def test_the_overflow_budget_subtracts_the_schemas_too():
    executor, _ = _executor({"big": _BigTool()})
    schema_tokens = executor._tool_schema_tokens()

    budget = executor._overflow_input_budget(
        "maximum context length is 200000 tokens, and you requested 250000 "
        "tokens (200000 in the messages, 50000 in the completion)"
    )

    # window 200000 - completion 50000 - system 10 - schemas, 10% safety.
    expected = int((200000 - 50000 - 10 - schema_tokens) * 0.9)
    assert budget == expected


def test_retrieval_budget_tracks_request_tools():
    case = retrieval.TestSelectToolsForInjection()
    executor, _ = _executor(case._make_self(100).tools, max_tokens=20000)
    executor._retrieved_mcp_names = set()
    executor.on_event = None
    vectors = {f"mcp_{i}": [1, 0] if i < 10 else [0, 1] for i in range(100)}
    manager = retrieval._FakeToolManager(vectors, [[1, 0], [0, 1], None])
    with patch("config.conf", return_value=case._conf(mcp_tool_retrieval_top_k=10)), \
            patch("agent.tools.ToolManager", return_value=manager):
        for count in (13, 23, 103):
            schema = build_tools_schema(executor._select_tools_for_injection())
            assert len(schema) == count
            cost = executor.agent._estimate_text_tokens(json.dumps(schema, ensure_ascii=False))
            if count < 103:
                assert executor._tool_schema_tokens() == cost
            assert executor._overflow_input_budget("", schema) == int((20000 - 10 - cost) * 0.9)
        assert manager._call == 3
        assert executor._overflow_input_budget("", []) == int((20000 - 10) * 0.9)


def test_cold_trim_does_not_reuse_previous_selection():
    case = retrieval.TestSelectToolsForInjection()
    executor, memory = _executor(case._make_self(100).tools, 100, 2048)
    executor._retrieved_mcp_names = set(executor.tools)
    cfg = case._conf(mcp_tool_retrieval_top_k=10)
    with patch("config.conf", return_value=cfg), patch("agent.tools.ToolManager") as manager:
        # Stop just after the real pre-loop trim, before any retrieval or model call.
        with patch.object(executor, "_validate_and_fix_messages", side_effect=StopIteration), \
                pytest.raises(StopIteration):
            executor.run_stream("next")
        assert len(executor.messages) == 13
        assert not memory.flush_calls
        manager.return_value.embed_query.assert_not_called()
        executor._retrieved_mcp_names = {"mcp_0", "mcp_1"}
        executor.tools.pop("mcp_1")
        available = [executor.tools[name] for name in ("read", "write", "bash", "mcp_0")]
        expected = json.dumps(build_tools_schema(available), ensure_ascii=False)
        assert executor._tool_schema_tokens() == executor.agent._estimate_text_tokens(expected)
        cfg["mcp_tool_retrieval_threshold"] = 100
        full = executor._tool_schema_tokens()
        cfg.update(mcp_tool_retrieval_enabled=False, mcp_tool_retrieval_threshold=20)
        assert executor._tool_schema_tokens() == full > 1800
