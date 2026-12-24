# encoding:utf-8
"""A one-time task that missed its run stays in the store.

The scheduler skips a run that is more than ten minutes late. A recurring task
then moves on to its next occurrence, but a one-time task was deleted, with only
a server-side log. The reminder was gone from the task list, and the week view
could not offer the missed run to be made up by hand.
"""

import time
from datetime import datetime, timedelta, timezone

import pytest

from agent.tools.scheduler import scheduler_service
from agent.tools.scheduler.calendar import build_calendar, executions_from_runs
from agent.tools.scheduler.scheduler_service import SchedulerService
from agent.tools.scheduler.scheduler_tool import SchedulerTool
from agent.tools.scheduler.task_store import TaskStore


def _store(tmp_path, offset, zone=None):
    now = datetime.now(timezone.utc) if zone else datetime.now()
    run_at = (now + offset).isoformat()
    schedule = {"type": "once", "run_at": run_at}
    if zone:
        schedule["timezone"] = zone
    store = TaskStore(str(tmp_path / "tasks.json"))
    store.add_task({
        "id": "t1",
        "name": "dentist",
        "enabled": True,
        "created_at": (datetime.now() - timedelta(days=1)).isoformat(),
        "schedule": schedule,
        "next_run_at": run_at,
        "action": {"type": "send_message", "content": "Call the dentist", "receiver": "u1"},
    })
    return store


def _service(store, result=True):
    calls = []

    def execute(task, trigger="scheduled"):
        calls.append(trigger)
        return result

    return SchedulerService(store, execute), calls


def _tool(store):
    tool = SchedulerTool()
    tool.task_store = store
    return tool


@pytest.mark.parametrize("zone", [None, "Asia/Shanghai"])
def test_a_one_time_task_missed_while_the_process_was_away_is_kept(tmp_path, zone):
    store = _store(tmp_path, timedelta(hours=-1), zone)
    service, calls = _service(store)

    service._check_and_execute_tasks()
    service._check_and_execute_tasks()

    task = store.get_task("t1")
    assert task is not None
    assert task["action"]["content"] == "Call the dentist"
    assert task["next_run_at"] is None
    assert calls == [], "a missed run must not be delivered late"


def test_a_one_time_task_whose_delivery_keeps_failing_is_kept(tmp_path, monkeypatch):
    class Clock(datetime):
        current = datetime.now()

        @classmethod
        def now(cls, tz=None):
            return cls.current if tz is None else cls.current.astimezone(tz)

    monkeypatch.setattr(scheduler_service, "datetime", Clock)
    store = _store(tmp_path, timedelta(seconds=-1))
    service, calls = _service(store, result=False)

    # The channel stays offline for twenty minutes.
    for _ in range(40):
        service._check_and_execute_tasks()
        Clock.current += timedelta(seconds=30)

    assert store.get_task("t1") is not None
    assert 0 < len(calls) < 40, "retries end with the catch-up window"


def test_the_week_view_shows_the_missed_run_and_run_now_makes_it_up(tmp_path):
    store = _store(tmp_path, timedelta(hours=-1))
    service, calls = _service(store)
    service._check_and_execute_tasks()
    now = time.time()
    bounds = [now - 86400, now + 86400]

    items = build_calendar(store.list_tasks(), [], bounds, now)["items"]
    assert [item["status"] for item in items] == ["missed"]

    service.run_task_now("t1")
    deadline = time.monotonic() + 5
    while not store.get_task("t1").get("last_run_at") and time.monotonic() < deadline:
        time.sleep(0.01)
    assert calls == ["manual"]

    runs = [{"run_id": "r1", "task_id": "t1", "status": "done", "started_at": now, "trigger": "manual"}]
    items = build_calendar(store.list_tasks(), executions_from_runs(runs, set()), bounds, now)["items"]
    assert [item["status"] for item in items] == ["done"]


def test_a_missed_task_runs_after_it_gets_a_new_time(tmp_path):
    store = _store(tmp_path, timedelta(hours=-1))
    service, calls = _service(store)
    service._check_and_execute_tasks()

    _tool(store)._update_task(task_id="t1", schedule_type="once", schedule_value="+1s")
    time.sleep(1.1)
    service._check_and_execute_tasks()

    assert calls == ["scheduled"]
    assert store.get_task("t1") is None, "a one-time task that ran is still removed"


def test_the_agent_sees_that_the_task_was_missed(tmp_path):
    store = _store(tmp_path, timedelta(hours=-1))
    _service(store)[0]._check_and_execute_tasks()

    assert "已错过" in _tool(store)._list_tasks()
    assert "已错过" in _tool(store)._get_task(task_id="t1")


def test_a_missed_task_cannot_be_paused_and_resumed_into_running(tmp_path):
    store = _store(tmp_path, timedelta(hours=-1))
    _service(store)[0]._check_and_execute_tasks()
    store.enable_task("t1", False)

    with pytest.raises(ValueError, match="has passed"):
        store.enable_task("t1", True)
