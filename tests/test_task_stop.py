# encoding:utf-8
"""Stopping tasks: a stopped run, a stopped reply and what comes after."""

import json
import threading
import time
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from agent.protocol.agent_stream import AgentStreamExecutor
from agent.protocol.cancel import AgentCancelledError
from agent.task import overview
from agent.task import runner
from agent.task import store as st
from bridge.reply import Reply, ReplyType

_SCHEDULE = {"id": "job1", "name": "daily", "action": {
    "type": "agent_task", "channel_type": "feishu", "receiver": "u1", "task_description": "report"}}


@pytest.fixture(autouse=True)
def _zh():
    with patch("common.i18n.get_language", return_value="zh"):
        yield


@pytest.fixture
def store(tmp_path):
    instance = st.TaskStore(str(tmp_path / "tasks.db"))
    with patch.object(st, "_store", instance):
        yield instance


def _running(store, **fields):
    task = store.create_task("t", "do it")
    store.claim_next(1)
    if fields:
        store.update_task(task["id"], **fields)
    return store.get_task(task["id"])


def _reply(text="partial", cancelled=False):
    reply = Reply(ReplyType.TEXT, text)
    reply.cancelled = cancelled
    return reply


# --- a reply the user stopped ---------------------------------------------------

def test_a_stopped_reply_waits_for_the_user_and_is_not_delivered(store):
    task = _running(store)
    with patch("agent.task.runner.deliver_result") as deliver:
        runner.TaskRunner()._finish(task, _reply(cancelled=True))
    deliver.assert_not_called()
    after = store.get_task(task["id"])
    assert after["status"] == st.WAITING and after["result"] == "partial"
    assert overview.status_line(after) == "回复已中断，等用户继续"


def test_a_follow_up_the_stopped_run_never_read_carries_it_on(store):
    task = _running(store)
    store.append_pending_input(task["id"], "do this instead")
    with patch("agent.task.runner.deliver_result") as deliver:
        runner.TaskRunner()._finish(task, _reply(cancelled=True))
    deliver.assert_not_called()
    assert store.get_task(task["id"])["status"] == st.QUEUED


def test_a_message_sent_after_stopping_the_reply_waits_for_the_next_round(store):
    from agent.protocol import get_cancel_registry

    task = _running(store)
    active = runner.TaskRunner()
    active._active[task["id"]] = "task_stop_test"
    get_cancel_registry().register("task_stop_test").set()
    bridge = MagicMock()
    try:
        with patch("agent.task.runner.get_runner", return_value=active), \
                patch("agent.task.runner._get_bridge", return_value=bridge):
            assert runner.reply_to_task(task["id"], "do this instead") == "queued"
    finally:
        get_cancel_registry().unregister("task_stop_test")
    # The stopping round would drop it; the next one reads it.
    bridge.steer_session.assert_not_called()
    with patch("agent.task.runner.deliver_result") as deliver:
        active._finish(task, _reply(cancelled=True))
    deliver.assert_not_called()
    after = store.get_task(task["id"])
    assert after["status"] == st.QUEUED and after["pending_input"] == "do this instead"


def test_a_finished_reply_is_still_delivered(store):
    task = _running(store)
    with patch("agent.task.runner.deliver_result") as deliver:
        runner.TaskRunner()._finish(task, _reply("all done"))
    deliver.assert_called_once()
    assert store.get_task(task["id"])["status"] == st.DONE


def test_a_message_carries_a_stopped_reply_on(store):
    task = _running(store, status=st.WAITING)
    with patch("agent.task.runner.wake_runner") as wake:
        assert runner.reply_to_task(task["id"], "go on") == "reopened"
    wake.assert_called_once()
    after = store.get_task(task["id"])
    assert after["status"] == st.QUEUED and after["pending_input"] == "go on"


def test_a_message_does_not_skip_an_open_approval(store):
    task = _running(store, status=st.WAITING)
    store.create_approval(task["id"], "Send the email?", session_id=task["session_id"])
    with patch("agent.task.runner.wake_runner") as wake:
        assert runner.reply_to_task(task["id"], "and cc me") == "queued"
    wake.assert_not_called()
    after = store.get_task(task["id"])
    assert after["status"] == st.WAITING and after["pending_input"] == "and cc me"
    assert overview.status_line(after) == "等用户审批"


