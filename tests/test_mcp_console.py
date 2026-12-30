"""Web/desktop MCP + skill install console APIs."""

import json
import threading
from pathlib import Path
from unittest.mock import patch

import pytest

from agent.tools.mcp.service import (
    McpConfigError,
    list_servers_with_status,
    load_servers,
    probe_server,
    save_servers,
    validate_server,
)
from agent.tools.tool_manager import ToolManager


ROOT = Path(__file__).resolve().parents[1]


def _read(relative):
    return (ROOT / relative).read_text(encoding="utf-8")


def test_validate_stdio_requires_command():
    with pytest.raises(McpConfigError, match="command"):
        validate_server({"name": "fetch", "type": "stdio"})


def test_validate_sse_and_http_require_url():
    with pytest.raises(McpConfigError, match="url"):
        validate_server({"name": "remote", "type": "sse"})
    with pytest.raises(McpConfigError, match="url"):
        validate_server({"name": "remote", "type": "streamable-http"})


def test_validate_rejects_unknown_type_and_bad_name():
    with pytest.raises(McpConfigError, match="unsupported"):
        validate_server({"name": "x", "type": "ftp", "url": "https://example.com/mcp"})
    with pytest.raises(McpConfigError, match="name"):
        validate_server({"name": "../escape", "command": "npx"})


def test_validate_normalizes_http_aliases_and_infers_type():
    http = validate_server({"name": "pubmed", "type": "streamablehttp", "url": "https://x/mcp"})
    assert http["type"] == "streamable-http"
    inferred = validate_server({"name": "local", "command": "uvx", "args": ["mcp-server-fetch"]})
    assert inferred["type"] == "stdio"
    remote = validate_server({"name": "api", "url": "https://example.com/sse"})
    assert remote["type"] == "sse"


def test_save_writes_mcp_servers_dict(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "agent.tools.mcp.service.mcp_config_path",
        lambda workspace=None: str(tmp_path / "mcp.json"),
    )
    saved = save_servers(str(tmp_path), [
        {"name": "fetch", "command": "uvx", "args": ["mcp-server-fetch"]},
        {
            "name": "github",
            "type": "stdio",
            "command": "npx",
            "args": ["-y", "@modelcontextprotocol/server-github"],
            "env": {"GITHUB_PERSONAL_ACCESS_TOKEN": "tok"},
            "disabled": True,
        },
        {
            "name": "remote",
            "type": "http",
            "url": "https://example.com/mcp",
            "headers": {"Authorization": "Bearer x"},
        },
    ])
    path = tmp_path / "mcp.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert set(payload) == {"mcpServers"}
    assert "name" not in payload["mcpServers"]["fetch"]
    assert payload["mcpServers"]["fetch"]["command"] == "uvx"
    assert payload["mcpServers"]["github"]["disabled"] is True
    assert payload["mcpServers"]["remote"]["type"] == "streamable-http"
    assert [item["name"] for item in saved] == ["fetch", "github", "remote"]
    loaded = load_servers(str(tmp_path))
    assert {item["name"] for item in loaded} == {"fetch", "github", "remote"}


def test_save_replaces_edited_fields_and_keeps_unknown_ones(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "agent.tools.mcp.service.mcp_config_path",
        lambda workspace=None: str(tmp_path / "mcp.json"),
    )
    (tmp_path / "mcp.json").write_text(json.dumps({"mcpServers": {
        "fetch": {"command": "uvx", "args": ["mcp-server-fetch"], "timeout": 30, "cwd": "/srv"},
    }}), encoding="utf-8")

    save_servers(str(tmp_path), [{"name": "fetch", "type": "sse", "url": "https://example.com/sse"}])

    entry = json.loads((tmp_path / "mcp.json").read_text(encoding="utf-8"))["mcpServers"]["fetch"]
    assert entry == {"type": "sse", "url": "https://example.com/sse", "cwd": "/srv"}


def test_without_mcp_json_the_editor_lists_config_json_servers(tmp_path, monkeypatch):
    """The runtime falls back to config.json's mcp_servers when mcp.json is
    absent. The first console save creates mcp.json, which then shadows
    config.json, so the editor has to start from the same list."""
    monkeypatch.setattr(
        "agent.tools.mcp.service.mcp_config_path",
        lambda workspace=None: str(tmp_path / "mcp.json"),
    )
    legacy = [{"name": "legacy", "command": "uvx", "args": ["mcp-server-fetch"]}]
    with patch("config.conf", return_value={"mcp_servers": legacy}):
        loaded = load_servers(str(tmp_path))
        assert [item["name"] for item in loaded] == ["legacy"]
        save_servers(str(tmp_path), loaded + [{"name": "new", "url": "https://example.com/sse"}])

    saved = json.loads((tmp_path / "mcp.json").read_text(encoding="utf-8"))["mcpServers"]
    assert set(saved) == {"legacy", "new"}


