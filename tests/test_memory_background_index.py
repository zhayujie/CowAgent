"""Opt-in paced background indexing for memory embeddings (#4477)."""
import time
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import requests

from agent.memory import indexing
from agent.memory.chunker import TextChunk
from agent.memory.config import MemoryConfig, provider_setting
from agent.memory.embedding import OpenAIEmbeddingProvider
from agent.memory.manager import MemoryManager


@pytest.fixture
def paced(tmp_path, monkeypatch):
    monkeypatch.setattr("common.state_dir.knowledge_dir", lambda **kw: tmp_path / "knowledge")
    clock = [1000.0]
    monkeypatch.setattr("time.time", lambda: clock[0])
    # Deterministic tests drive the worker step by step instead of a thread.
    monkeypatch.setattr(indexing, "_start_thread", lambda indexer: None)
    indexing._indexers.clear()
    calls = []
    state = {"fail": None}

    def post(url, headers, json, timeout):
        texts = list(json["input"])
        calls.append(texts)
        failure = state["fail"]
        if failure is not None:
            response = Mock(status_code=429, headers={})
            response.raise_for_status.side_effect = requests.HTTPError(response=response)
            if failure == "retry-info":
                response.json.return_value = [{"error": {"details": [
                    {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "16s"}
                ]}}]
            elif failure == "retry-after-1":
                response.headers["Retry-After"] = "1"
                response.json.return_value = {}
            else:
                response.json.return_value = {}
            return response
        response = Mock(status_code=200)
        response.json.return_value = {"data": [
            {"index": i, "embedding": [float(text), 1.0]} for i, text in enumerate(texts)
        ]}
        return response

    monkeypatch.setattr(requests, "post", post)

    @contextmanager
    def open_manager(**kwargs):
        provider = OpenAIEmbeddingProvider(
            model="test", api_key="test", dimensions=2, max_batch_size=64
        )
        provider.provider_key = "openai"
        config = MemoryConfig(
            workspace_root=str(tmp_path), embedding_provider="openai", **kwargs
        )
        manager = MemoryManager(config, embedding_provider=provider)
        manager.chunker.chunk_markdown = lambda content: [
            TextChunk(line, i, i) for i, line in enumerate(content.splitlines(), 1)
        ]
        try:
            yield manager
        finally:
            manager.close()

    return SimpleNamespace(
        tmp_path=tmp_path, clock=clock, calls=calls, state=state, open_manager=open_manager
    )


def _chunk_texts(manager, path):
    rows = manager.storage.conn.execute(
        "SELECT text FROM chunks WHERE path = ? ORDER BY start_line", (path,)
    ).fetchall()
    return [row["text"] for row in rows]


def test_pacing_is_off_by_default_and_force_rebuild_stays_inline(paced):
    root = paced.tmp_path
    (root / "MEMORY.md").write_text("0\n1", encoding="utf-8")

    with paced.open_manager(index_interval_seconds={"openai": 10}) as manager:
        manager.sync_files(force=True)  # explicit rebuild ignores pacing
        assert paced.calls == [["0", "1"]]
        assert manager.storage.get_stats()["chunks"] == 2

    indexing._indexers.clear()
    with paced.open_manager() as manager:
        (root / "MEMORY.md").write_text("2\n3", encoding="utf-8")
        manager.sync_files()
        assert paced.calls == [["0", "1"], ["2", "3"]]
        assert manager.storage.get_stats()["chunks"] == 2
        assert manager.background_status() is None


def test_paced_indexing_resumes_after_restart_without_resending(paced):
    root = paced.tmp_path
    (root / "MEMORY.md").write_text("0\n1", encoding="utf-8")
    (root / "memory").mkdir()
    (root / "memory" / "day.md").write_text("3\n4", encoding="utf-8")
    opts = dict(index_interval_seconds={"openai": 10}, index_batch_size={"openai": 2})

    with paced.open_manager(**opts) as manager:
        manager.sync_files()
        assert paced.calls == []  # queued to the worker, nothing embedded inline
        indexer = indexing._indexer_for(manager)
        more, next_at = indexer.run_once()
        assert paced.calls == [["0", "1"]]
        assert more is True and next_at == 1010.0
        # The first file is published and searchable as soon as its vectors exist.
        assert manager.storage.get_file_hash("MEMORY.md") == manager.storage.compute_hash("0\n1")
        assert manager.storage.get_file_hash("memory/day.md") is None
        hits = manager.storage.search_keyword("0")
        assert [hit.path for hit in hits] == ["MEMORY.md"]

    # Restart during the pacing interval: new manager, same workspace database.
    with paced.open_manager(**opts) as manager:
        manager.sync_files()
        indexer = indexing._indexer_for(manager)
        more, next_at = indexer.run_once()
        assert paced.calls == [["0", "1"]]  # no early request before the interval
        assert more is True and next_at == 1010.0
        paced.clock[0] += 10
        more, next_at = indexer.run_once()
        assert paced.calls == [["0", "1"], ["3", "4"]]  # only the missing inputs
        assert more is False
        assert manager.storage.get_stats()["chunks"] == 4
        assert manager.storage.get_file_hash("memory/day.md") == manager.storage.compute_hash("3\n4")
        # The staged vectors are gone, but the next-request deadline survives.
        assert manager.storage.pending_embedding_count() == 0
        assert manager.background_status()["deadline"] == 1020.0


