# encoding:utf-8
"""What a finished task sends to a chat, and what its run knows of its page."""

from types import SimpleNamespace
from unittest.mock import patch

import pytest

from agent.task import notify, overview, runner
from agent.task import store as st
from bridge.context import Context, ContextType
from bridge.reply import Reply, ReplyType

_FEISHU = {"channel_type": "feishu", "receiver": "u1", "session_id": "u1"}
_URL = "https://cow.example.com/task/1"


@pytest.fixture
def store(tmp_path):
    instance = st.TaskStore(str(tmp_path / "tasks.db"))
    with patch.object(st, "_store", instance):
        yield instance


@pytest.mark.parametrize("channel,address,known", [
    ("feishu", "https://cow.example.com/", True), ("feishu", "", False),
    ("web", "https://cow.example.com", False),
])
def test_the_model_is_told_the_task_page(store, channel, address, known):
    from agent.tools.task.task import TaskTool

    context = Context(ContextType.TEXT, "hi")
    for key, value in dict(_FEISHU, channel_type=channel).items():
        context[key] = value
    tool = TaskTool()
    tool.context = SimpleNamespace(_current_context=context, _current_agent_id="dev")
    with patch.object(runner, "wake_runner"), \
            patch("config.conf", return_value={"web_public_url": address, "task": {"enabled": True}}):
        created = tool.execute({"action": "create", "title": "t", "prompt": "p"}).result
        task = store.get_task(1)
        told = [created, overview.task_line(task), overview.task_detail(task), runner._build_prompt(task),
                runner._build_prompt({**task, "source": st.SOURCE_SCHEDULE})]
        assert [_URL in text for text in told] == [known] * len(told)
        approval = {"id": 3, "label": "Push", "summary": "s"}
        for notice in (notify.done_text(task, "r"), notify.failed_text(task, "e"), notify.approval_card(approval, task)):
            assert "/task/1" not in notice


@pytest.mark.parametrize("source", [st.SOURCE_CHAT, st.SOURCE_SCHEDULE])
def test_text_goes_first_and_every_sent_file_follows(store, source):
    task = store.create_task("t", "p", source=source, schedule_id="job1" if source == st.SOURCE_SCHEDULE else "",
                             origin=dict(_FEISHU))
    store.claim_next(1)
    reply = Reply(ReplyType.FILE, "file:///x/a.pdf")
    reply.text_content = "Done"
    reply.extra_replies = [Reply(ReplyType.FILE, "file:///x/b.pdf")]
    out = []
    with patch("agent.task.origin.send_to_origin", side_effect=lambda origin, r: out.append(r) or True), \
            patch.object(runner, "_record_schedule_run", return_value="r1"), \
            patch.object(runner, "_get_bridge", return_value=SimpleNamespace()), \
            patch("agent.tools.scheduler.integration._remember_delivered_output"):
        runner.TaskRunner()._finish(store.get_task(task["id"]), reply)

    assert out[0].type == ReplyType.TEXT and "Done" in out[0].content and "/x/a.pdf" not in out[0].content
    assert [r.content for r in out[1:]] == ["file:///x/a.pdf", "file:///x/b.pdf"]
    assert not any(getattr(r, "text_content", "") for r in out[1:])
