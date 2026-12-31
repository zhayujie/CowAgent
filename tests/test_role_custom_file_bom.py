"""Custom role files under plugins/role/roles/ are written by hand; a UTF-8
BOM from a Windows editor must not make the role disappear."""

import importlib
import json

import plugins

plugins.instance.current_plugin_path = "./plugins/role"
importlib.import_module("plugins.role.role")  # Registers the decorated plugin.
plugins.instance.current_plugin_path = None
Role = plugins.instance.plugins["ROLE"]


def test_custom_role_file_with_bom_is_loaded(tmp_path):
    plugin = Role.__new__(Role)
    plugin.roles = {}
    plugin.tags = {}
    role = {"title": "写作助理", "descs": ["Improve my writing"], "tags": ["write"]}
    path = tmp_path / "my_role.json"
    path.write_bytes(b"\xef\xbb\xbf" + json.dumps(role, ensure_ascii=False).encode("utf-8"))

    plugin._load_role_file(str(path))

    assert plugin.roles["写作助理"] == role
    assert plugin.tags["write"][1] == [role]
