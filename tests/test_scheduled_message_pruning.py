"""Ordinary questions must survive both scheduler retention paths."""

from types import SimpleNamespace

from agent.memory.conversation_store import ConversationStore
from bridge.agent_bridge import AgentBridge


def _pair(prompt, answer):
    return [
        {"role": "user", "content": [{"type": "text", "text": prompt}]},
        {"role": "assistant", "content": [{"type": "text", "text": answer}]},
    ]


def _texts(messages):
    return [m["content"][0]["text"] for m in messages]


def test_scheduler_retention_preserves_questions_and_their_replies(tmp_path):
    ordinary = (
        _pair("Scheduled tasks stopped after reboot. Why?", "first")
        + _pair("Scheduled task settings?", "second")
        + _pair("Scheduled task: how do I change the time?", "third")
    )
    newest = _pair("[SCHEDULED] new", "latest")
    messages = ordinary + _pair("[SCHEDULED] old", "older") + newest
    store = ConversationStore(tmp_path / "index.db")
    try:
        store.append_messages("s", messages)
        history = store.load_history_page("s")["messages"]
        assert [m["content"] for m in history] == _texts(ordinary) + ["older", "latest"]
        timeline = store.list_user_messages("s")["messages"]
        assert [m["preview"] for m in timeline] == _texts(ordinary)[::2]

        assert store.prune_scheduled_messages("s", keep_last_n=1) == 2
        assert _texts(store.load_messages("s", max_turns=10)) == _texts(ordinary + newest)
        assert store.prune_scheduled_messages("s", keep_last_n=1) == 0
    finally:
        store.close_thread_connection()


def test_in_memory_pruning_keeps_ordinary_questions_and_respects_custom_markers():
    question = _pair("Scheduled tasks stopped after reboot. Why?", "answer")
    task = _pair("[TASK] #1", "done")
    agent = SimpleNamespace(messages=question + _pair("[SCHEDULED] daily", "report") + task)
    AgentBridge._prune_scheduled_in_memory(agent, keep_last_n=0)
    assert agent.messages == question + task
    AgentBridge._prune_scheduled_in_memory(agent, keep_last_n=0, markers=["[TASK]"])
    assert agent.messages == question
