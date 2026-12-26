"""Exercise the opt-in Hindsight backend without a live service."""

import asyncio
from unittest.mock import patch

import pytest
import requests

from agent.memory.config import MemoryConfig
from agent.memory.hindsight import HindsightMemory
from agent.memory.manager import MemoryManager
from agent.tools.memory.memory_search import MemorySearchTool


@pytest.fixture
def endpoint(tmp_path, monkeypatch):
    monkeypatch.setenv("COW_HINDSIGHT_WORKSPACE", str(tmp_path))
    monkeypatch.setenv("COW_HINDSIGHT_URL", "https://memory.example/")
    monkeypatch.setenv("COW_HINDSIGHT_BANK", "team-1")
    monkeypatch.setenv("COW_HINDSIGHT_API_KEY", "test-key")
    monkeypatch.delenv("COW_HINDSIGHT_RETAIN", raising=False)
    with patch("agent.memory.hindsight.requests.post") as post:
        post.return_value.status_code = 200
        post.return_value.json.return_value = {"results": [{"text": "Remote note"}]}
        yield post


@pytest.fixture
def manager(tmp_path, endpoint):
    (tmp_path / "MEMORY.md").write_text("ORCHID launch plan", encoding="utf-8")
    mgr = MemoryManager(MemoryConfig(workspace_root=str(tmp_path), snippet_max_chars=32))
    asyncio.run(mgr.sync())
    yield mgr
    mgr.storage.close()


def test_explicit_workspace_required(endpoint, tmp_path, monkeypatch):
    assert HindsightMemory.for_workspace(tmp_path / "other") is None
    monkeypatch.delenv("COW_HINDSIGHT_WORKSPACE")
    assert HindsightMemory.for_workspace(tmp_path) is None
    endpoint.assert_not_called()


@pytest.mark.parametrize(
    "url,bank",
    [
        ("http://memory.example", "team"),
        ("https://memory.example", "../other"),
        ("https://user@memory.example", "team"),
        ("https://memory.example", ""),
    ],
)
def test_invalid_destination_disables_backend(endpoint, tmp_path, monkeypatch, url, bank):
    monkeypatch.setenv("COW_HINDSIGHT_URL", url)
    monkeypatch.setenv("COW_HINDSIGHT_BANK", bank)
    assert HindsightMemory.for_workspace(tmp_path) is None


def test_recall_combines_rankings_and_bounds_snippets(manager, endpoint):
    endpoint.return_value.json.return_value = {"results": [None, {}, {"text": "x" * 50}, {"text": "extra"}]}
    result = MemorySearchTool(manager).execute({"query": "ORCHID", "max_results": 2})
    assert result.status == "success"
    assert "1. MEMORY.md" in result.result
    assert "2. Hindsight" in result.result
    assert "x" * 32 in result.result and "x" * 33 not in result.result
    assert "extra" not in result.result
    endpoint.assert_called_once_with(
        "https://memory.example/v1/default/banks/team-1/memories/recall",
        json={"query": "ORCHID", "max_tokens": 256},
        headers={"Authorization": "Bearer test-key"},
        timeout=(2, 5),
        allow_redirects=False,
    )


def test_remote_only_result_and_read_only_default(manager, endpoint):
    assert manager.flush_manager.write_daily_summary("Local only")
    endpoint.assert_not_called()
    result = MemorySearchTool(manager).execute({"query": "unmatched", "max_results": 1})
    assert "1. Hindsight" in result.result and "Remote note" in result.result


def test_scoped_and_filtered_operations_stay_local(manager, endpoint):
    assert manager.flush_manager.write_daily_summary("Private", user_id="alice")
    MemorySearchTool(manager, user_id="alice").execute({"query": "private"})
    tool = MemorySearchTool(manager)
    for args in ({"date_from": "2026-10-01"}, {"date_to": "2026-10-01"}, {"min_score": 0.9}):
        assert tool.execute({"query": "ORCHID", **args}).status == "success"
    endpoint.assert_not_called()


def test_retain_only_shared_summaries_after_local_commit(tmp_path, endpoint, monkeypatch):
    from agent.memory.summarizer import MemoryFlushManager

    monkeypatch.setenv("COW_HINDSIGHT_RETAIN", "1")
    monkeypatch.setenv("COW_HINDSIGHT_URL", "http://127.0.0.1:8888")
    flush = MemoryFlushManager(tmp_path)
    assert flush.write_daily_summary("Private", user_id="alice")
    endpoint.assert_not_called()
    endpoint.side_effect = requests.Timeout()
    assert flush.write_daily_summary("Shared")
    assert "Shared" in flush.get_today_memory_file().read_text(encoding="utf-8")
    endpoint.assert_called_once()
    assert endpoint.call_args.args[0] == "http://127.0.0.1:8888/v1/default/banks/team-1/memories"
    assert endpoint.call_args.kwargs["json"] == {
        "items": [{"content": "Shared", "timestamp": flush.last_flush_timestamp.isoformat()}],
        "async": True,
    }
    with patch("agent.memory.summarizer.ensure_daily_memory_file", side_effect=OSError()):
        assert not flush.write_daily_summary("Failed")
    assert endpoint.call_count == 1


def test_recall_failure_preserves_local_hits(manager, endpoint):
    tool = MemorySearchTool(manager)
    endpoint.return_value.status_code = 503
    assert "MEMORY.md" in tool.execute({"query": "ORCHID"}).result
    endpoint.return_value.status_code = 200
    endpoint.return_value.json.side_effect = ValueError()
    assert "MEMORY.md" in tool.execute({"query": "ORCHID"}).result
    endpoint.side_effect = requests.Timeout()
    assert "MEMORY.md" in tool.execute({"query": "ORCHID"}).result
