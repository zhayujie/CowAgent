"""Background indexing with real Markdown, SQLite and a simulated endpoint."""
import asyncio
import sqlite3
from contextlib import closing
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import requests

from agent.memory import indexing
from agent.memory.config import MemoryConfig
from agent.memory.embedding import OpenAIEmbeddingProvider, create_default_embedding_provider
from agent.memory.manager import MemoryManager
from bridge.agent_initializer import AgentInitializer


def markdown(count):
    return "".join(f"# {i}\n" + "x" * 900 + "\n" for i in range(count))


def until(predicate):
    end = time.monotonic() + 5
    while not predicate():
        assert time.monotonic() < end, "indexing worker timed out"
        time.sleep(0.005)


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    monkeypatch.setattr("common.state_dir.knowledge_dir", lambda **kw: tmp_path / "knowledge")
    managers = []
    calls = []
    clock = [1000.0]
    fake = SimpleNamespace(time=lambda: clock[0], monotonic=lambda: clock[0])
    monkeypatch.setattr(indexing, "time", fake)
    monkeypatch.setattr("agent.memory.manager.time", fake)
    note = tmp_path / "MEMORY.md"

    def post(url, headers, json, timeout):
        texts = json["input"]
        if isinstance(texts, str):
            data = [{"embedding": [1., 1.]}]
        else:
            offsets = [int(t.split()[1]) for t in texts]
            calls.append((clock[0], offsets))
            if len(calls) == 2:
                response = Mock(status_code=429, headers={})
                response.json.return_value = [{"error": {"details": [
                    {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "16s"}
                ]}}]
                response.raise_for_status.side_effect = requests.HTTPError(response=response)
                return response
            data = [{"embedding": [float(i), 1.]} for i in offsets]
        response = Mock(status_code=200)
        response.json.return_value = {"data": data}
        return response

    monkeypatch.setattr(requests, "post", post)

    def create(root=tmp_path, model="test"):
        provider = OpenAIEmbeddingProvider(model=model, api_key="test", dimensions=2, max_batch_size=64)
        provider.index_interval = 2
        manager = MemoryManager(MemoryConfig(workspace_root=str(root)), provider)
        managers.append(manager)
        return manager

    yield create, note, calls, clock
    for manager in managers:
        manager.close()


def advance(manager, clock, seconds):
    with manager._scheduler.changed:
        clock[0] += seconds
        manager._scheduler.changed.notify_all()


def test_restart_and_wake_without_another_search(workspace, monkeypatch):
    create, note, calls, clock = workspace
    note.write_text(markdown(421))
    first = create()
    AgentInitializer._sync_memory(None, first)
    until(lambda: first.indexing_status()["state"] == "pacing")
    advance(first, clock, 2)
    until(lambda: first.indexing_status()["state"] == "cooldown")
    assert first.get_status()["indexing"] == {"state": "cooldown", "remaining": 357, "retry_in": 16}
    first.close()
    # A new process has no in-memory deadline.
    monkeypatch.setattr(indexing.IndexScheduler, "_instances", {})
    manager = create()
    AgentInitializer._sync_memory(None, manager)
    until(lambda: manager.indexing_status()["state"] == "cooldown")
    advance(manager, clock, 15)
    assert manager.indexing_status()["retry_in"] == 1
    assert len(calls) == 2
    advance(manager, clock, 1)
    for n in range(3, 8):
        until(lambda: len(calls) == n and manager.indexing_status()["state"] == "pacing")
        advance(manager, clock, 2)
    until(lambda: manager.indexing_status()["state"] == "idle")
    assert [t for t, _ in calls] == [1000, 1002, 1018, 1020, 1022, 1024, 1026, 1028]
    assert [batch[0] for _, batch in calls] == [0, 64, 64, 128, 192, 256, 320, 384]
    assert len(calls[-1][1]) == 37
    storage = manager.storage
    assert storage.get_file_hash(note.name) == storage.compute_hash(note.read_text())
    rows = storage.conn.execute("SELECT embedding FROM chunks ORDER BY start_line")
    assert [storage._decode_embedding(row[0]) for row in rows] == [[i, 1.] for i in range(421)]


