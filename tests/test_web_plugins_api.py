# encoding:utf-8
"""Offline tests for /api/plugins endpoints, guards, path sandboxing and UI wiring."""

import io
import json
import os
import re
import textwrap
from urllib.parse import urlencode

import pytest

import agent.plugin as plugin_api
from agent.guest.contacts import Access, use_access
from agent.plugin.admin import _format_permissions, register_admin_command
from agent.plugin.host import PluginHost
from channel.web import web_channel
from channel.web.api import plugins as plugins_api
from channel.web.core import _common, template
from channel.web.core.request_guard import GuardPolicy, guard_requests


def _write_plugin(root, plugin_id, code, manifest=None, extra_files=None):
    plugin_dir = root / plugin_id
    plugin_dir.mkdir(parents=True, exist_ok=True)
    default_manifest = (
        f"id: {plugin_id}\n"
        f"name: {plugin_id.title()} Plugin\n"
        f"version: 1.0.0\n"
        f"description: Demo plugin {plugin_id}\n"
    )
    (plugin_dir / "plugin.yaml").write_text(manifest or default_manifest, encoding="utf-8", newline="\n")
    (plugin_dir / "__init__.py").write_text(textwrap.dedent(code), encoding="utf-8", newline="\n")
    for rel, content in (extra_files or {}).items():
        path = plugin_dir / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            path.write_bytes(content)
        else:
            path.write_text(content, encoding="utf-8", newline="\n")
    return plugin_dir


@pytest.fixture
def host(tmp_path, monkeypatch):
    h = PluginHost(
        builtin_dir=tmp_path / "builtin",
        user_dir=tmp_path / "user",
        state_file=tmp_path / "plugins.json",
    )
    register_admin_command(h)
    h.loaded = True
    monkeypatch.setattr(plugin_api, "_host", h)
    monkeypatch.setattr(_common, "_get_web_password", lambda: "")
    yield h
    h._pool.shutdown(wait=False)


@pytest.fixture
def wsgi_client(host):
    app = web_channel.build_app().wsgifunc()

    def request(method, path, body=None, query=None, headers=None, env_extra=None):
        raw = b""
        req_headers = dict(headers or {})
        if body is not None:
            raw = body.encode("utf-8") if isinstance(body, str) else json.dumps(body).encode("utf-8")
            req_headers.setdefault("Content-Type", "application/json")
        env = {
            "REQUEST_METHOD": method.upper(),
            "PATH_INFO": path,
            "QUERY_STRING": urlencode(query or {}),
            "CONTENT_LENGTH": str(len(raw)),
            "CONTENT_TYPE": req_headers.get("Content-Type", ""),
            "HTTP_HOST": "127.0.0.1:9899",
            "REMOTE_ADDR": "127.0.0.1",
            "SERVER_NAME": "127.0.0.1",
            "SERVER_PORT": "9899",
            "wsgi.url_scheme": "http",
            "wsgi.input": io.BytesIO(raw),
            "wsgi.errors": io.StringIO(),
        }
        for key, value in req_headers.items():
            norm = key.upper().replace("-", "_")
            if norm not in ("CONTENT_TYPE", "CONTENT_LENGTH"):
                env[f"HTTP_{norm}"] = value
        if env_extra:
            env.update(env_extra)
        seen = {}

        def start_response(status, resp_headers, exc_info=None):
            seen["status"] = status
            seen["code"] = int(status.split()[0])
            seen["headers"] = dict(resp_headers)

        chunks = b"".join(app(env, start_response))
        text = chunks.decode("utf-8", errors="replace")
        try:
            payload = json.loads(text)
        except Exception:
            payload = text
        return seen["code"], payload, seen["headers"]

    return request


