"""The CLI follows AGENT_WORKSPACE, which overrides ``agent_workspace`` for the service.

``cow backup`` read config.json alone: it archived a directory the service does
not use, reported success, and left the real memory and skills out.
"""

import json
import zipfile

import pytest
from click.testing import CliRunner

from cli import utils as cli_utils
from cli.commands import backup, process


@pytest.fixture
def install(tmp_path, monkeypatch):
    data = tmp_path / "data"
    data.mkdir()
    for name in ("configured", "from-env"):
        (tmp_path / name).mkdir()
        (tmp_path / name / "MEMORY.md").write_text(name, encoding="utf-8")
    (data / "config.json").write_text(
        json.dumps({"agent_workspace": str(tmp_path / "configured")}), encoding="utf-8"
    )
    monkeypatch.setenv("COW_DATA_DIR", str(data))
    monkeypatch.setenv("AGENT_WORKSPACE", str(tmp_path / "from-env"))
    monkeypatch.delenv("COW_SERVICE_AGENT_WORKSPACE", raising=False)
    monkeypatch.setattr(process, "_read_pid", lambda: None)
    return tmp_path


def _backup(root):
    archive = root / "backup.zip"
    result = CliRunner().invoke(backup.backup_command, ["-o", str(archive)])
    assert result.exit_code == 0, result.output
    return archive


def _archived_memory(archive):
    with zipfile.ZipFile(archive) as bundle:
        return bundle.read("workspace/MEMORY.md").decode()


@pytest.mark.parametrize("has_config", [True, False])
def test_backup_archives_the_environment_workspace(install, has_config):
    if not has_config:
        (install / "data" / "config.json").unlink()
    assert _archived_memory(_backup(install)) == "from-env"


@pytest.mark.parametrize("has_config", [True, False])
def test_restore_writes_to_the_environment_workspace(install, has_config):
    archive = _backup(install)
    if not has_config:
        (install / "data" / "config.json").unlink()
    memory = install / "from-env" / "MEMORY.md"
    memory.write_text("newer", encoding="utf-8")

    result = CliRunner().invoke(backup.restore_command, [str(archive), "--yes"])

    assert result.exit_code == 0, result.output
    assert memory.read_text(encoding="utf-8") == "from-env"
    assert (install / "configured" / "MEMORY.md").read_text(encoding="utf-8") == "configured"
    [rollback] = install.glob("cow-pre-restore-*.zip")
    assert _archived_memory(rollback) == "newer"


def test_skills_and_knowledge_use_the_environment_workspace(install):
    assert cli_utils.get_workspace_dir() == str((install / "from-env").resolve())


@pytest.mark.parametrize("service, expected", [("", "configured"), ("from-env", "from-env")])
def test_an_agent_script_directory_is_not_the_workspace(install, monkeypatch, service, expected):
    # What Bash passes to a script: its own directory beside the service's value.
    monkeypatch.setenv("AGENT_WORKSPACE", str(install / "project"))
    monkeypatch.setenv("COW_SERVICE_AGENT_WORKSPACE", str(install / service) if service else "")
    assert cli_utils.get_workspace_dir() == str((install / expected).resolve())
    assert _archived_memory(_backup(install)) == expected


def test_a_blank_variable_keeps_the_configured_workspace(install, monkeypatch):
    monkeypatch.setenv("AGENT_WORKSPACE", "")
    assert _archived_memory(_backup(install)) == "configured"
