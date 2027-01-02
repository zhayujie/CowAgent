"""/memory explain shows the ranking search() uses, and leaves no trace of itself."""

import asyncio
import os
from datetime import timedelta
from types import SimpleNamespace

import pytest

import plugins
from agent.memory.config import MemoryConfig
from agent.memory.explain import (
    BELOW_MIN_SCORE,
    BEYOND_TOP_K,
    MAX_EXPLAINED_CANDIDATES,
    RETURNED,
    STAGE_FAILED,
    STAGE_OFF,
    STAGE_OK,
)
from agent.memory.manager import MemoryManager
from agent.memory.reranker import Reranker
from bridge.context import Context, ContextType
from common import i18n
from common.timezone import now_in_timezone


class FakeEmbedding:
    """Places a text by how often it says "atlas", so vector order is known."""

    model = "fake"
    dimensions = 2
    fail = False

    def embed_query(self, text):
        if self.fail:
            raise RuntimeError("quota")
        return [1.0, 0.0]

    def embed_batch(self, texts):
        return [[1.0, 1.0 / (1 + t.count("atlas"))] for t in texts]


class KeywordReranker(Reranker):
    """Prefers documents that contain ``word``."""

    def __init__(self, word):
        self.word = word

    def rerank(self, query, documents):
        return [0.9 if self.word in d else 0.2 for d in documents]


class BrokenReranker(Reranker):
    def rerank(self, query, documents):
        raise RuntimeError("model unavailable")


@pytest.fixture
def make_manager(tmp_path):
    managers = []

    def make(notes, *, embedding=None, reranker=None, boost=0.0, **config):
        for name, text in notes.items():
            target = tmp_path / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8")
        manager = MemoryManager(
            MemoryConfig(workspace_root=str(tmp_path), hit_boost_weight=boost, **config),
            embedding_provider=embedding,
            reranker=reranker,
        )
        managers.append(manager)
        manager.sync_files()
        return manager

    yield make
    for manager in managers:
        manager.close()


def _search(manager, query="atlas", **kwargs):
    return asyncio.run(manager.search(query, **kwargs))


def _places(items):
    return [(i.path, i.start_line, i.end_line) for i in items]


def _hits(manager):
    return manager.storage.conn.execute(
        "SELECT id, hit_count, last_hit_at FROM chunks ORDER BY id"
    ).fetchall()


NOTES = {
    "memory/one.md": "atlas atlas atlas launch",
    "memory/two.md": "atlas atlas launch plan with some more words around it",
    "memory/three.md": "atlas launch checklist, a much longer note about many other unrelated things",
}


@pytest.mark.parametrize("embedding", [None, FakeEmbedding()])
@pytest.mark.parametrize("reranker", [None, KeywordReranker("checklist"), BrokenReranker()])
@pytest.mark.parametrize("boost", [0.0, 0.05])
@pytest.mark.parametrize("limits", [{}, {"max_results": 2, "min_score": 0.985}, {"max_results": 1}])
def test_returned_candidates_are_the_search_results(make_manager, embedding, reranker, boost, limits):
    manager = make_manager(NOTES, embedding=embedding, reranker=reranker, boost=boost)
    _search(manager, "checklist")  # some hit history to boost

    explained = manager.explain("atlas", **limits)
    results = _search(manager, **limits)

    returned = [c for c in explained.candidates if c.outcome == RETURNED]
    assert results
    assert _places(returned) == _places(results)
    # Rank 1 may drift by the seconds between the two calls through recency.
    assert [c.final_score for c in returned] == pytest.approx([r.score for r in results], abs=1e-5)
    assert explained.returned == len(results)


def test_repeating_it_changes_neither_hits_nor_ranking(make_manager):
    manager = make_manager(NOTES, boost=0.05)
    _search(manager)
    before = [tuple(row) for row in _hits(manager)]
    assert any(row[1] for row in before)

    first, second = manager.explain("atlas"), manager.explain("atlas")

    assert [tuple(row) for row in _hits(manager)] == before
    assert _places(first.candidates) == _places(second.candidates)