def test_edit_during_pacing_wait_reuses_matching_inputs(paced):
    root = paced.tmp_path
    (root / "MEMORY.md").write_text("0\n1", encoding="utf-8")
    (root / "memory").mkdir()
    note_b = root / "memory" / "day.md"
    note_b.write_text("3\n4\n5", encoding="utf-8")
    opts = dict(index_interval_seconds={"openai": 10}, index_batch_size={"openai": 2})

    with paced.open_manager(**opts) as manager:
        manager.sync_files()
        indexer = indexing._indexer_for(manager)
        indexer.run_once()  # t=1000: ["0", "1"] -> MEMORY.md published
        paced.clock[0] += 10
        indexer.run_once()  # t=1010: ["3", "4"] -> day.md still incomplete ("5" left)
        assert paced.calls == [["0", "1"], ["3", "4"]]
        assert manager.storage.get_file_hash("memory/day.md") is None

        # The unfinished file is edited while the next batch waits.
        note_b.write_text("3\n4\n9", encoding="utf-8")
        paced.clock[0] += 10
        more, next_at = indexer.run_once()  # t=1020: only the changed input is sent
        assert paced.calls == [["0", "1"], ["3", "4"], ["9"]]
        assert more is False
        assert _chunk_texts(manager, "memory/day.md") == ["3", "4", "9"]
        assert manager.storage.get_file_hash("memory/day.md") == manager.storage.compute_hash("3\n4\n9")


def test_file_changed_during_paced_request_is_not_published(paced, monkeypatch):
    root = paced.tmp_path
    note = root / "MEMORY.md"
    note.write_text("0\n1", encoding="utf-8")
    opts = dict(index_interval_seconds={"openai": 10}, index_batch_size={"openai": 2})
    real_post = requests.post

    def edit_then_post(*args, **kwargs):
        note.write_text("7\n1", encoding="utf-8")
        return real_post(*args, **kwargs)

    with paced.open_manager(**opts) as manager:
        manager.sync_files()
        indexer = indexing._indexer_for(manager)
        monkeypatch.setattr(requests, "post", edit_then_post)
        more, next_at = indexer.run_once()  # embeds "0","1" but the file changed meanwhile
        assert paced.calls == [["0", "1"]]
        assert manager.storage.get_file_hash("MEMORY.md") is None
        assert manager.storage.get_stats()["chunks"] == 0
        assert more is True

        monkeypatch.setattr(requests, "post", real_post)
        paced.clock[0] += 10
        more, next_at = indexer.run_once()  # rescans: "7" is new, "1" is reused
        assert paced.calls == [["0", "1"], ["7"]]
        assert more is False
        assert _chunk_texts(manager, "MEMORY.md") == ["7", "1"]


def test_rate_limit_delay_is_honored_and_resumes(paced):
    root = paced.tmp_path
    (root / "MEMORY.md").write_text("0\n1\n2", encoding="utf-8")
    paced.state["fail"] = "retry-after-1"
    opts = dict(index_interval_seconds={"openai": 10}, index_batch_size={"openai": 2})

    with paced.open_manager(**opts) as manager:
        manager.sync_files()
        indexer = indexing._indexer_for(manager)
        more, next_at = indexer.run_once()  # t=1000: 429 with Retry-After 1s
        assert paced.calls == [["0", "1"]]  # one request; no inline retry sleep
        assert more is True and next_at == 1010.0  # max(interval, Retry-After)

        paced.state["fail"] = "retry-info"
        paced.clock[0] = 1010.0
        more, next_at = indexer.run_once()  # RetryInfo 16s outlasts the interval
        assert paced.calls == [["0", "1"], ["0", "1"]]
        assert more is True and next_at == 1026.0

        paced.state["fail"] = None
        paced.clock[0] = 1026.0
        more, next_at = indexer.run_once()
        assert paced.calls == [["0", "1"], ["0", "1"], ["0", "1"]]
        assert more is True and next_at == 1036.0

        paced.clock[0] = 1036.0
        more, next_at = indexer.run_once()
        assert paced.calls[-1] == ["2"]
        assert more is False
        assert manager.storage.get_stats()["chunks"] == 3