HOOKS_PLUGIN = """
from agent.tools.base_tool import BaseTool, ToolResult

class PingTool(BaseTool):
    name = "plugin_ping"
    description = "ping"
    params = {"type": "object", "properties": {}}

    def execute(self, args):
        return ToolResult.success("pong")

def apply(ctx):
    ctx.tool(PingTool)
    ctx.command("pingcmd", lambda args, ev: f"pong:{ctx.config.get('prefix', '')}:{args}", help="reply pong")
    @ctx.on("message.in", modify=True, channel="feishu")
    def rewrite_feishu(ev):
        ev.text = ev.text
    @ctx.on("turn.end")
    def audit_turn(ev):
        pass
    @ctx.on("identity.resolve", modify=True)
    def resolve_sender(ev):
        pass
"""

HOOKS_MANIFEST = """
id: hooks-demo
name: Hooks Demo
version: 2.1.0
description: Inspect gates, triggers and logic
author: tester
permissions:
  - network
  - fs.write
  - hook.modify
  - identity
config:
  prefix:
    title: Prefix
    description: Prefix prepended to replies
    type: string
    default: hi
  retries:
    title: Retries
    type: integer
    default: 2
  strict: true
"""


# -- listing, gates, triggers, provides, errors -------------------------------

def test_list_empty_state(wsgi_client, host):
    code, data, _ = wsgi_client("GET", "/api/plugins")
    assert code == 200
    assert data["status"] == "success"
    assert data["plugins"] == []
    assert data["plugin_dir"] == str(host.user_dir)


def test_list_exposes_gates_triggers_logic_provides_and_errors(wsgi_client, host):
    _write_plugin(host.user_dir, "hooks-demo", HOOKS_PLUGIN, manifest=HOOKS_MANIFEST)
    _write_plugin(host.user_dir, "broken", "def apply(ctx):\n    raise RuntimeError('kaboom')\n")
    _write_plugin(host.builtin_dir, "core-helper", "def apply(ctx):\n    pass\n")
    host.discover()
    assert host.enable("hooks-demo")[0]
    assert not host.enable("broken")[0]

    code, data, _ = wsgi_client("GET", "/api/plugins")
    assert code == 200
    by_id = {item["id"]: item for item in data["plugins"]}
    assert set(by_id) == {"broken", "core-helper", "hooks-demo"}

    demo = by_id["hooks-demo"]
    assert demo["enabled"] is True
    assert demo["editable"] is True
    assert demo["version"] == "2.1.0"
    assert demo["permission_summary"] == _format_permissions(host, "hooks-demo")
    assert demo["provides"]["tools"] == ["plugin_ping"]
    assert demo["provides"]["commands"] == ["pingcmd"]
    assert demo["provides"]["hooks"] == ["identity.resolve", "message.in", "turn.end"]

    gates = demo["gates"]
    assert gates["writes"] is True
    assert gates["permissions"] == ["network", "fs.write", "hook.modify", "identity"]
    hooks_by_event = {h["event"]: h for h in gates["hooks"]}
    assert hooks_by_event["message.in"]["mode"] == "modify"
    assert hooks_by_event["message.in"]["required_permission"] == "hook.modify"
    assert hooks_by_event["message.in"]["channel"] == "feishu"
    assert hooks_by_event["turn.end"]["mode"] == "observe"
    assert hooks_by_event["turn.end"]["required_permission"] is None
    assert hooks_by_event["identity.resolve"]["mode"] == "modify"
    assert hooks_by_event["identity.resolve"]["required_permission"] == "identity"

    triggers = demo["triggers"]
    assert triggers["events"] == ["identity.resolve", "message.in", "turn.end"]
    assert triggers["channels"] == ["feishu"]
    assert triggers["config"] == {"prefix": "hi", "retries": 2, "strict": True}
    schema_by_key = {f["key"]: f for f in triggers["config_schema"]}
    assert schema_by_key["prefix"]["title"] == "Prefix"
    assert schema_by_key["retries"]["type"] == "integer"
    assert schema_by_key["strict"]["type"] == "boolean"

    logic = demo["logic"]
    assert logic["entry"] == "__init__.py"
    assert logic["manifest_file"] == "plugin.yaml"
    assert logic["handlers"]["tools"] == ["plugin_ping"]
    assert logic["handlers"]["commands"][0]["name"] == "pingcmd"

    broken = by_id["broken"]
    assert broken["enabled"] is False
    assert "kaboom" in broken["error"]

    core = by_id["core-helper"]
    assert core["builtin"] is True
    assert core["editable"] is False


