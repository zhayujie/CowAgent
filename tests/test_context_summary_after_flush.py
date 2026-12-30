"""Turns cut from the context must be summarized into it, even when daily memory has them."""
import threading
from types import SimpleNamespace

import pytest

from agent.memory.summarizer import MemoryFlushManager
from agent.protocol.agent_stream import AgentStreamExecutor


class _Model:
    """Answers with the conversation it was asked to summarize."""

    def __init__(self):
        self.prompts = []

    def call(self, request):
        self.prompts.append(str(request.messages))
        return {"choices": [{"message": {"content": "- they talked"}}]}


def _turns(first, last):
    return [
        {"role": role, "content": [{"type": "text", "text": f"{role} text {i}."}]}
        for i in range(first, last) for role in ("user", "assistant")
    ]


@pytest.fixture
def manager(tmp_path, monkeypatch):
    threads = []
    start = threading.Thread.start
    monkeypatch.setattr(threading.Thread, "start", lambda self: (threads.append(self), start(self)))
    flush = MemoryFlushManager(workspace_dir=tmp_path, llm_model=_Model())
    flush.wait = lambda: [thread.join(10) for thread in threads]
    flush.daily = lambda: "".join(p.read_text("utf-8") for p in (tmp_path / "memory").glob("*.md"))
    return flush


def _executor(manager, messages):
    executor = AgentStreamExecutor.__new__(AgentStreamExecutor)
    executor.agent = SimpleNamespace(
        memory_manager=SimpleNamespace(flush_memory=manager.flush_from_messages),
        max_context_tokens=100,
        _get_model_context_window=lambda: 100,
        _get_output_reserve_tokens=lambda: 0,
        _estimate_message_tokens=lambda message: 10,
    )
    executor.messages = messages
    executor.system_prompt = ""
    executor.max_context_turns = 100
    executor._running = False
    executor._late_summaries = []
    executor._summary_lock = threading.Lock()
    return executor


def _first_text(executor):
    return executor.messages[0]["content"][0]["text"]


def test_trim_after_the_daily_summary(manager):
    messages = _turns(0, 8)
    assert manager.create_daily_summary(messages)
    manager.wait()
    daily = manager.daily()
    executor = _executor(manager, messages)
    executor._trim_messages()
    manager.wait()
    assert len(executor.messages) < 16
    assert "they talked" in _first_text(executor)
    assert manager.daily() == daily, "daily memory already has these turns"


def test_compaction_after_the_overflow_flush(manager, monkeypatch):
    executor = _executor(manager, _turns(0, 8))
    monkeypatch.setattr(executor, "_overflow_input_budget", lambda error, tools: 100)
    # The overflow handler records the whole history first, then compacts it.
    manager.flush_from_messages(executor.messages, reason="overflow")
    assert executor._smart_compact_to_budget("too long", [])
    manager.wait()
    assert "they talked" in _first_text(executor)
    assert manager.daily().count("they talked") == 1


def test_only_new_turns_reach_daily_memory_but_the_summary_covers_all(manager):
    manager.flush_from_messages(_turns(0, 2))
    manager.wait()
    summaries = []
    manager.llm_model.prompts.clear()
    manager.flush_from_messages(_turns(0, 3), context_summary_callback=summaries.append)
    manager.wait()
    assert summaries == ["- they talked"]
    old = ["user text 0" in prompt for prompt in manager.llm_model.prompts]
    assert all("user text 2" in prompt for prompt in manager.llm_model.prompts)
    assert sorted(old) == [False, True]


def test_new_turns_still_take_one_call(manager):
    summaries = []
    manager.flush_from_messages(_turns(0, 3) + _turns(0, 1), context_summary_callback=summaries.append)
    manager.wait()
    assert summaries == ["- they talked"] and len(manager.llm_model.prompts) == 1
