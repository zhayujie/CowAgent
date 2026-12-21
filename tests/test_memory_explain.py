"""Read-only search diagnostics, including the terminal boundary."""

import asyncio
import os
from datetime import date
from threading import RLock
from unittest.mock import AsyncMock, Mock

import pytest

import plugins
from agent.memory.config import MemoryConfig
from agent.memory.explain import explain_search, render
from agent.memory.manager import MemoryManager
from agent.memory.storage import MemoryChunk, SearchResult
from agent.protocol.agent import Agent
from agent.tools.memory.memory_search import MemorySearchTool
from agent.registry import AgentProfile, AgentRegistry
from agent.routing import AgentRouter
from bridge.agent_bridge import AgentBridge
from bridge.bridge import Bridge
from bridge.context import ContextType
from channel.channel import Channel
from channel.terminal.terminal_channel import TerminalChannel, TerminalMessage
from plugins import Event, EventContext

_old = plugins.instance.current_plugin_path
plugins.instance.current_plugin_path = os.path.join(os.getcwd(), "plugins", "cow_cli")
try:
    from plugins.cow_cli.cow_cli import CowCliPlugin
finally:
    plugins.instance.current_plugin_path = _old


@pytest.fixture
def manager(tmp_path):
    m = MemoryManager(MemoryConfig(workspace_root=str(tmp_path)))
    yield m
    m.storage.close()


def add(m, name, vector=None, *, path=None, scope="shared", user=None, text="atlas"):
    m.storage.save_chunk(MemoryChunk(
        "raw-" + name, user, scope, "memory", path or f"memory/{name}.md", 1, 2,
        text, vector, "hash-" + name))


def explain(m, **kwargs):
    return asyncio.run(explain_search(m, "atlas", **kwargs))


def test_preserves_rank_and_feedback(manager):
    m = manager
    m.embedding_provider = Mock(model="mock", embed_query=Mock(return_value=[1, 0]))
    m.reranker = Mock(rerank=Mock(side_effect=lambda q, docs: [
        .9 if "alpha" in d else .87 for d in docs]))
    add(m, "a", [.9, .1], text="atlas alpha")
    add(m, "b", [1, 0], text="atlas beta")
    add(m, "c", [0, 1])
    m.config.hit_boost_weight = .1
    key = ("raw-b", "memory/b.md", 1, 2)
    for _ in range(8):
        m.storage.record_hits([key])
    before = m.storage.get_hit_stats([key])
    m.sync = AsyncMock()
    m._dirty = True
    report = explain(m, k=2, min_score=.6)
    m.sync.assert_not_called()
    assert m._dirty and not m._embedding_cache.cache
    assert m.storage.get_hit_stats([key]) == before
    b, a, c = report["passes"][0]["rows"]
    assert b["vector"] == 1 and b["reranked"][0] == 2 and b["final"][0] == 1
    assert b["multiplier"] == 1.25 and a["multiplier"] == 1
    assert c["excluded"] == "below min_score" and "reranked" not in c
    m._dirty = False
    normal = asyncio.run(m.search("atlas", max_results=2, min_score=.6))
    assert [r.score for r in normal] == [b["final"][1], a["final"][1]]
    assert [r.path for r in normal] == ["memory/b.md", "memory/a.md"]
    assert m.storage.get_hit_stats([key])[key][0] == 9


def test_date_retry_and_cuts(manager):
    add(manager, "a", path="memory/2000-01-01.md")
    add(manager, "b", path="MEMORY.md")
    report = explain(manager, start=date(2022, 1, 1), k=1)
    probe, retry = report["passes"]
    assert {row["excluded"] for row in probe["rows"]} == {"date", "no diary in top K"}
    assert retry["rows"][0]["final"][0] == 1
    assert retry["rows"][1]["excluded"] == "outside top K"
    assert retry["rows"][1]["decay"] < 1
    assert "Retrying all dates" in render(report)
    one = explain(manager, start=date(2001, 1, 1), end=date(1999, 1, 1))
    assert len(one["passes"]) == 1 and len(one["passes"][0]["rows"]) == 2


def test_date_cap_and_output_bound(manager):
    for i in range(35):
        add(manager, str(i))
    report = explain(manager, k=1, end=date.today())
    rows = report["passes"][0]["rows"]
    assert sum(r["excluded"] == "date candidate limit" for r in rows) == 31
    assert "Showing 30 of 35" in render(report)


