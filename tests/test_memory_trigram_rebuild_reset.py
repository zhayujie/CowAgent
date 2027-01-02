"""Index rebuild and reset must drop/recreate chunks_fts_trigram alongside chunks_fts.

MemoryStorage maintains both chunks_fts (unicode61) and chunks_fts_trigram
(trigram for CJK/mixed search) as external-content FTS5 tables backed by
AFTER INSERT/DELETE/UPDATE triggers on chunks.

Regression tests covering:
1. replace_index recovers when chunks_fts_trigram has drifted from chunks.
2. replace_index clears corrupted chunks_fts_trigram_data segment blobs.
3. reset_fts5 recreates chunks_fts_trigram as well as chunks_fts.
4. clear_index drops FTS5/trigram triggers before DELETE FROM chunks so drifted
   shadow tables do not abort recovery before reset runs.
"""

import pytest

from agent.memory.embedding.rebuild import clear_index
from agent.memory.storage import MemoryChunk, MemoryStorage


def _chunk(cid: str, text: str, path: str = "MEMORY.md") -> MemoryChunk:
    return MemoryChunk(
        id=cid,
        user_id="u1",
        scope="shared",
        source="memory",
        path=path,
        start_line=1,
        end_line=2,
        text=text,
        embedding=None,
        hash=f"h-{cid}",
    )


def _check_fts_integrity(conn, table: str) -> None:
    conn.execute(
        f"INSERT INTO {table}({table}, rank) VALUES ('integrity-check', 1)"
    )


def _drift_table(storage: MemoryStorage, trigger_name: str, new_text: str) -> None:
    """Mutate chunks.text while an FTS5 update trigger is absent so the shadow index drifts."""
    storage.conn.execute(f"DROP TRIGGER IF EXISTS {trigger_name}")
    storage.conn.execute("UPDATE chunks SET text = ? WHERE id = 'old'", (new_text,))
    if trigger_name.startswith("chunks_trigram"):
        storage._create_trigram_objects(storage.conn)
    else:
        storage._create_fts5_objects(storage.conn)
    storage.conn.commit()


def test_replace_index_recovers_from_drifted_trigram_index(tmp_path):
    storage = MemoryStorage(tmp_path / "memory.db")
    try:
        if not storage.trigram_fts5_available:
            pytest.skip("SQLite build lacks FTS5 trigram tokenizer")

        storage.save_chunk(_chunk("old", "旧机密密码记录"))
        _drift_table(storage, "chunks_trigram_au", "被篡改后的文本内容")

        replacement = _chunk("new", "全新索引恢复验证文本")
        removed = storage.replace_index(
            [replacement],
            [("MEMORY.md", "memory", "h-new", 1.0, 10)],
            chunker_version=2,
        )
        assert removed == 1
        _check_fts_integrity(storage.conn, "chunks_fts")
        _check_fts_integrity(storage.conn, "chunks_fts_trigram")

        hits = storage.search_keyword("索引恢复", user_id="u1", limit=5)
        assert any(h.chunk_id == "new" for h in hits)
        stale = storage.search_keyword("旧机密", user_id="u1", limit=5)
        assert stale == []
    finally:
        storage.close()


def test_replace_index_clears_corrupt_trigram_segment_blob(tmp_path):
    storage = MemoryStorage(tmp_path / "memory.db")
    try:
        if not storage.trigram_fts5_available:
            pytest.skip("SQLite build lacks FTS5 trigram tokenizer")

        storage.save_chunk(_chunk("old", "一段中文检索测试记录"))
        storage.conn.execute(
            "UPDATE chunks_fts_trigram_data SET block = X'deadbeef' WHERE id > 10"
        )
        storage.conn.commit()

        replacement = _chunk("new", "重建后的健康中文记录")
        storage.replace_index(
            [replacement],
            [("MEMORY.md", "memory", "h-new", 1.0, 10)],
            chunker_version=2,
        )
        _check_fts_integrity(storage.conn, "chunks_fts")
        _check_fts_integrity(storage.conn, "chunks_fts_trigram")

        hits = storage.search_keyword("健康中文", user_id="u1", limit=5)
        assert any(h.chunk_id == "new" for h in hits)
    finally:
        storage.close()


def test_reset_fts5_recreates_corrupt_trigram_index(tmp_path):
    storage = MemoryStorage(tmp_path / "memory.db")
    try:
        if not storage.trigram_fts5_available:
            pytest.skip("SQLite build lacks FTS5 trigram tokenizer")

        storage.save_chunk(_chunk("old", "中文索引损坏测试"))
        storage.conn.execute("DELETE FROM chunks")
        storage.conn.execute(
            "UPDATE chunks_fts_trigram_data SET block = X'deadbeef' WHERE id > 10"
        )
        storage.conn.commit()

        with pytest.raises(Exception):
            _check_fts_integrity(storage.conn, "chunks_fts_trigram")
        storage.conn.rollback()

        storage.reset_fts5()

        _check_fts_integrity(storage.conn, "chunks_fts")
        _check_fts_integrity(storage.conn, "chunks_fts_trigram")
    finally:
        storage.close()


@pytest.mark.parametrize("trigger_name", ["chunks_au", "chunks_trigram_au"])
def test_clear_index_recovers_when_fts5_or_trigram_drifted(tmp_path, trigger_name):
    db_path = tmp_path / "memory.db"
    storage = MemoryStorage(db_path)
    try:
        if trigger_name == "chunks_trigram_au" and not storage.trigram_fts5_available:
            pytest.skip("SQLite build lacks FTS5 trigram tokenizer")
        if not storage.fts5_available:
            pytest.skip("SQLite build lacks FTS5")

        storage.save_chunk(_chunk("old", "alpha beta 旧机密记录"))
        _drift_table(storage, trigger_name, "gamma delta 新文本记录")

        removed = clear_index(db_path, storage=storage)
        assert removed == 1
        assert storage.conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0] == 0
        assert storage.conn.execute("SELECT COUNT(*) FROM files").fetchone()[0] == 0

        _check_fts_integrity(storage.conn, "chunks_fts")
        if storage.trigram_fts5_available:
            _check_fts_integrity(storage.conn, "chunks_fts_trigram")

        # Subsequent writes and searches work cleanly.
        storage.save_chunk(_chunk("fresh", "清空重建后全新中文条目"))
        hits = storage.search_keyword("全新中文", user_id="u1", limit=5)
        assert any(h.chunk_id == "fresh" for h in hits)
    finally:
        storage.close()
