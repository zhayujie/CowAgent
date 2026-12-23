"""Optional Milvus vector backend.

The tests in the first part need nothing beyond the core dependencies. The
ones marked ``milvus`` run against a real Milvus Lite file and are skipped
where ``pymilvus`` / ``milvus_lite`` are not installed (Windows, or CI without
the extra).
"""

import importlib.util
import random
from unittest.mock import patch

import pytest

from agent.memory import milvus_backend
from agent.memory.milvus_backend import MilvusVectorBackend, attach_configured_backend
from agent.memory.storage import MemoryChunk, MemoryStorage
from agent.memory.vector_backend import SQLiteVectorBackend, VectorBackend

milvus = pytest.mark.skipif(
    importlib.util.find_spec("pymilvus") is None or importlib.util.find_spec("milvus_lite") is None,
    reason="needs pymilvus with Milvus Lite (Linux or macOS)",
)


def _chunk(chunk_id, embedding, *, path="memory/shared/a.md", scope="shared", user_id=None):
    return MemoryChunk(
        id=chunk_id, user_id=user_id, scope=scope, source="memory", path=path,
        start_line=1, end_line=2, text=f"text for {chunk_id}", embedding=embedding,
        hash=f"hash-{chunk_id}", metadata={"kind": "note"},
    )


# ---------------------------------------------------------------------------
# Without Milvus
# ---------------------------------------------------------------------------

def test_filter_matches_the_sqlite_semantics():
    clauses = MilvusVectorBackend._filter({"scopes": ["shared", "user"], "user_id": "u1"}, True)
    assert clauses == ['scope in ["shared", "user"]', '(scope == "shared" or user_id == "u1")']
    assert MilvusVectorBackend._filter({"path": "a.md", "user_id": "u1"}, False) == \
        ['path == "a.md"', 'user_id == "u1"']
    assert MilvusVectorBackend._filter({"scopes": []}, True) is None, "no scope matches nothing"
    assert MilvusVectorBackend._filter({"path": None}, False) == []
    with pytest.raises(ValueError):
        MilvusVectorBackend._filter({"text": "x"}, False)


def test_filter_values_are_escaped_literals():
    clauses = MilvusVectorBackend._filter({"path": 'a" or id != "'}, False)
    assert clauses == ['path == "a\\" or id != \\""']


def test_one_collection_per_index_database(tmp_path):
    a, b = tmp_path / "a" / "index.db", tmp_path / "b" / "index.db"
    assert milvus_backend.collection_name(a) == milvus_backend.collection_name(a)
    assert milvus_backend.collection_name(a) != milvus_backend.collection_name(b)
    assert milvus_backend.default_uri(a) == str(tmp_path / "a" / "index.milvus.db")


def test_sqlite_stays_the_default(tmp_path):
    storage = MemoryStorage(tmp_path / "index.db")
    for raw in ({}, {"memory_vector_backend": "sqlite"}, {"memory_vector_backend": ""}):
        with patch("config.conf", return_value=raw):
            assert attach_configured_backend(storage, tmp_path / "index.db") is None
    assert type(storage.vector_backend) is SQLiteVectorBackend
    storage.close()


def test_unknown_backend_keeps_sqlite_and_says_so(tmp_path):
    storage = MemoryStorage(tmp_path / "index.db")
    with patch("config.conf", return_value={"memory_vector_backend": "faiss"}), \
            patch.object(milvus_backend.logger, "warning") as warn:
        assert attach_configured_backend(storage, tmp_path / "index.db") is None
    assert "faiss" in warn.call_args[0][0]
    assert type(storage.vector_backend) is SQLiteVectorBackend
    storage.close()


@pytest.mark.parametrize("error, expected", [
    (ImportError("No module named 'pymilvus'"), "pymilvus is not installed"),
    (RuntimeError("connection refused"), "not usable"),
])
def test_unusable_milvus_falls_back_to_sqlite(tmp_path, error, expected):
    storage = MemoryStorage(tmp_path / "index.db")
    storage.save_chunks_batch([_chunk("a", [1.0, 0.0])])
    with patch("config.conf", return_value={"memory_vector_backend": "milvus"}), \
            patch.object(milvus_backend, "_client", side_effect=error), \
            patch.object(milvus_backend.logger, "error") as log:
        assert attach_configured_backend(storage, tmp_path / "index.db") is None
    assert expected in log.call_args[0][0]
    assert type(storage.vector_backend) is SQLiteVectorBackend
    assert [r.chunk_id for r in storage.search_vector([1.0, 0.0])] == ["a"]
    storage.close()


