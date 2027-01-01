"""Syncing MCP tools must replace reloaded instances instead of keeping dead clients.

When an MCP server restarts or reloads (config edit, OAuth re-authorization) and
publishes tools under the same names, ToolManager._teardown_mcp_server shuts down
the old client and _load_mcp_tools_async registers fresh McpTool instances in
_mcp_tool_instances. sync_mcp_into_agent must swap out stale McpTool instances on
live agents (both dict and list tool collections) rather than comparing names only.
"""

import threading
from types import SimpleNamespace

import pytest

import agent.tools as tools_pkg
from agent.protocol.agent_stream import AgentStreamExecutor
from agent.tools.base_tool import BaseTool, ToolResult
from agent.tools.mcp.mcp_tool import McpTool
from agent.tools.tool_manager import ToolManager


class _FakeClient:
    """In-memory MCP client that fails once shut down."""

    def __init__(self, label: str):
        self.label = label
        self.closed = False
        self.calls = []

    def shutdown(self):
        self.closed = True

    def call_tool(self, name: str, arguments: dict) -> str:
        self.calls.append((name, arguments))
        if self.closed:
            raise RuntimeError(f"client {self.label} is shut down")
        return f"{self.label}:{name}:{arguments.get('query', '')}"


class _FakeRegistry:
    def __init__(self, clients: dict):
        self._registry_lock = threading.Lock()
        self._shared_pool_lock = threading.Lock()
        self._shared_pool = {}
        self._clients = dict(clients)


class _BuiltinTool(BaseTool):
    def __init__(self, name: str = "note", description: str = "Built-in note tool"):
        self.name = name
        self.description = description
        self.params = {"type": "object", "properties": {}}

    def execute(self, params: dict) -> ToolResult:
        return ToolResult.success("builtin")


def _make_manager(clients: dict, tools: list) -> ToolManager:
    manager = ToolManager.__new__(ToolManager)
    manager.workspace_root = ""
    manager._mcp_lock = threading.Lock()
    manager._mcp_registry = _FakeRegistry(clients)
    manager._mcp_tool_instances = {tool.name: tool for tool in tools}
    manager._mcp_vector_lock = threading.Lock()
    manager._mcp_tool_vectors = {}
    manager._mcp_status = {server: "ready" for server in clients}
    manager._mcp_active_configs = {}
    manager._mcp_signature = (None, None, 0)
    return manager


def _make_mcp_tool(client, name: str, server: str = "canary", description: str = "v1", schema=None) -> McpTool:
    return McpTool(
        client,
        {
            "name": name,
            "description": description,
            "inputSchema": schema or {"type": "object", "properties": {"query": {"type": "string"}}},
        },
        server,
    )


def _agent_tools_map(agent, as_dict: bool) -> dict:
    return agent.tools if as_dict else {t.name: t for t in agent.tools}


@pytest.mark.parametrize("as_dict", [True, False])
def test_sync_replaces_reloaded_mcp_tool_with_live_client(as_dict):
    old_client = _FakeClient("v1")
    old_tool = _make_mcp_tool(
        old_client,
        "canary_search",
        description="Search v1",
        schema={"type": "object", "properties": {"query": {"type": "string"}}},
    )
    manager = _make_manager({"canary": old_client}, [old_tool])

    builtin = _BuiltinTool("note")
    agent = SimpleNamespace(tools={"note": builtin} if as_dict else [builtin])
    assert manager.sync_mcp_into_agent(agent) == (["canary_search"], [])
    assert _agent_tools_map(agent, as_dict)["canary_search"] is old_tool

    # Simulate server reload: old client is shut down and replaced with a new
    # McpTool under the exact same name, with updated schema and a live client.
    manager._teardown_mcp_server("canary")
    assert old_client.closed is True

    new_client = _FakeClient("v2")
    new_schema = {
        "type": "object",
        "properties": {
            "query": {"type": "string"},
            "limit": {"type": "integer"},
        },
    }
    new_tool = _make_mcp_tool(
        new_client,
        "canary_search",
        description="Search v2",
        schema=new_schema,
    )
    manager._mcp_registry._clients["canary"] = new_client
    manager._mcp_tool_instances[new_tool.name] = new_tool
    manager._mcp_status["canary"] = "ready"

    assert manager.sync_mcp_into_agent(agent) == ([], [])

    synced = _agent_tools_map(agent, as_dict)["canary_search"]
    assert synced is new_tool
    assert synced.description == "Search v2"
    assert synced.params == new_schema
    assert _agent_tools_map(agent, as_dict)["note"] is builtin

    result = synced.execute({"query": "hello"})
    assert result.status == "success"
    assert result.result == "v2:canary_search:hello"
    assert old_client.calls == []
    assert new_client.calls == [("canary_search", {"query": "hello"})]


