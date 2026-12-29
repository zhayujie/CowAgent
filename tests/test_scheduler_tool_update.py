"""Changing a scheduled task from a conversation.

Every run starts clean, so what should hold for later runs has to be written
into the task itself rather than said in a chat.
"""

from unittest.mock import Mock

import pytest

from agent.tools.scheduler import integration
from agent.tools.scheduler.scheduler_tool import SchedulerTool
from agent.tools.scheduler.task_store import TaskStore
from bridge.context import Context, ContextType


@pytest.fixture
def modes(monkeypatch):
    pins = {}
    monkeypatch.setattr(
        "agent.workspace.session_prefs.get_prefs",
        lambda session_id, agent_id=None: {"permission": pins[(session_id, agent_id)]}
        if (session_id, agent_id) in pins else {},
    )
    monkeypatch.setattr("agent.permission.global_mode", lambda: "full-access")
    return pins


@pytest.fixture
def tool(tmp_path, modes):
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
    args = {"name": "daily", "ai_task": "summarize the news", "schedule_type": "cron",
            "schedule_value": "0 9 * * *", **kwargs}
    result = tool.execute({"action": "create", **args})
    assert result.status == "success", result.result
    return tool.task_store.list_tasks()[0]


def test_update_rewrites_the_description_and_keeps_the_delivery(tool):
    task = _create(tool)

    result = tool.execute({"action": "update", "task_id": task["id"],
                           "ai_task": "summarize the news, overseas included"})

    assert result.status == "success", result.result
    stored = tool.task_store.get_task(task["id"])
    assert stored["action"]["task_description"] == "summarize the news, overseas included"
    assert stored["action"]["receiver"] == task["action"]["receiver"]
    assert stored["action"]["notify_session_id"] == task["action"]["notify_session_id"]
    assert stored["schedule"] == task["schedule"]


def test_update_moves_the_schedule_and_its_next_run(tool):
    task = _create(tool, timezone="Asia/Shanghai")

    result = tool.execute({"action": "update", "task_id": task["id"],
                           "schedule_type": "cron", "schedule_value": "30 18 * * *"})

    assert result.status == "success", result.result
    stored = tool.task_store.get_task(task["id"])
    assert stored["schedule"] == {"type": "cron", "expression": "30 18 * * *", "timezone": "Asia/Shanghai"}
    assert stored["next_run_at"] != task["next_run_at"]


def test_update_and_list_show_the_zone_of_a_daily_schedule(tool):
    task = _create(tool, timezone="Europe/Sofia", name="wake up", ai_task="Say good morning. He went to bed at 02:14.")
    result = tool.execute(
        {
            "action": "update",
            "task_id": task["id"],
            "schedule_type": "cron",
            "schedule_value": "0 9 * * *",
            "timezone": "America/New_York",
        }
    )

    assert result.status == "success", result.result
    assert "每天 9:00 (America/New_York)" in result.result
    assert "每天 9:00 (America/New_York)" in tool.execute({"action": "list"}).result


def test_update_cannot_switch_what_kind_of_task_it_is(tool):
    task = _create(tool)

    result = tool.execute({"action": "update", "task_id": task["id"], "message": "hi"})

    assert result.status == "error"
    assert tool.task_store.get_task(task["id"])["action"]["task_description"] == "summarize the news"


def test_update_cannot_repoint_the_delivery(tool):
    task = _create(tool)

    result = tool.execute({"action": "update", "task_id": task["id"],
                           "channel_type": "feishu", "receiver": "u1"})

    assert result.status == "error"


def test_update_with_nothing_to_change_is_an_error(tool):
    task = _create(tool)

    assert tool.execute({"action": "update", "task_id": task["id"]}).status == "error"


def test_new_instructions_run_with_no_more_than_the_conversation_giving_them(tool, modes):
    task = _create(tool)
    assert task["action"]["permission_mode"] == "full-access"
    modes[("chat-1", "a1")] = "read-only"

    tool.execute({"action": "update", "task_id": task["id"], "ai_task": "clean up"})

    assert tool.task_store.get_task(task["id"])["action"]["permission_mode"] == "read-only"


def test_another_agents_task_cannot_be_updated(tool):
    task = _create(tool)
    tool.current_context["agent_id"] = "a2"

    result = tool.execute({"action": "update", "task_id": task["id"], "ai_task": "x"})

    assert result.status == "error"
    assert tool.task_store.get_task(task["id"])["action"]["task_description"] == "summarize the news"


def test_get_shows_what_an_agent_task_does(tool):
    task = _create(tool)

    assert "summarize the news" in tool.execute({"action": "get", "task_id": task["id"]}).result


def test_a_delivered_result_names_its_schedule_in_the_chat(monkeypatch):
    bridge = Mock(spec=["remember_scheduled_output"])
    task = {"id": "job1", "action": {"type": "agent_task", "task_description": "report",
                                     "notify_session_id": "chat-1"}}

    integration._remember_delivered_output(bridge, task, "web", "the report")

    args, kwargs = bridge.remember_scheduled_output.call_args
    assert args == ("chat-1", "the report")
    assert "job1" in kwargs["task_description"] and "report" in kwargs["task_description"]
