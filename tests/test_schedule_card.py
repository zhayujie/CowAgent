# encoding:utf-8
"""A scheduled task set up in a chat shows up there as a card the user can
pause or open, and the messages it sends say where they came from."""

from pathlib import Path
from unittest.mock import Mock, patch

import pytest

from agent.memory.conversation_store import ConversationStore
from agent.tools.scheduler import integration
from agent.tools.scheduler.scheduler_tool import SchedulerTool
from agent.tools.scheduler.task_store import TaskStore
from bridge.context import Context, ContextType


@pytest.fixture
def tool(tmp_path, monkeypatch):
    monkeypatch.setattr("agent.workspace.session_prefs.get_prefs", lambda *a, **k: {})
    monkeypatch.setattr("agent.permission.global_mode", lambda: "full-access")
    monkeypatch.setattr("common.i18n.t", lambda zh, en: en)
    context = Context(ContextType.TEXT, "hello")
    context["channel_type"] = "web"
    context["receiver"] = "chat-1"
    context["session_id"] = "chat-1"
    context["agent_id"] = "a1"
    context["isgroup"] = False
    instance = SchedulerTool({"channel_type": "web"})
    instance.current_context = context
    instance.task_store = TaskStore(str(tmp_path / "scheduler" / "tasks.json"))
    return instance


def _create(tool, **kwargs):
    args = {"action": "create", "name": "daily [news]", "ai_task": "summarize the news",
            "schedule_type": "cron", "schedule_value": "0 9 * * *", **kwargs}
    return tool.execute(args)


def test_create_and_update_link_the_task_for_the_card(tool):
    created = _create(tool)
    task = tool.task_store.list_tasks()[0]

    assert created.status == "success"
    assert created.display == f"Scheduled task created: [daily (news)](#schedule-{task['id']})"
    assert task["id"] in created.result

    updated = tool.execute({"action": "update", "task_id": task["id"], "name": "morning"})
    assert updated.display == f"Scheduled task updated: [morning](#schedule-{task['id']})"


def test_refusals_and_reads_show_no_card(tool):
    assert _create(tool, schedule_value="not cron").display is None
    _create(tool)
    assert tool.execute({"action": "list"}).display is None


def test_history_rebuilds_the_card_link(tool):
    from channel.web.api.sessions import _add_schedule_displays

    created = _create(tool)
    task = tool.task_store.list_tasks()[0]
    steps = [
        {"type": "tool", "name": "scheduler", "arguments": {"action": "create", "name": "daily"},
         "result": created.result},
        {"type": "tool", "name": "scheduler", "arguments": {"action": "update", "task_id": task["id"]},
         "result": f"✅ 任务 'daily' ({task['id']}) 已修改"},
        {"type": "tool", "name": "scheduler", "arguments": {"action": "create", "name": "x"},
         "result": "错误: 缺少调度值 (schedule_value)", "is_error": True},
        {"type": "tool", "name": "scheduler", "arguments": {"action": "list"}, "result": "✅ ..."},
    ]
    with patch.object(integration, "get_task_store", return_value=tool.task_store):
        _add_schedule_displays([{"role": "assistant", "steps": steps}])

    assert [s.get("display") for s in steps] == [
        f"Scheduled task created: [daily](#schedule-{task['id']})",
        f"Scheduled task updated: [daily (news)](#schedule-{task['id']})",
        None,
        None,
    ]


def test_history_marks_a_scheduled_reply_with_its_schedule(tmp_path):
    from channel.web.api.sessions import _link_board_tasks

    convs = ConversationStore(Path(tmp_path) / "index.db")
    convs.create_run("r-sched", task_source="scheduler", task_id="ab12cd34", session_id="s1")
    convs.create_run("r-chat", session_id="s1")
    for run_id, text in (("r-sched", "weekly plan"), ("r-chat", "hi")):
        convs.append_messages("s1", [
            {"role": "user", "content": [{"type": "text", "text": "q"}], "run_id": run_id},
            {"role": "assistant", "content": [{"type": "text", "text": text}], "run_id": run_id},
        ])
    messages = convs.load_history_page("s1")["messages"]

    _link_board_tasks(messages, convs)

    marks = {m["content"]: m.get("schedule_task_id") for m in messages if m["role"] == "assistant"}
    assert marks == {"weekly plan": "ab12cd34", "hi": None}


def _task(**overrides):
    task = {
        "id": "t1", "name": "standup",
        "schedule": {"type": "cron", "expression": "0 9 * * *"},
        "action": {"type": "send_message", "channel_type": "feishu", "notify_session_id": "s1"},
    }
    task.update(overrides)
    return task


def test_web_push_carries_its_schedule(tmp_path, monkeypatch):
    task = _task(action={"type": "send_message", "channel_type": "web", "content": "hi",
                         "receiver": "s1", "notify_session_id": "s1"})
    channel = Mock(request_to_session={})
    monkeypatch.setattr(integration, "_resolve_delivery_channel", lambda *a: channel)
    monkeypatch.setattr(integration, "_remember_delivered_output", lambda *a, **k: None)

    assert integration._execute_send_message(task, Mock(), "a1")

    reply, context = channel.send.call_args.args
    assert reply.content == "hi"
    assert context.get("schedule_task_id") == "t1"


def test_board_delivery_names_its_schedule(tmp_path, monkeypatch):
    from agent.task import runner
    from bridge.reply import Reply, ReplyType

    store = TaskStore(str(tmp_path / "tasks.json"))
    store.add_task(_task(action=dict(_task()["action"], type="agent_task", receiver="u1")))
    monkeypatch.setattr(integration, "get_task_store", lambda *a, **k: store)
    monkeypatch.setattr(runner, "_record_schedule_run", lambda *a, **k: "run-1")
    monkeypatch.setattr(runner, "_get_bridge", lambda: None)
    monkeypatch.setattr(integration, "_remember_delivered_output", lambda *a, **k: None)
    sent = []
    monkeypatch.setattr("agent.task.origin.send_to_origin",
                        lambda origin, reply: sent.append((origin, reply.content)) or True)
    board_task = {"id": 5, "schedule_id": "t1", "agent_id": "a1",
                  "origin": {"channel_type": "feishu", "receiver": "u1", "session_id": "s1"}}

    runner._deliver_scheduled(board_task, "report", Reply(ReplyType.TEXT, "report"))

    assert sent == [({**board_task["origin"], "schedule_task_id": "t1"}, "report")]
    assert "schedule_task_id" not in board_task["origin"]


def test_board_delivery_context_carries_its_schedule():
    from agent.task.origin import delivery_context

    context = delivery_context({"channel_type": "web", "receiver": "s1", "schedule_task_id": "t1"}, "x")
    assert context.get("schedule_task_id") == "t1"
