# encoding:utf-8
"""Tool output must not hand the model the keys from config.json, ~/.cow/.env
or the process environment; everything else in the output stays intact.
HOME is redirected so the real credential file is never touched.
"""
import json
from unittest.mock import patch

import pytest

import config as config_module
from agent.tools.utils import credentials
from agent.tools.utils.credentials import redact_secrets

_CONFIG_KEY = "sk-config-canary-1234567890"
_DOTENV_KEY = "sk-dotenv-canary-abcdefghij"
_ENV_KEY = "ghp_envcanary0987654321"


@pytest.fixture
def secrets(tmp_path, monkeypatch):
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(tmp_path))
    cow = tmp_path / ".cow"
    cow.mkdir()
    (cow / ".env").write_text(
        f"# comment\nexport BOCHA_API_KEY='{_DOTENV_KEY}'\nWORKSPACE_NAME=my-workspace-dir\n"
    )
    monkeypatch.setenv("GITHUB_TOKEN", _ENV_KEY)
    with patch.dict(config_module.config, {"open_ai_api_key": _CONFIG_KEY, "model": "gpt-4.1-mini-long"}):
        yield


def test_config_dotenv_and_env_values_are_masked(secrets):
    text = json.dumps({"open_ai_api_key": _CONFIG_KEY, "model": "gpt-4.1-mini-long"})
    text += f"\nBOCHA_API_KEY={_DOTENV_KEY}\nGITHUB_TOKEN={_ENV_KEY}\n"
    out = redact_secrets(text)
    for secret in (_CONFIG_KEY, _DOTENV_KEY, _ENV_KEY):
        assert secret not in out
    assert "sk-*****890" in out
    assert "gpt-4.1-mini-long" in out


def test_non_credential_values_are_kept(secrets):
    text = "model=gpt-4.1-mini-long WORKSPACE_NAME=my-workspace-dir"
    assert redact_secrets(text) == text


def test_short_values_are_not_treated_as_secrets(tmp_path, monkeypatch):
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(tmp_path))
    monkeypatch.setenv("SOME_TOKEN", "false")
    with patch.dict(config_module.config, {"web_password": "abc"}):
        assert redact_secrets("abc false") == "abc false"


def test_values_inside_home_or_workspace_path_are_kept(tmp_path, monkeypatch):
    home = tmp_path / "loginname"
    home.mkdir()
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(home))
    workspace = tmp_path / "agent-workspace-dir"
    monkeypatch.setattr("common.state_dir.real_state_root", lambda: str(workspace))
    with patch.dict(config_module.config, {
        "wechatmp_token": "loginname",
        "app_secret": "agent-workspace",
        "open_ai_api_key": _CONFIG_KEY,
    }):
        text = f'{{"files_written": ["{home}/cow/a.html", "{workspace}/b.md"]}} key={_CONFIG_KEY}'
        out = redact_secrets(text)
    assert f"{home}/cow/a.html" in out
    assert f"{workspace}/b.md" in out
    assert _CONFIG_KEY not in out


def test_nested_config_values_are_collected():
    found = []
    credentials._config_secrets(
        {"channels": [{"app_secret": "nested-secret-value"}], "name": "plain-name-value"}, found
    )
    assert found == ["nested-secret-value"]


def test_longer_secret_containing_shorter_one_is_masked_whole(tmp_path, monkeypatch):
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(tmp_path))
    with patch.dict(config_module.config, {"a_api_key": "abcdefgh", "b_api_key": "abcdefgh-ijklmnop"}):
        out = redact_secrets("k=abcdefgh-ijklmnop")
    assert "abcdefgh" not in out
