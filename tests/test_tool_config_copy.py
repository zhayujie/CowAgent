# encoding:utf-8
"""A tool's config is its own copy, not the live `tools.<name>` section of
config.json: per-run values written into it must not end up saved to disk."""
from agent.tools.tool_manager import ToolManager
from agent.tools.vision.vision import Vision
from config import conf


def test_tool_config_is_not_the_live_config_dict(monkeypatch):
    live = {"model": "m"}
    monkeypatch.setitem(conf(), "tools", {"vision": live})
    # Bypass the per-instance singleton so the shared manager is left alone.
    manager = object.__new__(ToolManager)
    manager.tool_classes = {"vision": Vision}
    manager.tool_configs = conf()["tools"]

    tool = manager.create_tool("vision")
    tool.config["cwd"] = "/some/agent/workspace"
    assert tool.config["model"] == "m"
    assert "cwd" not in live