def test_the_board_tells_a_stopped_reply_from_an_open_approval(store):
    stopped = _running(store, status=st.WAITING)
    asking = _running(store, status=st.WAITING)
    store.create_approval(asking["id"], "Send it?", session_id=asking["session_id"])
    assert store.tasks_awaiting_approval([stopped["id"], asking["id"]]) == {asking["id"]}
    assert store.tasks_awaiting_approval([]) == set()


def _api_get(handler, params=None, args=()):
    from channel.web.api import tasks as api

    with patch.object(api, "_require_auth"), patch.object(api.web, "header"), \
            patch.object(api.web, "input", side_effect=lambda **d: SimpleNamespace(**{**d, **(params or {})})), \
            patch.object(api, "_default_agent_id", return_value="a1"):
        return json.loads(handler().GET(*args))


def test_the_api_says_which_waiting_tasks_ask_for_an_approval(store):
    from channel.web.api import tasks as api

    stopped = _running(store, status=st.WAITING)
    asking = _running(store, status=st.WAITING)
    store.create_approval(asking["id"], "Send it?", session_id=asking["session_id"])
    running = _running(store)
    cards = {t["id"]: t for t in _api_get(api.TasksHandler)["tasks"]}
    assert cards[stopped["id"]]["awaiting_approval"] is False
    assert cards[asking["id"]]["awaiting_approval"] is True
    assert "awaiting_approval" not in cards[running["id"]]
    assert _api_get(api.TaskDetailHandler, args=(str(stopped["id"]),))["task"]["awaiting_approval"] is False


def test_the_task_list_tells_a_stopped_reply_from_an_open_approval(store):
    stopped = _running(store, status=st.WAITING)
    asking = _running(store, status=st.WAITING)
    store.create_approval(asking["id"], "Send it?", session_id=asking["session_id"])
    lines = overview.task_lines([store.get_task(stopped["id"]), store.get_task(asking["id"])])
    assert lines[0].endswith("回复已中断，等用户继续") and lines[1].endswith("等用户审批")


# --- stopping a task ----------------------------------------------------------

def test_a_run_in_flight_is_stopping_until_it_ends(store):
    task = _running(store)
    active = MagicMock()
    active.is_active.return_value = True
    with patch("agent.task.runner.get_runner", return_value=active):
        assert runner.cancel_task(task["id"])
        assert store.get_task(task["id"])["status"] == st.STOPPING
        assert runner.cancel_task(task["id"])  # asking again is not an error
    active.cancel.assert_called_once_with(task["id"])
    assert overview.status_line(store.get_task(task["id"])) == "正在停止"
    assert runner.reply_to_task(task["id"], "wait") is None

    # The run winds down as cancelled, and is not delivered or failed.
    with patch("agent.task.runner._run_agent", return_value=_reply(cancelled=True)), \
            patch("agent.task.runner.deliver_result") as deliver:
        runner.TaskRunner()._run(store.get_task(task["id"]), "a1", "tok")
    deliver.assert_not_called()
    after = store.get_task(task["id"])
    assert after["status"] == st.CANCELLED and after["finished_at"]


def test_a_run_that_crashes_while_stopping_still_ends_cancelled(store):
    task = _running(store, status=st.STOPPING)
    with patch("agent.task.runner._run_agent", side_effect=RuntimeError("boom")):
        runner.TaskRunner()._run(store.get_task(task["id"]), "a1", "tok")
    assert store.get_task(task["id"])["status"] == st.CANCELLED


def test_approvals_raised_while_stopping_expire_with_the_task(store):
    task = _running(store, status=st.STOPPING)
    store.create_approval(task["id"], "Post it?", session_id=task["session_id"])
    with patch("agent.task.runner._run_agent", return_value=_reply(cancelled=True)):
        runner.TaskRunner()._run(store.get_task(task["id"]), "a1", "tok")
    assert store.get_task(task["id"])["status"] == st.CANCELLED
    assert not store.pending_for_task(task["id"])


def test_a_task_with_nothing_running_here_is_cancelled_at_once(store):
    task = _running(store, status=st.WAITING)
    idle = MagicMock()
    idle.is_active.return_value = False
    with patch("agent.task.runner.get_runner", return_value=idle):
        assert runner.cancel_task(task["id"])
    assert store.get_task(task["id"])["status"] == st.CANCELLED


