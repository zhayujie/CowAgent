"""A scheduled agent task can name the model its runs use; empty keeps the
Agent's own."""

from unittest.mock import patch

from agent.tools.scheduler.task_store import TaskStore
from test_scheduler_console_only import _CONSOLE, _post, _stored, scheduler_api

_SCHEDULE = {"type": "cron", "expression": "0 9 * * 1"}


def _create(tmp_path, action):
    store = TaskStore(str(tmp_path / "tasks.json"))
    with patch.object(scheduler_api, "_console_task_agent_id", return_value="main"):
        res = _post(scheduler_api.SchedulerCreateHandler, store,
                    {"name": "report", "schedule": _SCHEDULE, "action": action})
    assert res["status"] == "success", res
    return store.get_task(res["task"]["id"])["action"]


def test_create_keeps_the_model_of_an_agent_task(tmp_path):
    action = _create(tmp_path, dict(_CONSOLE, model=" gpt-x ", provider="openai"))
    assert action["model"] == "gpt-x"
    assert action["provider"] == "openai"


def test_create_drops_an_empty_model_and_one_on_a_message(tmp_path):
    assert "model" not in _create(tmp_path, dict(_CONSOLE, model="", provider="openai"))
    message = {"type": "send_message", "channel_type": "web", "receiver": "", "content": "hi",
               "model": "gpt-x", "provider": "openai"}
    action = _create(tmp_path, message)
    assert "model" not in action and "provider" not in action


def _update(store, action):
    with patch.object(scheduler_api, "_console_task_agent_id", return_value="main"):
        res = _post(scheduler_api.SchedulerUpdateHandler, store, {"task_id": "job1", "action": action})
    assert res["status"] == "success", res
    return store.get_task("job1")["action"]


def test_update_sets_keeps_and_clears_the_model(tmp_path):
    store = _stored(tmp_path, dict(_CONSOLE))
    assert _update(store, dict(_CONSOLE, model="gpt-x", provider="openai"))["model"] == "gpt-x"
    # An editor that does not know the field leaves it alone.
    assert _update(store, dict(_CONSOLE))["model"] == "gpt-x"
    cleared = _update(store, dict(_CONSOLE, model="", provider=""))
    assert "model" not in cleared and "provider" not in cleared


def test_each_firing_runs_on_the_schedule_model():
    from agent.task import runner

    sched = {"id": "job1", "name": "report", "action": dict(_CONSOLE, model="gpt-x", provider="openai")}
    with patch.object(runner.st, "get_task_store") as store, \
            patch.object(runner, "create_task") as create:
        store.return_value.count_tasks.return_value = 0
        assert runner.handoff_scheduled_task(sched, "main")
    assert create.call_args.kwargs["model"] == "gpt-x"
    assert create.call_args.kwargs["provider"] == "openai"
