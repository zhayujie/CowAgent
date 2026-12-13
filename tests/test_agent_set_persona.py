"""The first-run profile form fills the Agent's roster entry and its core files."""

import json

import pytest

from agent.admin import AgentAdminService
from agent.prompt.workspace import _get_agent_template, _get_user_template, _is_onboarding_done
from agent.registry import set_agent_registry


@pytest.fixture
def install(tmp_path, monkeypatch):
    root = tmp_path / "cow"
    root.mkdir()
    (root / "AGENT.md").write_text(_get_agent_template(), encoding="utf-8")
    (root / "USER.md").write_text(_get_user_template(), encoding="utf-8")
    data = tmp_path / "data"
    data.mkdir()
    config = data / "config.json"
    config.write_text(json.dumps({"agent_workspace": str(root)}), encoding="utf-8")
    monkeypatch.setenv("COW_DATA_DIR", str(data))
    set_agent_registry(None)
    try:
        service = AgentAdminService(str(config))
        yield service, root, service.snapshot()["default_agent_id"]
    finally:
        set_agent_registry(None)


def test_fills_name_personality_and_how_to_address_the_user(install):
    service, root, agent_id = install
    assert not _is_onboarding_done(str(root))

    result = service.set_persona(agent_id, name="Momo", avatar="🐱", personality="轻松幽默", user_name="阿杰")

    agent_md = (root / "AGENT.md").read_text(encoding="utf-8")
    user_md = (root / "USER.md").read_text(encoding="utf-8")
    assert sorted(result["written"]) == ["AGENT.md", "USER.md"]
    assert ": Momo" in agent_md and ": 轻松幽默" in agent_md
    assert ": 阿杰" in user_md
    profile = next(a for a in service.snapshot()["agents"] if a["id"] == agent_id)
    assert profile["name"] == "Momo" and profile["avatar"] == "🐱"
    assert _is_onboarding_done(str(root))


def test_blank_fields_leave_files_untouched(install):
    service, root, agent_id = install
    before = (root / "AGENT.md").read_text(encoding="utf-8")

    result = service.set_persona(agent_id, user_name="Kai")

    assert result["written"] == ["USER.md"]
    assert (root / "AGENT.md").read_text(encoding="utf-8") == before
    assert not _is_onboarding_done(str(root))


def test_a_workspace_not_yet_initialised_gets_its_files_first(install):
    service, root, agent_id = install
    (root / "AGENT.md").unlink()
    (root / "USER.md").unlink()

    result = service.set_persona(agent_id, name="Momo", user_name="Kai")

    assert sorted(result["written"]) == ["AGENT.md", "USER.md"]
    assert ": Momo" in (root / "AGENT.md").read_text(encoding="utf-8")
    assert ": Kai" in (root / "USER.md").read_text(encoding="utf-8")
    assert _is_onboarding_done(str(root))


def test_an_edited_file_without_the_field_is_kept_as_is(install):
    service, root, agent_id = install
    (root / "AGENT.md").write_text("# My own persona\n\nNo template fields here.\n", encoding="utf-8")

    result = service.set_persona(agent_id, personality="calm")

    assert result["written"] == []
    assert (root / "AGENT.md").read_text(encoding="utf-8") == "# My own persona\n\nNo template fields here.\n"