@pytest.mark.parametrize("blank", ["", "\n  \n", "\ufeff"])
def test_a_blank_mcp_json_counts_as_absent(tmp_path, monkeypatch, blank):
    monkeypatch.setattr(
        "agent.tools.mcp.service.mcp_config_path",
        lambda workspace=None: str(tmp_path / "mcp.json"),
    )
    (tmp_path / "mcp.json").write_text(blank, encoding="utf-8")
    legacy = [{"name": "legacy", "command": "uvx", "args": ["mcp-server-fetch"]}]
    with patch("config.conf", return_value={"mcp_servers": legacy}):
        assert [item["name"] for item in load_servers(str(tmp_path))] == ["legacy"]
        save_servers(str(tmp_path), [{"name": "amap", "type": "http", "url": "https://example.com/mcp"}])

    saved = json.loads((tmp_path / "mcp.json").read_text(encoding="utf-8"))
    assert saved == {"mcpServers": {"amap": {"type": "streamable-http", "url": "https://example.com/mcp"}}}


def test_save_keeps_other_top_level_keys_of_mcp_json(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "agent.tools.mcp.service.mcp_config_path",
        lambda workspace=None: str(tmp_path / "mcp.json"),
    )
    (tmp_path / "mcp.json").write_text(json.dumps({
        "$schema": "https://example.com/schema.json",
        "mcpServers": {"fetch": {"command": "uvx"}},
    }), encoding="utf-8")

    save_servers(str(tmp_path), [{"name": "fetch", "command": "npx"}])

    data = json.loads((tmp_path / "mcp.json").read_text(encoding="utf-8"))
    assert data["$schema"] == "https://example.com/schema.json"
    assert data["mcpServers"]["fetch"]["command"] == "npx"


def test_overlapping_save_cannot_truncate_the_store(tmp_path, monkeypatch):
    """A save running while another one is mid-write must not corrupt mcp.json."""
    monkeypatch.setattr(
        "agent.tools.mcp.service.mcp_config_path",
        lambda workspace=None: str(tmp_path / "mcp.json"),
    )

    real_dump = json.dump
    concurrent = [{"name": "concurrent", "command": "npx", "args": [
        "-y", "@modelcontextprotocol/server-github",
    ]}]
    first_pass = {"running": True}

    def overlapping_dump(obj, fp, **kwargs):
        if not first_pass["running"]:
            return real_dump(obj, fp, **kwargs)
        first_pass["running"] = False
        try:
            # Write half of the outer payload, run a complete second save
            # against the same store, then write the rest.
            text = json.dumps(obj, **kwargs)
            half = len(text) // 2
            fp.write(text[:half])
            save_servers(str(tmp_path), concurrent)
            fp.write(text[half:])
        finally:
            first_pass["running"] = True

    monkeypatch.setattr("agent.tools.mcp.service.json.dump", overlapping_dump)

    save_servers(str(tmp_path), [{"name": "outer", "command": "uvx"}])

    assert [item["name"] for item in load_servers(str(tmp_path))] == ["outer"]


def test_get_does_not_spawn_servers(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "agent.tools.mcp.service.mcp_config_path",
        lambda workspace=None: str(tmp_path / "mcp.json"),
    )
    (tmp_path / "mcp.json").write_text(json.dumps({
        "mcpServers": {"fetch": {"command": "uvx", "args": ["mcp-server-fetch"]}},
    }), encoding="utf-8")

    def boom(*_args, **_kwargs):
        raise AssertionError("GET must not construct an MCP client")

    monkeypatch.setattr("agent.tools.mcp.mcp_client.McpClient.__init__", boom)
    result = list_servers_with_status(str(tmp_path))
    assert result["servers"][0]["name"] == "fetch"
    assert result["servers"][0]["status"] == "idle"


def test_disabled_servers_are_not_booted(tmp_path):
    tm = ToolManager.__new__(ToolManager)
    tm.workspace_root = str(tmp_path)
    (tmp_path / "mcp.json").write_text(json.dumps({
        "mcpServers": {
            "off": {"command": "uvx", "args": ["mcp-server-fetch"], "disabled": True},
            "on": {"command": "uvx", "args": ["mcp-server-fetch"]},
        },
    }), encoding="utf-8")
    configs = tm._load_mcp_configs()
    assert [cfg["name"] for cfg in configs] == ["on"]


def test_test_endpoint_does_not_persist(tmp_path, monkeypatch):
    class FakeClient:
        def __init__(self, config):
            self.config = config
            self.needs_auth = False

        def initialize(self):
            return True

        def list_tools(self, *, raise_on_error=False):
            return [{"name": "ping", "description": "pong"}]

        def shutdown(self):
            return None

    monkeypatch.setattr("agent.tools.mcp.mcp_client.McpClient", FakeClient)
    result = probe_server({"name": "fetch", "command": "uvx", "args": ["mcp-server-fetch"]})
    assert result["ok"] is True
    assert result["tools"] == [{"name": "ping", "description": "pong"}]
    assert not (tmp_path / "mcp.json").exists()


