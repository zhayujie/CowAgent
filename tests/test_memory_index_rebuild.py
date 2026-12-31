import asyncio
from unittest.mock import Mock

import pytest

from agent.memory.config import MemoryConfig
from agent.memory.embedding.rebuild import rebuild_in_process
from agent.memory.manager import MemoryManager


@pytest.fixture
def manager(tmp_path, monkeypatch):
    monkeypatch.setattr("common.state_dir.knowledge_dir", lambda **kw: tmp_path / "knowledge")
    provider = Mock()
    provider.embed_query.return_value = [1.0, 0.0]
    provider.embed_batch.side_effect = lambda texts: [[1.0, 0.0] for _ in texts]
    memory = MemoryManager(MemoryConfig(workspace_root=str(tmp_path)), embedding_provider=provider)
    yield memory
    memory.close()


def test_rebuild_keeps_old_index_when_batch_fails(manager):
    note = manager.config.get_workspace() / "MEMORY.md"
    note.write_text("orchard", encoding="utf-8")
    asyncio.run(manager.sync())
    previous_hash = manager.storage.get_file_hash("MEMORY.md")
    note.write_text("meadow", encoding="utf-8")
    provider = manager.embedding_provider
    provider.embed_batch.side_effect = RuntimeError("batch unavailable")

    result = rebuild_in_process(manager)

    provider.embed_query.assert_called_once_with("ping")
    assert not result.ok
    assert "batch unavailable" in result.error
    assert result.removed == 0
    assert manager.storage.get_file_hash("MEMORY.md") == previous_hash
    assert manager.storage.search_keyword("orchard")
    assert manager.storage.search_vector([1.0, 0.0])


def test_rebuild_reembeds_unchanged_files_and_accepts_empty_workspace(manager):
    note = manager.config.get_workspace() / "MEMORY.md"
    note.write_text("orchard", encoding="utf-8")
    asyncio.run(manager.sync())
    manager.embedding_provider.embed_batch.side_effect = lambda texts: [[0.0, 1.0] for _ in texts]

    result = rebuild_in_process(manager)
    assert result.ok and result.removed == result.chunks == result.files == 1
    assert manager.storage.search_vector([0.0, 1.0])[0].score == pytest.approx(1.0)

    note.unlink()
    manager.embedding_provider.embed_batch.reset_mock()
    result = rebuild_in_process(manager)
    assert result.ok and result.removed == 1 and result.chunks == result.files == 0
    manager.embedding_provider.embed_batch.assert_not_called()


@pytest.mark.parametrize("failure", ["short batch", "empty vector", "storage"])
def test_rebuild_preserves_index_if_replacement_is_unusable(manager, failure):
    note = manager.config.get_workspace() / "MEMORY.md"
    note.write_text("orchard", encoding="utf-8")
    asyncio.run(manager.sync())
    note.write_text("meadow", encoding="utf-8")

    if failure == "storage":
        # Reject publication after the new chunks have been inserted.
        manager.storage.conn.execute(
            "CREATE TRIGGER reject_metadata BEFORE INSERT ON files "
            "BEGIN SELECT RAISE(ABORT, 'metadata write failed'); END"
        )
    else:
        vectors = [] if failure == "short batch" else [[]]
        manager.embedding_provider.embed_batch.side_effect = lambda texts: vectors

    assert not rebuild_in_process(manager).ok
    assert manager.storage.search_keyword("orchard")
    assert not manager.storage.search_keyword("meadow")


@pytest.mark.parametrize("batch", [
    [], [[]], [None], [[0.0, 1.0], [1.0, 0.0]],
    [[float("nan"), 1.0]], [[0.0, float("inf")]], [[0.0, 1e40]],
])
def test_incremental_sync_retries_unusable_embeddings(manager, batch):
    note = manager.config.get_workspace() / "MEMORY.md"
    note.write_text("orchard", encoding="utf-8")
    asyncio.run(manager.sync())
    previous_hash = manager.storage.get_file_hash("MEMORY.md")

    note.write_text("meadow", encoding="utf-8")
    manager.embedding_provider.embed_batch.side_effect = [batch, [[0.0, 1.0]]]
    asyncio.run(manager.sync())

    assert manager.storage.get_file_hash("MEMORY.md") == previous_hash
    assert manager.storage.search_keyword("orchard")
    assert manager.storage.search_vector([1.0, 0.0])[0].score == pytest.approx(1.0)
    assert manager._dirty

    asyncio.run(manager.sync())
    assert not manager._dirty
    assert not manager.storage.search_keyword("orchard")
    assert manager.storage.search_keyword("meadow")
    assert manager.storage.search_vector([0.0, 1.0])[0].score == pytest.approx(1.0)


@pytest.mark.parametrize("force", [False, True])
def test_search_picks_up_edit_made_during_sync(manager, force):
    note = manager.config.get_workspace() / "MEMORY.md"
    note.write_text("orchard", encoding="utf-8")
    manager.mark_dirty()

    def embed(texts):
        # The write tool finishes after the indexer has read the old note.
        if any("orchard" in text for text in texts):
            note.write_text("meadow", encoding="utf-8")
            manager.mark_dirty()
        return [[1.0, 0.0] for _ in texts]

    manager.embedding_provider.embed_batch.side_effect = embed
    asyncio.run(manager.sync(force=force))

    hits = asyncio.run(manager.search("meadow", min_score=0))
    assert any("meadow" in hit.snippet for hit in hits)
    assert not manager.storage.search_keyword("orchard")
    assert not manager._dirty


def test_rebuild_rejects_mixed_vector_dimensions(manager):
    note = manager.config.get_workspace() / "MEMORY.md"
    note.write_text("orchard", encoding="utf-8")
    asyncio.run(manager.sync())
    note.write_text("meadow", encoding="utf-8")
    (manager.config.get_memory_dir() / "second.md").write_text("hill", encoding="utf-8")
    manager.embedding_provider.embed_batch.side_effect = lambda texts: [[1.0, 0.0], [1.0]]

    assert not rebuild_in_process(manager).ok
    assert manager.storage.search_keyword("orchard")
    assert not manager.storage.search_keyword("meadow")
    assert not manager.storage.search_keyword("hill")


def test_add_memory_rejects_empty_embedding_before_writing(manager):
    manager.embedding_provider.embed_batch.side_effect = lambda texts: [[]]
    with pytest.raises(ValueError, match="one nonempty embedding per chunk"):
        asyncio.run(manager.add_memory("meadow"))

    assert not list(manager.config.get_memory_dir().rglob("*.md"))
    assert not manager.storage.search_keyword("meadow")