@pytest.mark.parametrize("as_dict", [True, False])
def test_sync_replaces_reloaded_tool_alongside_add_and_remove(as_dict):
    alpha_v1_client = _FakeClient("alpha-v1")
    beta_client = _FakeClient("beta")
    alpha_v1 = _make_mcp_tool(alpha_v1_client, "alpha_tool", server="alpha", description="alpha v1")
    beta_tool = _make_mcp_tool(beta_client, "beta_tool", server="beta", description="beta")
    manager = _make_manager(
        {"alpha": alpha_v1_client, "beta": beta_client},
        [alpha_v1, beta_tool],
    )

    builtin = _BuiltinTool("note")
    agent = SimpleNamespace(
        tools={"note": builtin, "alpha_tool": alpha_v1, "beta_tool": beta_tool}
        if as_dict
        else [builtin, alpha_v1, beta_tool]
    )

    # Reload alpha, remove beta, and add gamma before the next sync.
    manager._teardown_mcp_server("alpha")
    manager._teardown_mcp_server("beta")
    alpha_v2_client = _FakeClient("alpha-v2")
    gamma_client = _FakeClient("gamma")
    alpha_v2 = _make_mcp_tool(alpha_v2_client, "alpha_tool", server="alpha", description="alpha v2")
    gamma_tool = _make_mcp_tool(gamma_client, "gamma_tool", server="gamma", description="gamma")
    manager._mcp_registry._clients["alpha"] = alpha_v2_client
    manager._mcp_registry._clients["gamma"] = gamma_client
    manager._mcp_tool_instances["alpha_tool"] = alpha_v2
    manager._mcp_tool_instances["gamma_tool"] = gamma_tool

    assert manager.sync_mcp_into_agent(agent) == (["gamma_tool"], ["beta_tool"])

    tools = _agent_tools_map(agent, as_dict)
    assert set(tools) == {"note", "alpha_tool", "gamma_tool"}
    assert tools["note"] is builtin
    assert tools["alpha_tool"] is alpha_v2
    assert tools["gamma_tool"] is gamma_tool

    if not as_dict:
        assert agent.tools == [builtin, alpha_v2, gamma_tool]


def test_list_sync_preserves_order_and_does_not_overwrite_same_name_builtin():
    old_client = _FakeClient("v1")
    old_mcp = _make_mcp_tool(old_client, "search", server="canary", description="mcp v1")
    manager = _make_manager({"canary": old_client}, [old_mcp])

    builtin_first = _BuiltinTool("first")
    builtin_same_name = _BuiltinTool("search", description="built-in search")
    builtin_last = _BuiltinTool("last")
    original_list = [builtin_first, builtin_same_name, old_mcp, builtin_last]
    agent = SimpleNamespace(tools=original_list)

    manager._teardown_mcp_server("canary")
    new_client = _FakeClient("v2")
    new_mcp = _make_mcp_tool(new_client, "search", server="canary", description="mcp v2")
    manager._mcp_registry._clients["canary"] = new_client
    manager._mcp_tool_instances["search"] = new_mcp

    assert manager.sync_mcp_into_agent(agent) == ([], [])

    assert agent.tools is original_list
    assert len(agent.tools) == 4
    assert agent.tools[0] is builtin_first
    assert agent.tools[1] is builtin_same_name
    assert agent.tools[2] is new_mcp
    assert agent.tools[3] is builtin_last


@pytest.mark.parametrize("as_dict", [True, False])
def test_allowlist_subagent_refreshes_only_allowed_reloaded_tool(as_dict):
    old_client = _FakeClient("v1")
    old_read = _make_mcp_tool(old_client, "canary_read", server="canary", description="read v1")
    old_write = _make_mcp_tool(old_client, "canary_write", server="canary", description="write v1")
    manager = _make_manager({"canary": old_client}, [old_read, old_write])

    builtin = _BuiltinTool("note")
    subagent = SimpleNamespace(
        tools={"note": builtin, "canary_read": old_read} if as_dict else [builtin, old_read],
        tool_allowlist=frozenset({"note", "canary_read"}),
    )

    manager._teardown_mcp_server("canary")
    new_client = _FakeClient("v2")
    new_read = _make_mcp_tool(new_client, "canary_read", server="canary", description="read v2")
    new_write = _make_mcp_tool(new_client, "canary_write", server="canary", description="write v2")
    manager._mcp_registry._clients["canary"] = new_client
    manager._mcp_tool_instances["canary_read"] = new_read
    manager._mcp_tool_instances["canary_write"] = new_write

    assert manager.sync_mcp_into_agent(subagent) == ([], [])

    tools = _agent_tools_map(subagent, as_dict)
    assert set(tools) == {"note", "canary_read"}
    assert tools["note"] is builtin
    assert tools["canary_read"] is new_read
    assert "canary_write" not in tools