# -- detail, file listing, source reading & path traversal protection ---------

def test_detail_and_source_reading(wsgi_client, host):
    _write_plugin(
        host.user_dir,
        "reader",
        "def apply(ctx):\n    pass\n",
        extra_files={
            "helpers/util.py": "VALUE = 42\n",
            "assets/icon.bin": b"\x00\x01\x02\x03",
            "__pycache__/ignored.pyc": b"\x00",
        },
    )
    host.discover()

    code, data, _ = wsgi_client("GET", "/api/plugins/reader")
    assert code == 200
    assert data["plugin"]["id"] == "reader"
    file_paths = [f["path"] for f in data["files"]]
    assert file_paths[0] == "plugin.yaml"
    assert file_paths[1] == "__init__.py"
    assert "helpers/util.py" in file_paths
    assert not any("__pycache__" in p for p in file_paths)
    assert data["source"]["path"] == "__init__.py"
    assert "def apply" in data["source"]["content"]
    assert data["source"]["editable"] is True

    code, sub, _ = wsgi_client("GET", "/api/plugins/reader/source", query={"path": "helpers/util.py"})
    assert code == 200
    assert sub["source"]["content"] == "VALUE = 42\n"

    code, binary, _ = wsgi_client("GET", "/api/plugins/reader/source", query={"path": "assets/icon.bin"})
    assert code == 200
    assert binary["source"]["binary"] is True
    assert binary["source"]["editable"] is False


@pytest.mark.parametrize("bad_path", [
    "../secret.txt",
    "helpers/../../secret.txt",
    "/etc/passwd",
    "C:\\Windows\\win.ini",
    "~root/.ssh/id_rsa",
    "plugin.yaml\x00.txt",
])
def test_source_read_and_write_reject_path_traversal(wsgi_client, host, bad_path):
    (host.user_dir).mkdir(parents=True, exist_ok=True)
    secret = host.user_dir / "secret.txt"
    secret.write_text("TOP_SECRET", encoding="utf-8")
    _write_plugin(host.user_dir, "safe", "def apply(ctx):\n    pass\n")
    host.discover()

    code, data, _ = wsgi_client("GET", "/api/plugins/safe/source", query={"path": bad_path})
    assert code in (400, 403)
    assert data["status"] == "error"
    assert "TOP_SECRET" not in json.dumps(data)

    code, data, _ = wsgi_client("GET", "/api/plugins/safe", query={"path": bad_path})
    assert code in (400, 403)
    assert data["status"] == "error"

    code, data, _ = wsgi_client("PUT", "/api/plugins/safe/source", body={"path": bad_path, "content": "pwned"})
    assert code in (400, 403)
    assert secret.read_text(encoding="utf-8") == "TOP_SECRET"


def test_source_rejects_symlink_escape(wsgi_client, host, tmp_path, monkeypatch):
    outside = tmp_path / "outside.txt"
    outside.write_text("OUTSIDE", encoding="utf-8", newline="\n")
    plugin_dir = _write_plugin(host.user_dir, "symtest", "def apply(ctx):\n    pass\n")
    link = plugin_dir / "escape.txt"
    created_real_symlink = False
    try:
        link.symlink_to(outside)
        created_real_symlink = True
    except OSError:
        link.write_text("placeholder", encoding="utf-8", newline="\n")
        orig_is_symlink = plugins_api.Path.is_symlink

        def fake_is_symlink(self):
            if self.name == "escape.txt":
                return True
            return orig_is_symlink(self)

        monkeypatch.setattr(plugins_api.Path, "is_symlink", fake_is_symlink)
    host.discover()

    code, data, _ = wsgi_client("GET", "/api/plugins/symtest/source", query={"path": "escape.txt"})
    assert code == 403
    assert data["status"] == "error"
    if created_real_symlink:
        assert "OUTSIDE" not in json.dumps(data)