def test_edit_and_burst_during_cooldown(workspace):
    create, note, calls, clock = workspace
    manager, other = create(), create()
    note.write_text(markdown(65))
    manager.mark_dirty()
    until(lambda: manager.indexing_status()["state"] == "pacing")
    advance(manager, clock, 2)
    until(lambda: manager.indexing_status()["state"] == "cooldown")
    note.write_text("# 999\nnew")
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(lambda m: m.mark_dirty(), [manager, other] * 20))
    assert manager._scheduler.worker is other._scheduler.worker
    assert len(calls) == 2
    advance(manager, clock, 16)
    until(lambda: manager.indexing_status()["state"] == "idle")
    assert calls[2:] == [(1018, [999])]
    assert manager.storage.get_stats()["chunks"] == 1
    assert manager.storage.search_keyword("new")


def test_search_uses_old_index_during_blocked_request(workspace, monkeypatch):
    create, note, calls, clock = workspace
    manager = create()
    note.write_text("# 1\noldword")
    manager.sync_files(force=True)
    calls.clear()
    note.write_text("# 2\nnewword")
    entered, release = threading.Event(), threading.Event()
    post = requests.post

    def blocked(*args, **kwargs):
        if isinstance(kwargs["json"]["input"], list):
            entered.set()
            assert release.wait(5)
        return post(*args, **kwargs)

    monkeypatch.setattr(requests, "post", blocked)
    manager.mark_dirty()
    assert entered.wait(5)
    with ThreadPoolExecutor(1) as pool:
        try:
            results = pool.submit(lambda: asyncio.run(manager.search("oldword"))).result(timeout=2)
            assert any("oldword" in hit.snippet for hit in results)
        finally:
            release.set()
    until(lambda: manager.indexing_status()["state"] == "idle")
    assert calls == [(1000, [2])]
    assert manager.storage.search_keyword("newword")


def test_other_workspace_and_provider_do_not_wait(workspace):
    create, note, calls, clock = workspace
    m = create()
    note.write_text(markdown(65))
    m.mark_dirty()
    until(lambda: m.indexing_status()["state"] == "pacing")
    advance(m, clock, 2)
    until(lambda: m.indexing_status()["state"] == "cooldown")
    second = create(note.parent / "other")
    (second.config.get_workspace() / "MEMORY.md").write_text("# 111")
    second.mark_dirty()
    until(lambda: second.indexing_status()["state"] == "idle")
    assert m.indexing_status()["state"] == "cooldown"
    switched = create(model="another")
    note.write_text("# 0")
    switched.mark_dirty()
    until(lambda: len(calls) == 4 and switched.indexing_status()["state"] == "idle")
    assert calls[2:] == [(1002, [111]), (1002, [0])]


def test_rebuild_interrupts_pacing_and_propagates_errors(workspace, monkeypatch):
    create, note, calls, clock = workspace
    manager = create()
    note.write_text(markdown(65))
    manager.sync_files()
    until(lambda: manager.indexing_status()["state"] == "pacing")
    note.write_text("# 777")
    calls.clear()
    assert manager.sync_files(force=True) == 0
    until(lambda: manager.indexing_status()["state"] == "idle")
    assert calls == [(1000, [777])]
    monkeypatch.setattr(manager.embedding_provider, "embed_batch", lambda *a, **kw: [[]])
    note.write_text("# 888")
    with pytest.raises(ValueError, match="nonempty"):
        manager.sync_files(force=True)
    manager.mark_dirty()
    # The preceding indexing request reserved a slot even though the rebuild interrupted it.
    advance(manager, clock, 2)
    until(lambda: manager.indexing_status()["state"] == "failed")
    assert manager.storage.get_file_hash(note.name) == manager.storage.compute_hash("# 777")


@pytest.mark.parametrize("setting,expected", [
    ({"openai": 2.5}, 2.5), ({"gemini": 2}, 0), ({"openai": True}, 0),
    ({"openai": -1}, 0), ({"openai": float("inf")}, 0), (None, 0),
])
def test_opt_in_by_provider(monkeypatch, setting, expected):
    monkeypatch.setattr("config.conf", lambda: {
        "embedding_provider": "openai", "open_ai_api_key": "test",
        "memory": {"index_interval_seconds": setting},
    })
    assert create_default_embedding_provider().index_interval == expected