def test_it_reads_the_index_as_it_is(make_manager, tmp_path):
    manager = make_manager(NOTES)
    (tmp_path / "memory/new.md").write_text("atlas brand new", encoding="utf-8")
    manager.mark_dirty()

    explained = manager.explain("atlas")

    assert explained.index_dirty
    assert "memory/new.md" not in [c.path for c in explained.candidates]
    assert "memory/new.md" in [r.path for r in _search(manager)]


def test_private_memories_are_left_out(make_manager):
    manager = make_manager({**NOTES, "memory/users/alice/secret.md": "atlas atlas secret"}, embedding=FakeEmbedding())
    assert any("alice" in r.path for r in _search(manager, user_id="alice"))

    explained = manager.explain("atlas")

    assert explained.total == 3
    assert not any("alice" in c.path for c in explained.candidates)


def test_cutoffs_say_which_limit_removed_a_candidate(make_manager):
    manager = make_manager(NOTES)

    low = manager.explain("atlas", max_results=2, min_score=1.0)
    assert [c.outcome for c in low.candidates] == [RETURNED, BELOW_MIN_SCORE, BELOW_MIN_SCORE]
    cut = low.candidates[1]
    assert cut.merged_score == pytest.approx(61 / 62)
    assert (cut.merged_rank, cut.final_rank, cut.final_score) == (2, None, None)

    crowded = manager.explain("atlas", max_results=2, min_score=0)
    assert [c.outcome for c in crowded.candidates] == [RETURNED, RETURNED, BEYOND_TOP_K]
    assert crowded.candidates[2].final_rank == 3


def test_channel_ranks_and_decay(make_manager):
    old = (now_in_timezone().date() - timedelta(days=30)).isoformat()
    manager = make_manager(
        {"memory/one.md": "atlas atlas atlas launch", f"memory/{old}.md": "a day without the word"},
        embedding=FakeEmbedding(),
    )

    explained = manager.explain("atlas", min_score=0)
    first, diary = explained.candidates

    assert (first.vector_rank, first.keyword_rank, first.decay) == (1, 1, 1.0)
    assert (diary.vector_rank, diary.keyword_rank) == (2, None)
    assert diary.decay == pytest.approx(0.85)
    assert diary.fused_score == pytest.approx(0.5 * 61 / 62)
    assert diary.merged_score == pytest.approx(diary.fused_score * diary.decay)


def test_rerank_and_boost_moves_are_reported(make_manager):
    manager = make_manager(NOTES, reranker=KeywordReranker("checklist"), boost=0.05)
    _search(manager, "checklist")

    explained = manager.explain("atlas")
    top = explained.candidates[0]

    assert (explained.rerank_state, explained.boost_state) == (STAGE_OK, STAGE_OK)
    assert top.path == "memory/three.md"
    assert top.merged_rank == 3 and top.reranked_rank == 1
    assert top.rerank_score == pytest.approx(0.9)
    assert top.boost == pytest.approx(1.1, abs=1e-4)
    assert top.final_score == pytest.approx(top.rerank_score * top.boost)


def test_failed_stages_are_reported_as_skipped(make_manager, monkeypatch):
    embedding = FakeEmbedding()
    manager = make_manager(NOTES, embedding=embedding, reranker=BrokenReranker(), boost=0.05)
    embedding.fail = True

    def broken(keys):
        raise RuntimeError("locked")

    monkeypatch.setattr(manager.storage, "get_hit_stats", broken)
    explained = manager.explain("atlas")

    assert explained.vector_state == explained.rerank_state == explained.boost_state == STAGE_FAILED
    assert explained.returned == 3
    assert all(c.rerank_score is None and c.boost is None for c in explained.candidates)