def test_a_restart_ends_tasks_left_stopping(store):
    stopping = _running(store, status=st.STOPPING)
    running = store.create_task("r", "p")
    store.claim_next(1)
    assert store.requeue_interrupted() == 1
    assert store.get_task(running["id"])["status"] == st.QUEUED
    after = store.get_task(stopping["id"])
    assert after["status"] == st.CANCELLED and after["finished_at"]


# --- schedules ------------------------------------------------------------------

@pytest.fixture
def scheduled(store):
    with patch("agent.task.runner.wake_runner"):
        yield store


def _fire(store):
    assert runner.handoff_scheduled_task(_SCHEDULE, "a1", "scheduled")
    return store.list_tasks(schedule_id="job1")


def test_a_stopped_firing_stays_open_and_lets_the_next_one_through(scheduled):
    first = _fire(scheduled)[0]
    scheduled.update_task(first["id"], status=st.WAITING)
    tasks = _fire(scheduled)
    assert len(tasks) == 2 and len({t["session_id"] for t in tasks}) == 2
    assert scheduled.get_task(first["id"])["status"] == st.WAITING


def test_a_firing_waiting_for_approval_holds_the_schedule(scheduled):
    first = _fire(scheduled)[0]
    scheduled.update_task(first["id"], status=st.WAITING)
    scheduled.create_approval(first["id"], "Post it?", session_id=first["session_id"])
    assert len(_fire(scheduled)) == 1


@pytest.mark.parametrize("status", [st.QUEUED, st.RUNNING, st.STOPPING])
def test_a_firing_still_going_holds_the_schedule(scheduled, status):
    first = _fire(scheduled)[0]
    scheduled.update_task(first["id"], status=status)
    assert len(_fire(scheduled)) == 1


def test_many_stopped_firings_do_not_hide_one_still_running(scheduled):
    first = _fire(scheduled)[0]
    scheduled.update_task(first["id"], status=st.RUNNING)
    for _ in range(60):
        stopped = scheduled.create_task("old", "p", source=st.SOURCE_SCHEDULE, schedule_id="job1")
        scheduled.update_task(stopped["id"], status=st.WAITING)
    runner.handoff_scheduled_task(_SCHEDULE, "a1", "scheduled")
    assert scheduled.count_tasks(schedule_id="job1") == 61


# --- the model call ---------------------------------------------------------------

def _executor(monkeypatch, call_stream, cancel_event):
    executor = AgentStreamExecutor.__new__(AgentStreamExecutor)
    executor.model = MagicMock(model="m", call_stream=call_stream,
                               fallback_available=lambda: False, use_fallback=lambda: False)
    executor.agent = None
    executor.messages = []
    executor.tools = {}
    executor.system_prompt = ""
    executor.cancel_event = cancel_event
    for name in ("_validate_and_fix_messages", "_emit_event"):
        monkeypatch.setattr(executor, name, lambda *a, **k: None)
    monkeypatch.setattr(executor, "_prepare_messages", lambda: [])
    monkeypatch.setattr(executor, "_identify_complete_turns", lambda: [])
    monkeypatch.setattr(executor, "_is_thinking_enabled", lambda: False)
    return executor


def test_an_error_after_a_stop_ends_the_run_instead_of_retrying(monkeypatch):
    calls = []

    def call_stream(request):
        calls.append(1)
        raise Exception("Read timeout while streaming")

    stop = threading.Event()
    stop.set()
    with pytest.raises(AgentCancelledError):
        _executor(monkeypatch, call_stream, stop)._call_llm_stream(retry_on_empty=False)
    assert len(calls) == 1


def test_a_stop_cuts_the_retry_wait_short(monkeypatch):
    calls = []

    def call_stream(request):
        calls.append(1)
        raise Exception("Read timeout while streaming")

    stop = threading.Event()
    threading.Timer(0.2, stop.set).start()
    started = time.monotonic()
    with pytest.raises(AgentCancelledError):
        _executor(monkeypatch, call_stream, stop)._call_llm_stream(retry_on_empty=False)
    assert time.monotonic() - started < 1.5  # the first wait alone is 2s
    assert len(calls) == 1