def test_evolution_restricted_agent_is_untouched_on_reload():
    old_client = _FakeClient("v1")
    old_tool = _make_mcp_tool(old_client, "canary_read", server="canary", description="v1")
    manager = _make_manager({"canary": old_client}, [old_tool])

    builtin = _BuiltinTool("note")
    restricted = SimpleNamespace(tools={"note": builtin, "canary_read": old_tool}, _evolution_restricted=True)

    manager._teardown_mcp_server("canary")
    new_client = _FakeClient("v2")
    new_tool = _make_mcp_tool(new_client, "canary_read", server="canary", description="v2")
    manager._mcp_tool_instances["canary_read"] = new_tool

    assert manager.sync_mcp_into_agent(restricted) == ([], [])
    assert restricted.tools["canary_read"] is old_tool


@pytest.mark.parametrize("as_dict", [True, False])
def test_sync_noop_when_registry_instances_are_unchanged(as_dict):
    client = _FakeClient("v1")
    tool = _make_mcp_tool(client, "canary_read", server="canary", description="v1")
    manager = _make_manager({"canary": client}, [tool])

    builtin = _BuiltinTool("note")
    tools_obj = {"note": builtin, "canary_read": tool} if as_dict else [builtin, tool]
    agent = SimpleNamespace(tools=tools_obj)

    assert manager.sync_mcp_into_agent(agent) == ([], [])
    assert agent.tools is tools_obj
    assert _agent_tools_map(agent, as_dict)["canary_read"] is tool


def test_stream_executor_uses_reloaded_tool_schema_and_live_client_on_next_turn(monkeypatch):
    old_client = _FakeClient("v1")
    old_tool = _make_mcp_tool(
        old_client,
        "canary_search",
        description="Search v1",
        schema={"type": "object", "properties": {"query": {"type": "string"}}},
    )
    manager = _make_manager({"canary": old_client}, [old_tool])
    monkeypatch.setattr(manager, "refresh_mcp_if_changed", lambda: None)
    monkeypatch.setattr(tools_pkg, "ToolManager", lambda *a, **k: manager)

    new_client = _FakeClient("v2")
    new_schema = {
        "type": "object",
        "properties": {
            "query": {"type": "string"},
            "limit": {"type": "integer"},
        },
    }
    new_tool = _make_mcp_tool(
        new_client,
        "canary_search",
        description="Search v2",
        schema=new_schema,
    )

    offered_schemas = []
    tool_results_seen = []

    class _Model:
        model = "test-model"

        def call_stream(self, request):
            by_name = {
                (t.get("function") or t).get("name"): (t.get("function") or t)
                for t in (request.tools or [])
            }
            offered_schemas.append(by_name["canary_search"])

            if len(offered_schemas) == 1:
                # Reload completes before the next model turn.
                manager._teardown_mcp_server("canary")
                manager._mcp_registry._clients["canary"] = new_client
                manager._mcp_tool_instances["canary_search"] = new_tool
                manager._mcp_status["canary"] = "ready"
                yield {
                    "choices": [{
                        "delta": {
                            "tool_calls": [{
                                "index": 0,
                                "id": "call_1",
                                "type": "function",
                                "function": {"name": "note", "arguments": "{}"},
                            }]
                        },
                        "finish_reason": "tool_calls",
                    }]
                }
            elif len(offered_schemas) == 2:
                yield {
                    "choices": [{
                        "delta": {
                            "tool_calls": [{
                                "index": 0,
                                "id": "call_2",
                                "type": "function",
                                "function": {
                                    "name": "canary_search",
                                    "arguments": '{"query": "cow"}',
                                },
                            }]
                        },
                        "finish_reason": "tool_calls",
                    }]
                }
            else:
                for msg in request.messages:
                    content = msg.get("content")
                    if isinstance(content, list):
                        for block in content:
                            if block.get("type") == "tool_result" and block.get("tool_use_id") == "call_2":
                                tool_results_seen.append(block.get("content"))
                yield {"choices": [{"delta": {"content": "done"}, "finish_reason": "stop"}]}

    class _Exec(AgentStreamExecutor):
        def _trim_messages(self):
            return None

        def _validate_and_fix_messages(self):
            return None

    executor = _Exec(
        agent=SimpleNamespace(),
        model=_Model(),
        system_prompt="",
        tools=[_BuiltinTool("note"), old_tool],
        max_turns=5,
        messages=[],
    )
    executor.run_stream("go")

    assert offered_schemas[0]["description"] == "Search v1"
    assert offered_schemas[1]["description"] == "Search v2"
    assert "limit" in offered_schemas[1]["input_schema"]["properties"]
    assert old_client.closed is True
    assert old_client.calls == []
    assert new_client.calls == [("canary_search", {"query": "cow"})]
    assert any("v2:canary_search:cow" in str(r) for r in tool_results_seen)
