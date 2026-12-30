# encoding:utf-8
"""A config push must still be saved when Godcmd / LinkAI are not loaded.

plugins/config.json can hold a "godcmd" or "linkai" section while the plugin
itself has no instance: disabled in plugins.json, failed to initialise, or
Godcmd in the desktop client, which never loads it.
"""

import json
import os
import sys
import types
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if "linkai" not in sys.modules:
    _stub = types.ModuleType("linkai")
    _stub.LinkAIClient = type("LinkAIClient", (), {"__init__": lambda self, *a, **k: None})
    _stub.PushMsg = type("PushMsg", (), {})
    sys.modules["linkai"] = _stub

import common.cloud_client as cloud_client  # noqa: E402
from common.cloud_client import CloudClient  # noqa: E402


class _Instance:
    def __init__(self):
        self.reloads = 0

    def reload(self):
        self.reloads += 1


def _push(root, remote_config, plugins, instances):
    client = CloudClient.__new__(CloudClient)
    client.client_id = "test-client"
    client._peer_transport = None
    client.channel_mgr = None
    manager = types.SimpleNamespace(instances=instances)
    with patch.object(cloud_client, "get_data_root", return_value=str(root)), \
            patch.object(cloud_client, "conf", return_value={}), \
            patch.object(cloud_client, "pconf", side_effect=lambda name: plugins.get(name.lower())), \
            patch.object(cloud_client, "PluginManager", return_value=manager):
        client.on_config(remote_config)
    return json.loads((root / "config.json").read_text(encoding="utf-8-sig"))


def test_admin_password_push_without_godcmd_instance_is_saved(tmp_path):
    (tmp_path / "config.json").write_text('{"channel_type": "web"}', encoding="utf-8")
    plugins = {"godcmd": {"password": "", "admin_users": []}}
    saved = _push(tmp_path, {"enabled": "Y", "admin_password": "s3cret", "model": "gpt-4o"}, plugins, {})
    assert saved["model"] == "gpt-4o"
    assert plugins["godcmd"]["password"] == "s3cret"


def test_group_app_map_push_without_linkai_instance_is_saved(tmp_path):
    (tmp_path / "config.json").write_text('{"channel_type": "web"}', encoding="utf-8")
    plugins = {"linkai": {"group_app_map": {}}}
    remote = {"enabled": "Y", "model": "gpt-4o",
              "group_app_map": [{"group_name": "g1", "app_code": "abc"}]}
    saved = _push(tmp_path, remote, plugins, {})
    assert saved["model"] == "gpt-4o"
    assert plugins["linkai"]["group_app_map"] == {"g1": "abc"}


def test_loaded_plugins_are_still_reloaded(tmp_path):
    (tmp_path / "config.json").write_text('{"channel_type": "web"}', encoding="utf-8")
    plugins = {"godcmd": {"password": "", "admin_users": []}, "linkai": {"group_app_map": {}}}
    godcmd, linkai = _Instance(), _Instance()
    remote = {"enabled": "Y", "admin_password": "s3cret",
              "group_app_map": [{"group_name": "g1", "app_code": "abc"}]}
    _push(tmp_path, remote, plugins, {"GODCMD": godcmd, "LINKAI": linkai})
    assert godcmd.reloads == 1
    assert linkai.reloads == 1
