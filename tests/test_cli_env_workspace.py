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
    archive = _backup(install)
    assert _archived_memory(archive) == "from-env"
    with zipfile.ZipFile(archive) as bundle:
        assert json.loads(bundle.read("manifest.json"))["version"] == 1
        assert ("data/config.json" in bundle.namelist()) is has_config


@pytest.mark.parametrize("config_text", [None, "{}"], ids=["missing", "empty"])
def test_backup_follows_an_external_workspace_in_the_roster(install, monkeypatch, config_text):
    config = install / "data" / "config.json"
    if config_text is None:
        config.unlink()
    else:
        config.write_text(config_text, encoding="utf-8")

    root = install / "from-env"
    external = install / "other-disk" / "research"
    external.mkdir(parents=True)
    (external / "MEMORY.md").write_text("outside", encoding="utf-8")
    roster = {
        "default_agent_id": "primary",
        "agents": [{"id": "primary"}, {"id": "research", "workspace": str(external)}],
    }
    (root / "agents").mkdir()
    (root / "agents" / "team.json").write_text(json.dumps(roster), encoding="utf-8")

    archive = _backup(install)
    with zipfile.ZipFile(archive) as bundle:
        manifest = json.loads(bundle.read("manifest.json"))
        assert manifest["contents"]["agent_workspaces"] == 2
        assert manifest["contents"]["config"] is True
        assert json.loads(bundle.read("data/config.json"))["agents"] == roster["agents"]
        assert bundle.read("agents/research/workspace/MEMORY.md") == b"outside"

    # The archive must stand on its own when neither original path exists.
    monkeypatch.delenv("AGENT_WORKSPACE")
    root.rename(install / "old-root")
    external.rename(install / "old-research")
    target = install / "restored"
    backup.restore_backup_archive(archive, install / "fresh-data", target)
    assert (target / "MEMORY.md").read_bytes() == b"from-env"
    assert (target / "agents" / "research" / "MEMORY.md").read_bytes() == b"outside"
    saved = json.loads((target / "agents" / "team.json").read_text(encoding="utf-8"))
    assert saved["default_agent_id"] == "primary"
    assert {a["id"] for a in saved["agents"]} == {"primary", "research"}


def test_backup_does_not_replace_malformed_config_with_synthetic_settings(install):
    raw = b'{"model":'
    (install / "data" / "config.json").write_bytes(raw)
    roster = install / "from-env" / "agents" / "team.json"
    roster.parent.mkdir()
    roster.write_text('{"agents":[{"id":"primary"}]}', encoding="utf-8")
    with zipfile.ZipFile(_backup(install)) as bundle:
        assert bundle.read("data/config.json") == raw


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
