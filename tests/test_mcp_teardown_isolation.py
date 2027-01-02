"""Teardown of an MCP server on one ToolManager must stay isolated from other Agents.

Each Agent workspace gets its own ToolManager while sharing a process-wide
McpClientRegistry. When two Agents configure distinct servers under the same
name (e.g. "filesystem"), tearing down Agent A's server must close and evict
only Agent A's client without killing Agent B's live client. Likewise, when two
Agents share one pooled client, detaching it from Agent A must keep the client
alive until no other ToolManager still references it.
"""

import pytest

from agent.tools.mcp import mcp_client
from agent.tools.mcp.mcp_client import McpClientRegistry
from agent.tools.tool_manager import ToolManager


class _FakeMcpClient:
    created: list["_FakeMcpClient"] = []

    def __init__(self, config: dict):
        self.config = dict(config)
        self.closed = False
        self.shutdown_calls = 0
        self.created.append(self)

    def initialize(self) -> bool:
        return True

    def list_tools(self, raise_on_error: bool = False):
        return [
            {
                "name": "read_file",
                "description": f"read via {self.config.get('command')}",
                "inputSchema": {"type": "object", "properties": {}},
            }
        ]

    def call_tool(self, name: str, arguments: dict) -> str:
        if self.closed:
            raise RuntimeError(f"client {self.config.get('command')} already closed")
        return f"{self.config.get('command')}:{name}"

    def shutdown(self):
        self.closed = True
        self.shutdown_calls += 1


def _reset_mcp_state():
    ToolManager.reset_instances()
    registry = McpClientRegistry()
    with registry._registry_lock:
        registry._clients.clear()
    with registry._shared_pool_lock:
        registry._shared_pool.clear()
    _FakeMcpClient.created.clear()


@pytest.fixture(autouse=True)
def _clean_mcp_singletons():
    _reset_mcp_state()
    yield
    _reset_mcp_state()


def _make_tool_manager(workspace, monkeypatch) -> ToolManager:
    monkeypatch.setattr("common.state_dir.real_state_root", lambda: str(workspace))
    return ToolManager()


def test_teardown_same_server_name_isolates_other_agent_and_closes_own_client(tmp_path, monkeypatch):
    monkeypatch.setattr(mcp_client, "McpClient", _FakeMcpClient)
    ws_a = tmp_path / "ws-a"
    ws_b = tmp_path / "ws-b"
    ws_a.mkdir()
    ws_b.mkdir()

    tm_a = _make_tool_manager(ws_a, monkeypatch)
    tm_b = _make_tool_manager(ws_b, monkeypatch)

    tm_a._load_mcp_tools_async([{"name": "filesystem", "command": "fs-a", "type": "stdio"}])
    tm_b._load_mcp_tools_async([{"name": "filesystem", "command": "fs-b", "type": "stdio"}])

    assert len(_FakeMcpClient.created) == 2
    client_a, client_b = _FakeMcpClient.created
    assert client_a is not client_b

    # Even though tm_b loaded second and overwrote registry._clients["filesystem"],
    # tearing down tm_a must close client_a (not client_b) and leave tm_b healthy.
    tm_a._teardown_mcp_server("filesystem")

    assert client_a.closed is True
    assert client_a.shutdown_calls == 1
    assert client_b.closed is False
    assert client_b.shutdown_calls == 0

    registry = McpClientRegistry()
    assert client_a not in registry._shared_pool.values()
    assert client_b in registry._shared_pool.values()
    assert registry._clients.get("filesystem") is client_b

    res = tm_b._mcp_tool_instances["read_file"].execute({})
    assert res.status == "success"
    assert res.result == "fs-b:read_file"