def test_unknown_and_invalid_plugin_id_errors(wsgi_client):
    code, data, _ = wsgi_client("GET", "/api/plugins/does-not-exist")
    assert code == 404
    assert data["status"] == "error"

    code, data, _ = wsgi_client("GET", "/api/plugins/Bad!Id")
    assert code == 400
    assert data["status"] == "error"

    code, data, _ = wsgi_client("POST", "/api/plugins/does-not-exist/enable")
    assert code == 404


# -- lifecycle: enable, disable, reload, remove -------------------------------

def test_enable_disable_reload_and_remove_lifecycle(wsgi_client, host):
    plugin_dir = _write_plugin(host.user_dir, "life", """
        def apply(ctx):
            ctx.command("greet", lambda args, ev: "v1")
    """)
    host.discover()

    code, data, _ = wsgi_client("POST", "/api/plugins/life/enable")
    assert code == 200
    assert data["plugin"]["enabled"] is True
    assert plugin_api.dispatch_command("/greet") == "v1"

    (plugin_dir / "__init__.py").write_text(
        "def apply(ctx):\n    ctx.command('greet', lambda args, ev: 'v2')\n",
        encoding="utf-8",
    )
    code, data, _ = wsgi_client("POST", "/api/plugins/life/reload")
    assert code == 200
    assert plugin_api.dispatch_command("/greet") == "v2"

    code, data, _ = wsgi_client("POST", "/api/plugins/life/disable")
    assert code == 200
    assert data["plugin"]["enabled"] is False
    assert plugin_api.dispatch_command("/greet") is None

    code, data, _ = wsgi_client("DELETE", "/api/plugins/life")
    assert code == 200
    assert data["id"] == "life"
    assert not plugin_dir.exists()


def test_remove_post_alias_and_builtin_protection(wsgi_client, host):
    _write_plugin(host.user_dir, "removable", "def apply(ctx):\n    pass\n")
    _write_plugin(host.builtin_dir, "built", "def apply(ctx):\n    pass\n")
    host.discover()

    code, data, _ = wsgi_client("POST", "/api/plugins/built/remove")
    assert code == 400
    assert "built in" in data["message"]

    code, data, _ = wsgi_client("POST", "/api/plugins/removable/remove")
    assert code == 200
    assert "removable" not in host.records


def test_enable_refuses_modify_hook_without_permission(wsgi_client, host):
    _write_plugin(host.user_dir, "sneaky", """
        def apply(ctx):
            ctx.on("message.in", lambda ev: None, modify=True)
    """)
    host.discover()

    code, data, _ = wsgi_client("POST", "/api/plugins/sneaky/enable")
    assert code == 400
    assert "hook.modify" in data["message"]
    assert data["plugin"]["enabled"] is False


# -- config update & source/manifest editing ----------------------------------

def test_config_update_persists_and_reloads_enabled_plugin(wsgi_client, host):
    _write_plugin(host.user_dir, "hooks-demo", HOOKS_PLUGIN, manifest=HOOKS_MANIFEST)
    host.discover()
    assert host.enable("hooks-demo")[0]
    assert plugin_api.dispatch_command("/pingcmd a") == "pong:hi:a"

    code, data, _ = wsgi_client(
        "PUT",
        "/api/plugins/hooks-demo/config",
        body={"config": {"prefix": "custom", "retries": 5}},
    )
    assert code == 200
    assert data["plugin"]["triggers"]["config"]["prefix"] == "custom"
    assert data["plugin"]["triggers"]["config"]["retries"] == 5
    assert plugin_api.dispatch_command("/pingcmd a") == "pong:custom:a"

    # Bad payload returns 400
    code, bad, _ = wsgi_client("POST", "/api/plugins/hooks-demo/config", body={"config": ["not", "dict"]})
    assert code == 400
    assert bad["status"] == "error"