def test_rate_limit_without_delay_uses_bounded_backoff_with_jitter(paced):
    root = paced.tmp_path
    (root / "MEMORY.md").write_text("0", encoding="utf-8")
    paced.state["fail"] = "plain"
    opts = dict(index_interval_seconds={"openai": 1}, index_batch_size={"openai": 1})

    with paced.open_manager(**opts) as manager:
        manager.sync_files()
        indexer = indexing._indexer_for(manager)
        more, first = indexer.run_once()  # t=1000, failure 1 -> 2s + jitter
        assert more is True
        assert 1002.0 <= first <= 1002.5

        paced.clock[0] = first
        more, second = indexer.run_once()  # failure 2 -> 4s + jitter
        assert more is True
        assert first + 4.0 <= second <= first + 4.5

        paced.state["fail"] = None
        paced.clock[0] = second
        more, next_at = indexer.run_once()
        assert more is False
        assert manager.storage.get_stats()["chunks"] == 1


def test_background_status_reports_pacing_progress(paced):
    root = paced.tmp_path
    (root / "MEMORY.md").write_text("0\n1\n2", encoding="utf-8")
    opts = dict(index_interval_seconds={"openai": 10}, index_batch_size={"openai": 2})

    with paced.open_manager(**opts) as manager:
        manager.sync_files()
        indexer = indexing._indexer_for(manager)
        indexer.run_once()
        status = manager.background_status()
        assert status["interval_seconds"] == 10.0
        assert status["pending_chunks"] == 1
        assert status["pending_files"] == 1
        assert status["next_request_in"] == 10.0
        assert status["staged_vectors"] == 2
        assert status["deadline"] == 1010.0


def test_provider_setting_lookup_order():
    provider = SimpleNamespace(provider_key="custom:foo")
    config = SimpleNamespace(embedding_provider="custom:foo")
    assert provider_setting({"custom:foo": 4, "custom": 2, "default": 9}, provider, config) == 4
    assert provider_setting({"custom": 2, "default": 9}, provider, config) == 2
    assert provider_setting({"default": 9}, provider, config) == 9
    assert provider_setting({}, provider, config) is None


def test_memory_status_shows_background_indexing(paced, monkeypatch):
    import os
    import plugins

    root = paced.tmp_path
    (root / "MEMORY.md").write_text("0\n1\n2", encoding="utf-8")
    opts = dict(index_interval_seconds={"openai": 10}, index_batch_size={"openai": 2})
    old_path = plugins.instance.current_plugin_path
    plugins.instance.current_plugin_path = os.path.join(os.getcwd(), "plugins", "cow_cli")
    try:
        from plugins.cow_cli.cow_cli import CowCliPlugin
    finally:
        plugins.instance.current_plugin_path = old_path

    with paced.open_manager(**opts) as manager:
        manager.sync_files()
        indexing._indexer_for(manager).run_once()
        cli = CowCliPlugin.__new__(CowCliPlugin)
        cli._get_agent = lambda session_id, e_context=None: SimpleNamespace(memory_manager=manager)
        monkeypatch.setattr(
            CowCliPlugin, "_resolve_active_embedding",
            staticmethod(lambda: ("openai", "test", 2)),
        )
        output = cli._memory_status()
        assert ("Background indexing" in output) or ("后台索引" in output)
        assert ("1 chunks / 1 files pending" in output) or ("待处理 1 chunks / 1 文件" in output)