def test_teardown_reverse_order_restores_remaining_managers_client_in_registry(tmp_path, monkeypatch):
    monkeypatch.setattr(mcp_client, "McpClient", _FakeMcpClient)
    ws_a = tmp_path / "ws-a"
    ws_b = tmp_path / "ws-b"
    ws_a.mkdir()
    ws_b.mkdir()

    tm_a = _make_tool_manager(ws_a, monkeypatch)
    tm_b = _make_tool_manager(ws_b, monkeypatch)

    tm_a._load_mcp_tools_async([{"name": "filesystem", "command": "fs-a", "type": "stdio"}])
    tm_b._load_mcp_tools_async([{"name": "filesystem", "command": "fs-b", "type": "stdio"}])
    client_a, client_b = _FakeMcpClient.created

    # Tearing down tm_b (which wrote registry._clients["filesystem"] last)
    # must close only client_b and restore client_a in registry._clients.
    tm_b._teardown_mcp_server("filesystem")

    assert client_b.closed is True
    assert client_a.closed is False
    registry = McpClientRegistry()
    assert registry._clients.get("filesystem") is client_a
    assert tm_a._mcp_tool_instances["read_file"].execute({}).status == "success"


def test_teardown_preserves_shared_pooled_client_while_other_manager_uses_it(tmp_path, monkeypatch):
    monkeypatch.setattr(mcp_client, "McpClient", _FakeMcpClient)
    shared_mcp_json = tmp_path / "shared_mcp.json"
    ws_a = tmp_path / "ws-a"
    ws_b = tmp_path / "ws-b"
    ws_a.mkdir()
    ws_b.mkdir()

    tm_a = _make_tool_manager(ws_a, monkeypatch)
    tm_b = _make_tool_manager(ws_b, monkeypatch)
    monkeypatch.setattr(tm_a, "_mcp_json_path", lambda: str(shared_mcp_json))
    monkeypatch.setattr(tm_b, "_mcp_json_path", lambda: str(shared_mcp_json))

    cfg = [{"name": "shared", "command": "shared-cmd", "type": "stdio"}]
    tm_a._load_mcp_tools_async(cfg)
    tm_b._load_mcp_tools_async(cfg)

    assert len(_FakeMcpClient.created) == 1
    shared_client = _FakeMcpClient.created[0]

    # Detaching from tm_a must keep the shared client alive for tm_b.
    tm_a._teardown_mcp_server("shared")
    assert shared_client.closed is False
    assert "read_file" not in tm_a._mcp_tool_instances
    assert tm_b._mcp_tool_instances["read_file"].execute({}).status == "success"

    # Once the last manager detaches, the shared client is evicted and shut down.
    tm_b._teardown_mcp_server("shared")
    assert shared_client.closed is True
    assert shared_client.shutdown_calls == 1
    assert shared_client not in McpClientRegistry()._shared_pool.values()


def test_teardown_fallback_still_closes_untracked_registry_client_without_touching_other_managers(tmp_path, monkeypatch):
    monkeypatch.setattr(mcp_client, "McpClient", _FakeMcpClient)
    ws_a = tmp_path / "ws-a"
    ws_b = tmp_path / "ws-b"
    ws_a.mkdir()
    ws_b.mkdir()

    # Even when tm_a has an empty _mcp_clients dict (from __init__), tearing down
    # a server present only in registry._clients still works if no other manager owns it,
    # while never touching a server owned by tm_b.
    tm_a = _make_tool_manager(ws_a, monkeypatch)
    tm_b = _make_tool_manager(ws_b, monkeypatch)
    tm_b._load_mcp_tools_async([{"name": "owned_by_b", "command": "cmd-b", "type": "stdio"}])
    client_b = _FakeMcpClient.created[0]

    tm_a._mcp_registry = McpClientRegistry()
    tm_a._teardown_mcp_server("owned_by_b")
    assert client_b.closed is False

    untracked = _FakeMcpClient({"name": "legacy", "command": "legacy"})
    with tm_a._mcp_registry._registry_lock:
        tm_a._mcp_registry._clients["legacy"] = untracked
    tm_a._teardown_mcp_server("legacy")
    assert untracked.closed is True