def test_private_and_stale_rows_never_reach_report_or_reranker(manager):
    m = manager
    add(m, "a", text="atlas allowed")
    add(m, "secret", scope="user", user="private", text="atlas hidden")
    add(m, "secret-session", scope="session")
    add(m, "secret-path", path="memory/users/other/secret.md")
    m.embedding_provider = Mock(model="mock", embed_query=Mock(return_value=[1, 0]))
    m.storage.search_vector = Mock(return_value=[
        SearchResult("memory/secret.md", 1, 2, 1, "atlas hidden", "memory", chunk_id="raw-secret"),
        SearchResult("memory/a.md", 1, 2, 1, "forged", "memory", chunk_id="raw-a"),
        SearchResult("memory/a.md", 1, 2, .5, "atlas allowed", "memory", chunk_id="raw-a"),
    ])
    m.reranker = Mock(rerank=Mock(return_value=[1]))
    report = explain(m)
    rows = report["passes"][0]["rows"]
    assert len(rows) == 1 and rows[0]["vector"] == 1
    m.reranker.rerank.assert_called_once_with("atlas", ["atlas allowed"])
    for marker in ("raw-", "secret", "private", "hidden", "other", "forged", "allowed"):
        assert marker not in str(report) and marker not in render(report)


def test_missing_provider_empty_and_duplicate_positions(manager):
    assert "No visible candidates" in render(explain(manager))
    for name in ("part1", "part2"):
        add(manager, name, path="MEMORY.md")
    result = explain(manager, min_score=1)
    a, b = result["passes"][0]["rows"]
    assert a["keyword"] == 1 and b["keyword"] == 2
    assert b["rrf"] == pytest.approx(61 / 62)
    assert "vector unknown" in render(result) and "raw-" not in str(result)


def test_failures_are_sanitized(manager):
    add(manager, "a")
    manager.config.hit_boost_weight = .1
    fail = Mock(side_effect=RuntimeError("private error"))
    manager.storage.get_hit_stats = fail
    manager.embedding_provider = Mock(model="mock", embed_query=fail)
    manager.reranker = Mock(rerank=fail)
    result = render(explain(manager))
    assert result.count("failed") == 3
    assert "private error" not in result and "final #1" in result


@pytest.fixture
def terminal(manager, tmp_path, monkeypatch):
    bridge = AgentBridge.__new__(AgentBridge)
    bridge.agent_registry = AgentRegistry([
        AgentProfile("main", "main", str(tmp_path / "main")),
        AgentProfile("second", "second", str(tmp_path)),
    ], "main")
    bridge.agent_router = AgentRouter(bridge.agent_registry)
    bridge._agents_lock = RLock()
    bridge._agent_instances = {
        ("main", "Chatgpt"): Agent("", enable_skills=False),
        ("second", "Chatgpt"): Agent("", tools=[MemorySearchTool(manager)], enable_skills=False,
                                     memory_manager=manager, workspace_dir=str(tmp_path)),
    }
    monkeypatch.setattr(Bridge(), "_agent_bridge", bridge)
    plugin = CowCliPlugin()
    # Dispatch directly here without starting a permanent queue consumer.
    channel = TerminalChannel.__new__(TerminalChannel)
    Channel.__init__(channel)

    def invoke(args, *, local=True, agent="second"):
        command = "/memory explain " + args
        context = channel._compose_context(ContextType.TEXT, command, msg=TerminalMessage(1, command))
        context["agent_id"] = agent
        event = EventContext(Event.ON_HANDLE_CONTEXT, {
            "channel": channel if local else None, "context": context})
        plugin.on_handle_context(event)
        assert event.is_pass()
        return event["reply"].content

    invoke.agent = bridge._agent_instances[("second", "Chatgpt")]
    return invoke


def test_terminal(manager, terminal):
    add(manager, "a", text="atlas synthetic")
    add(manager, "b", path="memory/2000-01-01.md", text="atlas synthetic")
    result = terminal("--from 2020-01-01 --min-score 0 --k 2 atlas")
    assert "Retrying all dates" in result and "final #1" in result
    assert "synthetic" not in result
    assert "No active" in terminal("atlas", agent="main")
    assert "only in the local terminal" in terminal("atlas", local=False)
    assert "only in the local terminal" in CowCliPlugin().execute("/memory explain atlas")
    manager.storage.search_keyword = Mock(side_effect=RuntimeError("private error"))
    assert terminal("atlas") == "Memory diagnostics unavailable."


@pytest.mark.parametrize("args", ["", "--k 0 x", "--k 21 x", "--min-score nan x",
                                   "--user peter atlas", "--to tomorrow atlas", "--from 2020-01-01"])
