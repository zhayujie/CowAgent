"""plugins/config.json is edited by hand (Docker users mount it); Windows
editors save it with a UTF-8 BOM, which must not hide every plugin's config."""

import json

import config
from plugins import plugin_manager


def test_global_plugin_config_with_bom(tmp_path, monkeypatch):
    payload = {"godcmd": {"password": "secret", "admin_users": []}}
    (tmp_path / "config.json").write_bytes(
        b"\xef\xbb\xbf" + json.dumps(payload).encode("utf-8")
    )
    monkeypatch.setattr(plugin_manager, "_plugins_resource_dir", lambda: str(tmp_path))
    logged = []
    monkeypatch.setattr(plugin_manager.logger, "info", logged.append)
    saved = dict(config.plugin_config)
    try:
        plugin_manager.PluginManager()._load_all_config()

        assert config.pconf("godcmd") == {"password": "secret", "admin_users": []}
        assert "godcmd" in str(logged) and "secret" not in str(logged)
    finally:
        config.plugin_config.clear()
        config.plugin_config.update(saved)