def test_real_timeout_wakes_worker_without_nudging_it(tmp_path, monkeypatch):
    monkeypatch.setattr("common.state_dir.knowledge_dir", lambda **kw: tmp_path / "knowledge")
    provider = OpenAIEmbeddingProvider(api_key="test", dimensions=2)
    provider.index_interval = 0.05
    manager = MemoryManager(MemoryConfig(workspace_root=str(tmp_path)), provider)
    (tmp_path / "MEMORY.md").write_text("# New page")
    calls = []

    def post(*args, **kwargs):
        calls.append(time.monotonic())
        if len(calls) == 1:
            response = Mock(status_code=429, headers={"Retry-After": "0.1"})
            response.raise_for_status.side_effect = requests.HTTPError(response=response)
            return response
        response = Mock(status_code=200)
        response.json.return_value = {"data": [{"embedding": [1., 1.]}]}
        return response

    monkeypatch.setattr(requests, "post", post)
    try:
        manager.mark_dirty()
        until(lambda: manager.indexing_status()["state"] == "idle")
        assert len(calls) == 2 and calls[1] - calls[0] >= 0.1
        assert manager.storage.get_stats()["embedded"] == 1
    finally:
        manager.close()


def test_missing_delay_backs_off_and_no_retry_on_401(workspace, monkeypatch):
    create, note, calls, clock = workspace
    manager = create()
    note.write_text("# 1")
    monkeypatch.setattr("agent.memory.embedding.provider.random.uniform", lambda *_: 0)

    def post(*args, **kwargs):
        calls.append(clock[0])
        response = Mock(status_code=429 if len(calls) <= 2 else 401, headers={})
        response.json.return_value = {}
        response.raise_for_status.side_effect = requests.HTTPError(response=response)
        return response

    monkeypatch.setattr(requests, "post", post)
    manager.mark_dirty()
    until(lambda: manager.indexing_status()["retry_in"] == 4)
    advance(manager, clock, 4)
    until(lambda: manager.indexing_status()["retry_in"] == 8)
    advance(manager, clock, 8)
    until(lambda: manager.indexing_status()["state"] == "failed")
    assert calls == [1000, 1004, 1012]
    assert manager.storage.get_file_hash(note.name) is None


def test_closing_coalesced_session_does_not_cancel_retry(workspace):
    create, note, calls, clock = workspace
    manager, other = create(), create()
    note.write_text(markdown(65))
    manager.mark_dirty()
    until(lambda: manager.indexing_status()["state"] == "pacing")
    advance(manager, clock, 2)
    until(lambda: manager.indexing_status()["state"] == "cooldown")
    other.mark_dirty()
    other.close()
    advance(manager, clock, 16)
    until(lambda: manager.indexing_status()["state"] == "idle")
    assert calls[2:] == [(1018, [64])]
    assert manager.storage.get_stats()["embedded"] == 65


@pytest.mark.parametrize("size,expected", [(3, 3), (1000, 64), (True, 64), (0, 64), (2.5, 64)])
def test_batch_size_only_caps_background_indexing(monkeypatch, size, expected):
    settings = {"index_interval_seconds": {"openai": 2}, "index_batch_size": {"openai": size}}
    monkeypatch.setattr("config.conf", lambda: {
        "embedding_provider": "openai", "open_ai_api_key": "test", "memory": settings,
    })
    provider = create_default_embedding_provider()
    assert provider.index_batch_size == expected
    assert provider.max_batch_size == 64
    settings["index_interval_seconds"] = {"gemini": 2}
    assert create_default_embedding_provider().index_batch_size == 64


@pytest.mark.parametrize("edit", [False, True])
def test_ordinary_restart_publishes_complete_files_only(workspace, monkeypatch, edit):
    create, note, calls, clock = workspace
    first = create()
    first.embedding_provider.index_batch_size = 2
    note.write_text("# 100\nfirstready")
    second = first.config.get_memory_dir() / "large.md"
    second.write_text(markdown(3))

    def post(url, headers, json, timeout):
        offsets = [int(t.split()[1]) for t in json["input"]]
        # A second connection must see the reservation before any HTTP response.
        with closing(sqlite3.connect(first.config.get_db_path())) as db:
            deadline = db.execute("SELECT value FROM _meta WHERE key=?",
                                  ("index_not_before:" + first._index_scope,)).fetchone()
            calls.append((clock[0], offsets, float(deadline[0])))
        response = Mock(status_code=200)
        response.json.return_value = {"data": [{"embedding": [i, 1]} for i in offsets]}
        return response

    monkeypatch.setattr(requests, "post", post)
    first.sync_files()
    until(lambda: first.indexing_status()["state"] == "pacing")
    assert calls == [(1000, [100, 0], 1002)]
    assert first.storage.search_keyword("firstready")
    assert first.storage.get_file_hash("memory/large.md") is None
    first.close()
    monkeypatch.setattr(indexing.IndexScheduler, "_instances", {})
    advance(first, clock, 1)
    manager = create()
    manager.embedding_provider.index_batch_size = 2
    AgentInitializer._sync_memory(None, manager)
    until(lambda: manager.indexing_status()["state"] == "pacing")
    assert len(calls) == 1
    if edit:
        second.write_text(markdown(3).replace("# 1", "# 81"))
    advance(manager, clock, 1)
    until(lambda: manager.indexing_status()["state"] == "idle")
    expected = [81 if edit else 1, 2]
    assert calls[1:] == [(1002, expected, 1004)]
    assert manager.storage.get_file_hash("memory/large.md") == manager.storage.compute_hash(second.read_text())
    rows = manager.storage.conn.execute(
        "SELECT text, embedding FROM chunks WHERE path='memory/large.md' ORDER BY start_line"
    )
    assert [(int(text.split()[1]), manager.storage._decode_embedding(blob)) for text, blob in rows] == [
        (i, [i, 1]) for i in [0] + expected
    ]
    assert manager.storage.get_meta("embedding_retry") is None


