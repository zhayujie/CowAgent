"""Scheduled tasks whose result stays in the console: created without a
recipient, run on a picked Agent, and recorded instead of sent."""

import json
import sys
import types
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from agent.task import store as st
from agent.tools.scheduler import integration
from agent.tools.scheduler.task_store import TaskStore

if "web" not in sys.modules:
    web_stub = types.ModuleType("web")
    web_stub.HTTPError = type("HTTPError", (Exception,), {})
    web_stub.cookies = lambda: {}
    web_stub.header = lambda *args, **kwargs: None
    web_stub.data = lambda: b"{}"
    web_stub.input = lambda **kwargs: types.SimpleNamespace(**kwargs)
    web_stub.setcookie = lambda *args, **kwargs: None
    web_stub.seeother = lambda *args, **kwargs: Exception("seeother")
    web_stub.notfound = lambda *args, **kwargs: Exception("notfound")
    web_stub.badrequest = lambda *args, **kwargs: Exception("badrequest")
    web_stub.application = lambda *args, **kwargs: types.SimpleNamespace(wsgifunc=lambda: None)
    web_stub.httpserver = types.SimpleNamespace(
        LogMiddleware=type("LogMiddleware", (), {"log": lambda *args, **kwargs: None}),
        StaticMiddleware=lambda app: app,
        WSGIServer=lambda *args, **kwargs: types.SimpleNamespace(serve_forever=lambda: None),
    )
    sys.modules["web"] = web_stub

from channel.web.api import scheduler as scheduler_api

_CONSOLE = {"type": "agent_task", "channel_type": "web", "receiver": "", "task_description": "weekly report"}


def _post(handler, store, payload):
    with patch.object(scheduler_api, "_require_auth"), \
            patch.object(scheduler_api.web, "header"), \
            patch.object(scheduler_api.web, "data", return_value=json.dumps(payload).encode()), \
            patch.object(scheduler_api, "_global_task_store", return_value=store):
        return json.loads(handler().POST())


def _registry(*enabled):
    def get(agent_id, require_enabled=False):
        if agent_id not in enabled:
            raise KeyError(agent_id)
        return SimpleNamespace(id=agent_id)
    return SimpleNamespace(get=get, default_agent_id="main")


def test_console_only_is_a_web_action_without_receiver():
    assert integration.is_console_only({"channel_type": "web", "receiver": ""})
    assert integration.is_console_only({"channel_type": "web"})
    assert not integration.is_console_only({"channel_type": "web", "receiver": "session-1"})
    assert not integration.is_console_only({"channel_type": "feishu", "receiver": ""})
    assert not integration.is_console_only(None)


def test_console_agent_is_the_picked_one_when_enabled():
    with patch("agent.registry.get_agent_registry", return_value=_registry("helper")):
        assert scheduler_api._console_task_agent_id("helper") == "helper"
        assert scheduler_api._console_task_agent_id("gone") == "main"
        assert scheduler_api._console_task_agent_id("") == "main"


def test_create_without_channel_makes_a_console_task(tmp_path):
    store = TaskStore(str(tmp_path / "tasks.json"))
    with patch.object(scheduler_api, "_console_task_agent_id", return_value="helper") as pick:
        res = _post(scheduler_api.SchedulerCreateHandler, store, {
            "name": "Weekly report",
            "schedule": {"type": "cron", "expression": "0 9 * * 1"},
            "action": {"type": "agent_task", "channel_type": "web", "receiver": "",
                       "task_description": "summarise the week"},
            "agent_id": "helper",
        })
    assert res["status"] == "success"
    pick.assert_called_once_with("helper")
    saved = store.get_task(res["task"]["id"])
    assert saved["agent_id"] == "helper"
    assert saved["action"] == {"type": "agent_task", "channel_type": "web", "receiver": "",
                               "task_description": "summarise the week", "by_admin": True}


def test_create_still_refuses_a_web_session_as_recipient(tmp_path):
    store = TaskStore(str(tmp_path / "tasks.json"))
    res = _post(scheduler_api.SchedulerCreateHandler, store, {
        "name": "x", "schedule": {"type": "cron", "expression": "0 9 * * 1"},
        "action": {"type": "send_message", "channel_type": "web", "receiver": "session-1", "content": "hi"},
    })
    assert res["status"] == "error"


