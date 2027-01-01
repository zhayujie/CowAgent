# encoding:utf-8
"""A reader's next memory_search must pick up shared knowledge changes.

KnowledgeService updates only the writer's MemoryManager index. A second Agent
sharing that resolved knowledge directory keeps its own dirty flag false, so
its search keeps returning pre-edit snippets and deleted pages.
"""

import asyncio

from agent.knowledge.service import KnowledgeService
from agent.memory.config import MemoryConfig
from agent.memory.manager import MemoryManager
from agent.tools.edit.edit import Edit
from agent.tools.write.write import Write


def test_shared_knowledge_edits_reach_another_agents_search(tmp_path, monkeypatch):
    shared = tmp_path / "shared"
    (shared / "knowledge").mkdir(parents=True)
    guide = shared / "knowledge" / "guide.md"
    guide.write_text(
        "# Guide\n\natlasquartz734 release RIVER101\n", encoding="utf-8"
    )

    workspace_a = tmp_path / "agent_a"
    workspace_b = tmp_path / "agent_b"
    workspace_a.mkdir()
    workspace_b.mkdir()

    monkeypatch.setattr("common.state_dir.shared_root", lambda: shared)

    manager_a = MemoryManager(
        config=MemoryConfig(workspace_root=str(workspace_a)),
        embedding_provider=None,
    )
    manager_b = MemoryManager(
        config=MemoryConfig(workspace_root=str(workspace_b)),
        embedding_provider=None,
    )
    asyncio.run(manager_a.sync())
    asyncio.run(manager_b.sync())

    initial = asyncio.run(manager_b.search("atlasquartz734", min_score=0))
    assert any("RIVER101" in result.snippet for result in initial)

    # The file tools write the shared page without going through KnowledgeService.
    tool_config = {"cwd": str(workspace_a), "memory_manager": manager_a}
    for tool, args, expected in (
        (Write(tool_config), {"content": "atlasquartz734 release AMBER103\n"}, "AMBER103"),
        (Edit(tool_config), {"oldText": "AMBER103", "newText": "COBALT104"}, "COBALT104"),
    ):
        assert tool.execute({"path": str(guide), **args}).status == "success"
        found = asyncio.run(manager_b.search("atlasquartz734", min_score=0))
        assert any(expected in result.snippet for result in found)

    # So does a save from the console's file editor.
    from channel.web.api.workspace import _publish_knowledge_save

    guide.write_text("atlasquartz734 release SILVER105\n", encoding="utf-8")
    _publish_knowledge_save("knowledge/guide.md")
    found = asyncio.run(manager_b.search("atlasquartz734", min_score=0))
    assert any("SILVER105" in result.snippet for result in found)

    service_a = KnowledgeService(str(workspace_a), manager_a)
    service_a.update_document(
        "guide.md",
        "# Guide\n\natlasquartz734 release FROST202\n",
    )

    updated = asyncio.run(manager_b.search("atlasquartz734", min_score=0))
    assert any("FROST202" in result.snippet for result in updated)
    assert all("RIVER101" not in result.snippet for result in updated)

    service_a.delete_documents(["guide.md"])

    after_delete = asyncio.run(manager_b.search("atlasquartz734", min_score=0))
    assert all(result.path != "knowledge/guide.md" for result in after_delete)
