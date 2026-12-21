"""Background indexing with real Markdown, SQLite and a simulated endpoint."""
import asyncio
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
