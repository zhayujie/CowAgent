"""A hand edit to mcp.json applies before the next model call, not the next message.

The executor reconciles its tools with the MCP registry before every model
call, but the registry used to re-read mcp.json only in the post-reply hot
reload. A server disabled by hand therefore stayed callable for one more turn.
"""

import json
import os
import threading
from types import SimpleNamespace

import agent.tools as tools_pkg
from agent.protocol.agent_stream import AgentStreamExecutor
from agent.tools.base_tool import BaseTool, ToolResult
from agent.tools.mcp import service
from agent.tools.mcp.mcp_tool import McpTool
from agent.tools.tool_manager import ToolManager
from config import conf

SERVER = {"command": "npx", "args": ["canary"]}


class _FakeClient:
    def __init__(self):
        self.shutdowns = 0

    def shutdown(self):
        self.shutdowns += 1


class _FakeRegistry:
    def __init__(self, client):
        self._registry_lock = threading.Lock()
        self._shared_pool_lock = threading.Lock()
        self._shared_pool = {}
        self._clients = {"canary": client}


class _Note(BaseTool):
    name = "note"
    description = "Write a note."
    params = {"type": "object", "properties": {}}

    def execute(self, params):
        return ToolResult.success("noted")


def _write_mcp_json(workspace, server):
    path = service.mcp_config_path(str(workspace))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"mcpServers": {"canary": server}}, f)


def _manager(workspace, client, tool):
    """A manager that has booted the canary server from the current mcp.json."""
    manager = ToolManager.__new__(ToolManager)
    manager.workspace_root = str(workspace)
    manager._mcp_lock = threading.Lock()
    manager._mcp_registry = _FakeRegistry(client)
    manager._mcp_tool_instances = {tool.name: tool}
    manager._mcp_vector_lock = threading.Lock()
    manager._mcp_tool_vectors = {}
    manager._mcp_status = {"canary": "ready"}
    manager._mcp_active_configs = {
        cfg.get("name"): cfg for cfg in manager._load_mcp_configs(strict=True)
    }
    manager._mcp_signature = manager._read_mcp_json_signature()
    return manager


def _tool_names(request):
    return sorted((t.get("function") or t).get("name") for t in (request.tools or []))


def test_a_server_disabled_mid_run_is_gone_on_the_next_model_call(tmp_path, monkeypatch):
    monkeypatch.setitem(conf(), "mcp_servers", [])
    _write_mcp_json(tmp_path, SERVER)
    client = _FakeClient()
    canary = McpTool(client, {"name": "canary_write", "inputSchema": {"type": "object"}}, "canary")
    manager = _manager(tmp_path, client, canary)
    monkeypatch.setattr(tools_pkg, "ToolManager", lambda *a, **k: manager)

    offered = []

    class _Model:
        model = "test-model"

        def call_stream(self, request):
            offered.append(_tool_names(request))
            if len(offered) == 1:
                # The user disables the server by hand while the run is in progress.
                _write_mcp_json(tmp_path, {**SERVER, "disabled": True})
                yield {"choices": [{"delta": {"tool_calls": [{
                    "index": 0, "id": "c1", "type": "function",
                    "function": {"name": "note", "arguments": "{}"},
                }]}, "finish_reason": "tool_calls"}]}
            else:
                yield {"choices": [{"delta": {"content": "done"}, "finish_reason": "stop"}]}

    class _Exec(AgentStreamExecutor):
        def _trim_messages(self):
            return None

        def _validate_and_fix_messages(self):
            return None

    executor = _Exec(
        agent=SimpleNamespace(), model=_Model(), system_prompt="",
        tools=[_Note(), canary], max_turns=4, messages=[],
    )
    executor.run_stream("go")

    assert offered[0] == ["canary_write", "note"]
    assert offered[1] == ["note"], "the disabled server's tool was still offered"
    assert client.shutdowns == 1


def test_a_failed_refresh_still_syncs_the_registry(tmp_path, monkeypatch):
    calls = []

    class _Manager:
        def refresh_mcp_if_changed(self):
            calls.append("refresh")
            raise RuntimeError("unreadable mcp.json")

        def sync_mcp_into_agent(self, agent):
            calls.append("sync")
            return ([], [])

    monkeypatch.setattr(tools_pkg, "ToolManager", lambda *a, **k: _Manager())

    class _Model:
        model = "test-model"

        def call_stream(self, request):
            yield {"choices": [{"delta": {"content": "done"}, "finish_reason": "stop"}]}

    class _Exec(AgentStreamExecutor):
        def _trim_messages(self):
            return None

        def _validate_and_fix_messages(self):
            return None

    _Exec(agent=SimpleNamespace(), model=_Model(), system_prompt="", tools=[], max_turns=2,
          messages=[]).run_stream("go")

    assert calls[:2] == ["refresh", "sync"]