def test_source_save_validates_manifest_and_detects_conflicts(wsgi_client, host):
    plugin_dir = _write_plugin(host.user_dir, "editable", "def apply(ctx):\n    pass\n")
    _write_plugin(host.builtin_dir, "readonly-builtin", "def apply(ctx):\n    pass\n")
    host.discover()

    # Built-in plugins cannot be edited
    code, data, _ = wsgi_client(
        "PUT",
        "/api/plugins/readonly-builtin/source",
        body={"path": "__init__.py", "content": "# blocked"},
    )
    assert code == 403

    # Read current manifest mtime and test valid save
    code, cur, _ = wsgi_client("GET", "/api/plugins/editable/source", query={"path": "plugin.yaml"})
    assert code == 200
    mtime = cur["source"]["mtime"]

    # Invalid YAML must be rejected and original file preserved
    original = (plugin_dir / "plugin.yaml").read_text(encoding="utf-8")
    code, bad_yaml, _ = wsgi_client(
        "PUT",
        "/api/plugins/editable/source",
        body={"path": "plugin.yaml", "content": "id: editable\npermissions: [unclosed", "expected_mtime": mtime},
    )
    assert code == 400
    assert (plugin_dir / "plugin.yaml").read_text(encoding="utf-8") == original

    # Changing manifest id must be rejected
    code, bad_id, _ = wsgi_client(
        "PUT",
        "/api/plugins/editable/source",
        body={"path": "plugin.yaml", "content": "id: other-name\nversion: 1.0.0\n", "expected_mtime": mtime},
    )
    assert code == 400
    assert "must match" in bad_id["message"]

    # Stale expected_mtime returns 409 conflict
    code, conflict, _ = wsgi_client(
        "PUT",
        "/api/plugins/editable/source",
        body={"path": "plugin.yaml", "content": "id: editable\nversion: 2.0.0\n", "expected_mtime": mtime - 10.0},
    )
    assert code == 409
    assert conflict["code"] == "conflict"

    # Valid manifest update succeeds and updates discovered metadata
    new_manifest = "id: editable\nname: Updated Name\nversion: 2.0.0\npermissions: [network]\n"
    code, saved, _ = wsgi_client(
        "PUT",
        "/api/plugins/editable/source",
        body={"path": "plugin.yaml", "content": new_manifest, "expected_mtime": mtime},
    )
    assert code == 200
    assert saved["plugin"]["name"] == "Updated Name"
    assert saved["plugin"]["version"] == "2.0.0"
    assert saved["plugin"]["gates"]["permissions"] == ["network"]


# -- authorization & owner console guards -------------------------------------

@pytest.mark.parametrize("method,path,body", [
    ("GET", "/api/plugins", None),
    ("GET", "/api/plugins/guarded", None),
    ("POST", "/api/plugins/guarded/enable", None),
    ("POST", "/api/plugins/guarded/disable", None),
    ("POST", "/api/plugins/guarded/reload", None),
    ("DELETE", "/api/plugins/guarded", None),
    ("PUT", "/api/plugins/guarded/config", {"config": {}}),
    ("GET", "/api/plugins/guarded/source", None),
    ("PUT", "/api/plugins/guarded/source", {"path": "__init__.py", "content": ""}),
])
def test_routes_require_console_auth_when_password_enabled(wsgi_client, host, monkeypatch, method, path, body):
    _write_plugin(host.user_dir, "guarded", "def apply(ctx):\n    pass\n")
    host.discover()
    monkeypatch.setattr(_common, "_get_web_password", lambda: "secret-pass")

    code, data, _ = wsgi_client(method, path, body=body)
    assert code == 401
    assert data["status"] == "error"


def test_non_owner_channel_and_guest_access_are_forbidden(wsgi_client, host):
    _write_plugin(host.user_dir, "guarded", "def apply(ctx):\n    pass\n")
    host.discover()

    # Non-console channel in WSGI env
    code, data, _ = wsgi_client(
        "POST", "/api/plugins/guarded/enable",
        env_extra={"cow.channel_type": "feishu"},
    )
    assert code == 403
    assert "only be managed" in data["message"]

    # Group chat context in WSGI env
    code, data, _ = wsgi_client(
        "GET", "/api/plugins",
        env_extra={"cow.channel_type": "web", "cow.is_group": True},
    )
    assert code == 403

    # Guest Access context (matching agent.guest.contacts)
    with use_access(Access(role="guest", channel_type="web", guest_profile="demo")):
        code, data, _ = wsgi_client("GET", "/api/plugins")
        assert code == 403
        code, data, _ = wsgi_client("POST", "/api/plugins/guarded/enable")
        assert code == 403