def test_terminal_bad_arguments(terminal, args):
    assert terminal(args).startswith("Usage:")


def test_date_retry_embeds_once_and_matches_memory_search(manager):
    add(manager, "a", [1, 0])
    manager.embedding_provider = Mock(model="mock", embed_query=Mock(return_value=[1, 0]))
    report = explain(manager, start=date(2022, 1, 1))
    manager.embedding_provider.embed_query.assert_called_once_with("atlas")
    assert not manager._embedding_cache.cache
    tool = MemorySearchTool(manager).execute({"query": "atlas", "date_from": "2022-01-01"})
    assert "all dates" in tool.result and len(report["passes"]) == 2
    score = report["passes"][1]["rows"][0]["final"][1]
    assert f"1. memory/a.md (lines 1-2)\n   Score: {score:.3f}" in tool.result


def test_diagnostic_load_failure_cannot_disable_live_model(manager, monkeypatch):
    from agent.memory.reranker import SentenceTransformerReranker

    add(manager, "a")
    manager.reranker = SentenceTransformerReranker()

    def fail(self):
        self._load_error = RuntimeError("simulated failure")
        raise self._load_error

    monkeypatch.setattr(SentenceTransformerReranker, "_load", fail)
    assert explain(manager)["passes"][0]["rerank"].startswith("failed")
    assert manager.reranker._load_error is None


def test_private_symlink_and_disabled_knowledge(manager, tmp_path, monkeypatch):
    monkeypatch.setattr("config.conf", lambda: {"knowledge": False})
    add(manager, "a", path="knowledge/private.md")
    add(manager, "b", path="memory/../private.md")
    add(manager, "c", path="memory/daily/other/private.md")
    add(manager, "d", path="memory/linked.md")
    try:
        (tmp_path / "memory/linked.md").symlink_to(tmp_path / "memory/users/user/private.md")
    except OSError:
        pytest.skip("Symlinks not available")
    assert not explain(manager)["passes"][0]["rows"]


def test_terminal_denies_changed_runtime_before_embedding(manager, terminal):
    agent = terminal.agent
    manager.embedding_provider = Mock()
    agent.tool_allowlist = set()
    assert "unavailable" in terminal("atlas")
    agent.tool_allowlist = None
    agent.tools[0].user_id = "private"
    assert "unavailable" in terminal("atlas")
    agent.tools.clear()
    assert "unavailable" in terminal("atlas")
    manager.embedding_provider.embed_query.assert_not_called()


@pytest.mark.parametrize("change", ["workspace", "knowledge"])
def test_terminal_rechecks_profile(manager, terminal, monkeypatch, tmp_path, change):
    registry = Bridge()._agent_bridge.agent_registry
    workspace = tmp_path / "different" if change == "workspace" else tmp_path
    selection = () if change == "knowledge" else None
    profile = AgentProfile("second", "second", str(workspace), knowledge=selection)
    monkeypatch.setattr(registry, "get", lambda *args, **kwargs: profile)
    manager.storage.search_keyword = Mock()
    assert "unavailable" in terminal("atlas")
    manager.storage.search_keyword.assert_not_called()


def test_terminal_is_read_only_even_when_dirty(manager, terminal):
    add(manager, "visible")
    add(manager, "other", scope="user", user="person")
    manager.config.hit_boost_weight = .1
    manager._dirty = True
    manager.sync = AsyncMock()
    db = manager.storage.conn
    before = db.total_changes
    db.execute("PRAGMA query_only=ON")
    try:
        first = terminal("atlas")
        assert "final #1" in first and "other" not in first
        assert terminal("atlas") == first
        assert db.total_changes == before and manager._dirty
        manager.sync.assert_not_called()
    finally:
        db.execute("PRAGMA query_only=OFF")


def test_only_matching_channel_has_zero_weight(manager):
    add(manager, "a")
    manager.config.keyword_weight = 0
    report = explain(manager)
    assert "no positive weight" in render(report)
    assert "fused unknown" in render(report)
    assert not asyncio.run(manager.search("atlas"))


def test_non_english_like_fallback(manager):
    add(manager, "a", text="项目发布")
    manager.storage.fts5_available = manager.storage.trigram_fts5_available = False
    report = asyncio.run(explain_search(manager, "发布"))
    row = report["passes"][0]["rows"][0]
    assert row["keyword_part"] == 1 and row["vector_part"] == 0
    assert row["final"] == (1, 1.0)