class _ReconcilingBackend(SQLiteVectorBackend):
    def __init__(self, connection):
        super().__init__(connection)
        self.reconciled = 0

    def reconcile(self):
        self.reconciled += 1


def test_full_rebuild_reconciles_an_external_backend(tmp_path):
    storage = MemoryStorage(tmp_path / "index.db")
    backend = _ReconcilingBackend(storage.conn)
    storage.vector_backend = backend
    storage.replace_index([_chunk("a", [1.0, 0.0])], [], chunker_version=1)
    assert backend.reconciled == 1
    storage.close()


# ---------------------------------------------------------------------------
# With Milvus Lite
# ---------------------------------------------------------------------------

@pytest.fixture
def milvus_storage(tmp_path):
    db = tmp_path / "index.db"
    storage = MemoryStorage(db)
    opened = []

    def attach():
        with patch("config.conf", return_value={"memory_vector_backend": "milvus"}):
            backend = attach_configured_backend(storage, db)
        assert isinstance(backend, MilvusVectorBackend)
        opened.append(backend)
        return backend

    yield storage, attach
    storage.close()
    for key in [k for k in milvus_backend._clients if k[0].startswith(str(tmp_path))]:
        milvus_backend._clients.pop(key).close()


def _random_chunks(count, dim=8, seed=7):
    rng = random.Random(seed)
    owners = [("shared", None), ("user", "u1"), ("user", "u2")]
    chunks = []
    for i in range(count):
        scope, user = owners[i % 3]
        chunks.append(_chunk(f"c{i}", [rng.uniform(-1, 1) for _ in range(dim)],
                             path=f"memory/{scope}/{i % 10}.md", scope=scope, user_id=user))
    return chunks


def _ids(storage, query, **kwargs):
    return [(r.chunk_id, round(r.score, 4)) for r in storage.search_vector(query, limit=20, **kwargs)]


@milvus
def test_milvus_returns_what_sqlite_returns(milvus_storage):
    storage, attach = milvus_storage
    storage.save_chunks_batch(_random_chunks(300))
    queries = [[random.Random(s).uniform(-1, 1) for _ in range(8)] for s in range(5)]
    cases = [{}, {"user_id": "u1"}, {"user_id": "u2", "scopes": ["user"]}, {"scopes": ["shared"]}]
    expected = [_ids(storage, q, **c) for q in queries for c in cases]
    backend = attach()
    assert [_ids(storage, q, **c) for q in queries for c in cases] == expected
    assert all(storage.search_vector(q, user_id="u1")[0].snippet.startswith("text for") for q in queries)
    assert isinstance(backend, VectorBackend)


@milvus
def test_existing_embeddings_are_loaded_without_reembedding(milvus_storage):
    storage, attach = milvus_storage
    storage.save_chunks_batch(_random_chunks(50))
    backend = attach()
    assert backend.reconcile() == (0, 0), "attaching already loaded every stored vector"
    assert len(backend._milvus_revisions()) == 50


@milvus
def test_writes_go_to_both_stores(milvus_storage):
    storage, attach = milvus_storage
    backend = attach()
    storage.save_chunk(_chunk("solo", [0.0, 1.0], path='memory/shared/q"uote 中文.md'))
    assert storage.get_chunk("solo").embedding == [0.0, 1.0], "SQLite keeps the embedding"
    assert set(backend._milvus_revisions()) == {"solo"}
    assert [r.chunk_id for r in storage.search_vector([0.0, 1.0])] == ["solo"]

    storage.delete_by_path('memory/shared/q"uote 中文.md')
    assert set(backend._milvus_revisions()) == set()
    assert storage.search_vector([0.0, 1.0]) == []


@milvus
def test_rows_removed_behind_its_back_are_not_returned(milvus_storage):
    storage, attach = milvus_storage
    storage.save_chunks_batch([_chunk("keep", [1.0, 0.0]), _chunk("gone", [1.0, 0.01], path="memory/shared/b.md")])
    backend = attach()
    storage.conn.execute("DELETE FROM chunks WHERE id = 'gone'")
    storage.conn.commit()
    assert [r.chunk_id for r in storage.search_vector([1.0, 0.0])] == ["keep"]
    assert backend.reconcile() == (0, 1)


