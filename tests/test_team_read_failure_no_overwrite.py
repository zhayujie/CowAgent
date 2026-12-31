"""A transient read failure on agents/team.json must not be followed by a full
rewrite that wipes existing Agents or channel_instances.
"""

import json
from pathlib import Path

import pytest

from agent import team
from agent.admin import AgentAdminService
from agent.registry import set_agent_registry
from channel.channel_instances import remove_instance, upsert_instance
from cli.commands.backup import create_backup_archive, restore_backup_archive


@pytest.fixture
def migrated_install(tmp_path):
    """A multi-Agent install whose roster has already migrated to team.json."""
    root = tmp_path / "cow"
    root.mkdir()
    config = tmp_path / "data" / "config.json"
    config.parent.mkdir()
    config.write_text(
        json.dumps(
            {
                "agent_workspace": str(root),
                "default_agent_id": "primary",
                "agents": [{"id": "primary", "name": "Primary", "workspace": str(root)}],
                "channel_instances": [
                    {
                        "instance_id": "feishu",
                        "channel_type": "feishu",
                        "agent_id": "primary",
                        "credentials": {"feishu_app_id": "cli_123", "feishu_app_secret": "sec_456"},
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    set_agent_registry(None)
    service = AgentAdminService(str(config))
    service.create_agent("research", "Research")
    try:
        yield service, root, config
    finally:
        set_agent_registry(None)


def _fail_team_read_on_call(monkeypatch, team_path: Path, fail_on: int = 1):
    """Raise OSError on the Nth read_text call targeting team_path."""
    real_read_text = Path.read_text
    calls = [0]

    def patched(self, *args, **kwargs):
        if self == team_path:
            calls[0] += 1
            if calls[0] == fail_on:
                raise OSError("transient read failure")
        return real_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", patched)


def test_direct_read_fallback_cannot_overwrite_team_json(migrated_install, monkeypatch):
    _, root, _ = migrated_install
    settings = {"agent_workspace": str(root)}
    team_path = team.team_file(settings)
    original = team_path.read_bytes()

    _fail_team_read_on_call(monkeypatch, team_path, fail_on=1)
    fallback = team.read(settings)
    assert fallback.get("_unread") is True

    with pytest.raises(OSError, match="read failure"):
        team.write(settings, fallback)
    assert team_path.read_bytes() == original


def test_create_agent_read_failure_preserves_team_json(migrated_install, monkeypatch):
    service, root, _ = migrated_install
    team_path = team.team_file({"agent_workspace": str(root)})
    original = team_path.read_bytes()

    _fail_team_read_on_call(monkeypatch, team_path, fail_on=1)
    with pytest.raises(OSError, match="transient read failure"):
        service.create_agent("writer", "Writer")

    assert team_path.read_bytes() == original
    assert not (root / "agents" / "writer").exists()


def test_update_agent_commit_read_failure_preserves_channels(migrated_install, monkeypatch):
    service, root, _ = migrated_install
    team_path = team.team_file({"agent_workspace": str(root)})
    original = team_path.read_bytes()

    # Fail on the second read inside _commit() while revision is None.
    _fail_team_read_on_call(monkeypatch, team_path, fail_on=2)
    with pytest.raises(OSError, match="transient read failure"):
        service.update_agent("primary", name="Renamed")

    assert team_path.read_bytes() == original


def test_upsert_instance_read_failure_preserves_agents_and_channels(migrated_install, monkeypatch):
    _, root, _ = migrated_install
    settings = {"agent_workspace": str(root)}
    team_path = team.team_file(settings)
    original = team_path.read_bytes()

    # Fail on the initial read_raw_instances() read.
    _fail_team_read_on_call(monkeypatch, team_path, fail_on=1)
    with pytest.raises(OSError, match="transient read failure"):
        upsert_instance(settings, "telegram", agent_id="primary", credentials={"telegram_bot_token": "tok"})
    assert team_path.read_bytes() == original

    # Fail on the second team.read() right before team.write().
    _fail_team_read_on_call(monkeypatch, team_path, fail_on=2)
    with pytest.raises(OSError, match="transient read failure"):
        upsert_instance(settings, "telegram", agent_id="primary", credentials={"telegram_bot_token": "tok"})
    assert team_path.read_bytes() == original


def test_remove_instance_read_failure_preserves_team_json(migrated_install, monkeypatch):
    _, root, _ = migrated_install
    settings = {"agent_workspace": str(root)}
    team_path = team.team_file(settings)
    original = team_path.read_bytes()

    _fail_team_read_on_call(monkeypatch, team_path, fail_on=2)
    with pytest.raises(OSError, match="transient read failure"):
        remove_instance(settings, "feishu")
    assert team_path.read_bytes() == original


def test_healthy_reads_still_persist_normally(migrated_install):
    service, root, _ = migrated_install
    settings = {"agent_workspace": str(root)}

    service.create_agent("writer", "Writer")
    upsert_instance(settings, "telegram", instance_id="tg1", agent_id="writer")

    stored = json.loads(team.team_file(settings).read_text(encoding="utf-8"))
    assert [item["id"] for item in stored["agents"]] == ["primary", "research", "writer"]
    assert [item["instance_id"] for item in stored["channel_instances"]] == ["feishu", "tg1"]


def test_backup_and_restore_stop_when_roster_cannot_be_read(migrated_install, monkeypatch, tmp_path):
    _, root, config = migrated_install
    settings = {"agent_workspace": str(root)}
    data_root = config.parent
    config.write_text(json.dumps(settings), encoding="utf-8")
    archive = tmp_path / "ok.zip"
    create_backup_archive(archive, data_root, root)

    _fail_team_read_on_call(monkeypatch, team.team_file(settings), fail_on=1)
    with pytest.raises(OSError, match="transient read failure"):
        create_backup_archive(tmp_path / "partial.zip", data_root, root)
    assert not (tmp_path / "partial.zip").exists()

    _fail_team_read_on_call(monkeypatch, team.team_file(settings), fail_on=1)
    with pytest.raises(OSError, match="transient read failure"):
        restore_backup_archive(archive, data_root)
