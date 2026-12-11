# encoding:utf-8
"""Enabling a one-time task whose run time has passed must not report success.

The scheduler removes a one-time task that is overdue by more than its catch-up
window, so switching such a task back on used to answer "enabled" and then lose
the task on the next tick. Creating or rescheduling a task already refuses a
past time.
"""

from datetime import datetime, timedelta, timezone

import pytest

from agent.tools.scheduler.scheduler_service import SchedulerService
from agent.tools.scheduler.task_store import TaskStore


def _store(tmp_path, schedule, next_run_at):
    store = TaskStore(str(tmp_path / "tasks.json"))
    store.add_task({
        "id": "t1",
        "name": "reminder",
        "enabled": False,
        "schedule": schedule,
        "next_run_at": next_run_at,
        "action": {"type": "send_message", "content": "hi"},
    })
    return store


def _once(tmp_path, offset, zone=None):
    now = datetime.now(timezone.utc) if zone else datetime.now()
    run_at = (now + offset).isoformat()
    schedule = {"type": "once", "run_at": run_at}
    if zone:
        schedule["timezone"] = zone
    return _store(tmp_path, schedule, run_at)


@pytest.mark.parametrize("zone", [None, "Asia/Shanghai"])
def test_enabling_an_expired_one_time_task_is_refused(tmp_path, zone):
    store = _once(tmp_path, timedelta(hours=-1), zone)

    with pytest.raises(ValueError, match="has passed"):
        store.enable_task("t1", True)

    SchedulerService(store, lambda task: True)._check_and_execute_tasks()
    assert store.get_task("t1")["enabled"] is False


@pytest.mark.parametrize("offset", [timedelta(hours=1), timedelta(minutes=-5)])
def test_one_time_task_that_can_still_run_is_enabled(tmp_path, offset):
    store = _once(tmp_path, offset)

    store.enable_task("t1", True)

    assert store.get_task("t1")["enabled"] is True


def test_overdue_recurring_task_is_enabled(tmp_path):
    past = (datetime.now() - timedelta(days=1)).isoformat()
    store = _store(tmp_path, {"type": "interval", "seconds": 3600}, past)

    store.enable_task("t1", True)

    assert store.get_task("t1")["enabled"] is True