def test_background_worker_runs_without_a_search(tmp_path, monkeypatch):
    monkeypatch.setattr("common.state_dir.knowledge_dir", lambda **kw: tmp_path / "knowledge")
    indexing._indexers.clear()
    calls = []

    def post(url, headers, json, timeout):
        texts = list(json["input"])
        calls.append(texts)
        response = Mock(status_code=200)
        response.json.return_value = {"data": [
            {"index": i, "embedding": [float(text), 1.0]} for i, text in enumerate(texts)
        ]}
        return response

    monkeypatch.setattr(requests, "post", post)
    (tmp_path / "MEMORY.md").write_text("0\n1\n2", encoding="utf-8")
    provider = OpenAIEmbeddingProvider(
        model="test", api_key="test", dimensions=2, max_batch_size=64
    )
    provider.provider_key = "openai"
    config = MemoryConfig(
        workspace_root=str(tmp_path), embedding_provider="openai",
        index_interval_seconds={"openai": 0.01}, index_batch_size={"openai": 1},
    )
    manager = MemoryManager(config, embedding_provider=provider)
    manager.chunker.chunk_markdown = lambda content: [
        TextChunk(line, i, i) for i, line in enumerate(content.splitlines(), 1)
    ]
    try:
        manager.sync_files()
        indexer = indexing._indexer_for(manager)
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            if manager.storage.get_stats()["chunks"] == 3 and not indexer.status()["running"]:
                break
            time.sleep(0.02)
        assert manager.storage.get_stats()["chunks"] == 3
        assert calls == [["0"], ["1"], ["2"]]
        assert manager.storage.get_file_hash("MEMORY.md") == manager.storage.compute_hash("0\n1\n2")
    finally:
        manager.close()


def test_completed_sync_keeps_the_interval_for_the_next_edit(paced):
    """Draining the backlog must not erase the reserved request deadline:
    with a 600s interval, writing MEMORY.md and stepping immediately, three
    times in a row, sends one request, not three."""
    root = paced.tmp_path
    note = root / "MEMORY.md"

    with paced.open_manager(index_interval_seconds={"openai": 600}) as manager:
        indexer = indexing._indexer_for(manager)
        for text in ("0", "1", "2"):
            note.write_text(text, encoding="utf-8")
            manager.sync_files()
            more, next_at = indexer.run_once()
        assert paced.calls == [["0"]]
        assert more is True and next_at == 1600.0
        assert manager.storage.pending_embedding_count() == 0
        assert manager.background_status()["deadline"] == 1600.0

        # Still inside the interval: the pending edit waits for the deadline.
        paced.clock[0] = 1599.0
        more, next_at = indexer.run_once()
        assert paced.calls == [["0"]]
        assert more is True and next_at == 1600.0

        paced.clock[0] = 1600.0
        more, next_at = indexer.run_once()
        assert paced.calls == [["0"], ["2"]]
        assert more is False
        assert _chunk_texts(manager, "MEMORY.md") == ["2"]


def test_knowledge_edit_keeps_old_rows_until_the_paced_worker_publishes(paced):
    from agent.knowledge.service import KnowledgeService

    knowledge = paced.tmp_path / "knowledge"
    (knowledge / "notes").mkdir(parents=True)
    (knowledge / "notes" / "a.md").write_text("10\n11", encoding="utf-8")

    with paced.open_manager(index_interval_seconds={"openai": 10}) as manager:
        manager.sync_files(force=True)  # explicit rebuild stays inline
        assert paced.calls == [["10", "11"]]

        svc = KnowledgeService(str(paced.tmp_path), manager)
        svc.update_document("notes/a.md", "20\n21")
        # The edited page keeps answering searches while the paced worker
        # waits to re-embed it.
        hits = manager.storage.search_keyword("10")
        assert [hit.path for hit in hits] == ["knowledge/notes/a.md"]
        assert manager.storage.search_keyword("20") == []

        indexer = indexing._indexer_for(manager)
        more, next_at = indexer.run_once()
        assert paced.calls == [["10", "11"], ["20", "21"]]
        assert more is False
        assert _chunk_texts(manager, "knowledge/notes/a.md") == ["20", "21"]
        assert manager.storage.search_keyword("10") == []


def test_pacing_settings_are_parsed_from_memory_config(monkeypatch):
    from agent.memory.config import pacing_settings_from_conf

    monkeypatch.setattr("config.conf", lambda: {"memory": {
        "index_interval_seconds": {"Gemini": "2", "bad": "-1", "off": True},
        "index_batch_size": {"default": 4, "zero": 0, "nan": "x"},
    }})
    settings = pacing_settings_from_conf()
    assert settings["index_interval_seconds"] == {"gemini": 2.0}
    assert settings["index_batch_size"] == {"default": 4}
    monkeypatch.setattr("config.conf", lambda: {"memory": "not-an-object"})
    assert pacing_settings_from_conf() == {
        "index_interval_seconds": {}, "index_batch_size": {},
    }