@milvus
def test_rebuild_with_a_new_embedding_dimension(milvus_storage):
    storage, attach = milvus_storage
    storage.save_chunks_batch(_random_chunks(30, dim=8))
    backend = attach()
    storage.replace_index(_random_chunks(20, dim=4, seed=3), [], chunker_version=1)
    assert backend._dim == 4
    assert len(backend._milvus_revisions()) == 20
    assert storage.search_vector([0.5, 0.5, 0.5, 0.5], user_id="u1")
    assert storage.search_vector([0.5] * 8) == [], "an old-dimension query finds nothing"


@milvus
def test_failed_rebuild_leaves_both_stores_as_they_were(milvus_storage):
    storage, attach = milvus_storage
    storage.save_chunks_batch(_random_chunks(10))
    query = [0.3] * 8
    before = _ids(storage, query, user_id="u1")
    backend = attach()
    # c0..c4 get new vectors and c10..c14 are new; the malformed files row then
    # fails the transaction after Milvus already took the new vectors.
    replacement = _random_chunks(15, seed=9)[:5] + _random_chunks(15, seed=9)[10:]
    with pytest.raises(Exception):
        storage.replace_index(replacement, [("not", "enough", "columns")], chunker_version=1)
    assert set(backend._milvus_revisions()) == {f"c{i}" for i in range(10)}
    assert _ids(storage, query, user_id="u1") == before
    storage.vector_backend = backend.sqlite
    assert _ids(storage, query, user_id="u1") == before


@milvus
def test_reattach_repairs_same_id_after_sqlite_only_writes(milvus_storage):
    storage, attach = milvus_storage
    storage.save_chunks_batch([_chunk("edit", [1.0, 0.0]), _chunk("keep", [1.0, 0.0])])
    backend = attach()
    # An edit in the same lines keeps its chunk id. Simulate a run with Milvus offline.
    storage.vector_backend = backend.sqlite
    storage.save_chunk(_chunk("edit", [0.0, 1.0]))
    expected = _ids(storage, [0.0, 1.0])
    assert expected == [("edit", 1.0)]
    backend = attach()
    assert _ids(storage, [0.0, 1.0]) == expected
    assert _ids(storage, [1.0, 0.0]) == [("keep", 1.0)]
    assert backend.reconcile() == (0, 0)


@milvus
@pytest.mark.parametrize("operation", ["save_chunk", "save_chunks_batch", "delete_by_path"])
def test_uncertain_write_uses_sqlite_until_reattachment(milvus_storage, operation):
    storage, attach = milvus_storage
    chunk = _chunk("edit", [1.0, 0.0])
    storage.save_chunk(chunk)
    backend = attach()
    method = "delete" if operation == "delete_by_path" else "upsert"
    write = getattr(backend.client, method)

    def lose_reply(*args, **kwargs):
        write(*args, **kwargs)
        raise TimeoutError("lost reply")

    updated = _chunk("edit", [0.0, 1.0])
    args = {"save_chunk": updated, "save_chunks_batch": [updated], "delete_by_path": chunk.path}
    with patch.object(backend.client, method, side_effect=lose_reply), pytest.raises(TimeoutError):
        getattr(storage, operation)(args[operation])
    assert storage.vector_backend is backend.sqlite
    assert _ids(storage, [1.0, 0.0]) == [("edit", 1.0)]
    assert _ids(storage, [0.0, 1.0]) == []
    attach()
    assert _ids(storage, [1.0, 0.0]) == [("edit", 1.0)]
    assert _ids(storage, [0.0, 1.0]) == []


def test_revision_tracks_vector_and_filter_changes_without_milvus(tmp_path):
    storage = MemoryStorage(tmp_path / "index.db")
    try:
        chunk = _chunk("a", [0.1, 0.2])
        storage.save_chunk(chunk)
        with patch.object(MilvusVectorBackend, "_collection_dim", return_value=None):
            backend = MilvusVectorBackend(storage.conn, None, "test")
        original = backend._sqlite_versions()
        chunk.text = "only the SQLite text changed"
        storage.save_chunk(chunk)
        assert backend._sqlite_versions() == original
        chunk.path = "memory/shared/elsewhere.md"
        storage.save_chunk(chunk)
        assert backend._sqlite_versions() != original
        chunk.path = "memory/shared/a.md"
        chunk.embedding = [0.2, 0.1]
        storage.save_chunk(chunk)
        assert backend._sqlite_versions() != original
    finally:
        storage.close()