def _stored(tmp_path, action, agent_id="main"):
    store = TaskStore(str(tmp_path / "tasks.json"))
    store.add_task({
        "id": "job1", "name": "report", "enabled": True, "agent_id": agent_id,
        "created_at": datetime.now().isoformat(), "updated_at": datetime.now().isoformat(),
        "next_run_at": (datetime.now() + timedelta(hours=1)).isoformat(),
        "schedule": {"type": "interval", "seconds": 3600},
        "action": action,
    })
    return store


def test_update_moves_an_im_task_to_the_console(tmp_path):
    store = _stored(tmp_path, {
        "type": "agent_task", "channel_type": "feishu", "instance_id": "feishu", "receiver": "u1",
        "receiver_name": "Ada", "notify_session_id": "u1", "task_description": "report",
    })
    with patch.object(scheduler_api, "_console_task_agent_id", side_effect=lambda a: a or "main"):
        res = _post(scheduler_api.SchedulerUpdateHandler, store, {
            "task_id": "job1", "agent_id": "helper",
            "action": {"type": "agent_task", "channel_type": "web", "receiver": "",
                       "task_description": "report"},
        })
    assert res["status"] == "success"
    saved = store.get_task("job1")
    assert saved["agent_id"] == "helper"
    assert saved["action"]["receiver"] == ""
    assert "instance_id" not in saved["action"] and "notify_session_id" not in saved["action"]


def test_update_moves_a_console_task_to_a_channel(tmp_path):
    store = _stored(tmp_path, dict(_CONSOLE))
    recipients = Mock()
    recipients.get.return_value = {"channel_type": "feishu", "instance_id": "feishu", "receiver": "u1",
                                   "name": "Ada"}
    with patch("agent.tools.scheduler.integration.get_recipient_store", return_value=recipients):
        res = _post(scheduler_api.SchedulerUpdateHandler, store, {
            "task_id": "job1",
            "action": {"type": "agent_task", "channel_type": "feishu", "instance_id": "feishu",
                       "receiver": "u1", "task_description": "report"},
        })
    assert res["status"] == "success", res
    assert store.get_task("job1")["action"]["receiver"] == "u1"


def test_a_console_reminder_is_recorded_not_sent():
    sink = {}
    task = {"id": "job1", "action": {"type": "send_message", "channel_type": "web", "receiver": "",
                                     "content": "stand up"}}
    with patch.object(integration, "_resolve_delivery_channel") as resolve:
        assert integration._execute_send_message(task, Mock(), "main", output_sink=sink)
    resolve.assert_not_called()
    assert sink["preview"] == "stand up"


def test_a_console_agent_task_runs_in_its_own_session_and_keeps_the_result():
    sink = {}
    bridge = Mock()
    bridge.agent_reply.return_value = SimpleNamespace(content="the report")
    task = {"id": "job1", "action": dict(_CONSOLE)}
    with patch.object(integration, "_resolve_delivery_channel") as resolve, \
            patch.object(integration, "_task_permission_mode", return_value="auto"):
        assert integration._execute_agent_task(task, bridge, "helper", output_sink=sink)
    resolve.assert_not_called()
    context = bridge.agent_reply.call_args.kwargs["context"]
    assert context["session_id"] == "scheduler_console_job1"
    assert bridge.agent_reply.call_args.kwargs["clear_history"] is True
    assert context["agent_id"] == "helper"
    assert sink["preview"] == "the report"


@pytest.fixture
def board(tmp_path):
    instance = st.TaskStore(str(tmp_path / "tasks.db"))
    with patch.object(st, "_store", instance):
        yield instance


def test_a_console_background_run_is_done_without_delivery(board):
    from agent.task import runner

    task = board.create_task("report", "p", source=st.SOURCE_SCHEDULE, schedule_id="job1",
                             origin={"channel_type": "web", "receiver": "console"})
    board.update_task(task["id"], status=st.DONE, result="the report")
    with patch("agent.task.origin.send_to_origin") as send, \
            patch("agent.task.origin.send_text_to_origin") as send_text, \
            patch.object(runner, "_record_schedule_run", return_value="r1") as record, \
            patch.object(runner, "_schedule_of", return_value={"id": "job1", "action": dict(_CONSOLE)}), \
            patch.object(runner, "_get_bridge"), \
            patch("agent.tools.scheduler.integration._remember_delivered_output"):
        runner.deliver_result(board.get_task(task["id"]))
    send.assert_not_called()
    send_text.assert_not_called()
    assert record.call_args.kwargs["status"] == "done"
    assert record.call_args.kwargs["output"] == "the report"
