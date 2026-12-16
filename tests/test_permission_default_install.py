"""The template's workspace-write reaches fresh installs, never a deployment that ran without config.json."""
import shutil

import pytest

import config as config_module


@pytest.fixture
def load(tmp_path, monkeypatch):
    monkeypatch.setenv("COW_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("AGENT_PERMISSION_MODE", raising=False)
    previous = config_module.config

    def run():
        config_module.load_config()
        return config_module.conf().get("agent_permission_mode")

    yield run
    config_module.config = previous


def test_a_config_copied_from_the_template_writes_only_in_the_workspace(load, tmp_path):
    shutil.copy(config_module.get_config_template_path(), tmp_path / "config.json")
    assert load() == "workspace-write"


def test_a_deployment_without_config_json_keeps_full_access(load):
    assert load() == "full-access"


def test_the_environment_still_decides(load, monkeypatch):
    monkeypatch.setenv("AGENT_PERMISSION_MODE", "read-only")
    assert load() == "read-only"


def test_a_packaged_client_starts_in_workspace_write(load, monkeypatch):
    monkeypatch.setattr(config_module, "is_app_bundled", lambda: True)
    assert load() == "workspace-write"


def test_a_first_console_save_keeps_the_mode_it_ran_with(tmp_path, monkeypatch):
    from channel.web.core import _common

    monkeypatch.setenv("COW_DATA_DIR", str(tmp_path))
    assert _common._read_config_file_for_write()["agent_permission_mode"] == "full-access"
    monkeypatch.setattr(_common, "is_app_bundled", lambda: True)
    assert _common._read_config_file_for_write()["agent_permission_mode"] == "workspace-write"
