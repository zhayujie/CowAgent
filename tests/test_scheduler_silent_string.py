"""The scheduler's silent flag is a JSON boolean, but models sometimes quote it.

A quoted "false" must not make the task silent: bool("false") is True, and a
silent task runs without ever sending its result to the chat.
"""

import pytest

from agent.tools.scheduler.scheduler_tool import SchedulerTool
from agent.tools.scheduler.task_store import TaskStore
from bridge.context import Context, ContextType


@pytest.fixture
def tool(tmp_path, monkeypatch):
    monkeypatch.setattr("agent.workspace.session_prefs.get_prefs",
                        lambda session_id, agent_id=None: {})
    monkeypatch.setattr("agent.permission.global_mode", lambda: "full-access")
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


def _create(tool, silent):
    result = tool.execute({"action": "create", "name": "daily", "ai_task": "summarize the news",
                           "schedule_type": "cron", "schedule_value": "0 9 * * *",
                           "silent": silent})
    assert result.status == "success", result.result
    return tool.task_store.list_tasks()[0]


@pytest.mark.parametrize("value", ["false", "False", " false ", "0"])
def test_quoted_false_on_create_keeps_the_task_delivering(tool, value):
    task = _create(tool, value)
    assert "silent" not in task["action"]


@pytest.mark.parametrize("value", ["true", "True", " TRUE ", "1"])
def test_quoted_true_on_create_makes_the_task_silent(tool, value):
    assert _create(tool, value)["action"]["silent"] is True


@pytest.mark.parametrize("value", ["false", "0"])
def test_quoted_false_on_update_turns_silent_mode_off(tool, value):
    task = _create(tool, True)
    result = tool.execute({"action": "update", "task_id": task["id"], "silent": value})
    assert result.status == "success", result.result
    assert "silent" not in tool.task_store.get_task(task["id"])["action"]


def test_quoted_true_on_update_turns_silent_mode_on(tool):
    task = _create(tool, False)
    result = tool.execute({"action": "update", "task_id": task["id"], "silent": "true"})
    assert result.status == "success", result.result
    assert tool.task_store.get_task(task["id"])["action"]["silent"] is True


def test_boolean_values_still_work(tool):
    assert _create(tool, True)["action"]["silent"] is True
    tool.task_store.delete_task(tool.task_store.list_tasks()[0]["id"])
    assert "silent" not in _create(tool, False)["action"]
