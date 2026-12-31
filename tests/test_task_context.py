# encoding:utf-8
"""A task gets the context of the chat it was started or followed up from."""

from types import SimpleNamespace
from unittest.mock import patch

from agent.task import runner
from agent.task import store as st


def test_the_excerpt_keeps_attachment_paths():
    long = "x" * 600 + " [图片: /tmp/shot.png]"
    messages = [
        {"role": "user", "content": [{"type": "text", "text": long}]},
        {"role": "assistant", "content": [{"type": "tool_use", "name": "send", "input": {"path": "/tmp/r.pdf"}}]},
    ]
    summary = runner.origin_context_summary(messages)
    assert "/tmp/shot.png" in summary and "/tmp/r.pdf" in summary


def test_a_follow_up_brings_the_chat_it_came_from(tmp_path):
    store = st.TaskStore(str(tmp_path / "tasks.db"))
    history = [{"role": "assistant", "content": "we settled on the blue one"}]
    bridge = SimpleNamespace(
        get_cached_agent=lambda *a, **kw: None,
        get_conversation_store=lambda agent_id: SimpleNamespace(load_messages=lambda *a, **kw: history),
    )
    with patch.object(st, "_store", store), patch.object(runner, "_bridge_ref", bridge):
        task_id = store.create_task("report", "write it")["id"]
        runner.reply_to_task(task_id, "use that", conversation={"session_id": "s1", "channel_type": "feishu"})
    pending, display = store.take_pending_input(task_id)
    assert "we settled on the blue one" in pending and display == "use that"
