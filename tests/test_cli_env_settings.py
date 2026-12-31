"""``cow start`` and ``cow status`` follow the settings the service takes from the environment."""

import json
import subprocess
from types import SimpleNamespace

import pytest
from click.testing import CliRunner

from cli.commands import process
from common import i18n


@pytest.fixture
def install(tmp_path, monkeypatch):
    (tmp_path / "app.py").write_text("pass", encoding="utf-8")
    (tmp_path / "config.json").write_text(
        json.dumps({"channel_type": "web", "model": "from-config", "agent": True, "cow_lang": "en"}),
        encoding="utf-8",
    )
    monkeypatch.setenv("COW_DATA_DIR", str(tmp_path))
    for name in ("CHANNEL_TYPE", "MODEL", "AGENT", "COW_LANG"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(i18n, "_resolved_lang", None)
    monkeypatch.setattr(process, "get_project_root", lambda: str(tmp_path))
    monkeypatch.setattr(process, "_read_pid", lambda: None)
    monkeypatch.setattr(process, "_write_pid", lambda pid: None)
    monkeypatch.setattr(process, "_IS_WIN", True)
    monkeypatch.setattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x200, raising=False)
    return tmp_path


@pytest.fixture
def launches(monkeypatch):
    calls = []

    def foreground(*args, **kwargs):
        calls.append("foreground")
        return 0

    def background(*args, **kwargs):
        calls.append(kwargs["stdin"])
        return SimpleNamespace(pid=1234)

    monkeypatch.setattr(process.subprocess, "call", foreground)
    monkeypatch.setattr(process.subprocess, "Popen", background)
    return calls


@pytest.mark.parametrize("has_config", [True, False])
def test_terminal_from_the_environment_starts_in_the_foreground(install, launches, monkeypatch, has_config):
    if not has_config:
        (install / "config.json").unlink()
    monkeypatch.setenv("CHANNEL_TYPE", "terminal")
    result = CliRunner().invoke(process.start, ["--no-logs"])
    assert result.exit_code == 0, result.output
    assert launches == ["foreground"]


@pytest.mark.parametrize("channels", ["terminal,feishu", "['feishu', 'terminal']"])
def test_terminal_among_environment_channels_keeps_stdin(install, launches, monkeypatch, channels):
    monkeypatch.setenv("CHANNEL_TYPE", channels)
    result = CliRunner().invoke(process.start, ["--no-logs"])
    assert result.exit_code == 0, result.output
    assert launches == [None]


@pytest.mark.parametrize("value", ["web", ""])
def test_other_environment_channels_start_in_the_background(install, launches, monkeypatch, value):
    monkeypatch.setenv("CHANNEL_TYPE", value)
    result = CliRunner().invoke(process.start, ["--no-logs"])
    assert result.exit_code == 0, result.output
    assert launches == [subprocess.DEVNULL]


@pytest.mark.parametrize("has_config", [True, False])
def test_status_reports_the_environment_settings(install, monkeypatch, has_config):
    if not has_config:
        (install / "config.json").unlink()
    monkeypatch.setenv("CHANNEL_TYPE", "feishu")
    monkeypatch.setenv("MODEL", "from-env")
    monkeypatch.setenv("AGENT", "false")
    monkeypatch.setenv("COW_LANG", "zh")
    output = CliRunner().invoke(process.status).output
    assert "通道: feishu" in output
    assert "模型: from-env" in output
    assert "模式: Chat" in output


def test_blank_variables_keep_the_configured_settings(install, monkeypatch):
    # docker-compose lists every key as ''.
    for name in ("CHANNEL_TYPE", "MODEL", "AGENT", "COW_LANG"):
        monkeypatch.setenv(name, "")
    output = CliRunner().invoke(process.status).output
    assert "Channel: web" in output
    assert "Model: from-config" in output
    assert "Mode: Agent" in output
