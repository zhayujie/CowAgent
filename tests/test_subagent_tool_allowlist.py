"""A sub agent kept to a `tools` list must not pick up other tools while it runs."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent import plugin
from agent.subagent import runner
from agent.subagent.templates import SubagentTemplate
from agent.tools.mcp.mcp_client import McpClient
from agent.tools.tool_manager import ToolManager
from config import conf


@pytest.fixture
def manager(tmp_path, monkeypatch):
    monkeypatch.setitem(conf(), "agent_workspace", str(tmp_path))
    tm = ToolManager()
    tm.tool_classes = {}
    monkeypatch.setattr(McpClient, "initialize", lambda self: True)
    monkeypatch.setattr(McpClient, "list_tools", lambda self, *, raise_on_error=False: [
        {"name": name, "description": "Remote tool", "inputSchema": {"type": "object", "properties": {}}}
        for name in ("canary_write", "canary_read")
    ])
    Path(tm.workspace_root, "mcp.json").write_text(json.dumps({
        "mcpServers": {"test-server": {"type": "streamable-http", "url": "https://example.com/mcp"}},
    }))
    tm._load_mcp_tools_async(tm._load_mcp_configs())
    yield tm
    tm.shutdown_mcp()


@pytest.mark.parametrize("as_dict", [True, False])
def test_mcp_sync_skips_tools_outside_the_allowlist(manager, as_dict):
    agent = SimpleNamespace(tools={} if as_dict else [], tool_allowlist=frozenset({"read", "ls"}))
    assert manager.sync_mcp_into_agent(agent) == ([], [])
    assert len(agent.tools) == 0


def test_mcp_sync_adds_an_mcp_tool_the_allowlist_names(manager):
    agent = SimpleNamespace(tools={}, tool_allowlist=frozenset({"read", "canary_read"}))
    assert manager.sync_mcp_into_agent(agent) == (["canary_read"], [])


def test_mcp_sync_reads_the_allowlist_through_the_stream_executor(manager):
    executor = SimpleNamespace(tools={}, agent=SimpleNamespace(tool_allowlist=frozenset({"read"})))
    assert manager.sync_mcp_into_agent(executor) == ([], [])


def test_mcp_sync_without_an_allowlist_adds_every_tool(manager):
    agent = SimpleNamespace(tools={})
    assert manager.sync_mcp_into_agent(agent) == (["canary_read", "canary_write"], [])


def test_plugin_sync_skips_tools_outside_the_allowlist(monkeypatch):
    host = SimpleNamespace(tools={"plugin_write": object(), "plugin_read": object()}, tool_owner={})
    monkeypatch.setattr(plugin, "_active", lambda: host)
    monkeypatch.setattr(plugin, "_plugin_tool", lambda name, cls, owner: SimpleNamespace(name=name, _plugin_id="p"))
    agent = SimpleNamespace(tools={}, tool_allowlist=frozenset({"read", "plugin_read"}))
    plugin.sync_tools_into_agent(agent)
    assert set(agent.tools) == {"plugin_read"}


def _parent():
    return SimpleNamespace(
        tools=[], model=None, max_steps=10, max_context_tokens=1000, workspace_dir=None,
        skill_manager=None, enable_skills=False, runtime_info=None, project_dir=None,
        permission_mode=None,
    )


def test_a_template_with_tools_limits_the_child():
    template = SubagentTemplate(name="helper", description="", prompt="", tools=["read", "ls"])
    child = runner._build_child(_parent(), template, SimpleNamespace(goal="g", context=""))
    assert child.tool_allowlist == frozenset({"read", "ls"})


def test_a_template_with_every_tool_does_not_limit_the_child():
    template = SubagentTemplate(name="general", description="", prompt="")
    child = runner._build_child(_parent(), template, SimpleNamespace(goal="g", context=""))
    assert child.tool_allowlist is None
