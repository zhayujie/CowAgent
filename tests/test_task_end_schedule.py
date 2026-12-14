# encoding:utf-8
"""A schedule's run turning its own schedule off once it is no longer needed,
and touching nothing else."""

from types import SimpleNamespace
from unittest.mock import patch

import pytest

from agent.task import store as st
from agent.tools.scheduler.task_store import TaskStore as ScheduleStore


@pytest.fixture
def store(tmp_path):
    instance = st.TaskStore(str(tmp_path / "tasks.db"))
    with patch.object(st, "_store", instance), patch("agent.task.runner.wake_runner"):
        yield instance


@pytest.fixture
def schedules(tmp_path):
    instance = ScheduleStore(str(tmp_path / "scheduler" / "tasks.json"))
    with patch("agent.tools.scheduler.integration.get_task_store", return_value=instance):
        yield instance


def _schedule(schedules, sid, kind="interval"):
    schedule = {"type": "interval", "seconds": 300} if kind == "interval" else {"type": "once", "run_at": "2030-01-01T08:00:00"}
    schedules.add_task({
        "id": sid, "name": f"watch {sid}", "enabled": True, "schedule": schedule,
        "action": {"type": "agent_task", "task_description": "check CI; stop once it passes"},
    })


def _run_of(store, schedule_id, source=st.SOURCE_SCHEDULE):
    origin = {"channel_type": "feishu", "receiver": "u1", "session_id": "u1", "agent_id": "dev"}
    return store.create_task("watch", "check CI", agent_id="dev", source=source,
                             origin=origin, schedule_id=schedule_id)


def _tool(context):
    from agent.tools.task.task import TaskTool

    tool = TaskTool()
    tool.context = SimpleNamespace(_current_context=context)
    return tool


def _schedule_ctx(task):
    return {"is_task": True, "is_scheduled_task": True, "task_id": str(task["id"])}


def test_a_schedule_run_turns_off_only_its_own_schedule(store, schedules):
    _schedule(schedules, "mine")
    _schedule(schedules, "other")
    run = _run_of(store, "mine")

    result = _tool(_schedule_ctx(run)).execute({"action": "end_schedule", "task_id": "other"})

    assert result.status == "success"
    assert schedules.get_task("mine")["enabled"] is False
    assert schedules.get_task("other")["enabled"] is True
    # Turned off, not removed: it stays listed and can be turned back on.
    assert schedules.get_task("mine")["action"]["task_description"]


def test_ending_twice_or_a_one_time_schedule_changes_nothing(store, schedules):
    _schedule(schedules, "mine")
    run = _run_of(store, "mine")
    tool = _tool(_schedule_ctx(run))
    tool.execute({"action": "end_schedule"})
    again = tool.execute({"action": "end_schedule"})
    assert again.status == "success" and "already" in str(again.result)

    _schedule(schedules, "once", kind="once")
    once_run = _run_of(store, "once")
    result = _tool(_schedule_ctx(once_run)).execute({"action": "end_schedule"})
    assert result.status == "success"
    assert schedules.get_task("once")["enabled"] is True


def test_only_a_schedule_run_can_end_a_schedule(store, schedules):
    _schedule(schedules, "mine")
    child = _run_of(store, "mine", source=st.SOURCE_TASK)
    # A task split off from a scheduled run is not the schedule's run.
    result = _tool(_schedule_ctx(child)).execute({"action": "end_schedule"})
    assert result.status == "error"

    plain = _run_of(store, "", source=st.SOURCE_CHAT)
    result = _tool({"is_task": True, "task_id": str(plain["id"])}).execute({"action": "end_schedule"})
    assert result.status == "error"

    result = _tool({"channel_type": "web", "session_id": "s"}).execute({"action": "end_schedule"})
    assert result.status == "error"
    assert schedules.get_task("mine")["enabled"] is True


def test_end_schedule_is_offered_only_in_a_schedule_run(store):
    run = _run_of(store, "mine")
    scheduled = _tool(_schedule_ctx(run))
    assert "end_schedule" in scheduled.params["properties"]["action"]["enum"]
    assert "end_schedule" in scheduled.description

    background = _tool({"is_task": True, "task_id": str(run["id"])})
    assert background.params["properties"]["action"]["enum"] == ["create"]
    assert "end_schedule" not in background.description

    chat = _tool({"channel_type": "web", "session_id": "s"})
    assert "end_schedule" not in chat.params["properties"]["action"]["enum"]
    assert "end_schedule" not in chat.description


def test_a_background_run_is_shown_only_what_it_can_use(store):
    run = _run_of(store, "mine")
    tool = _tool(_schedule_ctx(run))
    assert tool.params["properties"]["action"]["enum"] == ["create", "end_schedule"]
    assert "task_id" not in tool.params["properties"]
    for action in ("- list", "- follow", "- cancel", "- delete"):
        assert action not in tool.description