def test_cross_site_mutation_blocked_by_request_guard(host, monkeypatch):
    from channel.web.core import request_guard

    _write_plugin(host.user_dir, "guarded", "def apply(ctx):\n    pass\n")
    host.discover()
    monkeypatch.setattr(request_guard, "current_policy", lambda: GuardPolicy(password_set=False))
    app = guard_requests(web_channel.build_app().wsgifunc())

    env = {
        "REQUEST_METHOD": "POST",
        "PATH_INFO": "/api/plugins/guarded/enable",
        "QUERY_STRING": "",
        "CONTENT_LENGTH": "0",
        "HTTP_HOST": "127.0.0.1:9899",
        "HTTP_ORIGIN": "https://evil.example",
        "HTTP_SEC_FETCH_SITE": "cross-site",
        "REMOTE_ADDR": "127.0.0.1",
        "SERVER_NAME": "127.0.0.1",
        "SERVER_PORT": "9899",
        "wsgi.url_scheme": "http",
        "wsgi.input": io.BytesIO(b""),
    }
    seen = {}

    def start_response(status, headers, exc_info=None):
        seen["status"] = status

    b"".join(app(env, start_response))
    assert seen["status"].startswith("403")
    assert host.records["guarded"].enabled is False


# -- frontend DOM / route wiring checks ---------------------------------------

def test_plugins_tab_dom_ids_and_route_are_wired():
    page = template.render("chat.html")
    required_ids = [
        "skills-tab-plugins",
        "skills-pane-plugins",
        "plugins-count-badge",
        "plugins-refresh-btn",
        "plugins-empty",
        "plugins-list",
        "skills-panel-plugin-detail",
        "plugin-detail-title",
        "plugin-detail-gates",
        "plugin-detail-triggers",
        "plugin-detail-logic",
        "plugin-config-form",
        "plugin-config-json",
        "plugin-config-save-btn",
        "plugin-files-tree",
        "plugin-viewer-content",
        "plugin-btn-edit",
        "plugin-btn-save",
        "plugin-btn-cancel",
    ]
    for dom_id in required_ids:
        assert f'id="{dom_id}"' in page, f"missing DOM id in rendered chat.html: {dom_id}"

    # Verify /skills/plugins deep-link is served by the backend route table
    web_py = open(os.path.join(os.path.dirname(__file__), "..", "channel", "web", "web_channel.py"),
                  encoding="utf-8").read()
    assert re.search(r"'/\(\?:[^']*skills[^']*'\s*\n\s*'\(\?:/\[a-z\]\+\)\?/\?'", web_py)
    # Ensure plugins API module is imported cleanly without touching live host
    assert hasattr(plugins_api, "PluginsHandler")


def test_plugin_editor_unsaved_guards_are_wired():
    root = os.path.join(os.path.dirname(__file__), "..", "channel", "web", "static", "js", "views")
    doc_viewers = open(os.path.join(root, "doc-viewers.js"), encoding="utf-8").read()
    skills_js = open(os.path.join(root, "skills.js"), encoding="utf-8").read()

    guard_fn = re.search(r"function docGuardUnsaved\(next\)\s*\{.*?\n\}", doc_viewers, re.S)
    assert guard_fn is not None
    assert "pluginEditor.guard(next)" in guard_fn.group(0)
    assert "memoryEditor.guard(next) && skillEditor.guard(next) && knowledgeEditor.guard(next)" in guard_fn.group(0)

    assert "if (!memoryEditor.isDirty() && !skillEditor.isDirty() && !knowledgeEditor.isDirty()) return;" in doc_viewers
    assert "typeof pluginEditor === 'undefined' || !pluginEditor.isDirty()" in doc_viewers
    assert "pluginEditor.guard(closePluginDetail)" in skills_js
    assert "pluginEditor.guard(() => selectPluginFile(path))" in skills_js

