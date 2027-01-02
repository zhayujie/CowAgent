import json
from unittest.mock import patch

import pytest

from agent.tools.mcp.service import load_servers, probe_server, save_servers, validate_server


@pytest.fixture
def config_path(tmp_path, monkeypatch):
    path = tmp_path / "mcp.json"
    monkeypatch.setattr(
        "agent.tools.mcp.service.mcp_config_path",
        lambda workspace=None: str(path),
    )
    return path


@pytest.mark.parametrize("empty", ["", " "])
def test_validate_preserves_empty_list_arguments(empty):
    args = ["--prefix", empty, "--transport", "stdio"]
    entry = validate_server({"name": "server", "command": "mcp-server", "args": args})
    assert entry["args"] == args


def test_saving_another_server_preserves_existing_empty_arguments(tmp_path, config_path):
    args = ["-c", "print('ok')", ""]
    config_path.write_text(json.dumps({"mcpServers": {
        "existing": {"type": "stdio", "command": "python", "args": args},
    }}), encoding="utf-8")

    loaded = load_servers(str(tmp_path))
    save_servers(str(tmp_path), loaded + [
        {"name": "remote", "type": "sse", "url": "https://example.com/sse"},
    ])

    saved = json.loads(config_path.read_text(encoding="utf-8"))["mcpServers"]
    assert saved["existing"]["args"] == args


def test_probe_passes_empty_arguments_to_mcp_server():
    args = ["--prefix", "", "--verbose"]
    with patch("agent.tools.mcp.mcp_client.McpClient") as client_class:
        client = client_class.return_value
        client.initialize.return_value = True
        client.list_tools.return_value = []
        result = probe_server({"name": "server", "command": "mcp-server", "args": args})

    assert result["ok"] is True
    assert client_class.call_args.args[0]["args"] == args
    client.shutdown.assert_called_once()


def test_argument_normalization_keeps_existing_conversions():
    entry = validate_server({"name": "server", "command": "mcp-server", "args": [None, 8080, "--name"]})
    assert entry["args"] == ["8080", "--name"]
    text = validate_server({"name": "server", "command": "mcp-server", "args": "--name,  value"})
    assert text["args"] == ["--name", "value"]
