"""The roster page and the running registry must read the same workspace."""

import json

import pytest

from agent import team
from agent.admin import AgentAdminService


def _roster(root, *ids):
    path = root / "agents" / "team.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    agents = [{"id": i, "name": i} for i in ids]
    path.write_text(json.dumps({"agents": agents, "default_agent_id": ids[0]}))
    return path


def _ids(service):
    return sorted(a["id"] for a in service.snapshot()["agents"])


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for name in ("agent_workspace", "AGENT_WORKSPACE", "COW_SERVICE_AGENT_WORKSPACE"):
        monkeypatch.delenv(name, raising=False)


@pytest.mark.parametrize("variable", ["agent_workspace", "AGENT_WORKSPACE"])
@pytest.mark.parametrize("has_config", [True, False])
def test_env_workspace_wins_for_reads_and_writes(tmp_path, monkeypatch, variable, has_config):
    in_file, in_env = tmp_path / "file", tmp_path / "env"
    other = _roster(in_file, "default", "other")
    before = other.read_text()
    _roster(in_env, "default", "writer")
    config = tmp_path / "config.json"
    if has_config:
        config.write_text(json.dumps({"agent_workspace": str(in_file)}))
    monkeypatch.setenv(variable, str(in_env))

    service = AgentAdminService(str(config))
    assert _ids(service) == ["default", "writer"]
    service.update_agent("writer", name="Renamed")

    assert other.read_text() == before
    stored = team.read({"agent_workspace": str(in_env)})["agents"]
    assert [a["name"] for a in stored if a["id"] == "writer"] == ["Renamed"]


def test_edit_without_config_json_keeps_the_existing_roster(tmp_path, monkeypatch):
    _roster(tmp_path, "default", "writer")
    monkeypatch.setenv("agent_workspace", str(tmp_path))

    service = AgentAdminService(str(tmp_path / "config.json"))
    service.update_agent("default", name="Renamed")

    assert _ids(service) == ["default", "writer"]
