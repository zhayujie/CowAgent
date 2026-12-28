"""The runtime must read a BOM-prefixed mcp.json the way the console does.

Windows Notepad and PowerShell 5.1 save UTF-8 with a BOM. The console reader
(``service.load_servers``) already opens mcp.json as utf-8-sig, so it lists
the servers, but the runtime loader in ``ToolManager`` used plain utf-8: the
BOM made ``json.loads`` fail and every server in the file was dropped.
"""

import json
import os

from agent.tools.mcp import service
from agent.tools.tool_manager import ToolManager

SERVERS = {"mcpServers": {"demo": {"command": "npx", "args": ["-y", "demo"]}}}


def _write_bom_mcp_json(workspace):
    path = service.mcp_config_path(workspace)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8-sig") as f:
        json.dump(SERVERS, f)


def _manager(workspace):
    manager = ToolManager.__new__(ToolManager)
    manager.workspace_root = workspace
    return manager


def test_runtime_loads_bom_mcp_json(tmp_path):
    _write_bom_mcp_json(str(tmp_path))

    names = {s["name"] for s in _manager(str(tmp_path))._load_mcp_configs()}

    assert names == {"demo"}
    assert {s["name"] for s in service.load_servers(str(tmp_path))} == names


def test_reload_path_accepts_bom_mcp_json(tmp_path):
    _write_bom_mcp_json(str(tmp_path))

    configs = _manager(str(tmp_path))._load_mcp_configs(strict=True)

    assert [c["name"] for c in configs] == ["demo"]