def test_optional_stages_are_off_by_default(make_manager):
    explained = make_manager(NOTES).explain("atlas")
    assert explained.vector_state == explained.rerank_state == explained.boost_state == STAGE_OFF


def test_listing_is_bounded_but_never_hides_a_result(make_manager):
    count = MAX_EXPLAINED_CANDIDATES + 10
    manager = make_manager({f"memory/n{i}.md": f"atlas note {i}" for i in range(count)})

    explained = manager.explain("atlas", max_results=count // 2)
    assert (len(explained.candidates), explained.total) == (MAX_EXPLAINED_CANDIDATES, count)

    explained = manager.explain("atlas", max_results=count - 1)
    assert len(explained.candidates) == explained.returned == count - 1


# -- the command -------------------------------------------------------------


@pytest.fixture
def run(monkeypatch):
    """Send a message through the plugin as ``channel_type`` would."""
    monkeypatch.setattr(i18n, "_resolved_lang", "en", raising=False)
    monkeypatch.setattr(plugins.instance, "current_plugin_path", os.path.join(os.getcwd(), "plugins", "cow_cli"))
    from plugins.cow_cli.cow_cli import CowCliPlugin

    plugin = CowCliPlugin()
    asked = []

    def send(text, manager=None, channel_type="terminal"):
        def get_agent(session_id, e_context=None):
            asked.append((session_id, e_context))
            return SimpleNamespace(memory_manager=manager) if manager else None

        monkeypatch.setattr(plugin, "_get_agent", get_agent)
        context = Context(ContextType.TEXT, text, {"channel_type": channel_type, "session_id": "s1"})
        token, args = plugin._parse_command(text)
        _, cmd, args = plugin._resolve(token, args)
        e_context = {"context": context, "channel": None}
        return plugin._dispatch(cmd, args, e_context)

    send.asked = asked
    send.plugin = plugin
    return send


def test_command_explains_without_text_or_ids(make_manager, run):
    manager = make_manager(NOTES, embedding=FakeEmbedding(), boost=0.05)
    reply = run("/memory explain atlas", manager)

    assert "memory/one.md:1-1  [returned]" in reply
    assert "vector #1, keyword #1" in reply
    assert "Returned : 3 of 3" in reply
    assert "checklist" not in reply
    assert not any(row["id"] in reply for row in _hits(manager))
    # The Agent bound to this chat, not the default one.
    session_id, e_context = run.asked[-1]
    assert session_id == "s1" and e_context is not None


@pytest.mark.parametrize("channel_type", ["web", "weixin", "telegram", None])
def test_command_is_refused_outside_the_terminal(make_manager, run, channel_type):
    reply = run("/memory explain atlas", make_manager(NOTES), channel_type)
    assert "only available in the local terminal" in reply
    assert "memory/one.md" not in reply
    assert not run.asked


def test_command_is_refused_without_a_channel(run):
    assert "only available in the local terminal" in run.plugin.execute("/memory explain atlas")


def test_command_keeps_the_query_as_typed(run):
    queries = []
    manager = SimpleNamespace(explain=lambda q: queries.append(q) or (_ for _ in ()).throw(RuntimeError("stop")))
    run("/memory EXPLAIN  Atlas  Launch plan ", manager)
    assert queries == ["Atlas  Launch plan"]


def test_command_edge_replies(make_manager, run):
    assert "Usage: /memory explain <query>" in run("/memory explain")
    assert "not initialized" in run("/memory explain atlas")
    assert "No matching memories" in run("/memory explain zebra", make_manager(NOTES))
    assert "explain <query>" in run("/memory")


def test_command_neutralizes_control_characters_in_file_names(make_manager, run):
    manager = make_manager(NOTES)
    manager.storage.conn.execute("UPDATE chunks SET path = 'memory/' || char(27) || '[2Jx.md'")
    reply = run("/memory explain atlas", manager)
    assert "\x1b" not in reply and "memory/?[2Jx.md" in reply
