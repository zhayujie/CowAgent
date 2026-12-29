"""write and edit accept the "knowledge/..." spelling its Agent is handed.

An Agent with no ``knowledge/`` of its own uses the shared base, and having the
directory is what opts it out. A write that created it in the workspace cut the
Agent off from every shared page.
"""

import os
import shutil
from types import SimpleNamespace

import pytest

from agent.permission import FULL_ACCESS, WORKSPACE_WRITE, policy
from agent.protocol.agent import Agent
from agent.protocol.agent_stream import AgentStreamExecutor
from agent.registry import AgentProfile, AgentRegistry, set_agent_registry
from agent.tools.edit.edit import Edit
from agent.tools.write.write import Write
from common import state_dir


@pytest.fixture
def team(tmp_path):
    main, second = tmp_path / "main", tmp_path / "second"
    (main / "knowledge" / "tech").mkdir(parents=True)
    (main / "knowledge" / "tech" / "rag.md").write_text("# RAG\n", encoding="utf-8")
    second.mkdir()
    set_agent_registry(AgentRegistry(
        [AgentProfile("main", "Main", str(main)), AgentProfile("second", "Second", str(second))],
        "main",
    ))
    yield SimpleNamespace(main=main, second=second, tmp=tmp_path)
    set_agent_registry(None)


@pytest.fixture
def no_temp_roots(monkeypatch):
    """tmp_path sits in the temp dir, which workspace-write always leaves writable."""
    monkeypatch.setattr(policy, "_temp_roots", lambda: [])


def _run(workspace, tool, args, mode=FULL_ACCESS, project=None):
    agent = Agent(
        system_prompt="", model=SimpleNamespace(), tools=[tool({"cwd": str(workspace)})],
        workspace_dir=str(workspace), output_mode="logger",
    )
    agent.apply_project_dir(str(project) if project else None)
    agent.apply_permission_mode(mode)
    executor = AgentStreamExecutor(agent, agent.model, "", agent.tools)
    return executor._execute_tool({"id": "1", "name": tool.name, "arguments": args})


PAGE = {"path": "knowledge/tech/new.md", "content": "# New\n"}


def test_a_new_page_lands_in_the_shared_base(team):
    assert _run(team.second, Write, PAGE)["status"] == "success"
    assert (team.main / "knowledge/tech/new.md").read_text(encoding="utf-8") == "# New\n"
    assert not (team.second / "knowledge").exists()
    assert state_dir.knowledge_dir(base=team.second) == state_dir.shared_root() / "knowledge"


def test_a_shared_page_can_be_edited(team):
    args = {"path": "./knowledge/tech/rag.md", "oldText": "# RAG", "newText": "# Retrieval"}
    assert _run(team.second, Edit, args)["status"] == "success"
    assert (team.main / "knowledge/tech/rag.md").read_text(encoding="utf-8") == "# Retrieval\n"


def test_an_agent_with_its_own_base_keeps_writing_there(team):
    (team.second / "knowledge").mkdir()
    assert _run(team.second, Write, PAGE)["status"] == "success"
    assert (team.second / "knowledge/tech/new.md").exists()
    assert not (team.main / "knowledge/tech/new.md").exists()


def test_workspace_write_allows_the_shared_base_and_nothing_beside_it(team, no_temp_roots):
    assert _run(team.second, Write, PAGE, mode=WORKSPACE_WRITE)["status"] == "success"
    assert (team.main / "knowledge/tech/new.md").exists()

    beside = {"path": str(team.main / "notes.md"), "content": "x"}
    result = _run(team.second, Write, beside, mode=WORKSPACE_WRITE)
    assert "outside the writable area" in result["result"]
    assert not (team.main / "notes.md").exists()


@pytest.mark.skipif(os.name == "nt", reason="needs symlinks")
@pytest.mark.parametrize("owner", ["second", "main"])
def test_a_knowledge_link_does_not_widen_what_is_writable(team, no_temp_roots, owner):
    outside = team.tmp / "outside"
    outside.mkdir()
    link = getattr(team, owner) / "knowledge"
    if link.exists():
        shutil.rmtree(link)
    link.symlink_to(outside, target_is_directory=True)
    page = {"path": "knowledge/new.md", "content": "x"}
    result = _run(team.second, Write, page, mode=WORKSPACE_WRITE)
    if owner == "second":
        assert "outside the writable area" in result["result"]
    assert not (outside / "new.md").exists()


@pytest.mark.skipif(os.name == "nt", reason="needs symlinks")
def test_the_console_link_to_the_shared_base_is_writable(team, no_temp_roots):
    (team.second / "knowledge").symlink_to(team.main / "knowledge", target_is_directory=True)
    assert _run(team.second, Write, PAGE, mode=WORKSPACE_WRITE)["status"] == "success"
    assert (team.main / "knowledge/tech/new.md").exists()


def test_a_project_keeps_its_own_knowledge_directory(team):
    project = team.tmp / "project"
    project.mkdir()
    assert _run(team.second, Write, PAGE, project=project)["status"] == "success"
    assert (project / "knowledge/tech/new.md").exists()


def test_a_workspace_of_no_registered_agent_is_left_alone(team):
    guest = team.tmp / "guest"
    guest.mkdir()
    assert _run(guest, Write, PAGE)["status"] == "success"
    assert (guest / "knowledge/tech/new.md").exists()
    assert not (team.main / "knowledge/tech/new.md").exists()


def test_leaving_the_knowledge_directory_is_not_redirected(team):
    args = {"path": "knowledge/../notes.md", "content": "x\n"}
    assert _run(team.second, Write, args)["status"] == "success"
    assert (team.second / "notes.md").exists()
