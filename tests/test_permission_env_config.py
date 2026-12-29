"""Workspace-write may store API keys with env_config, not process-wide settings."""

import pytest

from agent.permission.policy import FULL_ACCESS, READ_ONLY, WORKSPACE_WRITE, check_tool_call


def _env_config(mode, action, key):
    return check_tool_call(mode, "env_config", {"action": action, "key": key, "value": "x"},
                           cwd="/work", write_roots=["/work"])


@pytest.mark.parametrize("key", [
    "WEB_SECURITY_SSRF_PROTECTION",
    "AGENT_PERMISSION_MODE",
    "WEB_PASSWORD",
    "web_allowed_hosts",
    "COW_DATA_DIR",
    "PATH",
    "LD_PRELOAD",
    "PYTHONPATH",
    "BASH_ENV",
    "HTTPS_PROXY",
    "https_proxy",
    "NO_PROXY",
    "SSL_CERT_FILE",
    "GIT_SSH_COMMAND",
    "PIP_INDEX_URL",
    "EDITOR",
    "MY_SETTING",
])
@pytest.mark.parametrize("action", ["set", "delete"])
def test_workspace_write_refuses_process_wide_settings(key, action):
    decision = _env_config(WORKSPACE_WRITE, action, key)
    assert not decision.allowed
    assert key in decision.reason


@pytest.mark.parametrize("key", [
    "OPENAI_API_KEY",
    "OPENAI_API_BASE",
    "BOCHA_API_KEY",
    "TAVILY_API_KEY",
    "LINKAI_API_KEY",
    "DEEPSEEK_API_BASE",
    "FEISHU_APP_SECRET",
    "MY_SKILL_TOKEN",
    "BAIDU_SEM_USERNAME",
    "BAIDU_SEM_USER_ID",
    "SKILL_IMAGE_GENERATION_MODEL",
])
def test_workspace_write_still_stores_credentials(key):
    assert _env_config(WORKSPACE_WRITE, "set", key).allowed


@pytest.mark.parametrize("action", ["get", "list"])
def test_reading_is_unaffected(action):
    assert _env_config(WORKSPACE_WRITE, action, "WEB_SECURITY_SSRF_PROTECTION").allowed


def test_other_modes_are_unchanged():
    assert _env_config(FULL_ACCESS, "set", "WEB_SECURITY_SSRF_PROTECTION").allowed
    assert not _env_config(READ_ONLY, "set", "OPENAI_API_KEY").allowed