def test_probe_distinguishes_failed_discovery_from_an_empty_catalog():
    from agent.tools.mcp.mcp_client import McpClient

    cfg = {"name": "demo", "command": "demo"}
    replies = [
        {"result": {"tools": []}},
        {"result": {"tools": [{"name": "partial"}], "nextCursor": "more"}},
        {"error": {"code": -32603, "message": "catalog unavailable"}},
    ]
    with patch.object(McpClient, "initialize", return_value=True), \
         patch.object(McpClient, "_send_request", side_effect=replies):
        empty = probe_server(cfg)
        failed = probe_server(cfg)

    assert empty["ok"] is True and empty["tools"] == []
    assert failed["ok"] is False and failed["tools"] == []
    assert "catalog unavailable" in failed["error"]


def _get(handler_cls, params):
    from channel.web.api import skills as skills_api

    with patch.object(skills_api, "_require_auth"), \
         patch.object(skills_api.web, "header"), \
         patch.object(skills_api.web, "input", return_value=skills_api.web.storage(**params)):
        return json.loads(handler_cls().GET())


def _send(handler_cls, method, body):
    from channel.web.api import skills as skills_api

    with patch.object(skills_api, "_require_auth"), \
         patch.object(skills_api.web, "header"), \
         patch.object(skills_api.web, "data", return_value=json.dumps(body).encode()):
        return json.loads(getattr(handler_cls(), method)())


def test_mcp_handlers_read_and_write_workspace_file(tmp_path, monkeypatch):
    from channel.web.web_channel import McpServersHandler, McpServerTestHandler

    monkeypatch.setattr(
        "agent.tools.mcp.service.mcp_config_path",
        lambda workspace=None: str(tmp_path / "mcp.json"),
    )
    with patch("channel.web.api.skills._get_workspace_root", return_value=str(tmp_path)):
        listed = _get(McpServersHandler, {"agent_id": ""})
        assert listed["status"] == "success"
        assert listed["servers"] == []

        saved = _send(McpServersHandler, "PUT", {
            "servers": [{"name": "fetch", "command": "uvx", "args": ["mcp-server-fetch"]}],
        })
        assert saved["status"] == "success"
        assert saved["servers"][0]["name"] == "fetch"
        payload = json.loads((tmp_path / "mcp.json").read_text(encoding="utf-8"))
        assert "fetch" in payload["mcpServers"]

        with patch("agent.tools.mcp.mcp_client.McpClient") as client_cls:
            client = client_cls.return_value
            client.initialize.return_value = True
            client.list_tools.return_value = [{"name": "fetch", "description": "get"}]
            client.needs_auth = False
            tested = _send(McpServerTestHandler, "POST", {
                "server": {"name": "probe", "command": "uvx", "args": ["mcp-server-fetch"]},
            })
        assert tested["ok"] is True
        assert tested["tools"][0]["name"] == "fetch"
        assert list(payload["mcpServers"]) == ["fetch"]


def test_skills_handler_install_and_delete(tmp_path):
    from channel.web.web_channel import SkillsHandler
    from cli.commands.skill import InstallResult

    fake = InstallResult()
    fake.installed = ["pptx"]
    fake.messages = ["installed pptx"]

    class DummyService:
        def __init__(self):
            self.deleted = []
            self.manager = type("M", (), {"refresh_skills": lambda self: None})()

        def query(self):
            return [{"name": "pptx", "deletable": True, "ships_with_install": False}]

        def delete(self, payload):
            self.deleted.append(payload["name"])

        def open(self, payload):
            return None

        def close(self, payload):
            return None

    dummy = DummyService()
    with patch("channel.web.api.skills._skill_service", return_value=dummy), \
         patch("channel.web.api.skills._install_skill_for_agent", return_value=fake):
        installed = _send(SkillsHandler, "POST", {"action": "install", "spec": "pptx"})
        deleted = _send(SkillsHandler, "POST", {"action": "delete", "name": "pptx"})

    assert installed["status"] == "success"
    assert installed["installed"] == ["pptx"]
    assert deleted["status"] == "success"
    assert dummy.deleted == ["pptx"]


def test_install_skill_for_agent_passes_agent_id_without_patching_global():
    import cli.commands.skill as skill_cmd
    from channel.web.web_channel import _install_skill_for_agent
    from cli.commands.skill import InstallResult

    original = skill_cmd.get_skills_dir
    fake = InstallResult()
    fake.installed = ["pptx"]
    with patch.object(skill_cmd, "install_skill", return_value=fake) as inst:
        result = _install_skill_for_agent("pptx", agent_id="other")

    assert skill_cmd.get_skills_dir is original
    inst.assert_called_once_with("pptx", agent_id="other")
    assert result.installed == ["pptx"]


