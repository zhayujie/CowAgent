"""Edits to the next task in a tick take effect before it is claimed or expired."""
from datetime import datetime, timedelta

import pytest

from agent.tools.scheduler import scheduler_service
from agent.tools.scheduler.scheduler_service import SchedulerService
from agent.tools.scheduler.task_store import TaskStore


@pytest.mark.parametrize("edit", ["disable", "delete", "postpone_expired", "change_action"])
def test_edit_while_previous_callback_runs(tmp_path, monkeypatch, edit):
    now = datetime(2026, 1, 15, 12)

    class Clock(datetime):
        @classmethod
        def now(cls):
            return now

    monkeypatch.setattr(scheduler_service, "datetime", Clock)
    store = TaskStore(str(tmp_path / "tasks.json"))
    due = now - timedelta(seconds=1)
    old = due - timedelta(hours=1) if edit == "postpone_expired" else due
    future = (now + timedelta(days=1)).isoformat()
    for name, at, created in [("first", due, now), ("second", old, old)]:
        store.add_task({
            "id": name, "name": name, "action": {"content": "original"},
            "created_at": created.isoformat(), "next_run_at": at.isoformat(),
            "schedule": {"type": "once", "run_at": at.isoformat()},
        })

    calls = []

    def execute(task):
        calls.append((task["id"], task["action"]["content"]))
        if task["id"] == "first":
            if edit == "disable":
                store.enable_task("second", False)
            elif edit == "delete":
                store.delete_task("second")
            elif edit == "postpone_expired":
                store.update_task("second", {"schedule": {"type": "once", "run_at": future},
                                             "next_run_at": future})
            else:
                store.update_task("second", {"action": {"content": "updated"}})
        return True

    SchedulerService(store, execute)._check_and_execute_tasks()
    if edit == "change_action":
        assert calls == [("first", "original"), ("second", "updated")]
    else:
        assert calls == [("first", "original")]
    if edit == "postpone_expired":
        assert store.get_task("second")["next_run_at"] == future
    elif edit == "disable":
        assert store.get_task("second")["enabled"] is False
