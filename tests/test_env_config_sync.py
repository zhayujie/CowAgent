"""The startup sync must not remove variables set with env_config.

It mirrors a few config.json keys into the shared env file, which env_config
writes too. HOME and the config are both isolated; every key here is fake.
"""

import json
import os
from unittest.mock import patch

import pytest
from dotenv import dotenv_values

from agent.tools.env_config.env_config import EnvConfig
from bridge.agent_initializer import AgentInitializer
from config import Config, conf

KEYS = {
    "open_ai_api_key": "OPENAI_API_KEY",
    "open_ai_api_base": "OPENAI_API_BASE",
    "gemini_api_key": "GEMINI_API_KEY",
    "claude_api_key": "CLAUDE_API_KEY",
    "linkai_api_key": "LINKAI_API_KEY",
}


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    for env_key in KEYS.values():
        monkeypatch.delenv(env_key, raising=False)
    monkeypatch.setattr("config.config", Config({}))
    yield
    for env_key in KEYS.values():
        os.environ.pop(env_key, None)


def sync():
    """What initializing an agent does with the keys."""
    initializer = AgentInitializer.__new__(AgentInitializer)
    initializer._migrate_config_to_env("")
    initializer._load_env_file()


def env_set(env_key, value):
    assert EnvConfig().execute({"action": "set", "key": env_key, "value": value}).status == "success"


def stored():
    return EnvConfig()._read_env_file()


def test_keys_set_with_env_config_survive_a_new_agent(subtests):
    for config_key, env_key in KEYS.items():
        with subtests.test(env_key):
            env_set(env_key, "fake-from-tool")
            conf()[config_key] = ""

            sync()

            assert stored()[env_key] == "fake-from-tool"
            assert os.environ[env_key] == "fake-from-tool"


def test_configured_values_are_still_synced(subtests):
    for config_key, env_key in KEYS.items():
        with subtests.test(env_key):
            env_set(env_key, "fake-old")
            conf()[config_key] = "fake-configured"

            sync()

            assert stored()[env_key] == "fake-configured"
            assert os.environ[env_key] == "fake-configured"


@pytest.fixture()
def console(tmp_path, monkeypatch):
    """The two console save paths, writing to a config.json under tmp_path."""
    from channel.web.api import config as config_api
    from channel.web.api import models as models_api

    path = tmp_path / "config.json"
    path.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(config_api, "get_data_root", lambda: str(tmp_path))
    monkeypatch.setattr(config_api, "_read_config_file_for_write", lambda: json.loads(path.read_text()))
    monkeypatch.setattr(models_api.ModelsHandler, "_config_path", staticmethod(lambda: str(path)))
    monkeypatch.setattr(models_api.ModelsHandler, "_read_file_config", lambda self: json.loads(path.read_text()))
    monkeypatch.setattr(models_api.ModelsHandler, "_reset_bridge", lambda self: None)

    def models_page(action, **data):
        handler = models_api.ModelsHandler()
        return json.loads(getattr(handler, action)({"provider_id": "linkai", **data}))

    def settings_page(value):
        body = json.dumps({"updates": {"linkai_api_key": value}})
        with patch.object(config_api, "_require_auth"), patch.object(config_api.web, "header"), \
                patch.object(config_api.web, "data", return_value=body):
            return json.loads(config_api.ConfigHandler().POST())

    return models_page, settings_page


def test_clearing_in_the_console_removes_the_synced_copy(console, subtests):
    models_page, settings_page = console
    clearers = {
        "models page": lambda: models_page("_handle_delete_provider"),
        "settings page": lambda: settings_page(""),
    }
    for name, clear in clearers.items():
        with subtests.test(name):
            conf()["linkai_api_key"] = "fake-configured"
            sync()

            assert clear()["status"] == "success"
            sync()

            assert "LINKAI_API_KEY" not in stored()
            assert "LINKAI_API_KEY" not in os.environ


def test_clearing_after_a_change_leaves_no_earlier_key(console):
    models_page, _ = console
    conf()["linkai_api_key"] = "fake-first"
    sync()

    # No agent is initialized between the two edits.
    models_page("_handle_set_provider", api_key="fake-second")
    assert stored()["LINKAI_API_KEY"] == "fake-second"
    models_page("_handle_delete_provider")

    assert "LINKAI_API_KEY" not in stored()


def test_clearing_keeps_a_different_value_set_with_env_config(console):
    models_page, _ = console
    conf()["linkai_api_key"] = "fake-configured"
    sync()
    env_set("LINKAI_API_KEY", "fake-from-tool")

    models_page("_handle_delete_provider")
    sync()

    assert stored()["LINKAI_API_KEY"] == "fake-from-tool"
    assert os.environ["LINKAI_API_KEY"] == "fake-from-tool"


def test_a_byte_order_mark_does_not_lose_the_first_key():
    path = os.path.expanduser("~/.cow/.env")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as handle:
        handle.write(b"\xef\xbb\xbfBOCHA_API_KEY=test-first\r\nSECOND=2\r\n")

    conf()["open_ai_api_key"] = "test-configured"
    sync()
    env_set("OTHER_KEY", "3")

    assert stored()["BOCHA_API_KEY"] == "test-first"
    assert dotenv_values(path)["BOCHA_API_KEY"] == "test-first"
