"""An interrupted incremental sync must not spend the next quota on the same inputs."""
from contextlib import contextmanager
from unittest.mock import Mock

import pytest
import requests

from agent.memory.chunker import TextChunk
from agent.memory.config import MemoryConfig
from agent.memory.embedding import DoubaoEmbeddingProvider, OpenAIEmbeddingProvider
from agent.memory.manager import MemoryManager


@pytest.fixture
def sync(tmp_path, monkeypatch):
    monkeypatch.setattr("common.state_dir.knowledge_dir", lambda **kw: tmp_path / "knowledge")
    clock = [1000.0]
    monkeypatch.setattr("time.time", lambda: clock[0])
    calls = []

    def post(url, headers, json, timeout):
        doubao = url.endswith("/embeddings/multimodal")
        texts = [json["input"][0]["text"]] if doubao else json["input"]
        calls.append(texts)
        if len(calls) == 2:
            response = Mock(status_code=429, headers={})
            response.raise_for_status.side_effect = requests.HTTPError(response=response)
            if doubao:
                response.headers["Retry-After"] = "16"
                return response
            response.json.return_value = [{"error": {"details": [
                {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "16s"}
            ]}}]
            return response
        response = Mock(status_code=200)
        if doubao:
            response.json.return_value = {"data": {"embedding": [float(texts[0]), 1.0]}}
            return response
        response.json.return_value = {"data": [
            {"index": i, "embedding": [float(text), 1.0]} for i, text in enumerate(texts)
        ]}
        return response

    monkeypatch.setattr(requests, "post", post)

    @contextmanager
    def open_manager(model="test", vendor="openai", **kwargs):
        if vendor == "doubao":
            provider = DoubaoEmbeddingProvider(model=model, api_key="test", **kwargs)
        else:
            provider = OpenAIEmbeddingProvider(
                model=model, api_key="test", dimensions=2, max_batch_size=64, **kwargs
            )
        config = MemoryConfig(workspace_root=str(tmp_path), embedding_provider=vendor)
        manager = MemoryManager(config, embedding_provider=provider)
        manager.chunker.chunk_markdown = lambda content: [
            TextChunk(line, i, i) for i, line in enumerate(content.splitlines(), 1)
        ]
        try:
            yield manager
        finally:
            manager.close()

    note = tmp_path / "MEMORY.md"
    note.write_text("\n".join(map(str, range(421))), encoding="utf-8")
    return open_manager, note, calls, clock


def test_resume_after_restart(sync):
    open_manager, note, calls, clock = sync
    with open_manager() as manager:
        manager.sync_files()
        assert manager.storage.get_file_hash(note.name) is None
    with open_manager() as manager:
        manager.sync_files()
        assert [batch[0] for batch in calls] == ["0", "64"]
        clock[0] += 16
        manager.sync_files()
        assert [int(batch[0]) for batch in calls] == [0, 64, 64, 128, 192, 256, 320, 384]
        assert manager.storage.get_stats()["chunks"] == 421
        assert manager.storage.get_file_hash(note.name) == manager.storage.compute_hash(note.read_text())


def test_doubao_resumes_after_restart(sync):
    open_manager, note, calls, clock = sync
    note.write_text("0\n1\n2", encoding="utf-8")
    with open_manager(vendor="doubao") as manager:
        manager.sync_files()
        assert manager.storage.get_file_hash(note.name) is None
    with open_manager(vendor="doubao") as manager:
        clock[0] += 15
        manager.sync_files()
        assert calls == [["0"], ["1"]]
        clock[0] += 1
        manager.sync_files()
        assert calls == [["0"], ["1"], ["1"], ["2"]]
        rows = manager.storage.conn.execute("SELECT embedding FROM chunks ORDER BY start_line")
        vectors = [manager.storage._decode_embedding(row["embedding"]) for row in rows]
        assert vectors == [[0, 1], [1, 1], [2, 1]]
        assert manager.storage.get_meta("embedding_retry") is None


def test_changed_input_during_cooldown(sync):
    open_manager, note, calls, clock = sync
    with open_manager() as manager:
        manager.sync_files()
    note.write_text("900\n1", encoding="utf-8")
    with open_manager() as manager:
        manager.sync_files()
        assert len(calls) == 2
        clock[0] += 16
        manager.sync_files()
        assert calls[2:] == [["900"]]
        rows = manager.storage.conn.execute("SELECT text, embedding FROM chunks ORDER BY start_line")
        assert [manager.storage._decode_embedding(row["embedding"]) for row in rows] == [[900, 1], [1, 1]]


@pytest.mark.parametrize("vendor", ["openai", "doubao"])
@pytest.mark.parametrize("settings", [{"model": "other"}, {"extra_headers": {"X-Route": "other"}}])
def test_different_provider_does_not_reuse_checkpoint(sync, vendor, settings):
    open_manager, note, calls, clock = sync
    with open_manager(vendor=vendor) as manager:
        manager.sync_files()
    with open_manager(vendor=vendor, **settings) as manager:
        manager.sync_files()
        assert calls[2] == calls[0]


def test_second_limit_keeps_both_completed_batches(sync):
    open_manager, note, calls, clock = sync
    with open_manager() as manager:
        manager.sync_files()
        clock[0] += 16
        calls.clear()
        manager.sync_files()
        assert [batch[0] for batch in calls] == ["64", "128"]
    with open_manager() as manager:
        clock[0] += 16
        manager.sync_files()
        assert calls[2][0] == "128"
        assert manager.storage.get_stats()["chunks"] == 421
        assert manager.storage.get_meta("embedding_retry") is None


def test_edit_during_resumed_request_is_not_published(sync, monkeypatch):
    open_manager, note, calls, clock = sync
    with open_manager() as manager:
        manager.sync_files()
        clock[0] += 16
        post = requests.post

        def edit_then_post(*args, **kwargs):
            note.write_text("999", encoding="utf-8")
            return post(*args, **kwargs)

        monkeypatch.setattr(requests, "post", edit_then_post)
        manager.sync_files()
        assert manager.storage.get_file_hash(note.name) is None
        manager.sync_files()
        assert calls[-1] == ["999"]
        assert manager.storage.get_stats()["chunks"] == 1


def test_bad_checkpoint_does_not_wedge_future_syncs(sync, monkeypatch):
    open_manager, note, calls, clock = sync
    with open_manager() as manager:
        provider = manager.embedding_provider
        with monkeypatch.context() as patch:
            patch.setattr(provider, "_post_process", lambda vector: vector[:1])
            manager.sync_files()
        clock[0] += 16
        manager.sync_files()
        assert manager.storage.get_file_hash(note.name) is None
        manager.sync_files()
        assert manager.storage.get_stats()["chunks"] == 421


def test_failed_publication_keeps_old_vectors_and_hash(sync, monkeypatch):
    open_manager, note, calls, clock = sync
    replacement = note.read_text()
    note.write_text("800", encoding="utf-8")
    with open_manager() as manager:
        manager.sync_files()
        calls.clear()
        note.write_text(replacement, encoding="utf-8")
        manager.sync_files()
        storage = manager.storage
        old_hash = storage.compute_hash("800")
        assert storage.get_file_hash(note.name) == old_hash
        clock[0] += 16

        def fail_write(*args):
            assert storage.get_file_hash(note.name) == old_hash
            assert storage.get_stats()["chunks"] == 1
            raise RuntimeError("write failed")

        monkeypatch.setattr(storage, "_upsert_chunks", fail_write)
        with pytest.raises(RuntimeError, match="write failed"):
            manager.sync_files()
        assert storage.get_file_hash(note.name) == old_hash
        assert storage.search_keyword("800")
