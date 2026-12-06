"""Browser settings persistence and validation, without a running server."""
import copy
import json

import pytest

from agent.tools.browser import browser_settings
from channel.web.api import browser_settings as api


@pytest.fixture
def settings(monkeypatch, tmp_path):
    cfg = {"tools": {"browser": {"headless": False}, "read": {"other": True}}, "model": "keep"}
    persisted = copy.deepcopy(cfg)
    monkeypatch.setattr(api, "conf", lambda: cfg)
    monkeypatch.setattr(browser_settings, "live_config", lambda: (cfg.get("tools") or {}).get("browser") or {})
    monkeypatch.setattr(browser_settings, "is_container_runtime", lambda: False)
    monkeypatch.setattr(api, "get_data_root", lambda: str(tmp_path))
    monkeypatch.setattr(api, "_require_auth", lambda: None)
    monkeypatch.setattr(api.web, "header", lambda *a, **kw: None)
    monkeypatch.setattr(api, "_read_config_file_for_write", lambda: copy.deepcopy(persisted))

    def save(path, value):
        persisted.clear()
        persisted.update(copy.deepcopy(value))
    monkeypatch.setattr(api, "_write_config_file_for_write", save)
    return cfg, persisted


def post(monkeypatch, value):
    monkeypatch.setattr(api.web, "data", lambda: json.dumps(value).encode())
    return json.loads(api.BrowserSettingsHandler().POST())


def test_defaults_are_reported_until_something_is_configured(settings):
    payload = json.loads(api.BrowserSettingsHandler().GET())
    assert payload["runtime"] == "local"
    assert (payload["max_tabs"], payload["idle_timeout"]) == (10, 1800)
    assert payload["configured"] == {"max_tabs": False, "idle_timeout": False}


def test_save_merges_into_the_browser_config_and_applies_live(settings, monkeypatch):
    cfg, persisted = settings
    result = post(monkeypatch, {"max_tabs": 4, "idle_timeout": 600})
    assert result["status"] == "success"
    assert (result["max_tabs"], result["idle_timeout"]) == (4, 600)
    assert persisted["tools"]["browser"] == {"headless": False, "max_tabs": 4, "idle_timeout": 600}
    assert persisted["tools"]["read"] == {"other": True}
    assert cfg == persisted
    assert browser_settings.max_tabs() == 4


def test_the_agent_id_the_console_adds_is_ignored(settings, monkeypatch):
    cfg, persisted = settings
    result = post(monkeypatch, {"max_tabs": 3, "agent_id": "main"})
    assert result["status"] == "success"
    assert persisted["tools"]["browser"] == {"headless": False, "max_tabs": 3}


def test_null_restores_the_default(settings, monkeypatch):
    cfg, persisted = settings
    post(monkeypatch, {"max_tabs": 4, "idle_timeout": 600})
    result = post(monkeypatch, {"max_tabs": None, "idle_timeout": None})
    assert result["configured"] == {"max_tabs": False, "idle_timeout": False}
    assert persisted["tools"]["browser"] == {"headless": False}
    assert result["max_tabs"] == 10


def test_container_defaults_are_reported(settings, monkeypatch):
    monkeypatch.setattr(browser_settings, "is_container_runtime", lambda: True)
    payload = json.loads(api.BrowserSettingsHandler().GET())
    assert payload["runtime"] == "container"
    assert (payload["max_tabs"], payload["idle_timeout"]) == (1, 300)


@pytest.mark.parametrize("value", [
    {"max_tabs": 0}, {"max_tabs": 51}, {"max_tabs": 2.5}, {"max_tabs": True},
    {"idle_timeout": -1}, {"idle_timeout": 86401}, {"idle_timeout": "soon"},
    {"other": 1}, {}, [],
])
def test_invalid_values_are_not_persisted(settings, monkeypatch, value):
    cfg, persisted = settings
    before = copy.deepcopy(cfg)
    assert post(monkeypatch, value)["code"] == "invalid_request"
    assert cfg == persisted == before


def test_failed_disk_write_leaves_live_configuration_untouched(settings, monkeypatch):
    cfg, persisted = settings
    before = copy.deepcopy(cfg)

    def fail(*args):
        raise OSError("disk full")
    monkeypatch.setattr(api, "_write_config_file_for_write", fail)
    assert post(monkeypatch, {"max_tabs": 3})["code"] == "save_failed"
    assert cfg == persisted == before


def test_authentication_is_required(monkeypatch):
    def denied():
        raise PermissionError("authentication required")
    monkeypatch.setattr(api, "_require_auth", denied)
    with pytest.raises(PermissionError):
        api.BrowserSettingsHandler().GET()
    with pytest.raises(PermissionError):
        api.BrowserSettingsHandler().POST()