@pytest.mark.parametrize("bad", [[], [1.], [1., float("inf")], [float("nan"), 1.], [1., 1e100]])
def test_invalid_page_is_never_staged_or_published(workspace, monkeypatch, bad):
    create, note, calls, clock = workspace
    manager = create()
    note.write_text(markdown(2))
    monkeypatch.setattr(manager.embedding_provider, "embed_batch", lambda *a, **kw: [[0., 1.], bad])
    manager.mark_dirty()
    until(lambda: manager.indexing_status()["state"] == "failed")
    assert manager.storage.get_meta("embedding_retry") is None
    assert manager.storage.get_file_hash(note.name) is None


def test_failed_publication_reuses_successful_batch_during_pacing(workspace, monkeypatch):
    create, note, calls, clock = workspace
    manager = create()
    note.write_text("# 1\noldword")
    manager.sync_files(force=True)
    calls.clear()
    note.write_text("# 2\nnewword")

    def fail(*args):
        raise RuntimeError("write failed")

    with monkeypatch.context() as patch:
        patch.setattr(manager.storage, "_upsert_chunks", fail)
        manager.sync_files()
        until(lambda: manager.indexing_status()["state"] == "failed")
    assert manager.storage.search_keyword("oldword")
    assert manager.storage.get_file_hash(note.name) == manager.storage.compute_hash("# 1\noldword")
    manager.sync_files()
    until(lambda: manager.indexing_status()["state"] == "idle")
    assert calls == [(1000, [2])]
    assert manager.storage.search_keyword("newword")


def test_edit_in_flight_preserves_old_file_and_reuses_unchanged_input(workspace, monkeypatch):
    create, note, calls, clock = workspace
    manager = create()
    note.write_text("# 99\noldword")
    manager.sync_files(force=True)
    old_hash = manager.storage.get_file_hash(note.name)
    note.write_text(markdown(2))
    calls.clear()

    def post(url, headers, json, timeout):
        offsets = [int(t.split()[1]) for t in json["input"]]
        calls.append(offsets)
        if len(calls) == 1:
            note.write_text(markdown(2).replace("# 1", "# 88"))
        response = Mock(status_code=200)
        response.json.return_value = {"data": [{"embedding": [i, 1]} for i in offsets]}
        return response

    monkeypatch.setattr(requests, "post", post)
    manager.mark_dirty()
    until(lambda: manager.indexing_status()["state"] == "pacing")
    assert manager.storage.get_file_hash(note.name) == old_hash
    assert manager.storage.search_keyword("oldword")
    advance(manager, clock, 2)
    until(lambda: manager.indexing_status()["state"] == "idle")
    assert calls == [[0, 1], [88]]
    assert manager.storage.get_file_hash(note.name) == manager.storage.compute_hash(note.read_text())
    rows = manager.storage.conn.execute("SELECT embedding FROM chunks ORDER BY start_line")
    assert [manager.storage._decode_embedding(row[0]) for row in rows] == [[0, 1], [88, 1]]


def test_duplicate_inputs_share_a_slot_but_both_files_are_published(workspace):
    create, note, calls, clock = workspace
    manager = create()
    manager.embedding_provider.index_batch_size = 1
    note.write_text("# 6")
    (manager.config.get_memory_dir() / "copy.md").write_text("# 6")
    manager.mark_dirty()
    until(lambda: manager.indexing_status()["state"] == "idle")
    assert calls == [(1000, [6])]
    assert manager.storage.get_stats()["embedded"] == 2