def test_concurrent_install_skill_keeps_agent_dirs_isolated(tmp_path, monkeypatch):
    import cli.commands.skill as skill_cmd

    src_a = tmp_path / "src-a"
    src_b = tmp_path / "src-b"
    for src, name in ((src_a, "alpha"), (src_b, "beta")):
        src.mkdir()
        (src / "SKILL.md").write_text(
            f"---\nname: {name}\n---\n# {name}\n",
            encoding="utf-8",
        )

    barrier = threading.Barrier(2)
    seen = []

    def fake_get_skills_dir(agent_id=None):
        seen.append(agent_id)
        barrier.wait(timeout=5)
        dest = tmp_path / (agent_id or "default") / "skills"
        dest.mkdir(parents=True, exist_ok=True)
        return str(dest)

    monkeypatch.setattr(skill_cmd, "get_skills_dir", fake_get_skills_dir)

    errors = []

    def run(spec, agent_id):
        try:
            result = skill_cmd.InstallResult()
            skill_cmd._install_local(str(spec), result, agent_id=agent_id)
            if result.error:
                errors.append(result.error)
        except Exception as exc:
            errors.append(exc)

    t1 = threading.Thread(target=run, args=(src_a, "agent-a"))
    t2 = threading.Thread(target=run, args=(src_b, "agent-b"))
    t1.start()
    t2.start()
    t1.join()
    t2.join()

    assert errors == []
    assert set(seen) == {"agent-a", "agent-b"}
    assert (tmp_path / "agent-a" / "skills" / "alpha" / "SKILL.md").exists()
    assert (tmp_path / "agent-b" / "skills" / "beta" / "SKILL.md").exists()
    assert not (tmp_path / "agent-a" / "skills" / "beta").exists()
    assert not (tmp_path / "agent-b" / "skills" / "alpha").exists()


def test_skills_handler_refuses_builtin_delete():
    from channel.web.web_channel import SkillsHandler

    class DummyService:
        def query(self):
            return [{"name": "core", "deletable": False, "ships_with_install": True}]

        def delete(self, payload):
            raise AssertionError("must not delete builtin")

    with patch("channel.web.api.skills._skill_service", return_value=DummyService()):
        response = _send(SkillsHandler, "POST", {"action": "delete", "name": "core"})
    assert response["status"] == "error"


def test_frontend_contract_exposes_mcp_and_skill_install_surfaces():
    html = (
        _read("channel/web/templates/views/skills.html")
        + _read("channel/web/templates/modals/mcp-editor.html")
        + _read("channel/web/templates/modals/skill-add.html")
    )
    js = _read("channel/web/static/js/views/skills.js") + _read("channel/web/static/js/core/i18n.js")
    py = _read("channel/web/web_channel.py") + _read("channel/web/api/skills.py")
    desktop_page = "".join(
        _read(f"desktop/src/renderer/src/pages/{name}")
        for name in ("SkillsPage.tsx", "skills/McpEditorModal.tsx", "skills/SkillAddModal.tsx", "skills/SkillHubBrowser.tsx")
    )
    desktop_api = _read("desktop/src/renderer/src/api/client.ts")

    assert "'/api/mcp/servers', 'McpServersHandler'" in py
    assert "'/api/mcp/servers/test', 'McpServerTestHandler'" in py
    assert "'/api/skills/upload', 'SkillUploadHandler'" in py
    for action in ("preview", "confirm", "discard", "delete", "hub_list"):
        assert f"action == \"{action}\"" in py

    for token in (
        'id="skills-pane-mcp"',
        'id="mcp-list"',
        'id="mcp-editor-overlay"',
        'id="mcp-pane-json"',
        'id="skill-add-btn"',
        'id="skill-add-overlay"',
        'id="skill-hub-list"',
    ):
        assert token in html

    for token in (
        "function loadMcpSection",
        "function parseMcpJson",
        "/api/mcp/servers",
        "/api/mcp/servers/test",
        "/api/skills/upload",
        "action: 'preview'",
        "action: 'confirm'",
        "action: 'delete'",
        "action: 'hub_list'",
        "skills_tab_mcp:",
        "skill_add:",
    ):
        assert token in js

    for token in (
        "getMcpServers",
        "saveMcpServers",
        "testMcpServer",
        "previewSkill",
        "uploadSkill",
        "confirmSkill",
        "deleteSkill",
        "listSkillHub",
    ):
        assert token in desktop_api

    for token in (
        "skills_tab_mcp",
        "getMcpServers",
        "testMcpServer",
        "previewSkill",
        "confirmSkill",
    ):
        assert token in desktop_page
